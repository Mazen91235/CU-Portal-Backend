"""CachingHandler against fakeredis, with TESTING=false so the real paths run."""

import asyncio
import json

import fakeredis
import pytest

from core.utils.cachingHandler import CachingHandler


@pytest.fixture
def cache(monkeypatch):
    monkeypatch.setenv("TESTING", "false")
    handler = CachingHandler()
    handler.redis_client = fakeredis.FakeAsyncRedis(decode_responses=True)
    return handler


async def test_set_then_get_round_trips_json(cache):
    await cache.set("k", {"a": 1})
    assert await cache.get("k") == {"a": 1}


async def test_get_missing_key_returns_none(cache):
    assert await cache.get("nope") is None


async def test_get_corrupt_json_returns_none(cache):
    await cache.redis_client.set("k", "{not json")
    assert await cache.get("k") is None


async def test_set_applies_ttl(cache):
    await cache.set("k", {"a": 1}, expire=50)
    assert 0 < await cache.redis_client.ttl("k") <= 50


async def test_raw_round_trip(cache):
    await cache.set_raw("k", "payload")
    assert await cache.get_raw("k") == "payload"
    assert await cache.get_raw("missing") is None


async def test_get_schedules_ttl_refresh_guarded_by_current_value(cache):
    # fakeredis cannot execute Lua, so verify what would be sent to Redis instead.
    calls = []

    async def fake_eval(script, numkeys, key, value, expire):
        calls.append((numkeys, key, value, expire))

    cache.redis_client.eval = fake_eval
    await cache.set("k", {"a": 1}, expire=5)
    await cache.get("k", expire=500)
    await asyncio.gather(*list(cache._refresh_tasks))
    assert calls == [(1, "k", json.dumps({"a": 1}), "500")]


async def test_ttl_refresh_failure_is_swallowed(cache):
    async def broken_eval(*args):
        raise RuntimeError("redis down")

    cache.redis_client.eval = broken_eval
    await cache.set("k", {"a": 1})
    assert await cache.get("k") == {"a": 1}
    await asyncio.gather(*list(cache._refresh_tasks))  # must not raise


async def test_delete_removes_keys(cache):
    await cache.set("a", {"x": 1})
    await cache.set("b", {"x": 1})
    await cache.delete("a", "b")
    assert await cache.get("a") is None and await cache.get("b") is None


async def test_invalidate_module_cache_deletes_matching_keys_only(cache):
    await cache.set("1:/user/years/", {"x": 1})
    await cache.set("1:/user/other/", {"x": 1})
    await cache.invalidate_module_cache("years")
    assert await cache.get("1:/user/years/") is None
    assert await cache.get("1:/user/other/") == {"x": 1}


@pytest.mark.parametrize(
    "module,cascades_to",
    [
        ("task", "calendar"),
        ("exam", "calendar"),
        ("note", "calendar"),
        ("subject", "material"),
        ("course", "announcement"),
        ("auth", "user"),
        ("material", "week"),
    ],
)
async def test_invalidation_cascades_to_dependent_modules(cache, module, cascades_to):
    await cache.set(f"x:{cascades_to}:1", {"x": 1})
    await cache.invalidate_module_cache(module)
    assert await cache.get(f"x:{cascades_to}:1") is None


async def test_lock_is_exclusive_until_released(cache):
    assert await cache.acquire_lock("lock") is True
    assert await cache.acquire_lock("lock") is False
    await cache.release_lock("lock")
    assert await cache.acquire_lock("lock") is True


async def test_lock_expires(cache):
    await cache.acquire_lock("lock", expire=30)
    assert 0 < await cache.redis_client.ttl("lock") <= 30


# ---------- TESTING=true turns the cache into a no-op ----------
@pytest.fixture
def disabled(monkeypatch):
    monkeypatch.setenv("TESTING", "true")
    handler = CachingHandler()
    handler.redis_client = fakeredis.FakeAsyncRedis(decode_responses=True)
    return handler


async def test_testing_mode_never_stores_or_reads(disabled):
    await disabled.set("k", {"a": 1})
    await disabled.set_raw("r", "x")
    assert await disabled.redis_client.keys("*") == []
    assert await disabled.get("k") is None
    assert await disabled.get_raw("r") is None


async def test_testing_mode_locks_always_succeed_and_delete_is_noop(disabled):
    assert await disabled.acquire_lock("l") is True
    assert await disabled.acquire_lock("l") is True
    await disabled.release_lock("l")
    await disabled.delete("a")
    await disabled.invalidate_module_cache("years")
    assert json.dumps(await disabled.redis_client.keys("*")) == "[]"
