from types import SimpleNamespace

import pytest

from business.services.facultyService import FacultyService
from tests.unit.helpers import fail, ok


@pytest.fixture
def svc(mock_repo, mock_logger, mock_helper):
    return FacultyService(mock_repo, mock_logger, mock_helper)


def faculty(id=1, name="Science", users=None):
    return SimpleNamespace(id=id, name=name, users=users or [])


def dto(name="Science", id=1):
    return SimpleNamespace(id=id, name=name)


# ---------- find_one / find ----------
async def test_find_one_success(svc, mock_repo):
    mock_repo.find_one.return_value = ok(faculty())
    assert (await svc.find_one()).data.id == 1


async def test_find_one_propagates_failure(svc, mock_repo):
    mock_repo.find_one.return_value = fail(404, "x")
    res = await svc.find_one()
    assert not res.success and res.code == 404


async def test_find_one_exception_is_500(svc, mock_repo, mock_logger):
    mock_repo.find_one.side_effect = RuntimeError
    assert (await svc.find_one()).code == 500
    mock_logger.log.assert_awaited_once()


async def test_find_success_and_next_page(svc, mock_repo):
    mock_repo.find.return_value = ok([faculty()], next_page=True)
    res = await svc.find()
    assert res.success and res.next_page is True


async def test_find_propagates_failure(svc, mock_repo):
    mock_repo.find.return_value = fail(503, "x")
    assert (await svc.find()).code == 503


async def test_find_exception_is_500(svc, mock_repo):
    mock_repo.find.side_effect = RuntimeError
    assert (await svc.find()).code == 500


# ---------- create ----------
async def test_create_trims_name_and_succeeds(svc, mock_repo):
    mock_repo.find_one.return_value = ok(None)
    mock_repo.create.return_value = ok(faculty())
    data = dto("  Science  ")
    res = await svc.create(data)
    assert res.success and res.code == 201
    assert data.name == "Science"


async def test_create_duplicate_is_400(svc, mock_repo):
    mock_repo.find_one.return_value = ok(faculty())
    res = await svc.create(dto())
    assert res.code == 400
    mock_repo.create.assert_not_called()


async def test_create_lookup_failure_propagates(svc, mock_repo):
    mock_repo.find_one.return_value = fail(500, "lookup")
    assert (await svc.create(dto())).message == "lookup"


async def test_create_repo_failure_propagates(svc, mock_repo):
    mock_repo.find_one.return_value = ok(None)
    mock_repo.create.return_value = fail(409, "c")
    assert (await svc.create(dto())).code == 409


async def test_create_repo_returns_nothing_is_500(svc, mock_repo):
    mock_repo.find_one.return_value = ok(None)
    mock_repo.create.return_value = ok(None)
    res = await svc.create(dto())
    assert res.code == 500 and not res.success


async def test_create_exception_is_500(svc, mock_repo):
    mock_repo.find_one.side_effect = RuntimeError
    assert (await svc.create(dto())).code == 500


# ---------- update ----------
async def test_update_success_trims_and_persists_only_name(svc, mock_repo):
    target = faculty(1, "Old")
    mock_repo.find_one.side_effect = [ok(target), ok(None)]
    mock_repo.update.return_value = ok(target)
    res = await svc.update(dto("  New  ", 1))
    assert res.success and res.code == 200 and target.name == "New"
    mock_repo.update.assert_awaited_once_with(target, ["name"])


async def test_update_same_record_same_name_is_allowed(svc, mock_repo):
    target = faculty(1, "Science")
    mock_repo.find_one.side_effect = [ok(target), ok(target)]
    mock_repo.update.return_value = ok(target)
    assert (await svc.update(dto("science", 1))).success


async def test_update_first_lookup_failure_propagates(svc, mock_repo):
    mock_repo.find_one.return_value = fail(500, "db")
    assert (await svc.update(dto())).message == "db"


async def test_update_not_found_is_404(svc, mock_repo):
    mock_repo.find_one.return_value = ok(None)
    assert (await svc.update(dto())).code == 404


async def test_update_name_taken_by_other_faculty_is_400(svc, mock_repo):
    mock_repo.find_one.side_effect = [ok(faculty(1)), ok(faculty(2, "Taken"))]
    res = await svc.update(dto("Taken", 1))
    assert res.code == 400
    mock_repo.update.assert_not_called()


async def test_update_duplicate_lookup_failure_propagates(svc, mock_repo):
    mock_repo.find_one.side_effect = [ok(faculty()), fail(500, "dup")]
    assert (await svc.update(dto())).message == "dup"


async def test_update_repo_failure_propagates(svc, mock_repo):
    mock_repo.find_one.side_effect = [ok(faculty()), ok(None)]
    mock_repo.update.return_value = fail(409, "ver")
    assert (await svc.update(dto())).code == 409


async def test_update_repo_returns_nothing_is_500(svc, mock_repo):
    mock_repo.find_one.side_effect = [ok(faculty()), ok(None)]
    mock_repo.update.return_value = ok(None)
    assert (await svc.update(dto())).code == 500


async def test_update_exception_is_500(svc, mock_repo):
    mock_repo.find_one.side_effect = RuntimeError
    assert (await svc.update(dto())).code == 500


# ---------- delete ----------
async def test_delete_success(svc, mock_repo):
    target = faculty()
    mock_repo.find_one.return_value = ok(target)
    mock_repo.delete.return_value = ok(True)
    res = await svc.delete(dto())
    assert res.success and res.data is True
    mock_repo.delete.assert_awaited_once_with(target)


async def test_delete_lookup_failure_propagates(svc, mock_repo):
    mock_repo.find_one.return_value = fail(500, "db")
    assert (await svc.delete(dto())).message == "db"


async def test_delete_not_found_is_404(svc, mock_repo):
    mock_repo.find_one.return_value = ok(None)
    assert (await svc.delete(dto())).code == 404


async def test_delete_with_users_is_400(svc, mock_repo):
    mock_repo.find_one.return_value = ok(faculty(users=[object()]))
    res = await svc.delete(dto())
    assert res.code == 400
    mock_repo.delete.assert_not_called()


async def test_delete_repo_failure_propagates(svc, mock_repo):
    mock_repo.find_one.return_value = ok(faculty())
    mock_repo.delete.return_value = fail(500, "fk")
    assert (await svc.delete(dto())).message == "fk"


async def test_delete_exception_is_500(svc, mock_repo):
    mock_repo.find_one.side_effect = RuntimeError
    assert (await svc.delete(dto())).code == 500


@pytest.mark.parametrize(
    "name", ["begin_transaction", "commit_transaction", "rollback_transaction"]
)
async def test_transactions_delegate_to_repository(svc, mock_repo, name):
    await getattr(svc, name)()
    getattr(mock_repo, name).assert_awaited_once()
