from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from business.services.weekService import WeekService
from tests.unit.helpers import fail, ok

START = datetime(2026, 9, 20, tzinfo=timezone.utc)


@pytest.fixture
def svc(mock_repo, mock_logger, mock_helper):
    return WeekService(mock_repo, mock_logger, mock_helper)


def week(id=1, start=START, number=1, materials=None):
    return SimpleNamespace(id=id, start_date=start, week_number=number, materials=materials or [])


def dto(id=1, start=START, number=1):
    return SimpleNamespace(id=id, start_date=start, week_number=number)


# ---------- find_one / find ----------
async def test_find_one_success_and_failure_and_exception(svc, mock_repo):
    mock_repo.find_one.return_value = ok(week())
    assert (await svc.find_one()).success
    mock_repo.find_one.return_value = fail(404, "x")
    assert (await svc.find_one()).code == 404
    mock_repo.find_one.side_effect = RuntimeError
    assert (await svc.find_one()).code == 500


async def test_find_success_and_failure_and_exception(svc, mock_repo):
    mock_repo.find.return_value = ok([week()])
    res = await svc.find()
    assert res.success and len(res.data) == 1
    mock_repo.find.return_value = fail(503, "x")
    assert (await svc.find()).code == 503
    mock_repo.find.side_effect = RuntimeError
    assert (await svc.find()).code == 500


# ---------- create: the 7-day rule ----------
async def test_create_succeeds_when_no_nearby_week(svc, mock_repo):
    mock_repo.find_one.return_value = ok(None)
    mock_repo.create.return_value = ok(week())
    res = await svc.create(dto())
    assert res.success and res.code == 201


@pytest.mark.parametrize(
    "days_apart,allowed",
    [(0, False), (3, False), (6, False), (-6, False), (7, True), (-7, True), (30, True)],
)
async def test_create_enforces_minimum_seven_day_gap(svc, mock_repo, days_apart, allowed):
    mock_repo.find_one.return_value = ok(week(start=START + timedelta(days=days_apart)))
    mock_repo.create.return_value = ok(week(id=2))
    res = await svc.create(dto(id=None))
    assert res.success is allowed
    if not allowed:
        assert res.code == 400
        mock_repo.create.assert_not_called()


async def test_create_lookup_failure_propagates(svc, mock_repo):
    mock_repo.find_one.return_value = fail(500, "db")
    assert (await svc.create(dto())).message == "db"


async def test_create_repo_failure_propagates(svc, mock_repo):
    mock_repo.find_one.return_value = ok(None)
    mock_repo.create.return_value = fail(409, "c")
    assert (await svc.create(dto())).code == 409


async def test_create_repo_returns_nothing_is_500(svc, mock_repo):
    mock_repo.find_one.return_value = ok(None)
    mock_repo.create.return_value = ok(None)
    assert (await svc.create(dto())).code == 500


async def test_create_exception_is_500(svc, mock_repo):
    mock_repo.find_one.side_effect = RuntimeError
    assert (await svc.create(dto())).code == 500


# ---------- update ----------
async def test_update_success_changes_number_and_start(svc, mock_repo):
    target = week(id=1)
    mock_repo.find_one.return_value = ok(target)
    mock_repo.find.return_value = ok([target])  # only itself nearby
    mock_repo.update.return_value = ok(target)
    new_start = START + timedelta(days=14)
    res = await svc.update(dto(id=1, start=new_start, number=3))
    assert res.success and res.code == 200
    assert (target.week_number, target.start_date) == (3, new_start)


async def test_update_ignores_itself_when_checking_the_gap(svc, mock_repo):
    target = week(id=1)
    mock_repo.find_one.return_value = ok(target)
    mock_repo.find.return_value = ok([target])
    mock_repo.update.return_value = ok(target)
    assert (await svc.update(dto(id=1, start=START + timedelta(days=1)))).success


async def test_update_rejects_start_within_seven_days_of_another_week(svc, mock_repo):
    target, other = week(id=1), week(id=2, start=START + timedelta(days=10))
    mock_repo.find_one.return_value = ok(target)
    mock_repo.find.return_value = ok([target, other])
    res = await svc.update(dto(id=1, start=START + timedelta(days=12)))
    assert res.code == 400
    mock_repo.update.assert_not_called()


async def test_update_allows_exactly_seven_days_from_another_week(svc, mock_repo):
    target, other = week(id=1), week(id=2, start=START + timedelta(days=10))
    mock_repo.find_one.return_value = ok(target)
    mock_repo.find.return_value = ok([target, other])
    mock_repo.update.return_value = ok(target)
    assert (await svc.update(dto(id=1, start=START + timedelta(days=17)))).success


async def test_update_target_lookup_failure_propagates(svc, mock_repo):
    mock_repo.find_one.return_value = fail(500, "db")
    assert (await svc.update(dto())).message == "db"


async def test_update_missing_week_is_404(svc, mock_repo):
    mock_repo.find_one.return_value = ok(None)
    assert (await svc.update(dto())).code == 404


async def test_update_neighbour_lookup_failure_propagates(svc, mock_repo):
    mock_repo.find_one.return_value = ok(week())
    mock_repo.find.return_value = fail(500, "nb")
    assert (await svc.update(dto())).message == "nb"


async def test_update_repo_failure_propagates(svc, mock_repo):
    mock_repo.find_one.return_value = ok(week())
    mock_repo.find.return_value = ok([])
    mock_repo.update.return_value = fail(409, "ver")
    assert (await svc.update(dto())).code == 409


async def test_update_repo_returns_nothing_is_500(svc, mock_repo):
    mock_repo.find_one.return_value = ok(week())
    mock_repo.find.return_value = ok([])
    mock_repo.update.return_value = ok(None)
    assert (await svc.update(dto())).code == 500


async def test_update_exception_is_500(svc, mock_repo):
    mock_repo.find_one.side_effect = RuntimeError
    assert (await svc.update(dto())).code == 500


# ---------- delete ----------
async def test_delete_success(svc, mock_repo):
    target = week()
    mock_repo.find_one.return_value = ok(target)
    mock_repo.delete.return_value = ok(True)
    res = await svc.delete(dto())
    assert res.success and res.data is True
    mock_repo.delete.assert_awaited_once_with(target)


async def test_delete_lookup_failure_propagates(svc, mock_repo):
    mock_repo.find_one.return_value = fail(500, "db")
    assert (await svc.delete(dto())).message == "db"


async def test_delete_missing_week_is_404(svc, mock_repo):
    mock_repo.find_one.return_value = ok(None)
    assert (await svc.delete(dto())).code == 404


async def test_delete_week_with_materials_is_400(svc, mock_repo):
    mock_repo.find_one.return_value = ok(week(materials=[object()]))
    res = await svc.delete(dto())
    assert res.code == 400
    mock_repo.delete.assert_not_called()


async def test_delete_repo_failure_propagates(svc, mock_repo):
    mock_repo.find_one.return_value = ok(week())
    mock_repo.delete.return_value = fail(500, "fk")
    assert (await svc.delete(dto())).message == "fk"


async def test_delete_exception_is_500(svc, mock_repo):
    mock_repo.find_one.side_effect = RuntimeError
    assert (await svc.delete(dto())).code == 500


@pytest.mark.parametrize(
    "name", ["begin_transaction", "commit_transaction", "rollback_transaction"]
)
async def test_transactions_delegate(svc, mock_repo, name):
    await getattr(svc, name)()
    getattr(mock_repo, name).assert_awaited_once()
