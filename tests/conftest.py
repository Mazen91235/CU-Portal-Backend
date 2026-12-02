"""Root test configuration.

Environment variables MUST be set before any `src` module is imported, because
`api.di.container` reads the database URL at import time.
"""

import os

from cryptography.fernet import Fernet

os.environ.setdefault("TESTING", "true")
os.environ.setdefault("HOSTED", "false")
os.environ.setdefault("SECRET_KEY", "test-secret-key")
os.environ.setdefault("API_KEY", "test-api-key")
os.environ.setdefault("USER_TOKEN_SECRET_KEY", "test-user-token-secret")
os.environ.setdefault("GOOGLE_TOKEN_SECRET_KEY", "test-google-token-secret")
os.environ.setdefault("FERNET_KEY", Fernet.generate_key().decode())
os.environ.setdefault("FRONTEND_URL", "http://localhost:5173")
os.environ.setdefault("BACKGROUND_WORKER_URL", "http://127.0.0.1:9")
os.environ.setdefault(
    "DATABASE_URL",
    "postgresql+asyncpg://postgres:postgres@127.0.0.1:5432/cu_portal_test",
)
# Safety net: the API tests TRUNCATE every table, so never run against a remote DB.
_db_host = os.environ["DATABASE_URL"].split("@")[-1].split("/")[0].split(":")[0]
if _db_host not in {"localhost", "127.0.0.1", "postgres"}:
    raise RuntimeError(
        f"Refusing to run tests: DATABASE_URL host '{_db_host}' is not local/CI."
    )
# Never let a developer's real .env point tests at real services.
os.environ["REDIS_URL"] = os.environ.get("TEST_REDIS_URL", "redis://127.0.0.1:6399/0")

from unittest.mock import AsyncMock  # noqa: E402

import pytest  # noqa: E402


def pytest_collection_modifyitems(items):
    """Mark tests by folder so `-m unit` / `-m api` work without decorators."""
    for item in items:
        path = str(item.fspath).replace("\\", "/")
        if "/tests/unit/" in path:
            item.add_marker(pytest.mark.unit)
        elif "/tests/api/" in path:
            item.add_marker(pytest.mark.api)


@pytest.fixture(autouse=True)
def block_external_services(monkeypatch):
    """No test may reach Firebase, Google, Brevo or the background worker."""
    from core.utils.firebaseHandler import FirebaseHandler

    monkeypatch.setattr(FirebaseHandler, "init_firebase", staticmethod(lambda: None))
    monkeypatch.setattr(
        FirebaseHandler,
        "send_notification",
        staticmethod(lambda *a, **k: None),
    )


@pytest.fixture
def mock_repo():
    return AsyncMock()


@pytest.fixture
def mock_logger():
    return AsyncMock()


@pytest.fixture
def mock_helper():
    from unittest.mock import MagicMock

    helper = MagicMock()
    helper.generate_dynamic_predicate.return_value = None
    helper.generate_dynamic_includes.return_value = None
    helper.generate_dynamic_selects.return_value = None
    helper.generate_dynamic_order_by.return_value = None
    return helper
