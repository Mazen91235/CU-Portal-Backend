from types import SimpleNamespace

import pytest

from business.services.yearService import YearService
from core.dtos.yearDtos import YearCreateDto
from tests.unit.helpers import fail, ok


@pytest.fixture
def svc(mock_repo, mock_logger, mock_helper):
    return YearService(mock_repo, mock_logger, mock_helper)


def year(id=1, value=2025, users=None):
    return SimpleNamespace(id=id, year=value, users=users or [])


# ---------- find_one / find ----------
async def test_find_one_success(svc, mock_repo):
    mock_repo.find_one.return_value = ok(year())
    res = await svc.find_one()
    assert res.success and res.data.id == 1


async def test_find_one_propagates_repo_failure(svc, mock_repo):
    mock_repo.find_one.return_value = fail(404, "nope")
    res = await svc.find_one()
    assert not res.success and res.code == 404 and res.message == "nope"


async def test_find_one_exception_returns_500_and_logs(svc, mock_repo, mock_logger):
    mock_repo.find_one.side_effect = RuntimeError("db down")
    res = await svc.find_one()
    assert not res.success and res.code == 500
    mock_logger.log.assert_awaited_once()


async def test_find_success_keeps_next_page(svc, mock_repo):
    mock_repo.find.return_value = ok([year()], next_page=True)
    res = await svc.find()
    assert res.success and res.next_page is True and len(res.data) == 1


async def test_find_propagates_repo_failure(svc, mock_repo):
    mock_repo.find.return_value = fail(503, "unavailable")
    res = await svc.find()
    assert not res.success and res.code == 503


async def test_find_exception_returns_500(svc, mock_repo, mock_logger):
    mock_repo.find.side_effect = RuntimeError
    res = await svc.find()
    assert res.code == 500
    mock_logger.log.assert_awaited_once()


# ---------- create ----------
async def test_create_success(svc, mock_repo):
    mock_repo.find_one.return_value = ok(None)
    mock_repo.create.return_value = ok(year(value=2030))
    res = await svc.create(YearCreateDto(year=2030))
    assert res.success and res.code == 201 and res.data.year == 2030


async def test_create_duplicate_returns_400(svc, mock_repo):
    mock_repo.find_one.return_value = ok(year())
    res = await svc.create(YearCreateDto(year=2025))
    assert not res.success and res.code == 400
    mock_repo.create.assert_not_called()


async def test_create_lookup_failure_propagates(svc, mock_repo):
    mock_repo.find_one.return_value = fail(500, "lookup")
    res = await svc.create(YearCreateDto(year=2025))
    assert not res.success and res.message == "lookup"
    mock_repo.create.assert_not_called()


async def test_create_repo_failure_propagates(svc, mock_repo):
    mock_repo.find_one.return_value = ok(None)
    mock_repo.create.return_value = fail(409, "conflict")
    res = await svc.create(YearCreateDto(year=2025))
    assert not res.success and res.code == 409


async def test_create_repo_returns_nothing_is_500(svc, mock_repo):
    mock_repo.find_one.return_value = ok(None)
    mock_repo.create.return_value = ok(None)
    res = await svc.create(YearCreateDto(year=2025))
    assert not res.success and res.code == 500
    assert res.message == "Failed to create year"


async def test_create_exception_returns_500(svc, mock_repo):
    mock_repo.find_one.side_effect = RuntimeError
    res = await svc.create(YearCreateDto(year=2025))
    assert res.code == 500


# ---------- update ----------
async def test_update_success(svc, mock_repo):
    target = year(id=1, value=2025)
    mock_repo.find_one.side_effect = [ok(target), ok(None)]
    mock_repo.update.return_value = ok(target)
    res = await svc.update(SimpleNamespace(id=1, year=2031))
    assert res.success and res.code == 200
    assert target.year == 2031
    mock_repo.update.assert_awaited_once_with(target, ["year"])


async def test_update_allows_same_record_with_same_value(svc, mock_repo):
    target = year(id=1, value=2025)
    mock_repo.find_one.side_effect = [ok(target), ok(target)]
    mock_repo.update.return_value = ok(target)
    res = await svc.update(SimpleNamespace(id=1, year=2025))
    assert res.success


async def test_update_not_found_returns_404(svc, mock_repo):
    mock_repo.find_one.return_value = ok(None)
    res = await svc.update(SimpleNamespace(id=9, year=2031))
    assert not res.success and res.code == 404
    mock_repo.update.assert_not_called()


async def test_update_first_lookup_failure_propagates(svc, mock_repo):
    mock_repo.find_one.return_value = fail(500, "db")
    res = await svc.update(SimpleNamespace(id=1, year=2031))
    assert not res.success and res.message == "db"


async def test_update_duplicate_on_other_record_returns_400(svc, mock_repo):
    mock_repo.find_one.side_effect = [ok(year(id=1)), ok(year(id=2, value=2031))]
    res = await svc.update(SimpleNamespace(id=1, year=2031))
    assert not res.success and res.code == 400
    mock_repo.update.assert_not_called()


async def test_update_second_lookup_failure_propagates(svc, mock_repo):
    mock_repo.find_one.side_effect = [ok(year()), fail(500, "dup-check")]
    res = await svc.update(SimpleNamespace(id=1, year=2031))
    assert not res.success and res.message == "dup-check"


async def test_update_repo_failure_propagates(svc, mock_repo):
    mock_repo.find_one.side_effect = [ok(year()), ok(None)]
    mock_repo.update.return_value = fail(409, "version conflict")
    res = await svc.update(SimpleNamespace(id=1, year=2031))
    assert not res.success and res.code == 409


async def test_update_repo_returns_nothing_is_500(svc, mock_repo):
    mock_repo.find_one.side_effect = [ok(year()), ok(None)]
    mock_repo.update.return_value = ok(None)
    res = await svc.update(SimpleNamespace(id=1, year=2031))
    assert not res.success and res.code == 500


async def test_update_exception_returns_500(svc, mock_repo):
    mock_repo.find_one.side_effect = RuntimeError
    res = await svc.update(SimpleNamespace(id=1, year=2031))
    assert res.code == 500


# ---------- delete ----------
async def test_delete_success(svc, mock_repo):
    target = year()
    mock_repo.find_one.return_value = ok(target)
    mock_repo.delete.return_value = ok(True)
    res = await svc.delete(SimpleNamespace(id=1))
    assert res.success and res.code == 200 and res.data is True
    mock_repo.delete.assert_awaited_once_with(target)


async def test_delete_not_found_returns_404(svc, mock_repo):
    mock_repo.find_one.return_value = ok(None)
    res = await svc.delete(SimpleNamespace(id=1))
    assert not res.success and res.code == 404


async def test_delete_lookup_failure_propagates(svc, mock_repo):
    mock_repo.find_one.return_value = fail(500, "db")
    res = await svc.delete(SimpleNamespace(id=1))
    assert not res.success and res.message == "db"


async def test_delete_with_users_returns_400(svc, mock_repo):
    mock_repo.find_one.return_value = ok(year(users=[object()]))
    res = await svc.delete(SimpleNamespace(id=1))
    assert not res.success and res.code == 400
    mock_repo.delete.assert_not_called()


async def test_delete_repo_failure_propagates(svc, mock_repo):
    mock_repo.find_one.return_value = ok(year())
    mock_repo.delete.return_value = fail(500, "fk")
    res = await svc.delete(SimpleNamespace(id=1))
    assert not res.success and res.message == "fk"


async def test_delete_exception_returns_500(svc, mock_repo):
    mock_repo.find_one.side_effect = RuntimeError
    res = await svc.delete(SimpleNamespace(id=1))
    assert res.code == 500


# ---------- transactions ----------
@pytest.mark.parametrize(
    "name", ["begin_transaction", "commit_transaction", "rollback_transaction"]
)
async def test_transaction_methods_delegate_to_repository(svc, mock_repo, name):
    await getattr(svc, name)()
    getattr(mock_repo, name).assert_awaited_once()
