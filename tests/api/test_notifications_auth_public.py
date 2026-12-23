"""Notifications (API-key create + user inbox), auth session endpoints, API-key guards."""

import pytest

API_KEY = {"X-API-Key": "test-api-key"}  # matches tests/conftest.py


# ================= API-key guards =================
@pytest.mark.parametrize(
    "method,path",
    [
        ("POST", "/notifications/"),
        ("POST", "/notifications/reminders"),
        ("POST", "/attachments/seed"),
        ("POST", "/attachments/validate"),
    ],
)
async def test_key_protected_endpoints_reject_missing_or_wrong_key(anon_client, method, path):
    assert (await anon_client.request(method, path, json={})).status_code == 401
    wrong = await anon_client.request(method, path, json={}, headers={"X-API-Key": "nope"})
    assert wrong.status_code == 401


async def test_user_cookie_is_not_a_substitute_for_the_api_key(admin_client):
    res = await admin_client.post("/notifications/", json={})
    assert res.status_code == 401


# ================= notifications =================
async def wait_for_inbox(client, timeout=5.0):
    """Delivery to users happens in a background task after the response is sent."""
    import asyncio

    deadline = asyncio.get_running_loop().time() + timeout
    while True:
        data = (await client.get("/user/notifications/")).json()["data"]
        if data or asyncio.get_running_loop().time() > deadline:
            return data
        await asyncio.sleep(0.2)


def notification(**over):
    data = {"notification_type": "announcement", "parent_id": 1, "content": "New announcement"}
    data.update(over)
    return data


async def test_user_notification_endpoints_require_login(anon_client):
    assert (await anon_client.get("/user/notifications/")).status_code == 401
    assert (await anon_client.patch("/user/notifications/seen", json={"notification_ids": [1]})).status_code == 401


async def test_notification_reaches_targeted_user_and_can_be_marked_seen(
    anon_client, student_client, admin_client, seed, monkeypatch
):
    # Off the worker host the app forwards notifications to the background worker over HTTP;
    # HOSTED=true makes this process the worker so delivery happens in-process.
    monkeypatch.setenv("HOSTED", "true")
    created = await anon_client.post(
        "/notifications/",
        json=notification(user_ids=[seed.users["student"]]),
        headers=API_KEY,
    )
    assert created.status_code in (200, 201), created.text

    inbox = await wait_for_inbox(student_client)
    assert len(inbox) == 1 and inbox[0]["seen"] is False
    # someone who was not targeted gets nothing
    assert (await admin_client.get("/user/notifications/")).json()["data"] == []

    notification_id = inbox[0]["notification"]["id"] if "notification" in inbox[0] else inbox[0]["id"]
    seen = await student_client.patch("/user/notifications/seen", json={"notification_ids": [notification_id]})
    assert seen.status_code == 200, seen.text
    after = (await student_client.get("/user/notifications/")).json()["data"]
    assert all(n["seen"] is True for n in after)


async def test_notification_validates_payload(anon_client):
    bad_type = await anon_client.post(
        "/notifications/", json=notification(notification_type="spam"), headers=API_KEY
    )
    assert bad_type.status_code in (400, 422)
    missing = await anon_client.post("/notifications/", json={"content": "x"}, headers=API_KEY)
    assert missing.status_code in (400, 422)


async def test_mark_seen_requires_at_least_one_id(student_client):
    res = await student_client.patch("/user/notifications/seen", json={"notification_ids": []})
    assert res.status_code == 422


# ================= auth session endpoints =================
async def test_is_logged_in_for_valid_and_missing_sessions(student_client, anon_client):
    assert (await student_client.get("/auth/is-logged-in")).status_code == 200
    assert (await anon_client.get("/auth/is-logged-in")).status_code == 401


async def test_expired_or_invalid_token_is_rejected(app, seed):
    import httpx

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test", cookies={"token": "garbage"}
    ) as client:
        assert (await client.get("/user/me")).status_code == 401


async def test_invalidated_token_is_rejected(app, seed, db):
    import httpx
    from sqlalchemy import update

    from core.entities.token import Token

    await db.execute(update(Token).where(Token.token == seed.tokens["student"]).values(is_valid=False))
    await db.commit()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
        cookies={"token": seed.tokens["student"]},
    ) as client:
        assert (await client.get("/user/me")).status_code == 401


async def test_logout_ends_the_session(student_client):
    assert (await student_client.get("/user/me")).status_code == 200
    res = await student_client.get("/auth/logout")
    assert res.status_code == 200, res.text
    # the cookie is still on the client, but the token must no longer be valid
    assert (await student_client.get("/user/me")).status_code == 401


async def test_a_logged_in_user_cannot_start_registration(student_client):
    res = await student_client.post("/auth/resend-token", json={})
    assert res.status_code == 400  # is_logged_out guard


async def test_register_requires_all_fields_when_logged_out(anon_client):
    res = await anon_client.post("/auth/register", json={"name": "Sara"})
    assert res.status_code in (400, 422)


async def test_token_details_without_a_saved_token_is_rejected(anon_client, monkeypatch):
    monkeypatch.setenv("HOSTED", "true")  # run on the worker host instead of being redirected
    res = await anon_client.get("/auth/token-details")
    assert res.status_code in (400, 401, 404)


# ================= CORS / preflight at the app boundary =================
async def test_preflight_from_allowed_origin(anon_client):
    res = await anon_client.options("/user/years/", headers={"Origin": "https://cu-portal.com"})
    assert res.status_code == 204
    assert res.headers["access-control-allow-origin"] == "https://cu-portal.com"
    assert res.headers["access-control-allow-credentials"] == "true"


async def test_request_from_unknown_origin_is_blocked(anon_client):
    res = await anon_client.get("/system/health", headers={"Origin": "https://evil.example"})
    assert res.status_code == 403
    assert "not allowed" in res.json()["message"]


async def test_allowed_origin_gets_cors_headers_on_normal_requests(anon_client):
    res = await anon_client.get("/system/health", headers={"Origin": "http://localhost:5173"})
    assert res.status_code == 200
    assert res.headers["access-control-allow-origin"] == "http://localhost:5173"
