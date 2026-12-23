"""Releases (public read / admin write), contact messages (public write), and logs (admin)."""

from datetime import timedelta

import pytest

import business.services.messageService as message_service_module
from core.dtos.baseDtos import BaseResponseDto
from core.utils.timezoneHandler import TimezoneHandler


# ================= releases =================
def release_body(**over):
    data = {
        "release_number": "1.0.0",
        "title": "First release",
        "date": TimezoneHandler.now("UTC").isoformat(),
        "release_items": [],
    }
    data.update(over)
    return data


async def make_release(client, **over):
    res = await client.post("/admin/releases/", json=release_body(**over))
    assert res.status_code == 201, res.text
    return res.json()["data"]


@pytest.mark.parametrize(
    "method,path",
    [
        ("GET", "/user/releases/"),
        ("GET", "/admin/releases/"),
        ("POST", "/admin/releases/"),
        ("PATCH", "/admin/releases/1"),
        ("DELETE", "/admin/releases/1"),
        ("GET", "/admin/logs/"),
        ("DELETE", "/admin/logs/"),
        ("GET", "/admin/messages/"),
    ],
)
async def test_anonymous_requests_are_rejected(anon_client, method, path):
    assert (await anon_client.request(method, path, json={})).status_code == 401


async def test_release_crud_round_trip(admin_client, student_client):
    rel = await make_release(admin_client)
    assert rel["release_number"] == "1.0.0"
    assert (await student_client.get(f"/user/releases/{rel['id']}")).status_code == 200
    assert rel["id"] in [r["id"] for r in (await student_client.get("/user/releases/")).json()["data"]]

    upd = await admin_client.patch(
        f"/admin/releases/{rel['id']}", json={**release_body(title="Renamed"), "id": rel["id"]}
    )
    assert upd.status_code == 200, upd.text
    assert upd.json()["data"]["title"] == "Renamed"

    assert (await admin_client.delete(f"/admin/releases/{rel['id']}")).status_code == 200
    assert (await admin_client.get(f"/admin/releases/{rel['id']}")).status_code == 404


async def test_duplicate_release_number_is_rejected(admin_client):
    await make_release(admin_client)
    res = await admin_client.post("/admin/releases/", json=release_body(title="Again"))
    assert res.status_code in (400, 409)


@pytest.mark.parametrize("missing", ["release_number", "title", "date"])
async def test_release_requires_fields(admin_client, missing):
    data = release_body()
    del data[missing]
    assert (await admin_client.post("/admin/releases/", json=data)).status_code in (400, 422)


async def test_release_missing_ids_are_404(admin_client, student_client):
    assert (await student_client.get("/user/releases/9999")).status_code == 404
    assert (await admin_client.patch("/admin/releases/9999", json={**release_body(), "id": 9999})).status_code == 404
    assert (await admin_client.delete("/admin/releases/9999")).status_code == 404


async def test_student_cannot_write_releases(student_client):
    assert (await student_client.post("/admin/releases/", json=release_body())).status_code == 403
    assert (await student_client.delete("/admin/releases/1")).status_code == 403


# ================= messages =================
@pytest.fixture
def offline_email_validation(monkeypatch):
    """The real validator does a DNS deliverability lookup; keep tests offline."""

    class Validated:
        normalized = "sara@example.com"

    monkeypatch.setattr(
        message_service_module.Validator,
        "validate_email",
        staticmethod(
            lambda email, return_validated=False: BaseResponseDto(success=True, code=200, data=Validated())
        ),
    )


MESSAGE = {"name": "Sara", "email": "sara@example.com", "phone": "01012345678", "content": "Hello!"}


async def test_anyone_can_send_a_message(anon_client, offline_email_validation, admin_client):
    res = await anon_client.post("/messages/", json=MESSAGE)
    assert res.status_code == 201, res.text
    listed = await admin_client.get("/admin/messages/")
    assert listed.status_code == 200
    assert "Hello!" in [m["content"] for m in listed.json()["data"]]


async def test_message_with_bad_phone_is_400(anon_client, offline_email_validation):
    res = await anon_client.post("/messages/", json={**MESSAGE, "phone": "123"})
    assert res.status_code == 400


async def test_message_with_malformed_email_is_rejected(anon_client):
    res = await anon_client.post("/messages/", json={**MESSAGE, "email": "not-an-email"})
    assert res.status_code in (400, 422)


@pytest.mark.parametrize("missing", ["name", "email", "phone", "content"])
async def test_message_requires_all_fields(anon_client, missing):
    data = dict(MESSAGE)
    del data[missing]
    assert (await anon_client.post("/messages/", json=data)).status_code in (400, 422)


async def test_student_cannot_read_messages(student_client):
    assert (await student_client.get("/admin/messages/")).status_code == 403


async def test_admin_gets_message_by_id_and_missing_is_404(anon_client, admin_client, offline_email_validation):
    await anon_client.post("/messages/", json=MESSAGE)
    first = (await admin_client.get("/admin/messages/")).json()["data"][0]
    assert (await admin_client.get(f"/admin/messages/{first['id']}")).status_code == 200
    assert (await admin_client.get("/admin/messages/9999")).status_code == 404


# ================= logs =================
async def test_admin_reads_logs_and_metadata(admin_client):
    # the request itself (and the auth check) produce log rows
    assert (await admin_client.get("/admin/roles/")).status_code == 200
    listed = await admin_client.get("/admin/logs/")
    assert listed.status_code == 200
    for path in ("/admin/logs/count", "/admin/logs/actions", "/admin/logs/entities"):
        assert (await admin_client.get(path)).status_code == 200, path


async def test_student_cannot_read_or_delete_logs(student_client):
    assert (await student_client.get("/admin/logs/")).status_code == 403
    assert (await student_client.delete("/admin/logs/")).status_code == 403


async def test_get_missing_log_is_404(admin_client):
    assert (await admin_client.get("/admin/logs/999999")).status_code == 404


async def test_delete_logs_requires_a_count(admin_client):
    assert (await admin_client.delete("/admin/logs/")).status_code == 422


async def test_admin_deletes_the_requested_number_of_logs(admin_client, student_client):
    for _ in range(3):
        await student_client.get("/admin/roles/")  # each denial writes a log row
    before = (await admin_client.get("/admin/logs/")).json()["data"]
    old_ids = {entry["id"] for entry in before}
    assert len(old_ids) >= 3

    res = await admin_client.delete("/admin/logs/", params={"logs_count": len(old_ids)})
    assert res.status_code == 200, res.text

    # (the delete itself writes a fresh log row, so compare ids, not totals)
    remaining = {entry["id"] for entry in (await admin_client.get("/admin/logs/")).json()["data"]}
    assert not (old_ids & remaining)


async def test_denied_request_is_logged(student_client, admin_client):
    await student_client.get("/admin/roles/")  # 403 -> authorization warning
    logs = (await admin_client.get("/admin/logs/")).json()["data"]
    assert any(l["response_code"] == 403 for l in logs)
