from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException

import api.middlewares.requestLimitMiddleware as limit_mod
from api.middlewares.requestLimitMiddleware import RequestLimitMiddleware
from api.middlewares.validationMiddleware import ValidationMiddleware
from core.utils.timezoneHandler import TimezoneHandler


def json_request(payload=None, headers=None, error=None):
    async def _json():
        if error:
            raise error
        return payload

    return SimpleNamespace(json=_json, headers=headers or {})


# ---------- ValidationMiddleware ----------
@pytest.fixture
def validation(mock_logger):
    return ValidationMiddleware(mock_logger)


async def raises(coro, status):
    with pytest.raises(HTTPException) as exc:
        await coro
    assert exc.value.status_code == status
    return exc.value


async def test_validate_passes_when_all_keys_present(validation):
    assert await validation.validate(json_request({"a": 1, "b": "x"}), "a", "b") is None


@pytest.mark.parametrize("payload", [{}, {"a": None}, {"a": ""}, {"a": "   "}])
async def test_validate_missing_null_or_blank_is_400(validation, payload):
    err = await raises(validation.validate(json_request(payload), "a"), 400)
    assert "a" in err.detail


async def test_validate_allows_falsy_non_string_values(validation):
    assert await validation.validate(json_request({"a": 0, "b": False}), "a", "b") is None


async def test_validate_unparseable_body_is_500_and_logged(validation, mock_logger):
    await raises(validation.validate(json_request(error=ValueError("bad")), "a"), 500)
    mock_logger.log.assert_awaited_once()


async def test_validate_details_numbers_accepts_numbers(validation):
    req = json_request({"details": {"x": "1.5", "y": 3}})
    assert await validation.validate_details_numbers(req, "x", "y") is None


async def test_validate_details_numbers_rejects_non_numeric(validation):
    req = json_request({"details": {"x": "abc"}})
    await raises(validation.validate_details_numbers(req, "x"), 400)


async def test_validate_details_numbers_ignores_absent_keys_and_details(validation):
    assert await validation.validate_details_numbers(json_request({}), "x") is None


async def test_validate_details_numbers_bad_body_is_500(validation):
    await raises(
        validation.validate_details_numbers(json_request(error=ValueError()), "x"), 500
    )


async def test_api_key_valid(validation, monkeypatch):
    monkeypatch.setenv("API_KEY", "secret")
    assert await validation.validate_api_key(json_request(headers={"X-API-Key": "secret"})) is None


@pytest.mark.parametrize("headers", [{}, {"X-API-Key": "wrong"}])
async def test_api_key_missing_or_wrong_is_401(validation, monkeypatch, headers):
    monkeypatch.setenv("API_KEY", "secret")
    await raises(validation.validate_api_key(json_request(headers=headers)), 401)


async def test_api_key_unset_on_server_rejects_even_empty_header(validation, monkeypatch):
    monkeypatch.delenv("API_KEY", raising=False)
    await raises(validation.validate_api_key(json_request(headers={"X-API-Key": ""})), 401)


async def test_api_key_unexpected_error_is_500(validation):
    bad = SimpleNamespace(headers=None)  # .get on None blows up
    await raises(validation.validate_api_key(bad), 500)


# ---------- RequestLimitMiddleware ----------
@pytest.fixture
def limiter(mock_logger, monkeypatch):
    cache = SimpleNamespace(get=AsyncMock(return_value=None), set=AsyncMock())
    monkeypatch.setattr(limit_mod, "caching_handler", cache)
    monkeypatch.setenv("REQUEST_LIMIT_THRESHOLD", "3")
    mw = RequestLimitMiddleware(mock_logger, MagicMock())
    mw.cache = cache
    return mw


def client_request(ip="1.2.3.4"):
    return SimpleNamespace(client=SimpleNamespace(host=ip) if ip else None)


def stamp(seconds_ago):
    return TimezoneHandler.add_minutes(-seconds_ago / 60).isoformat()


async def test_throttle_allows_when_ip_unknown(limiter):
    assert await limiter.throttle(client_request(None)) is None
    limiter.cache.get.assert_not_called()


async def test_throttle_records_first_request(limiter):
    assert await limiter.throttle(client_request()) is None
    key, payload = limiter.cache.set.await_args.args
    assert key == "request_limit:1.2.3.4" and len(payload["requests"]) == 1


async def test_throttle_blocks_at_threshold_with_429(limiter):
    limiter.cache.get.return_value = {"requests": [stamp(1), stamp(2), stamp(3)]}
    await raises(limiter.throttle(client_request()), 429)
    limiter.cache.set.assert_not_called()


async def test_throttle_allows_below_threshold_and_appends(limiter):
    limiter.cache.get.return_value = {"requests": [stamp(1), stamp(2)]}
    assert await limiter.throttle(client_request()) is None
    assert len(limiter.cache.set.await_args.args[1]["requests"]) == 3


async def test_throttle_ignores_requests_older_than_a_minute(limiter):
    # Stored newest-first: entries past the first one that is still inside the
    # window are kept; once all are stale the list is dropped.
    limiter.cache.get.return_value = {"requests": [stamp(120), stamp(130), stamp(140)]}
    assert await limiter.throttle(client_request()) is None
    assert len(limiter.cache.set.await_args.args[1]["requests"]) == 1


async def test_throttle_cache_failure_is_500_and_logged(limiter, mock_logger):
    limiter.cache.get.side_effect = RuntimeError("redis down")
    await raises(limiter.throttle(client_request()), 500)
    mock_logger.log.assert_awaited_once()
