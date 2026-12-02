"""Sign-up: Google token -> /auth/register -> emailed code -> /auth/verify-email -> user exists.

Google itself is never contacted: the one-time "Google token" row that the OAuth callback would
have stored is created directly, and the DNS email-deliverability check is stubbed.
"""

import json
import os
from datetime import timedelta
from http.cookies import SimpleCookie
from types import SimpleNamespace

import jwt
import pytest
from sqlalchemy import select

from core.dtos.baseDtos import BaseResponseDto
from core.entities.token import Token
from core.entities.user import User
from core.utils.fernetHandler import FernetHandler
from core.utils.timezoneHandler import TimezoneHandler
from core.utils.validator import Validator
from tests.api import factories

EMAIL = "sara@stud.cu.edu.eg"


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    """No DNS lookups; run on the 'worker' host so nothing is redirected."""
    monkeypatch.setenv("HOSTED", "true")

    def fake_validate(email, return_validated=False):
        domain = email.split("@")[-1]
        validated = SimpleNamespace(normalized=email, domain=domain)
        return BaseResponseDto(success=True, code=200, data=validated)

    monkeypatch.setattr(Validator, "validate_email", staticmethod(fake_validate))


async def make_google_token(db, *, expired=False):
    payload = {
        "google_id": "g-123",
        "google_name": "Sara Google",
        "google_email": "sara.google@gmail.com",
        "google_avatar": "https://lh3.example/a.png",
        "google_refresh_token": "refresh-xyz",
    }
    signed = jwt.encode(payload, os.environ["GOOGLE_TOKEN_SECRET_KEY"], algorithm="HS256")
    token = f"gtok-{len(signed) % 997}-{TimezoneHandler.now().timestamp()}"
    db.add(
        Token(
            token=token,
            token_type=Token.TokenType.GOOGLE_TOKEN["value"],
            expires_at=TimezoneHandler.now("UTC") + timedelta(hours=-1 if expired else 1),
            details={"token": signed},
            is_valid=True,
        )
    )
    await db.commit()
    return token


def body(google_token, **over):
    data = {
        "name": "Sara Ahmed",
        "email": EMAIL,
        "phone": "01012345678",
        "gender": "female",
        "agreed": True,
        "is_early_access": False,
        "google_details_token": google_token,
    }
    data.update(over)
    return data


def saved_token(res) -> dict:
    """The verification code travels in the `saved_token` cookie as JSON (encrypted code)."""
    jar = SimpleCookie()
    jar.load(res.headers["set-cookie"])
    return json.loads(jar["saved_token"].value)


def code_from(res) -> str:
    return FernetHandler.decrypt(saved_token(res)["token"])


async def register(client, db, **over):
    token = await make_google_token(db)
    return token, await client.post("/auth/register", json=body(token, **over))


@pytest.fixture
async def user_role(db, seed):
    return await factories.make_role(db, "user", [])


# ---------- the happy path ----------
async def test_full_registration_creates_an_active_user(anon_client, db, user_role):
    _, res = await register(anon_client, db)
    assert res.status_code == 201, res.text
    code = code_from(res)
    assert code.isdigit() and len(code) == Token.SHORT_LENGTH
    # the code never appears in clear text in the response
    assert code not in res.text and code not in res.headers["set-cookie"]
    assert "can_resend_after" in saved_token(res)

    verified = await anon_client.post("/auth/verify-email", json={"token": code})
    assert verified.status_code == 200, verified.text

    user = (await db.execute(select(User).where(User.email == EMAIL))).scalar_one()
    assert user.status is True and user.role_id == user_role.id
    assert user.google_id == "g-123" and user.phone == "01012345678"
    # the Google refresh token is stored encrypted, not in clear text
    assert user.google_refresh_token != "refresh-xyz"
    assert FernetHandler.decrypt(user.google_refresh_token) == "refresh-xyz"


async def test_the_verification_code_works_only_once(anon_client, db, user_role):
    _, res = await register(anon_client, db)
    code = code_from(res)
    assert (await anon_client.post("/auth/verify-email", json={"token": code})).status_code == 200
    again = await anon_client.post("/auth/verify-email", json={"token": code})
    assert again.status_code == 400


async def test_wrong_or_missing_verification_code_is_rejected(anon_client, user_role):
    assert (await anon_client.post("/auth/verify-email", json={"token": "000000"})).status_code == 400
    assert (await anon_client.post("/auth/verify-email", json={})).status_code in (400, 422)


async def test_registered_user_can_not_register_again_with_the_same_email(anon_client, db, user_role):
    _, first = await register(anon_client, db)
    await anon_client.post(
        "/auth/verify-email", json={"token": code_from(first)}
    )
    _, second = await register(anon_client, db, phone="01099999999")
    assert second.status_code == 400 and "Email already exists" in second.json()["message"]


async def test_phone_number_must_be_unique(anon_client, db, user_role, seed):
    _, first = await register(anon_client, db)
    await anon_client.post(
        "/auth/verify-email", json={"token": code_from(first)}
    )
    _, second = await register(anon_client, db, email="other@stud.cu.edu.eg")
    assert second.status_code == 400 and "Phone" in second.json()["message"]


# ---------- Google token handling ----------
async def test_register_without_a_known_google_token_is_rejected(anon_client, user_role):
    res = await anon_client.post("/auth/register", json=body("not-a-real-token"))
    assert res.status_code == 400 and "authorizing with Google again" in res.json()["message"]


async def test_expired_google_token_is_rejected(anon_client, db, user_role):
    token = await make_google_token(db, expired=True)
    res = await anon_client.post("/auth/register", json=body(token))
    assert res.status_code == 400


async def test_google_token_is_single_use(anon_client, db, user_role):
    token, first = await register(anon_client, db)
    assert first.status_code == 201
    second = await anon_client.post("/auth/register", json=body(token, email="x@stud.cu.edu.eg", phone="01011111111"))
    assert second.status_code == 400


# ---------- a validation error must not burn the one-time Google token ----------
# NOTE: UserService.create expires the Google token before it validates the input, but the controller
# rolls the transaction back on every failure, which undoes that. These tests pin the behaviour users
# rely on (a typo must not force a new Google authorisation) so a refactor of either layer cannot
# silently break it.


@pytest.mark.parametrize(
    "bad",
    [{"phone": "123"}, {"email": "sara@gmail.com"}],
    ids=["invalid-phone", "missing-approval-image"],
)
async def test_a_rejected_registration_does_not_consume_the_google_token(anon_client, db, user_role, bad):
    token = await make_google_token(db)
    rejected = await anon_client.post("/auth/register", json=body(token, **bad))
    assert rejected.status_code == 400

    retry = await anon_client.post("/auth/register", json=body(token))  # corrected data, same token
    assert retry.status_code == 201, retry.text


async def test_a_duplicate_email_does_not_consume_the_google_token(anon_client, db, user_role):
    _, first = await register(anon_client, db)
    await anon_client.post("/auth/verify-email", json={"token": code_from(first)})

    token = await make_google_token(db)
    duplicate = await anon_client.post("/auth/register", json=body(token, phone="01099999999"))
    assert duplicate.status_code == 400

    retry = await anon_client.post(
        "/auth/register", json=body(token, email="other@stud.cu.edu.eg", phone="01099999999")
    )
    assert retry.status_code == 201, retry.text


# ---------- validation ----------
@pytest.mark.parametrize("phone", ["123", "abcdefghijk", "+3012345678901", ""])
async def test_invalid_phone_is_rejected(anon_client, db, user_role, phone):
    _, res = await register(anon_client, db, phone=phone)
    assert res.status_code in (400, 422)


async def test_non_university_email_requires_an_approval_image(anon_client, db, user_role):
    _, res = await register(anon_client, db, email="sara@gmail.com")
    assert res.status_code == 400
    assert "Approval Image" in res.json()["message"] or "University Email" in res.json()["message"]


@pytest.mark.parametrize("missing", ["name", "email", "phone", "gender", "agreed", "google_details_token"])
async def test_register_requires_all_fields(anon_client, db, user_role, missing):
    token = await make_google_token(db)
    data = body(token)
    del data[missing]
    assert (await anon_client.post("/auth/register", json=data)).status_code in (400, 422)


# ---------- guards ----------
async def test_logged_in_users_cannot_register(student_client, db, user_role):
    token = await make_google_token(db)
    assert (await student_client.post("/auth/register", json=body(token))).status_code == 400


async def test_verification_fails_cleanly_when_the_user_role_is_missing(anon_client, db, seed):
    # no "user" role seeded -> the service must answer 500 with a message, not crash
    _, res = await register(anon_client, db)
    code = code_from(res)
    out = await anon_client.post("/auth/verify-email", json={"token": code})
    assert out.status_code == 500 and out.json()["success"] is False
