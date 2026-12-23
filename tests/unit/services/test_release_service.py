from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from business.services.releaseService import ReleaseService
from core.entities.version import Version
from tests.unit.helpers import fail, ok


@pytest.fixture
def repos():
    return SimpleNamespace(release=AsyncMock(), version=AsyncMock(), item=AsyncMock())


@pytest.fixture
def svc(repos, mock_logger, mock_helper):
    return ReleaseService(repos.release, repos.version, repos.item, mock_logger, mock_helper)


def dto(number="2.1.0", id=1):
    return SimpleNamespace(
        id=id,
        release_number=number,
        title="t",
        date=datetime(2025, 1, 1),
        details=None,
        release_items=[SimpleNamespace(item_type="feature", content="x")],
    )


def release(number="1.0.0", id=1):
    return SimpleNamespace(
        id=id, release_number=number, release_items=set(), release_version=None
    )


# ---------- transactions ----------
async def test_transaction_helpers_delegate(svc, repos):
    await svc.begin_transaction()
    await svc.commit_transaction()
    await svc.rollback_transaction()
    repos.release.begin_transaction.assert_awaited_once()
    repos.release.commit_transaction.assert_awaited_once()
    repos.release.rollback_transaction.assert_awaited_once()


# ---------- find_versions / find_one / find ----------
async def test_find_versions_ok_fail_error(svc, repos, mock_logger):
    repos.version.find.return_value = ok([1])
    assert (await svc.find_versions()).data == [1]
    repos.version.find.return_value = fail(503, "x")
    assert (await svc.find_versions()).code == 503
    repos.version.find.side_effect = RuntimeError
    assert (await svc.find_versions()).code == 500
    mock_logger.log.assert_awaited_once()


async def test_find_one_ok_fail_error(svc, repos, mock_logger):
    repos.release.find_one.return_value = ok(release())
    assert (await svc.find_one()).success
    repos.release.find_one.return_value = fail(404, "n")
    assert (await svc.find_one()).code == 404
    repos.release.find_one.side_effect = RuntimeError
    assert (await svc.find_one()).code == 500
    mock_logger.log.assert_awaited_once()


async def test_find_ok_fail_error(svc, repos, mock_logger):
    repos.release.find.return_value = ok([release()], next_page=True)
    res = await svc.find()
    assert res.success and res.next_page is True
    repos.release.find.return_value = fail(400, "bad")
    assert (await svc.find()).code == 400
    repos.release.find.side_effect = RuntimeError
    assert (await svc.find()).code == 500


# ---------- create ----------
async def test_create_creates_missing_version(svc, repos):
    repos.version.find_one.return_value = ok(None)
    repos.version.create.return_value = ok(Version(version_number=2))
    repos.release.find_one.return_value = ok(None)
    repos.release.create.return_value = ok(release("2.1.0"))
    res = await svc.create(dto())
    assert res.success and res.code == 201
    repos.version.create.assert_awaited_once()


async def test_create_reuses_existing_version(svc, repos):
    repos.version.find_one.return_value = ok(Version(version_number=2))
    repos.release.find_one.return_value = ok(None)
    repos.release.create.return_value = ok(release("2.1.0"))
    assert (await svc.create(dto())).success
    repos.version.create.assert_not_called()


async def test_create_version_lookup_failure(svc, repos):
    repos.version.find_one.return_value = fail(500, "v")
    assert (await svc.create(dto())).message == "v"


async def test_create_version_create_failure(svc, repos):
    repos.version.find_one.return_value = ok(None)
    repos.version.create.return_value = fail(409, "dup")
    assert (await svc.create(dto())).code == 409


async def test_create_version_create_returns_nothing_is_500(svc, repos, mock_logger):
    repos.version.find_one.return_value = ok(None)
    repos.version.create.return_value = ok(None)
    res = await svc.create(dto())
    assert res.code == 500
    mock_logger.log.assert_awaited_once()


async def test_create_duplicate_release_number_is_400(svc, repos):
    repos.version.find_one.return_value = ok(Version(version_number=2))
    repos.release.find_one.return_value = ok(release())
    res = await svc.create(dto())
    assert res.code == 400
    repos.release.create.assert_not_called()


async def test_create_existing_release_lookup_failure(svc, repos):
    repos.version.find_one.return_value = ok(Version(version_number=2))
    repos.release.find_one.return_value = fail(500, "r")
    assert (await svc.create(dto())).message == "r"


async def test_create_repo_failure_and_empty_result(svc, repos):
    repos.version.find_one.return_value = ok(Version(version_number=2))
    repos.release.find_one.return_value = ok(None)
    repos.release.create.return_value = fail(422, "bad")
    assert (await svc.create(dto())).code == 422
    repos.release.create.return_value = ok(None)
    assert (await svc.create(dto())).code == 500


async def test_create_exception_is_500(svc, repos):
    repos.version.find_one.side_effect = RuntimeError
    assert (await svc.create(dto())).code == 500


# ---------- update ----------
def prime_update(repos, *, target=None, version=None, existing=None):
    repos.release.find_one.side_effect = [
        ok(target if target is not None else release("1.0.0")),
        ok(existing),
    ]
    repos.version.find_one.return_value = ok(
        version if version is not None else Version(version_number=2)
    )


async def test_update_not_found(svc, repos):
    repos.release.find_one.return_value = ok(None)
    assert (await svc.update(dto())).code == 404


async def test_update_target_lookup_failure(svc, repos):
    repos.release.find_one.return_value = fail(500, "t")
    assert (await svc.update(dto())).message == "t"


async def test_update_duplicate_number_on_other_release(svc, repos):
    prime_update(repos, existing=release("2.1.0", id=99))
    assert (await svc.update(dto())).code == 400
    repos.release.update.assert_not_called()


async def test_update_same_number_on_same_release_ok_same_major(svc, repos):
    prime_update(repos, target=release("2.0.0"), existing=release("2.1.0", id=1))
    repos.release.update.return_value = ok(release("2.1.0"))
    res = await svc.update(dto())
    assert res.success and res.code == 200
    repos.version.delete.assert_not_called()


async def test_update_major_change_deletes_emptied_old_version(svc, repos):
    prime_update(repos)
    repos.release.update.return_value = ok(release("2.1.0"))
    # second version lookup (old version) returns an empty one
    repos.version.find_one.side_effect = [
        ok(Version(version_number=2)),
        ok(SimpleNamespace(releases=[])),
    ]
    repos.version.delete.return_value = ok(None)
    assert (await svc.update(dto())).success
    repos.version.delete.assert_awaited_once()


async def test_update_major_change_keeps_non_empty_old_version(svc, repos):
    prime_update(repos)
    repos.release.update.return_value = ok(release("2.1.0"))
    repos.version.find_one.side_effect = [
        ok(Version(version_number=2)),
        ok(SimpleNamespace(releases=[1])),
    ]
    assert (await svc.update(dto())).success
    repos.version.delete.assert_not_called()


async def test_update_old_version_delete_failure_propagates(svc, repos):
    prime_update(repos)
    repos.release.update.return_value = ok(release("2.1.0"))
    repos.version.find_one.side_effect = [
        ok(Version(version_number=2)),
        ok(SimpleNamespace(releases=[])),
    ]
    repos.version.delete.return_value = fail(500, "del")
    assert (await svc.update(dto())).message == "del"


async def test_update_old_version_lookup_failure_propagates(svc, repos):
    prime_update(repos)
    repos.release.update.return_value = ok(release("2.1.0"))
    repos.version.find_one.side_effect = [ok(Version(version_number=2)), fail(500, "ov")]
    assert (await svc.update(dto())).message == "ov"


async def test_update_creates_missing_version(svc, repos):
    repos.release.find_one.side_effect = [ok(release("2.0.0")), ok(None)]
    repos.version.find_one.return_value = ok(None)
    repos.version.create.return_value = ok(Version(version_number=2))
    repos.release.update.return_value = ok(release("2.1.0"))
    assert (await svc.update(dto())).success
    repos.version.create.assert_awaited_once()


async def test_update_version_create_failure_and_empty(svc, repos):
    repos.release.find_one.return_value = ok(release("2.0.0"))
    repos.version.find_one.return_value = ok(None)
    repos.version.create.return_value = fail(409, "c")
    assert (await svc.update(dto())).code == 409
    repos.version.create.return_value = ok(None)
    assert (await svc.update(dto())).code == 500


async def test_update_version_lookup_failure(svc, repos):
    repos.release.find_one.return_value = ok(release("2.0.0"))
    repos.version.find_one.return_value = fail(500, "vl")
    assert (await svc.update(dto())).message == "vl"


async def test_update_repo_failure_and_empty(svc, repos):
    prime_update(repos, target=release("2.0.0"))
    repos.release.update.return_value = fail(422, "u")
    assert (await svc.update(dto())).code == 422
    prime_update(repos, target=release("2.0.0"))
    repos.release.update.return_value = ok(None)
    assert (await svc.update(dto())).code == 500


async def test_update_exception_is_500(svc, repos):
    repos.release.find_one.side_effect = RuntimeError
    assert (await svc.update(dto())).code == 500


# ---------- delete ----------
async def test_delete_not_found_and_lookup_failure(svc, repos):
    repos.release.find_one.return_value = ok(None)
    assert (await svc.delete(SimpleNamespace(id=1))).code == 404
    repos.release.find_one.return_value = fail(500, "x")
    assert (await svc.delete(SimpleNamespace(id=1))).code == 500


async def test_delete_removes_emptied_version(svc, repos):
    repos.release.find_one.return_value = ok(release("3.0.0"))
    repos.release.delete.return_value = ok(None)
    repos.version.find_one.return_value = ok(SimpleNamespace(releases=[]))
    repos.version.delete.return_value = ok(None)
    res = await svc.delete(SimpleNamespace(id=1))
    assert res.success
    repos.version.delete.assert_awaited_once()


async def test_delete_keeps_version_with_other_releases_or_missing(svc, repos):
    repos.release.find_one.return_value = ok(release("3.0.0"))
    repos.release.delete.return_value = ok(None)
    repos.version.find_one.return_value = ok(SimpleNamespace(releases=[1]))
    assert (await svc.delete(SimpleNamespace(id=1))).success
    repos.version.find_one.return_value = ok(None)
    assert (await svc.delete(SimpleNamespace(id=1))).success
    repos.version.delete.assert_not_called()


async def test_delete_failure_branches(svc, repos):
    repos.release.find_one.return_value = ok(release("3.0.0"))
    repos.release.delete.return_value = fail(409, "d")
    assert (await svc.delete(SimpleNamespace(id=1))).code == 409
    repos.release.delete.return_value = ok(None)
    repos.version.find_one.return_value = fail(500, "v")
    assert (await svc.delete(SimpleNamespace(id=1))).message == "v"
    repos.version.find_one.return_value = ok(SimpleNamespace(releases=[]))
    repos.version.delete.return_value = fail(500, "vd")
    assert (await svc.delete(SimpleNamespace(id=1))).message == "vd"


async def test_delete_exception_is_500(svc, repos):
    repos.release.find_one.side_effect = RuntimeError
    assert (await svc.delete(SimpleNamespace(id=1))).code == 500
