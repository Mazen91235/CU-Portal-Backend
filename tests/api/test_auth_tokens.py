"""Token flows around sign-in: verification-code resend and details, Google token exchange,
refresh-token sliding expiry and logout. Google/Drive are never contacted."""

import json
from datetime import timedelta

import pytest
from sqlalchemy import select

from business.services.helperService import HelperService
from core.dtos.baseDtos import BaseResponseDto
from core.entities.token import Token
from core.utils.fernetHandler import FernetHandler
from core.utils.timezoneHandler import TimezoneHandler
from tests.api import factories
from tests.api.test_registration import (  # noqa: F401  (offline is an autouse fixture)
    code_from,
    make_google_token,
    offline,
    register,
    saved_token,
)


@pytest.fixture
async def user_role(db, seed):
    return await factories.make_role(db, "user", [])


def set_saved_token(client, details: dict):
    """Replace the saved_token cookie (the server always includes can_resend_after)."""
    for cookie in list(client.cookies.jar):
        if cookie.name == "saved_token":
            client.cookies.jar.clear(cookie.domain, cookie.path, cookie.name)
    details = {
        "can_resend_after": (TimezoneHandler.now("UTC") + timedelta(minutes=1)).isoformat(),
        **details,
    }
    client.cookies.set("saved_token", json.dumps(details), domain="test.local")


async def started_registration(anon_client, db):
    _, res = await register(anon_client, db)
    assert res.status_code == 201, res.text
    return res


# ================= token details =================
async def test_token_details_returns_the_pending_users_name_and_email(anon_client, db, user_role):
    await started_registration(anon_client, db)
    res = await anon_client.get("/auth/token-details")
    assert res.status_code == 200, res.text
    assert res.json()["data"]["name"] == "Sara Ahmed"
    assert res.json()["data"]["email"] == "sara@stud.cu.edu.eg"


async def test_token_details_for_an_unknown_token_is_404(anon_client):
    set_saved_token(anon_client, {"token": FernetHandler.encrypt("999999")})
    assert (await anon_client.get("/auth/token-details")).status_code == 404


async def test_token_details_for_an_expired_token_is_404(anon_client, db, user_role):
    res = await started_registration(anon_client, db)
    code = code_from(res)
    row = (await db.execute(select(Token).where(Token.token == code))).scalar_one()
    row.expires_at = TimezoneHandler.now("UTC") - timedelta(minutes=1)
    await db.commit()
    assert (await anon_client.get("/auth/token-details")).status_code == 404


async def test_token_details_with_a_garbage_cookie_is_rejected(anon_client):
    set_saved_token(anon_client, {"token": "not-encrypted"})
    assert (await anon_client.get("/auth/token-details")).status_code in (400, 404, 500)


# ================= resend =================
async def test_resend_without_a_saved_token_is_400(anon_client):
    assert (await anon_client.post("/auth/resend-token")).status_code == 400


async def test_resend_is_rate_limited(anon_client, db, user_role):
    await started_registration(anon_client, db)
    res = await anon_client.post("/auth/resend-token")
    assert res.status_code in (400, 429)
    assert "wait" in res.json()["message"].lower() or "seconds" in res.json()["message"].lower()


async def test_resend_issues_a_new_code_and_retires_the_old_one(anon_client, db, user_role):
    first = await started_registration(anon_client, db)
    old_code = code_from(first)
    details = saved_token(first)
    details["can_resend_after"] = (TimezoneHandler.now("UTC") - timedelta(seconds=5)).isoformat()
    set_saved_token(anon_client, details)

    res = await anon_client.post("/auth/resend-token")
    assert res.status_code == 200, res.text
    new_code = code_from(res)

    # the token row was re-keyed: the new code verifies the account, the old one is gone
    # (a 6-digit code can, very rarely, repeat, in which case there is nothing to retire)
    if new_code != old_code:
        assert (await anon_client.post("/auth/verify-email", json={"token": old_code})).status_code == 400
    assert (await anon_client.post("/auth/verify-email", json={"token": new_code})).status_code == 200


async def test_resend_for_an_unknown_token_is_404(anon_client):
    set_saved_token(
        anon_client,
        {
            "token": FernetHandler.encrypt("123456"),
            "can_resend_after": (TimezoneHandler.now("UTC") - timedelta(seconds=5)).isoformat(),
        },
    )
    assert (await anon_client.post("/auth/resend-token")).status_code == 404


async def test_logged_in_users_cannot_resend(student_client):
    assert (await student_client.post("/auth/resend-token")).status_code == 400


# ================= Google token exchange =================
@pytest.fixture
def google_access(monkeypatch):
    calls = []

    async def fake(self, refresh_token, *args, **kwargs):
        calls.append(refresh_token)
        return BaseResponseDto(success=True, code=200, data="access-123")

    monkeypatch.setattr(HelperService, "get_google_access_token", fake)
    return calls


async def test_stored_google_token_is_exchanged_for_an_access_token(anon_client, db, google_access):
    token = await make_google_token(db)
    res = await anon_client.post(
        "/auth/google-stored-token", json={"google_details_token": token, "oauth_state": "s"}
    )
    assert res.status_code == 200, res.text
    assert res.json()["data"] == "access-123"
    assert google_access == ["refresh-xyz"]  # the refresh token inside the signed payload was used


async def test_unknown_or_expired_google_token_is_404(anon_client, db, google_access):
    assert (
        await anon_client.post(
            "/auth/google-stored-token", json={"google_details_token": "nope", "oauth_state": "s"}
        )
    ).status_code == 404
    expired = await make_google_token(db, expired=True)
    res = await anon_client.post(
        "/auth/google-stored-token", json={"google_details_token": expired, "oauth_state": "s"}
    )
    assert res.status_code == 404
    assert google_access == []


async def test_google_failure_is_forwarded(anon_client, db, monkeypatch):
    async def failing(self, refresh_token, *args, **kwargs):
        return BaseResponseDto(success=False, code=401, message="Google rejected the refresh token")

    monkeypatch.setattr(HelperService, "get_google_access_token", failing)
    token = await make_google_token(db)
    res = await anon_client.post(
        "/auth/google-stored-token", json={"google_details_token": token, "oauth_state": "s"}
    )
    assert res.status_code == 401 and res.json()["success"] is False


@pytest.mark.parametrize("missing", ["google_details_token", "oauth_state"])
async def test_google_stored_token_requires_both_fields(anon_client, missing):
    body = {"google_details_token": "t", "oauth_state": "s"}
    del body[missing]
    assert (await anon_client.post("/auth/google-stored-token", json=body)).status_code in (400, 422)


async def test_logged_in_users_cannot_use_the_stored_token_endpoint(student_client, google_access):
    res = await student_client.post(
        "/auth/google-stored-token", json={"google_details_token": "t", "oauth_state": "s"}
    )
    assert res.status_code == 400


async def test_logged_in_user_gets_a_google_access_token(student_client, anon_client, google_access):
    res = await student_client.get("/auth/google-access-token")
    assert res.status_code == 200 and res.json()["data"] == "access-123"
    assert (await anon_client.get("/auth/google-access-token")).status_code == 401


async def test_google_access_token_failure_is_forwarded(student_client, monkeypatch):
    async def failing(self, refresh_token, *args, **kwargs):
        return BaseResponseDto(success=False, code=502, message="Google is down")

    monkeypatch.setattr(HelperService, "get_google_access_token", failing)
    assert (await student_client.get("/auth/google-access-token")).status_code == 502


# ================= refresh-token sliding expiry =================
async def expiry_of(db_engine, token):
    """Read through a short-lived connection so no transaction stays open between tests."""
    async with db_engine.connect() as conn:
        return (await conn.execute(select(Token.expires_at).where(Token.token == token))).scalar_one()


def days_left(expires_at):
    return (expires_at - TimezoneHandler.now("UTC")).days


async def make_client(app, token):
    import httpx

    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test", cookies={"token": token}
    )


async def test_a_session_close_to_expiry_is_extended_by_a_write_request(app, db, db_engine, seed):
    token = await factories.make_refresh_token(db, seed.users["student"], days=2)
    async with await make_client(app, token) as client:
        assert (await client.patch("/user/", json={"name": "Sara Ahmed"})).status_code == 200
    assert days_left(await expiry_of(db_engine, token)) >= 29


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason=(
        "KNOWN BUG: the sliding session extension is written inside the request transaction, "
        "which app.py rolls back unless a controller commits. GET controllers never commit, so a "
        "user who only reads data (most traffic) is never extended and is logged out ~30 days "
        "after login despite daily use. It is only persisted on write requests."
    ),
)
@pytest.mark.parametrize("path", ["/user/me", "/user/years/"])
async def test_a_session_close_to_expiry_is_extended_by_a_read_request(app, db, db_engine, seed, path):
    token = await factories.make_refresh_token(db, seed.users["student"], days=2)
    async with await make_client(app, token) as client:
        assert (await client.get(path)).status_code == 200
    assert days_left(await expiry_of(db_engine, token)) >= 29


async def test_a_healthy_session_is_not_touched(app, db, db_engine, seed):
    token = await factories.make_refresh_token(db, seed.users["student"], days=20)
    before = await expiry_of(db_engine, token)
    async with await make_client(app, token) as client:
        assert (await client.patch("/user/", json={"name": "Sara Ahmed"})).status_code == 200
    assert await expiry_of(db_engine, token) == before


async def test_an_expired_session_is_rejected(app, db, seed):
    token = await factories.make_refresh_token(db, seed.users["student"], days=-1)
    async with await make_client(app, token) as client:
        assert (await client.get("/user/me")).status_code == 401


# ================= logout =================
async def test_logout_without_a_session_still_succeeds(anon_client):
    res = await anon_client.get("/auth/logout")
    assert res.status_code == 200 and res.json()["success"] is True


async def test_logout_invalidates_only_the_current_session(app, db, seed):
    other = await factories.make_refresh_token(db, seed.users["student"])
    mine = await factories.make_refresh_token(db, seed.users["student"])
    async with await make_client(app, mine) as me, await make_client(app, other) as second:
        assert (await me.get("/auth/logout")).status_code == 200
        assert (await me.get("/user/me")).status_code == 401
        assert (await second.get("/user/me")).status_code == 200  # other device stays signed in
