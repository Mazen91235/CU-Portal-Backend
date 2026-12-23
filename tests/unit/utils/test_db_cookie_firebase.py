import sys
from unittest.mock import MagicMock

import pytest
from fastapi import Response
from firebase_admin import messaging
from sqlalchemy.pool import NullPool

from core.utils.cookieHandler import CookieHandler
from core.utils.databaseHandler import DatabaseHandler
from core.utils.firebaseHandler import FirebaseHandler

# The autouse fixture in conftest replaces these on FirebaseHandler; keep the real ones.
REAL_SEND = FirebaseHandler.send_notification
REAL_INIT = FirebaseHandler.init_firebase


# ================= DatabaseHandler =================
DB_ENV = (
    "DATABASE_URL",
    "POSTGRES_USER",
    "POSTGRES_PASSWORD",
    "POSTGRES_HOST",
    "POSTGRES_PORT",
    "POSTGRES_DB",
    "SQLITE_DB_PATH",
    "DB_POOL_MODE",
)


@pytest.fixture
def clean_db_env(monkeypatch):
    for name in DB_ENV:
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


def test_explicit_database_url_wins(clean_db_env):
    clean_db_env.setenv("DATABASE_URL", "postgresql+asyncpg://u:p@h:5432/d")
    clean_db_env.setenv("POSTGRES_USER", "ignored")
    assert DatabaseHandler.get_db_url() == "postgresql+asyncpg://u:p@h:5432/d"


def test_url_is_built_from_postgres_parts(clean_db_env):
    for key, value in dict(
        POSTGRES_USER="u", POSTGRES_PASSWORD="p", POSTGRES_HOST="h", POSTGRES_PORT="6543", POSTGRES_DB="d"
    ).items():
        clean_db_env.setenv(key, value)
    assert DatabaseHandler.get_db_url() == (
        "postgresql+asyncpg://u:p@h:6543/d?prepared_statement_cache_size=0"
    )


def test_incomplete_postgres_parts_fall_back_to_sqlite(clean_db_env, tmp_path):
    clean_db_env.setenv("POSTGRES_USER", "u")
    clean_db_env.setenv("SQLITE_DB_PATH", str(tmp_path / "t.db"))
    url = DatabaseHandler.get_db_url()
    assert url.startswith("sqlite+aiosqlite:///") and url.endswith("t.db")


def test_sqlite_needs_no_engine_options():
    assert DatabaseHandler.get_engine_options("sqlite+aiosqlite:///x.db") == {}


@pytest.mark.parametrize(
    "url",
    ["postgresql+asyncpg://u:p@h:6543/d", "postgresql+asyncpg://u:p@h:6543?x=1"],
)
def test_transaction_pooler_port_uses_nullpool_without_prepared_statements(clean_db_env, url):
    options = DatabaseHandler.get_engine_options(url)
    assert options["poolclass"] is NullPool
    assert options["connect_args"]["statement_cache_size"] == 0


def test_pool_mode_env_forces_transaction_mode(clean_db_env):
    clean_db_env.setenv("DB_POOL_MODE", "transaction")
    assert DatabaseHandler.get_engine_options("postgresql+asyncpg://u:p@h:5432/d")["poolclass"] is NullPool


def test_direct_connection_gets_a_sized_pool(clean_db_env):
    clean_db_env.setenv("DB_POOL_SIZE", "9")
    options = DatabaseHandler.get_engine_options("postgresql+asyncpg://u:p@h:5432/d")
    assert options["pool_size"] == 9 and options["max_overflow"] == 5
    assert options["pool_pre_ping"] is True and "poolclass" not in options


def test_json_serializer_stringifies_unknown_objects():
    import datetime

    options = DatabaseHandler.get_engine_options("postgresql+asyncpg://u:p@h:5432/d")
    assert options["json_serializer"]({"d": datetime.date(2026, 1, 2)}) == '{"d": "2026-01-02"}'


# ================= CookieHandler =================
def cookie_header(response: Response) -> str:
    return response.headers.get("set-cookie", "")


def test_set_cookie_defaults_are_secure_httponly_samesite_none(monkeypatch):
    monkeypatch.setenv("TESTING", "false")
    response = Response()
    CookieHandler.set_cookie(response, "token", "abc", max_age=60)
    header = cookie_header(response).lower()
    assert "token=abc" in header and "httponly" in header and "secure" in header
    assert "samesite=none" in header and "max-age=60" in header


def test_set_cookie_drops_secure_flag_while_testing(monkeypatch):
    monkeypatch.setenv("TESTING", "true")
    response = Response()
    CookieHandler.set_cookie(response, "token", "abc")
    assert "secure" not in cookie_header(response).lower()


def test_set_cookie_with_empty_value_deletes_it():
    response = Response()
    CookieHandler.set_cookie(response, "token", None)
    assert 'token=""' in cookie_header(response) or "token=;" in cookie_header(response)
    assert "max-age=0" in cookie_header(response).lower()


def test_delete_cookie_expires_it():
    response = Response()
    CookieHandler.delete_cookie(response, "token")
    assert "max-age=0" in cookie_header(response).lower()


def test_get_cookie_reads_from_request():
    request = MagicMock()
    request.cookies = {"saved_token": "v"}
    assert CookieHandler.get_cookie(request, "saved_token") == "v"
    assert CookieHandler.get_cookie(request, "other") is None


# ================= FirebaseHandler =================
@pytest.fixture
def real_firebase(monkeypatch):
    monkeypatch.setattr(FirebaseHandler, "send_notification", staticmethod(REAL_SEND))
    monkeypatch.setattr(FirebaseHandler, "init_firebase", staticmethod(REAL_INIT))
    return monkeypatch


def test_send_notification_builds_absolute_links_and_returns_message_id(real_firebase, monkeypatch):
    monkeypatch.setenv("FRONTEND_URL", "https://app.example")
    sent = {}

    def fake_send(message):
        sent["message"] = message
        return "msg-123"

    monkeypatch.setattr(messaging, "send", fake_send)
    res = FirebaseHandler.send_notification("device-token", "Title", "Body", url="/tasks/1", notification_id=5)
    assert res.success and res.data == "msg-123"
    data = sent["message"].data
    assert data["url"] == "https://app.example/tasks/1"
    assert data["icon"] == "https://app.example/logo.png"
    assert data["notification_id"] == "5" and sent["message"].token == "device-token"


def test_send_notification_keeps_absolute_urls_and_defaults_ids(real_firebase, monkeypatch):
    sent = {}
    monkeypatch.setattr(messaging, "send", lambda message: sent.setdefault("m", message) and "ok")
    FirebaseHandler.send_notification("t", "T", "B", url="https://x.example/p", icon="https://x.example/i.png")
    assert sent["m"].data["url"] == "https://x.example/p"
    assert sent["m"].data["icon"] == "https://x.example/i.png"
    assert sent["m"].data["notification_id"] == "0"


def test_unregistered_token_is_reported_as_404(real_firebase, monkeypatch):
    def boom(message):
        raise messaging.UnregisteredError("gone", cause=None, http_response=None)

    monkeypatch.setattr(messaging, "send", boom)
    res = FirebaseHandler.send_notification("t", "T", "B")
    assert not res.success and res.code == 404


@pytest.mark.parametrize("text", ["NotRegistered", "invalid argument", "UNREGISTERED token"])
def test_errors_that_mention_a_dead_token_are_reported_as_404(real_firebase, monkeypatch, text):
    def boom(message):
        raise RuntimeError(text)

    monkeypatch.setattr(messaging, "send", boom)
    assert FirebaseHandler.send_notification("t", "T", "B").code == 404


def test_other_firebase_errors_are_reported_as_500(real_firebase, monkeypatch):
    def boom(message):
        raise RuntimeError("quota exceeded")

    monkeypatch.setattr(messaging, "send", boom)
    res = FirebaseHandler.send_notification("t", "T", "B")
    assert not res.success and res.code == 500 and "quota" in res.error


def test_init_firebase_initialises_once(real_firebase, monkeypatch):
    import firebase_admin
    from firebase_admin import credentials

    monkeypatch.setattr(firebase_admin, "_apps", {}, raising=False)
    certificate = MagicMock(return_value="cred")
    init_app = MagicMock()
    monkeypatch.setattr(credentials, "Certificate", certificate)
    monkeypatch.setattr(firebase_admin, "initialize_app", init_app)
    monkeypatch.setenv("FIREBASE_PROJECT_ID", "proj")

    FirebaseHandler.init_firebase()
    init_app.assert_called_once_with("cred")
    assert certificate.call_args.args[0]["project_id"] == "proj"

    monkeypatch.setattr(firebase_admin, "_apps", {"[DEFAULT]": object()}, raising=False)
    FirebaseHandler.init_firebase()
    init_app.assert_called_once()  # already initialised -> not called again
