"""HelperService: notification delivery (push + email fallback), email sending, Drive writes."""

import os
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

import business.services.helperService as helper_module
from business.contextVars.requestContext import request_context
from business.services.helperService import HelperService
from core.dtos.baseDtos import BaseResponseDto
from core.entities.notification import Notification
from core.models.fileModels import DownloadedFileModel, RequestResponseModel
from tests.unit.helpers import fail, ok


@pytest.fixture
def helper():
    h = HelperService(*[AsyncMock() for _ in range(12)])
    h._log = AsyncMock()
    return h


@pytest.fixture
def http(helper):
    helper._request_with_retries = AsyncMock()
    return helper._request_with_retries


def api(data=None, code=200):
    return BaseResponseDto(success=True, code=code, data=data)


# ================= notification titles / urls / email body =================
@pytest.mark.parametrize(
    "kind,body,expected",
    [
        ("announcement", "New thing", "New Announcement has been posted"),
        ("task", "New thing", "New Task has been assigned"),
        ("exam", "New thing", "New Exam has been scheduled"),
        ("event", "New thing", "New Event has been created"),
        ("material", "New thing", "New Material has been added"),
        ("announcement", "It was updated", "Announcement has been updated"),
        ("task", "It was updated", "Task has been updated"),
        ("exam", "It was updated", "Exam has been updated"),
        ("event", "It was updated", "Event has been updated"),
        ("material", "It was updated", "Material has been updated"),
        ("task", "Reminder: due soon", "New Notification"),
        ("other", "New thing", "New Notification"),
        ("other", "updated", "New Notification"),
    ],
)
def test_notification_title(helper, kind, body, expected):
    assert helper._get_notification_title(kind, body) == expected


def test_notification_title_accepts_enum(helper):
    title = helper._get_notification_title(Notification.NotificationType.TASK, "new")
    assert title == "New Task has been assigned"


def test_absolute_frontend_url(helper, monkeypatch):
    monkeypatch.setenv("FRONTEND_URL", "https://app.example.com/")
    assert helper._get_absolute_frontend_url(None) == "https://app.example.com/"
    assert helper._get_absolute_frontend_url("/user/tasks/1") == "https://app.example.com/user/tasks/1"
    assert helper._get_absolute_frontend_url("user/tasks/1") == "https://app.example.com/user/tasks/1"
    assert helper._get_absolute_frontend_url("https://other.io/x") == "https://other.io/x"


def test_email_body_escapes_user_content(helper, monkeypatch):
    monkeypatch.setenv("FRONTEND_URL", "https://app.example.com")
    user = SimpleNamespace(name="<b>Eve</b>")
    html = helper._build_notification_email(user, "T<script>", "line1\nline2 & <i>", '/x"onmouseover="y')
    assert "<b>Eve</b>" not in html and "&lt;b&gt;Eve&lt;/b&gt;" in html
    assert "<script>" not in html
    assert "line1<br>line2 &amp; &lt;i&gt;" in html
    assert 'href="https://app.example.com/x&quot;onmouseover=&quot;y"' in html


def test_email_body_defaults_name(helper):
    assert "Hello there," in helper._build_notification_email(SimpleNamespace(name=None), "t", "b", None)


# ================= email fallback =================
async def test_fallback_needs_an_email_address(helper):
    helper.send_email = AsyncMock()
    res = await helper._send_notification_email_fallback(SimpleNamespace(id=1, email=None), "t", "b", None)
    assert res.code == 400 and not res.success
    helper.send_email.assert_not_called()


async def test_fallback_sends_email_with_subject_prefix(helper):
    helper.send_email = AsyncMock(return_value=ok(True))
    user = SimpleNamespace(id=1, email="a@b.c", name="A")
    res = await helper._send_notification_email_fallback(user, "Title", "Body", "/u")
    assert res.success
    kwargs = helper.send_email.await_args.kwargs
    assert kwargs["to_email"] == "a@b.c" and kwargs["subject"] == "CU Portal - Title"


async def test_fallback_reports_send_failure(helper):
    helper.send_email = AsyncMock(return_value=BaseResponseDto(success=False, code=502, message="bad", error="e"))
    res = await helper._send_notification_email_fallback(SimpleNamespace(id=1, email="a@b.c", name="A"), "t", "b", None)
    assert not res.success and res.code == 502 and res.error == "e"


# ================= push notifications =================
def user_with(devices, email="u@x.io", id=1):
    return SimpleNamespace(id=id, email=email, name="U", devices=devices)


def device(token="tok", id=1):
    return SimpleNamespace(id=id, device_token=token)


@pytest.fixture
def push(helper, monkeypatch):
    helper.user_repository.find_one = AsyncMock()
    helper.device_repository.delete = AsyncMock(return_value=ok(None))
    helper.send_email = AsyncMock(return_value=ok(True))
    sender = MagicMock(return_value=ok(True))
    monkeypatch.setattr(helper_module.FirebaseHandler, "send_notification", staticmethod(sender))
    return sender


async def test_push_goes_out_per_device_without_email(helper, push):
    helper.user_repository.find_one.return_value = ok(user_with([device("a"), device("b", 2)]))
    res = await helper._send_push_notifications(None, [1], 9, "task", "new", "/u")
    assert res.success and res.data is True
    assert push.call_count == 2
    assert push.call_args.kwargs["notification_id"] == 9
    helper.send_email.assert_not_called()


async def test_no_devices_falls_back_to_email(helper, push):
    helper.user_repository.find_one.return_value = ok(user_with([]))
    res = await helper._send_push_notifications(None, [1], 9, "task", "new")
    assert res.success and res.data is True
    helper.send_email.assert_awaited_once()


async def test_blank_tokens_are_skipped_then_email(helper, push):
    helper.user_repository.find_one.return_value = ok(user_with([device(""), device("  ", 2), device(None, 3)]))
    await helper._send_push_notifications(None, [1], 9, "task", "new")
    push.assert_not_called()
    helper.send_email.assert_awaited_once()


async def test_failed_push_falls_back_to_email_and_unknown_device_is_removed(helper, push):
    dev = device()
    push.return_value = fail(404, "unregistered")
    helper.user_repository.find_one.return_value = ok(user_with([dev]))
    res = await helper._send_push_notifications(None, [1], 9, "task", "new")
    assert res.success
    helper.device_repository.delete.assert_awaited_once()
    assert helper.device_repository.delete.await_args.args[0] is dev
    helper.send_email.assert_awaited_once()


async def test_non_404_push_failure_keeps_device(helper, push):
    push.return_value = fail(500, "fcm down")
    helper.user_repository.find_one.return_value = ok(user_with([device()]))
    await helper._send_push_notifications(None, [1], 9, "task", "new")
    helper.device_repository.delete.assert_not_called()
    helper.send_email.assert_awaited_once()


async def test_one_working_device_is_enough(helper, push):
    push.side_effect = [fail(404, "gone"), ok(True)]
    helper.user_repository.find_one.return_value = ok(user_with([device("a"), device("b", 2)]))
    await helper._send_push_notifications(None, [1], 9, "task", "new")
    helper.send_email.assert_not_called()


async def test_device_removal_failure_is_logged_not_fatal(helper, push):
    push.return_value = fail(404, "gone")
    helper.device_repository.delete.return_value = fail(500, "db")
    helper.user_repository.find_one.return_value = ok(user_with([device()]))
    assert (await helper._send_push_notifications(None, [1], 9, "task", "new")).success


async def test_email_fallback_failure_makes_overall_result_false(helper, push):
    helper.user_repository.find_one.return_value = ok(user_with([], email=None))
    res = await helper._send_push_notifications(None, [1], 9, "task", "new")
    assert res.success and res.data is False


async def test_missing_or_failing_user_is_skipped(helper, push):
    helper.user_repository.find_one.side_effect = [fail(500, "x"), ok(None), ok(user_with([device()], id=3))]
    res = await helper._send_push_notifications(None, [1, 2, 3], 9, "task", "new")
    assert res.success and res.data is True
    assert push.call_count == 1


async def test_push_unexpected_error_is_500(helper, push):
    helper.user_repository.find_one.side_effect = RuntimeError("boom")
    res = await helper._send_push_notifications(None, [1], 9, "task", "new")
    assert res.code == 500 and res.data is False


async def test_push_with_no_users_is_a_noop(helper, push):
    assert (await helper._send_push_notifications(None, None, 9, "task", "new")).success
    helper.user_repository.find_one.assert_not_called()


# ================= background worker hand-off =================
async def test_worker_post_is_authenticated_and_carries_payload(helper, http, monkeypatch):
    monkeypatch.setenv("BACKGROUND_WORKER_URL", "http://worker:3000")
    monkeypatch.setenv("API_KEY", "k")
    http.return_value = api(RequestResponseModel())
    res = await helper._send_notification_to_background_worker("task", 5, "hi", "/u", subject_id=2, user_ids=[1])
    assert res.success
    kwargs = http.await_args.kwargs
    assert kwargs["method"] == "POST" and kwargs["url"] == "http://worker:3000/notifications"
    assert kwargs["headers"]["X-API-Key"] == "k"
    assert kwargs["json_data"]["parent_id"] == 5 and kwargs["json_data"]["user_ids"] == [1]


@pytest.mark.parametrize("missing", ["BACKGROUND_WORKER_URL", "API_KEY"])
async def test_worker_requires_configuration(helper, http, monkeypatch, missing):
    monkeypatch.setenv("BACKGROUND_WORKER_URL", "http://w")
    monkeypatch.setenv("API_KEY", "k")
    monkeypatch.delenv(missing)
    res = await helper._send_notification_to_background_worker("task", 1, "c")
    assert res.code == 500 and "not configured" in res.message
    http.assert_not_called()


async def test_worker_http_failure_is_forwarded(helper, http, monkeypatch):
    monkeypatch.setenv("BACKGROUND_WORKER_URL", "http://w")
    monkeypatch.setenv("API_KEY", "k")
    http.return_value = BaseResponseDto(success=False, code=503, message="down", error="e")
    res = await helper._send_notification_to_background_worker("task", 1, "c")
    assert res.code == 503 and "down" in res.message
    http.side_effect = RuntimeError
    assert (await helper._send_notification_to_background_worker("task", 1, "c")).code == 500


# ================= send_notification dispatch =================
@pytest.fixture
def request_for():
    def _set(hostname):
        req = SimpleNamespace(url=SimpleNamespace(hostname=hostname, path="/x"), state=SimpleNamespace())
        request_context.set(req)
        return req

    yield _set
    request_context.set(None)


async def test_send_notification_without_request_context(helper):
    request_context.set(None)
    assert (await helper.send_notification("task", 1, "c")).code == 500


async def test_send_notification_without_hostname(helper, request_for):
    request_for(None)
    assert (await helper.send_notification("task", 1, "c")).code == 500


async def test_worker_host_delivers_in_process(helper, request_for, monkeypatch):
    monkeypatch.setattr(helper, "_send_notification", MagicMock(return_value="COROUTINE"))
    helper._send_notification_to_background_worker = MagicMock()
    req = request_for("my-bg-worker.internal")
    res = await helper.send_notification("task", 1, "c", "/u", subject_id=4)
    assert res.success and res.data == "COROUTINE"
    assert req.state.background == "COROUTINE"
    helper._send_notification.assert_called_once()
    helper._send_notification_to_background_worker.assert_not_called()


async def test_api_host_forwards_to_worker(helper, request_for, monkeypatch):
    monkeypatch.setenv("HOSTED", "false")
    monkeypatch.setattr(helper, "_send_notification", MagicMock())
    helper._send_notification_to_background_worker = MagicMock(return_value="FORWARD")
    req = request_for("api.example.com")
    res = await helper.send_notification("task", 1, "c", user_ids=[3])
    assert res.data == "FORWARD" and req.state.background == "FORWARD"
    assert helper._send_notification_to_background_worker.call_args.kwargs["user_ids"] == [3]
    helper._send_notification.assert_not_called()


# ================= send_email =================
class FakeEmailSession:
    def __init__(self, status=201, text="body", raises=None):
        self.status, self._text, self.raises = status, text, raises
        self.calls = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        if self.raises:
            raise self.raises
        return SimpleNamespace(status=self.status, text=AsyncMock(return_value=self._text))


@pytest.fixture
def live_email(monkeypatch):
    monkeypatch.setenv("TESTING", "false")
    monkeypatch.setenv("HOSTED", "false")


async def test_email_is_a_noop_while_testing(helper):
    assert os.environ["TESTING"] == "true"
    res = await helper.send_email("a@b.c", "s", "b")
    assert res.success


async def test_email_goes_through_brevo(helper, live_email, monkeypatch):
    session = FakeEmailSession()
    monkeypatch.setattr(helper_module.aiohttp, "ClientSession", lambda: session)
    helper.brevo_api_url, helper.brevo_api_key = "https://brevo/api", "key"
    helper.smtp_name, helper.smtp_email = "CU", "no@cu.edu"
    res = await helper.send_email("a@b.c", "Subj", "<p>x</p>")
    assert res.success
    url, kwargs = session.calls[0]
    assert url == "https://brevo/api" and kwargs["headers"]["api-key"] == "key"
    assert kwargs["json"]["to"] == [{"email": "a@b.c"}] and kwargs["json"]["htmlContent"] == "<p>x</p>"


async def test_email_brevo_rejection_is_reported(helper, live_email, monkeypatch):
    monkeypatch.setattr(helper_module.aiohttp, "ClientSession", lambda: FakeEmailSession(status=400, text="nope"))
    res = await helper.send_email("a@b.c", "s", "b")
    assert not res.success and res.code == 400 and "nope" in res.error


async def test_email_unexpected_error_is_500(helper, live_email, monkeypatch):
    monkeypatch.setattr(helper_module.aiohttp, "ClientSession", lambda: FakeEmailSession(raises=RuntimeError("x")))
    assert (await helper.send_email("a@b.c", "s", "b")).code == 500


async def test_email_prefers_local_smtp_when_hosted(helper, live_email, monkeypatch):
    monkeypatch.setenv("HOSTED", "true")
    helper.smtp_send_local = True
    sent = AsyncMock()
    monkeypatch.setattr(helper_module.aiosmtplib, "send", sent)
    brevo = FakeEmailSession()
    monkeypatch.setattr(helper_module.aiohttp, "ClientSession", lambda: brevo)
    assert (await helper.send_email("a@b.c", "s", "b")).success
    sent.assert_awaited_once()
    assert brevo.calls == []


async def test_email_falls_back_to_brevo_when_smtp_fails(helper, live_email, monkeypatch):
    monkeypatch.setenv("HOSTED", "true")
    helper.smtp_send_local = True
    monkeypatch.setattr(helper_module.aiosmtplib, "send", AsyncMock(side_effect=OSError))
    brevo = FakeEmailSession()
    monkeypatch.setattr(helper_module.aiohttp, "ClientSession", lambda: brevo)
    assert (await helper.send_email("a@b.c", "s", "b")).success
    assert len(brevo.calls) == 1


async def test_smtp_not_used_when_not_hosted(helper, live_email, monkeypatch):
    helper.smtp_send_local = True
    sent = AsyncMock()
    monkeypatch.setattr(helper_module.aiosmtplib, "send", sent)
    monkeypatch.setattr(helper_module.aiohttp, "ClientSession", lambda: FakeEmailSession())
    await helper.send_email("a@b.c", "s", "b")
    sent.assert_not_called()


# ================= Drive writes =================
async def test_set_public_validates_and_posts_reader_permission(helper, http):
    assert (await helper.set_file_public_on_drive("", "f")).code == 400
    assert (await helper.set_file_public_on_drive("t", "")).code == 400
    http.return_value = api(RequestResponseModel(json_response={"id": "p"}))
    assert (await helper.set_file_public_on_drive("t", "f")).data is True
    kwargs = http.await_args.kwargs
    assert kwargs["url"].endswith("/files/f/permissions")
    assert kwargs["json_data"] == {"role": "reader", "type": "anyone"}
    assert kwargs["headers"]["Authorization"] == "Bearer t"


async def test_set_public_failure_modes(helper, http):
    http.return_value = fail(403, "denied")
    assert (await helper.set_file_public_on_drive("t", "f")).code == 403
    http.return_value = api(None)
    assert (await helper.set_file_public_on_drive("t", "f")).code == 500
    http.return_value = api(RequestResponseModel(json_response={"nope": 1}))
    assert (await helper.set_file_public_on_drive("t", "f")).code == 500
    http.side_effect = RuntimeError
    assert (await helper.set_file_public_on_drive("t", "f")).code == 500


async def test_delete_from_drive(helper, http):
    assert (await helper.delete_file_from_drive("", "f")).code == 400
    http.return_value = api(RequestResponseModel())
    assert (await helper.delete_file_from_drive("t", "f")).data is True
    assert http.await_args.kwargs["method"] == "DELETE"
    http.return_value = fail(404, "gone")
    assert (await helper.delete_file_from_drive("t", "f")).code == 404
    http.side_effect = RuntimeError
    assert (await helper.delete_file_from_drive("t", "f")).code == 500


async def test_upload_validates_arguments(helper, http):
    assert (await helper.upload_file_to_drive("", "n", b"x")).code == 400
    assert (await helper.upload_file_to_drive("t", "", b"x")).code == 400
    assert (await helper.upload_file_to_drive("t", "n", None)).code == 400
    http.assert_not_called()


async def test_upload_creates_then_publishes_the_file(helper, http):
    helper.set_file_public_on_drive = AsyncMock(return_value=ok(True))
    http.return_value = api(
        RequestResponseModel(json_response={"id": "new", "name": "a.pdf", "mimeType": "application/pdf"})
    )
    res = await helper.upload_file_to_drive("t", "a.pdf", b"x", size="3 MB")
    assert res.success and res.data.id == "new" and res.data.size == "3 MB"
    assert http.await_args.kwargs["max_retries"] == 1
    assert helper.set_file_public_on_drive.await_args.kwargs["file_id"] == "new"


async def test_upload_failure_modes(helper, http):
    http.return_value = fail(500, "x")
    assert (await helper.upload_file_to_drive("t", "n", b"x")).code == 500
    http.return_value = api(None)
    assert "Bad Response" in (await helper.upload_file_to_drive("t", "n", b"x")).message
    http.return_value = api(RequestResponseModel(json_response={}))
    assert (await helper.upload_file_to_drive("t", "n", b"x")).code == 500

    http.return_value = api(RequestResponseModel(json_response={"id": "i", "name": "n", "mimeType": "x/y"}))
    helper.set_file_public_on_drive = AsyncMock(return_value=fail(403, "no"))
    assert (await helper.upload_file_to_drive("t", "n", b"x")).code == 403
    http.side_effect = RuntimeError
    assert (await helper.upload_file_to_drive("t", "n", b"x")).code == 500


# ---- download ----
def fetched(link="https://drive/dl?x=1", name="a.pdf", size="1 MB"):
    file = SimpleNamespace(web_content_link=link, name=name, size=size)
    return ok(SimpleNamespace(data=file))


async def test_download_requires_file_id(helper):
    assert (await helper.download_file_from_drive("")).code == 400


async def test_download_streams_with_api_key(helper, http, monkeypatch):
    monkeypatch.setenv("GOOGLE_TOKEN_API_KEY", "K")
    helper.fetch_from_drive = AsyncMock(return_value=fetched())

    async def gen():
        yield b"x"

    http.return_value = api(RequestResponseModel(content=gen()))
    res = await helper.download_file_from_drive("f")
    assert res.success and isinstance(res.data, DownloadedFileModel)
    assert (res.data.name, res.data.size) == ("a.pdf", "1 MB")
    kwargs = http.await_args.kwargs
    assert kwargs["url"] == "https://drive/dl?x=1&key=K" and kwargs["stream_response"] is True


async def test_download_failure_modes(helper, http):
    helper.fetch_from_drive = AsyncMock(return_value=fail(404, "nf"))
    assert (await helper.download_file_from_drive("f")).code == 404
    helper.fetch_from_drive.return_value = ok(None)
    assert (await helper.download_file_from_drive("f")).code == 500
    helper.fetch_from_drive.return_value = fetched(link=None)
    assert (await helper.download_file_from_drive("f")).code == 400
    helper.fetch_from_drive.return_value = fetched()
    http.return_value = fail(502, "x")
    assert (await helper.download_file_from_drive("f")).code == 502
    http.return_value = api(None)
    assert (await helper.download_file_from_drive("f")).code == 500
    http.return_value = api(RequestResponseModel(content=None))
    assert (await helper.download_file_from_drive("f")).code == 500
    http.side_effect = RuntimeError
    assert (await helper.download_file_from_drive("f")).code == 500


# ---- copy ----
async def test_copy_validates_arguments(helper):
    assert (await helper.copy_file_on_drive("", "f")).code == 400
    assert (await helper.copy_file_on_drive("t", "")).code == 400


async def test_copy_downloads_then_uploads_under_new_or_original_name(helper):
    stream = SimpleNamespace(name="orig.pdf", size="2 MB", content="STREAM")
    helper.download_file_from_drive = AsyncMock(return_value=ok(stream))
    helper.upload_file_to_drive = AsyncMock(return_value=ok(SimpleNamespace(id="copy")))
    res = await helper.copy_file_on_drive("t", "f", new_name="renamed.pdf")
    assert res.data.id == "copy"
    kwargs = helper.upload_file_to_drive.await_args.kwargs
    assert kwargs["name"] == "renamed.pdf" and kwargs["content"] == "STREAM" and kwargs["size"] == "2 MB"
    await helper.copy_file_on_drive("t", "f")
    assert helper.upload_file_to_drive.await_args.kwargs["name"] == "orig.pdf"


async def test_copy_failure_modes(helper):
    helper.download_file_from_drive = AsyncMock(return_value=fail(404, "nf"))
    assert (await helper.copy_file_on_drive("t", "f")).code == 404
    helper.download_file_from_drive.return_value = ok(None)
    assert (await helper.copy_file_on_drive("t", "f")).code == 500
    helper.download_file_from_drive.return_value = ok(SimpleNamespace(name="n", size="1", content="c"))
    helper.upload_file_to_drive = AsyncMock(return_value=fail(507, "full"))
    assert (await helper.copy_file_on_drive("t", "f")).code == 507
    helper.upload_file_to_drive.return_value = ok(None)
    assert (await helper.copy_file_on_drive("t", "f")).code == 500
    helper.download_file_from_drive.side_effect = RuntimeError
    assert (await helper.copy_file_on_drive("t", "f")).code == 500


# ---- remove_files_from_drive ----
async def test_remove_files_deletes_each_with_owners_token(helper):
    helper.user_repository.find_one = AsyncMock(
        side_effect=[ok(SimpleNamespace(google_refresh_token="r1")), ok(SimpleNamespace(google_refresh_token="r2"))]
    )
    helper.get_google_access_token = AsyncMock(side_effect=[ok("t1"), ok("t2")])
    helper.delete_file_from_drive = AsyncMock(return_value=ok(True))
    res = await helper.remove_files_from_drive([{"user_id": 1, "file_id": "a"}, {"user_id": 2, "file_id": "b"}])
    assert res.success and res.data is True
    assert [c.args for c in helper.delete_file_from_drive.await_args_list] == [("t1", "a"), ("t2", "b")]


async def test_remove_files_with_empty_list_succeeds(helper):
    assert (await helper.remove_files_from_drive([])).success


@pytest.mark.parametrize("entry", [{"user_id": 1}, {"file_id": "a"}, {}])
async def test_remove_files_requires_user_and_file(helper, entry):
    assert (await helper.remove_files_from_drive([entry])).code == 400


async def test_remove_files_failure_modes(helper):
    entry = [{"user_id": 1, "file_id": "a"}]
    helper.user_repository.find_one = AsyncMock(return_value=fail(500, "db"))
    assert (await helper.remove_files_from_drive(entry)).code == 500
    helper.user_repository.find_one.return_value = ok(None)
    assert (await helper.remove_files_from_drive(entry)).code == 404
    helper.user_repository.find_one.return_value = ok(SimpleNamespace(google_refresh_token="r"))
    helper.get_google_access_token = AsyncMock(return_value=fail(401, "expired"))
    assert (await helper.remove_files_from_drive(entry)).code == 401
    helper.get_google_access_token.return_value = ok(None)
    assert (await helper.remove_files_from_drive(entry)).code == 500
    helper.get_google_access_token.return_value = ok("t")
    helper.delete_file_from_drive = AsyncMock(return_value=fail(403, "no"))
    assert (await helper.remove_files_from_drive(entry)).code == 403
    helper.user_repository.find_one.side_effect = RuntimeError
    assert (await helper.remove_files_from_drive(entry)).code == 500


# ================= update_attachment / delete_attachment =================
def attachment(is_file=True, fetched=False, url="https://drive.google.com/file/d/FID1234567890abcdefghijklmnop/view", id=3):
    return SimpleNamespace(
        id=id,
        is_file=is_file,
        url=url,
        details={"fetched": fetched},
        author_google_refresh_token="rt",
    )


async def test_update_attachment_branches(helper):
    assert (await helper.update_attachment(None)).code == 400
    helper.attachment_repository.update = AsyncMock(return_value=ok(attachment()))
    assert (await helper.update_attachment(attachment())).success
    helper.attachment_repository.update.return_value = fail(409, "c")
    assert (await helper.update_attachment(attachment())).code == 409
    helper.attachment_repository.update.return_value = ok(None)
    assert (await helper.update_attachment(attachment())).code == 500
    helper.attachment_repository.update.side_effect = RuntimeError
    assert (await helper.update_attachment(attachment())).code == 500


async def test_delete_attachment_requires_id_or_object(helper):
    assert (await helper.delete_attachment()).code == 400


async def test_delete_attachment_by_id_lookup(helper):
    helper.attachment_repository.find_one = AsyncMock(return_value=fail(500, "db"))
    assert (await helper.delete_attachment(attachment_id=1)).code == 500
    helper.attachment_repository.find_one.return_value = ok(None)
    assert (await helper.delete_attachment(attachment_id=1)).code == 404


async def test_delete_attachment_row_failure_stops_before_drive(helper):
    helper.attachment_repository.delete = AsyncMock(return_value=fail(409, "d"))
    helper.delete_file_from_drive = AsyncMock()
    assert (await helper.delete_attachment(attachment=attachment())).code == 409
    helper.delete_file_from_drive.assert_not_called()


async def test_delete_attachment_removes_drive_file_with_authors_token(helper):
    helper.attachment_repository.delete = AsyncMock(return_value=ok(None))
    helper.get_google_access_token = AsyncMock(return_value=ok("tok"))
    helper.get_file_id_from_url = MagicMock(return_value="FID")
    helper.delete_file_from_drive = AsyncMock(return_value=ok(True))
    res = await helper.delete_attachment(attachment=attachment())
    assert res.success and res.message == "Attachment deleted successfully"
    helper.get_google_access_token.assert_awaited_once_with("rt")
    helper.delete_file_from_drive.assert_awaited_once_with("tok", "FID")


@pytest.mark.parametrize(
    "att,kwargs",
    [
        (attachment(is_file=False), {}),
        (attachment(fetched=True), {}),
        (attachment(), {"should_delete_file": False}),
    ],
    ids=["link", "fetched-from-drive", "caller-opted-out"],
)
async def test_delete_attachment_leaves_drive_alone_when_not_ours(helper, att, kwargs):
    helper.attachment_repository.delete = AsyncMock(return_value=ok(None))
    helper.delete_file_from_drive = AsyncMock()
    assert (await helper.delete_attachment(attachment=att, **kwargs)).success
    helper.delete_file_from_drive.assert_not_called()


async def test_delete_attachment_drive_problems_never_fail_the_delete(helper):
    helper.attachment_repository.delete = AsyncMock(return_value=ok(None))
    helper.get_google_access_token = AsyncMock(return_value=fail(401, "x"))
    assert (await helper.delete_attachment(attachment=attachment())).success
    helper.get_google_access_token.return_value = ok("tok")
    helper.get_file_id_from_url = MagicMock(return_value=None)
    assert (await helper.delete_attachment(attachment=attachment())).success
    helper.get_file_id_from_url = MagicMock(return_value="FID")
    helper.delete_file_from_drive = AsyncMock(return_value=fail(500, "drive"))
    assert (await helper.delete_attachment(attachment=attachment())).success
    helper._log.assert_awaited()


async def test_delete_attachment_unexpected_error(helper):
    helper.attachment_repository.delete = AsyncMock(side_effect=RuntimeError)
    assert (await helper.delete_attachment(attachment=attachment())).code == 500
