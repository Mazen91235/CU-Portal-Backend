from types import SimpleNamespace

import pytest

from business.services.noteService import NoteService
from tests.unit.helpers import fail, ok


@pytest.fixture
def svc(mock_repo, mock_logger, mock_helper):
    mock_helper.get_logged_in_user = _async_returning(ok(SimpleNamespace(id=7)))
    return NoteService(mock_repo, mock_logger, mock_helper)


def _async_returning(value):
    from unittest.mock import AsyncMock

    return AsyncMock(return_value=value)


def note(id=1, author_id=7, title="t", content="c"):
    return SimpleNamespace(id=id, author_id=author_id, title=title, content=content, date=None)


def dto(id=1, title="t", content="c"):
    return SimpleNamespace(id=id, title=title, content=content, date=None, author_id=None)


# ---------- create ----------
async def test_create_sets_author_from_logged_in_user(svc, mock_repo):
    mock_repo.find_one.return_value = ok(None)
    mock_repo.create.return_value = ok(note())
    data = dto()
    res = await svc.create(data)
    assert res.success and res.code == 201
    assert data.author_id == 7


@pytest.mark.parametrize(
    "login",
    [fail(500, "x"), ok(None)],
    ids=["lookup-failed", "no-user"],
)
async def test_create_requires_logged_in_user(svc, mock_repo, mock_helper, login):
    mock_helper.get_logged_in_user.return_value = login
    res = await svc.create(dto())
    assert res.code == 401
    mock_repo.create.assert_not_called()


async def test_create_duplicate_is_409(svc, mock_repo):
    mock_repo.find_one.return_value = ok(note())
    res = await svc.create(dto())
    assert res.code == 409
    mock_repo.create.assert_not_called()


async def test_create_lookup_failure_propagates(svc, mock_repo):
    mock_repo.find_one.return_value = fail(503, "db")
    assert (await svc.create(dto())).code == 503


async def test_create_repo_failure_propagates(svc, mock_repo):
    mock_repo.find_one.return_value = ok(None)
    mock_repo.create.return_value = fail(400, "bad")
    assert (await svc.create(dto())).message == "bad"


async def test_create_repo_returns_nothing_is_500(svc, mock_repo):
    mock_repo.find_one.return_value = ok(None)
    mock_repo.create.return_value = ok(None)
    assert (await svc.create(dto())).code == 500


async def test_create_exception_is_500(svc, mock_repo):
    mock_repo.find_one.side_effect = RuntimeError
    assert (await svc.create(dto())).code == 500


# ---------- update ----------
async def test_update_own_note_applies_fields(svc, mock_repo):
    target = note()
    mock_repo.find_one.side_effect = [ok(target), ok(None)]
    mock_repo.update.return_value = ok(target)
    res = await svc.update(dto(title="new", content="body"))
    assert res.success and res.code == 200
    assert (target.title, target.content) == ("new", "body")


async def test_update_lookup_failure_propagates(svc, mock_repo):
    mock_repo.find_one.return_value = fail(500, "db")
    assert (await svc.update(dto())).message == "db"


async def test_update_missing_note_is_404(svc, mock_repo):
    mock_repo.find_one.return_value = ok(None)
    assert (await svc.update(dto())).code == 404


@pytest.mark.parametrize("login", [fail(500, "x"), ok(None)], ids=["failed", "none"])
async def test_update_without_logged_in_user_is_404(svc, mock_repo, mock_helper, login):
    mock_repo.find_one.return_value = ok(note())
    mock_helper.get_logged_in_user.return_value = login
    assert (await svc.update(dto())).code == 404


async def test_update_someone_elses_note_is_403(svc, mock_repo):
    mock_repo.find_one.return_value = ok(note(author_id=99))
    res = await svc.update(dto())
    assert res.code == 403
    mock_repo.update.assert_not_called()


async def test_update_into_duplicate_of_another_note_is_409(svc, mock_repo):
    mock_repo.find_one.side_effect = [ok(note(id=1)), ok(note(id=2))]
    assert (await svc.update(dto())).code == 409


async def test_update_duplicate_lookup_failure_propagates(svc, mock_repo):
    mock_repo.find_one.side_effect = [ok(note()), fail(500, "dup")]
    assert (await svc.update(dto())).message == "dup"


async def test_update_repo_failure_propagates(svc, mock_repo):
    mock_repo.find_one.side_effect = [ok(note()), ok(None)]
    mock_repo.update.return_value = fail(409, "ver")
    assert (await svc.update(dto())).code == 409


async def test_update_repo_returns_nothing_is_500(svc, mock_repo):
    mock_repo.find_one.side_effect = [ok(note()), ok(None)]
    mock_repo.update.return_value = ok(None)
    assert (await svc.update(dto())).code == 500


async def test_update_exception_is_500(svc, mock_repo):
    mock_repo.find_one.side_effect = RuntimeError
    assert (await svc.update(dto())).code == 500


# ---------- delete ----------
async def test_delete_own_note(svc, mock_repo):
    target = note()
    mock_repo.find_one.return_value = ok(target)
    mock_repo.delete.return_value = ok(True)
    assert (await svc.delete(dto())).success
    mock_repo.delete.assert_awaited_once_with(target)


async def test_delete_lookup_failure_propagates(svc, mock_repo):
    mock_repo.find_one.return_value = fail(500, "db")
    assert (await svc.delete(dto())).message == "db"


async def test_delete_missing_note_is_404(svc, mock_repo):
    mock_repo.find_one.return_value = ok(None)
    assert (await svc.delete(dto())).code == 404


@pytest.mark.parametrize("login", [fail(500, "x"), ok(None)], ids=["failed", "none"])
async def test_delete_without_logged_in_user_is_404(svc, mock_repo, mock_helper, login):
    mock_repo.find_one.return_value = ok(note())
    mock_helper.get_logged_in_user.return_value = login
    assert (await svc.delete(dto())).code == 404


async def test_delete_someone_elses_note_is_403(svc, mock_repo):
    mock_repo.find_one.return_value = ok(note(author_id=99))
    res = await svc.delete(dto())
    assert res.code == 403
    mock_repo.delete.assert_not_called()


async def test_delete_repo_failure_propagates(svc, mock_repo):
    mock_repo.find_one.return_value = ok(note())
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
