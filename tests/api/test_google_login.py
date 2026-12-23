"""Google sign-in: start (login / change account) and the OAuth callback.

Only the two calls that talk to Google (building the consent URL, exchanging the code) are
stubbed; state tokens, user lookup, refresh tokens, cookies and redirects are all real.
"""

import os
from datetime import timedelta
from http.cookies import SimpleCookie
from urllib.parse import parse_qs, urlparse

import jwt
import pytest
from fastapi.responses import RedirectResponse
from sqlalchemy import select, update

from core.entities.token import Token
from core.entities.user import User
from core.utils.fernetHandler import FernetHandler
from core.utils.oauthHandler import OAuthHandler
from core.utils.timezoneHandler import TimezoneHandler

SCOPES = (
    "openid https://www.googleapis.com/auth/userinfo.email "
    "https://www.googleapis.com/auth/userinfo.profile https://www.googleapis.com/auth/drive.file"
)


@pytest.fixture(autouse=True)
def worker_host(monkeypatch):
    monkeypatch.setenv("HOSTED", "true")


@pytest.fixture
def google(monkeypatch):
    """Stub the Google round-trips; `calls` records what the app asked Google for."""
    calls = {"redirect": None, "exchange": None}
    result = {
        "scope": SCOPES,
        "refresh_token": "google-refresh-1",
        "userinfo": {"sub": "sub-777", "name": "Sara G", "email": "sara@gmail.com", "picture": "http://pic"},
    }
    failure = {"error": None}

    async def fake_redirect(request, redirect_url, state, nonce):
        calls["redirect"] = {"redirect_url": redirect_url, "state": state, "nonce": nonce}
        return RedirectResponse(f"https://accounts.example/auth?state={state}", status_code=302)

    async def fake_exchange(request, nonce):
        calls["exchange"] = {"nonce": nonce, "code": request.query_params.get("code")}
        if failure["error"]:
            raise failure["error"]
        return dict(result)

    monkeypatch.setattr(OAuthHandler, "authorize_google_redirect", staticmethod(fake_redirect))
    monkeypatch.setattr(OAuthHandler, "authorize_google_access_token", staticmethod(fake_exchange))
    calls["result"] = result
    calls["failure"] = failure
    return calls


async def add_state(db, state="state-token-1234567890", user_id=None, nonce="n-1", expired=False):
    db.add(
        Token(
            token=state,
            token_type=Token.TokenType.GOOGLE_TOKEN["value"],
            expires_at=TimezoneHandler.now("UTC") + timedelta(hours=-1 if expired else 1),
            user_id=user_id,
            details={"nonce": nonce} if nonce else None,
            is_valid=True,
        )
    )
    await db.commit()
    return state


async def link_google(db, user_id, google_id="sub-777"):
    await db.execute(update(User).where(User.id == user_id).values(google_id=google_id))
    await db.commit()


def callback(client, state, code="auth-code"):
    return client.get("/auth/google-authentication-redirect", params={"code": code, "state": state})


# ================= starting a login =================
async def test_login_redirects_to_google_and_stores_a_state_token(anon_client, db, google):
    res = await anon_client.get("/auth/login-with-google", follow_redirects=False)
    assert res.status_code == 302
    state = google["redirect"]["state"]
    assert res.headers["location"].endswith(f"state={state}")
    assert google["redirect"]["redirect_url"].endswith("/auth/google-authentication-redirect")
    row = (await db.execute(select(Token).where(Token.token == state))).scalar_one()
    assert row.token_type == Token.TokenType.GOOGLE_TOKEN["value"] and len(state) == 40
    assert row.expires_at > TimezoneHandler.now("UTC")


async def test_every_login_attempt_gets_a_fresh_state(anon_client, google):
    await anon_client.get("/auth/login-with-google", follow_redirects=False)
    first = google["redirect"]["state"]
    await anon_client.get("/auth/login-with-google", follow_redirects=False)
    assert google["redirect"]["state"] != first


async def test_login_stores_the_nonce_it_sent_to_google(anon_client, db, google):
    await anon_client.get("/auth/login-with-google", follow_redirects=False)
    sent = google["redirect"]
    row = (await db.execute(select(Token).where(Token.token == sent["state"]))).scalar_one()
    assert (row.details or {}).get("nonce") == sent["nonce"]


# ================= changing the Google account =================
async def test_change_account_requires_login(anon_client, google):
    assert (await anon_client.get("/user/change-google-account")).status_code == 401


async def test_change_account_binds_the_state_to_the_user_and_keeps_the_nonce(student_client, db, seed, google):
    res = await student_client.get("/user/change-google-account", follow_redirects=False)
    assert res.status_code == 302, res.text
    sent = google["redirect"]
    row = (await db.execute(select(Token).where(Token.token == sent["state"]))).scalar_one()
    assert row.user_id == seed.users["student"]
    assert row.details["nonce"] == sent["nonce"]


# ================= the callback: existing user =================
async def test_callback_logs_an_existing_user_in(anon_client, db, seed, google):
    await link_google(db, seed.users["student"])
    state = await add_state(db)

    res = await callback(anon_client, state)

    assert res.status_code == 307
    assert urlparse(res.headers["location"]).path == "/user"
    jar = SimpleCookie()
    jar.load(res.headers["set-cookie"])
    session = jar["token"].value
    row = (await db.execute(select(Token).where(Token.token == session))).scalar_one()
    assert row.user_id == seed.users["student"]
    assert row.token_type == Token.TokenType.REFRESH_TOKEN["value"]
    assert (row.expires_at - TimezoneHandler.now("UTC")).days >= 29
    # the session works
    assert (await anon_client.get("/user/me", cookies={"token": session})).status_code == 200


async def test_callback_stores_the_new_google_refresh_token_encrypted(anon_client, db, seed, google):
    await link_google(db, seed.users["student"])
    await callback(anon_client, await add_state(db))
    await db.rollback()
    user = (await db.execute(select(User).where(User.id == seed.users["student"]))).scalar_one()
    await db.refresh(user)
    assert user.google_refresh_token != "google-refresh-1"
    assert FernetHandler.decrypt(user.google_refresh_token) == "google-refresh-1"


async def test_callback_passes_the_stored_nonce_and_code_to_google(anon_client, db, seed, google):
    await link_google(db, seed.users["student"])
    await callback(anon_client, await add_state(db, nonce="the-nonce"), code="abc")
    assert google["exchange"] == {"nonce": "the-nonce", "code": "abc"}


# ================= the callback: first-time user =================
async def test_callback_for_an_unknown_google_user_hands_over_a_one_time_token(anon_client, db, google):
    state = await add_state(db)
    res = await callback(anon_client, state)

    assert res.status_code == 307
    target = urlparse(res.headers["location"])
    assert target.path == "/login-success"
    query = parse_qs(target.query)
    assert query["state"] == [state]
    handover, _, seconds = query["token"][0].partition("___")
    assert seconds.isdigit()
    assert "set-cookie" not in res.headers  # no session yet: they still have to register

    row = (await db.execute(select(Token).where(Token.token == handover))).scalar_one()
    details = jwt.decode(row.details["token"], os.environ["GOOGLE_TOKEN_SECRET_KEY"], algorithms=["HS256"])
    assert details["google_id"] == "sub-777" and details["google_email"] == "sara@gmail.com"
    assert FernetHandler.decrypt(details["google_refresh_token"]) == "google-refresh-1"


# ================= the callback: changing account =================
async def test_callback_changes_the_logged_in_users_google_account(anon_client, db, seed, google):
    state = await add_state(db, user_id=seed.users["student"])
    res = await callback(anon_client, state)

    assert res.status_code == 307
    assert "/user/settings/profile" in res.headers["location"] and "success=" in res.headers["location"]
    await db.rollback()
    user = (await db.execute(select(User).where(User.id == seed.users["student"]))).scalar_one()
    await db.refresh(user)
    assert user.google_id == "sub-777" and user.google_email == "sara@gmail.com"


# ================= the callback: failures =================
@pytest.mark.parametrize("kind", ["unknown", "expired"])
async def test_callback_rejects_unknown_or_expired_state(anon_client, db, google, kind):
    state = "never-issued" if kind == "unknown" else await add_state(db, expired=True)
    res = await callback(anon_client, state)
    assert res.status_code in (400, 404) and res.json()["success"] is False
    assert google["exchange"] is None  # Google was never asked


async def test_callback_without_a_state_is_rejected(anon_client, google):
    res = await anon_client.get("/auth/google-authentication-redirect", params={"code": "x"})
    assert res.status_code in (400, 404)


async def test_callback_requires_every_requested_permission(anon_client, db, google):
    google["result"]["scope"] = "openid https://www.googleapis.com/auth/userinfo.email"
    res = await callback(anon_client, await add_state(db))
    assert res.status_code == 403 and "grant all requested permissions" in res.json()["message"]
    assert "drive.file" in res.json()["message"]


async def test_callback_without_user_info_is_an_error(anon_client, db, google):
    google["result"]["userinfo"] = None
    res = await callback(anon_client, await add_state(db))
    assert res.status_code >= 400 and res.json()["success"] is False


async def test_callback_when_google_fails_is_a_clean_500(anon_client, db, google):
    google["failure"]["error"] = RuntimeError("google is down")
    res = await callback(anon_client, await add_state(db))
    assert res.status_code == 500 and res.json()["success"] is False


async def test_state_token_is_not_consumed_by_a_failed_callback(anon_client, db, google):
    """A failed attempt rolls back, so the user can retry the same consent screen."""
    state = await add_state(db)
    google["failure"]["error"] = RuntimeError("boom")
    assert (await callback(anon_client, state)).status_code == 500
    google["failure"]["error"] = None
    assert (await callback(anon_client, state)).status_code == 307
