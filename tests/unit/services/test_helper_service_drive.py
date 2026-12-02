"""HelperService network layer: the retrying HTTP client, Google token refresh and Drive reads.

aiohttp is replaced by a scripted fake and asyncio.sleep by a recorder, so nothing touches the
network and retries run instantly.
"""

from unittest.mock import MagicMock

import pytest

import business.services.helperService as helper_module
from business.services.helperService import HelperService
from core.dtos.baseDtos import BaseResponseDto
from core.models.fileModels import RequestResponseModel
from core.utils.fernetHandler import FernetHandler
from tests.unit.helpers import fail, ok


@pytest.fixture
def helper():
    return HelperService(*[MagicMock() for _ in range(12)])


# ================= fake aiohttp =================
class FakeContent:
    def __init__(self, chunks):
        self.chunks = chunks

    async def iter_chunked(self, size):
        for chunk in self.chunks:
            yield chunk


class FakeResponse:
    def __init__(self, status=200, body=None, headers=None, chunks=(), json_error=False):
        self.status = status
        self.body = body if body is not None else {}
        self.headers = headers or {}
        self.content = FakeContent(list(chunks))
        self.json_error = json_error
        self.released = False

    async def json(self):
        if self.json_error:
            raise ValueError("not json")
        return self.body

    def release(self):
        self.released = True


class Network:
    """Scripted sequence of outcomes: a FakeResponse, or an Exception to raise."""

    def __init__(self, script):
        self.script = list(script)
        self.requests = []
        self.sessions = []

    def session_factory(self):
        network = self

        class Session:
            def __init__(self):
                self.closed = False
                network.sessions.append(self)

            async def request(self, method, url, **kwargs):
                network.requests.append((method, url, kwargs))
                outcome = network.script.pop(0)
                if isinstance(outcome, Exception):
                    raise outcome
                return outcome

            async def close(self):
                self.closed = True

        return Session


@pytest.fixture
def sleeps(monkeypatch):
    recorded = []

    async def fake_sleep(seconds):
        recorded.append(seconds)

    monkeypatch.setattr(helper_module.asyncio, "sleep", fake_sleep)
    return recorded


@pytest.fixture
def network(monkeypatch, sleeps):
    def install(*script):
        net = Network(script)
        monkeypatch.setattr(helper_module.aiohttp, "ClientSession", net.session_factory())
        return net

    return install


# ================= _request_with_retries =================
async def test_success_returns_the_json_body_and_closes_the_session(helper, network):
    net = network(FakeResponse(200, {"ok": True}))
    res = await helper._request_with_retries("GET", "https://x.example/a", params={"q": 1})
    assert res.success and res.code == 200 and res.data.json_response == {"ok": True}
    assert net.requests == [("GET", "https://x.example/a", {"headers": None, "params": {"q": 1}, "data": None, "json": None})]
    assert all(s.closed for s in net.sessions)


async def test_non_2xx_fails_immediately_without_retrying(helper, network, sleeps):
    net = network(FakeResponse(404, {"error": "nope"}))
    res = await helper._request_with_retries("GET", "https://x.example/a")
    assert not res.success and res.code == 404 and "404" in res.message
    assert len(net.requests) == 1 and sleeps == []


async def test_non_json_error_body_is_tolerated(helper, network):
    network(FakeResponse(500, json_error=True))
    res = await helper._request_with_retries("GET", "https://x.example/a")
    assert not res.success and res.code == 500


async def test_429_waits_for_retry_after_then_succeeds(helper, network, sleeps):
    net = network(FakeResponse(429, headers={"Retry-After": "3"}), FakeResponse(200, {"a": 1}))
    res = await helper._request_with_retries("GET", "https://x.example/a")
    assert res.success and sleeps == [3] and len(net.requests) == 2


@pytest.mark.parametrize("reason", ["userRateLimitExceeded", "rateLimitExceeded", "quotaExceeded"])
async def test_403_rate_limit_reasons_are_retried(helper, network, sleeps, reason):
    limited = FakeResponse(403, {"error": {"errors": [{"reason": reason}]}})
    net = network(limited, FakeResponse(200, {"a": 1}))
    res = await helper._request_with_retries("GET", "https://x.example/a")
    assert res.success and len(net.requests) == 2 and sleeps == [1]


async def test_other_403_is_a_permission_error_not_retried(helper, network, sleeps):
    net = network(FakeResponse(403, {"error": {"errors": [{"reason": "forbidden"}]}}))
    res = await helper._request_with_retries("GET", "https://x.example/a")
    assert not res.success and res.code == 403 and len(net.requests) == 1 and sleeps == []


async def test_network_errors_back_off_exponentially_then_give_up(helper, network, sleeps):
    net = network(*[ConnectionError("down")] * 4)
    res = await helper._request_with_retries("GET", "https://x.example/a", max_retries=4)
    assert not res.success and res.code == 500 and "Max retries exceeded" in res.message
    assert len(net.requests) == 4
    assert sleeps == [1, 2, 4]  # 2**attempt, no sleep after the last attempt
    assert all(s.closed for s in net.sessions)


async def test_recovers_after_a_transient_network_error(helper, network, sleeps):
    network(ConnectionError("blip"), FakeResponse(200, {"a": 1}))
    res = await helper._request_with_retries("GET", "https://x.example/a")
    assert res.success and sleeps == [1]


async def test_repeated_429_eventually_gives_up(helper, network):
    network(*[FakeResponse(429)] * 3)
    res = await helper._request_with_retries("GET", "https://x.example/a", max_retries=3)
    assert not res.success and res.code == 500 and "Max retries exceeded" in res.message


async def test_streaming_response_yields_chunks_then_closes_the_session(helper, network):
    net = network(FakeResponse(200, chunks=[b"ab", b"", b"cd"]))
    res = await helper._request_with_retries("GET", "https://x.example/f", stream_response=True)
    assert res.success
    assert [chunk async for chunk in res.data.content] == [b"ab", b"cd"]  # empty chunks skipped
    assert net.sessions[0].closed is True


async def test_streaming_error_status_is_reported(helper, network):
    network(FakeResponse(404))
    res = await helper._request_with_retries("GET", "https://x.example/f", stream_response=True)
    assert not res.success and res.code == 404


# ================= get_google_access_token =================
async def test_no_refresh_token_is_a_400(helper):
    res = await helper.get_google_access_token("")
    assert not res.success and res.code == 400


async def test_access_token_is_fetched_with_the_decrypted_refresh_token(helper, monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "secret")
    seen = {}

    async def fake_request(**kwargs):
        seen.update(kwargs)
        return ok(RequestResponseModel(json_response={"access_token": "ya29.token"}))

    helper._request_with_retries = fake_request
    res = await helper.get_google_access_token(FernetHandler.encrypt("refresh-abc"))
    assert res.success and res.data == "ya29.token"
    assert seen["url"] == "https://oauth2.googleapis.com/token" and seen["method"] == "POST"
    fields = {f[0]["name"]: f[2] for f in seen["data"]._fields}
    assert fields["refresh_token"] == "refresh-abc" and fields["grant_type"] == "refresh_token"
    assert fields["client_id"] == "cid"


@pytest.mark.parametrize(
    "response,code",
    [
        (fail(401, "invalid_grant"), 401),
        (ok(None), 500),
        (ok(RequestResponseModel(json_response={})), 500),
        (ok(RequestResponseModel(json_response={"error": "x"})), 500),
    ],
    ids=["google-error", "no-data", "empty-json", "no-access-token"],
)
async def test_access_token_failure_modes(helper, response, code):
    async def fake_request(**kwargs):
        return response

    helper._request_with_retries = fake_request
    res = await helper.get_google_access_token(FernetHandler.encrypt("r"))
    assert not res.success and res.code == code


async def test_access_token_with_an_undecryptable_token_is_a_500(helper):
    res = await helper.get_google_access_token("not-a-fernet-token")
    assert not res.success and res.code == 500


# ================= Drive reads =================
def meta(id, name, mime="application/pdf", size="2048", **extra):
    return {"id": id, "name": name, "mimeType": mime, "size": size, **extra}


FOLDER = "application/vnd.google-apps.folder"


def script_drive(helper, responses):
    """Make _request_with_retries return the given json bodies in order; record the calls."""
    calls = []
    queue = list(responses)

    async def fake_request(**kwargs):
        calls.append(kwargs)
        item = queue.pop(0)
        if isinstance(item, BaseResponseDto):
            return item
        return ok(RequestResponseModel(json_response=item))

    helper._request_with_retries = fake_request
    return calls


async def test_fetch_requires_a_file_id(helper):
    res = await helper.fetch_from_drive("")
    assert not res.success and res.code == 400


async def test_fetch_a_single_file(helper):
    calls = script_drive(helper, [meta("F1", "notes.pdf")])
    res = await helper.fetch_from_drive("F1")
    assert res.success and res.data.data.name == "notes.pdf" and res.data.data.size == "2.00 KB"
    assert res.data.children == []
    assert calls[0]["url"].endswith("/files/F1")


async def test_fetch_a_folder_walks_its_children_and_pages(helper):
    calls = script_drive(
        helper,
        [
            meta("D1", "Course", FOLDER),
            {"files": [meta("F1", "a.pdf")], "nextPageToken": "page2"},
            {"files": [meta("F2", "b.pdf")]},
        ],
    )
    res = await helper.fetch_from_drive("D1")
    assert res.success
    assert [c.data.name for c in res.data.children] == ["a.pdf", "b.pdf"]
    assert calls[2]["params"]["pageToken"] == "page2"
    assert "'D1' in parents" in calls[1]["params"]["q"]


async def test_fetch_recurses_into_subfolders(helper):
    script_drive(
        helper,
        [
            meta("D1", "Root", FOLDER),
            {"files": [meta("D2", "Sub", FOLDER)]},
            {"files": [meta("F9", "deep.pdf")]},
        ],
    )
    res = await helper.fetch_from_drive("D1")
    sub = res.data.children[0]
    assert sub.data.name == "Sub" and [c.data.name for c in sub.children] == ["deep.pdf"]


async def test_fetch_follows_a_shortcut_and_keeps_the_shortcuts_name(helper):
    script_drive(
        helper,
        [
            meta("S1", "My Shortcut", "application/vnd.google-apps.shortcut", shortcutDetails={"targetId": "T1"}),
            meta("T1", "real-name.pdf"),
        ],
    )
    res = await helper.fetch_from_drive("S1")
    assert res.success and res.data.data.id == "T1" and res.data.data.name == "My Shortcut"


async def test_fetch_detects_a_circular_shortcut(helper):
    script_drive(
        helper,
        [meta("S1", "Loop", "application/vnd.google-apps.shortcut", shortcutDetails={"targetId": "S1"})],
    )
    res = await helper.fetch_from_drive("S1")
    assert not res.success and res.code == 400 and "Circular" in res.message


async def test_fetch_forwards_drive_errors_and_empty_bodies(helper):
    script_drive(helper, [fail(404, "File not found")])
    assert (await helper.fetch_from_drive("X")).code == 404
    script_drive(helper, [{}])
    empty = await helper.fetch_from_drive("X")
    assert not empty.success and empty.code == 500


async def test_fetch_child_listing_failure_is_reported(helper):
    script_drive(helper, [meta("D1", "Root", FOLDER), fail(500, "listing failed")])
    res = await helper.fetch_from_drive("D1")
    assert not res.success and res.code == 500


async def test_fetch_uses_the_api_key_not_a_user_token(helper, monkeypatch):
    monkeypatch.setenv("GOOGLE_TOKEN_API_KEY", "k-123")
    calls = script_drive(helper, [meta("F1", "a.pdf")])
    await helper.fetch_from_drive("F1")
    assert calls[0]["params"]["key"] == "k-123"


# ================= verify_file_exists_on_drive =================
async def test_verify_rejects_urls_without_a_drive_id(helper):
    res = await helper.verify_file_exists_on_drive("https://example.com/x")
    assert not res.success and res.code == 400


async def test_verify_accepts_a_real_file(helper):
    script_drive(helper, [meta("F1", "a.pdf")])
    res = await helper.verify_file_exists_on_drive("https://drive.google.com/file/d/F1/view")
    assert res.success and res.data.name == "a.pdf"


async def test_verify_rejects_a_folder_url(helper):
    script_drive(helper, [meta("D1", "Root", FOLDER), {"files": [meta("F1", "a.pdf")]}])
    res = await helper.verify_file_exists_on_drive("https://drive.google.com/drive/folders/D1")
    assert not res.success and res.code == 400 and "folder" in res.message


async def test_verify_forwards_drive_errors(helper):
    script_drive(helper, [fail(404, "gone")])
    res = await helper.verify_file_exists_on_drive("https://drive.google.com/file/d/F1/view")
    assert not res.success and res.code == 404
