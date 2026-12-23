from datetime import timedelta

import jwt
import pytest
from cryptography.fernet import Fernet

from core.utils.fernetHandler import FernetHandler
from core.utils.jwtHandler import JWTHandler
from core.utils.timezoneHandler import TimezoneHandler

SECRET = "unit-test-secret-that-is-long-enough-32b"


# ---------- JWT ----------
def test_jwt_round_trip():
    enc = JWTHandler.encode_jwt({"sub": "1"}, SECRET, "HS256")
    assert enc.success
    dec = JWTHandler.decode_jwt(enc.data, SECRET, ["HS256"])
    assert dec.success and dec.data["sub"] == "1"


def test_jwt_encode_without_secret_fails():
    res = JWTHandler.encode_jwt({"a": 1}, None, "HS256")
    assert not res.success and "Secret key" in res.error


def test_jwt_encode_bad_algorithm_is_caught():
    res = JWTHandler.encode_jwt({"a": 1}, SECRET, "NOPE")
    assert not res.success


def test_jwt_decode_missing_token():
    res = JWTHandler.decode_jwt(None, SECRET, ["HS256"])
    assert not res.success and res.message == "Token is not provided"


def test_jwt_decode_missing_secret():
    res = JWTHandler.decode_jwt("x", None, ["HS256"])
    assert not res.success and "Secret key" in res.error


def test_jwt_decode_expired():
    expired = jwt.encode(
        {"exp": TimezoneHandler.now("UTC") - timedelta(seconds=30)}, SECRET, "HS256"
    )
    res = JWTHandler.decode_jwt(expired, SECRET, ["HS256"])
    assert not res.success and res.message == "Token has expired"


def test_jwt_decode_wrong_secret_is_invalid():
    token = jwt.encode({"a": 1}, SECRET, "HS256")
    res = JWTHandler.decode_jwt(token, SECRET + "x", ["HS256"])
    assert not res.success and res.message == "Invalid token"


def test_jwt_decode_garbage_is_invalid():
    res = JWTHandler.decode_jwt("not.a.jwt", SECRET, ["HS256"])
    assert not res.success and res.message == "Invalid token"


# ---------- Fernet ----------
def test_fernet_round_trip(monkeypatch):
    monkeypatch.setenv("FERNET_KEY", Fernet.generate_key().decode())
    cipher = FernetHandler.encrypt("secret value")
    assert cipher != "secret value"
    assert FernetHandler.decrypt(cipher) == "secret value"


def test_fernet_empty_inputs_return_empty_string(monkeypatch):
    monkeypatch.setenv("FERNET_KEY", Fernet.generate_key().decode())
    assert FernetHandler.encrypt("") == ""
    assert FernetHandler.decrypt("") == ""


def test_fernet_missing_key_raises(monkeypatch):
    monkeypatch.setenv("FERNET_KEY", "")
    with pytest.raises(ValueError):
        FernetHandler.get_fernet()
