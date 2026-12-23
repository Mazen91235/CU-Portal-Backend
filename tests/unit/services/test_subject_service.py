from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import business.services.subjectService as module
from business.services.subjectService import SubjectService
from tests.unit.helpers import fail, ok


@pytest.fixture
def repos():
    return SimpleNamespace(subject=AsyncMock(), link=AsyncMock(), year=AsyncMock())


@pytest.fixture
def cache(monkeypatch):
    handler = SimpleNamespace(delete=AsyncMock())
    monkeypatch.setattr(module, "caching_handler", handler)
    return handler


@pytest.fixture
def svc(repos, mock_logger, mock_helper, cache):
    user = SimpleNamespace(
        id=7, faculty_id=1, department_id=2, year_id=3, refresh_token="rt"
    )
    mock_helper.get_logged_in_user = AsyncMock(return_value=ok(user))
    mock_helper.verify_restricted_access = AsyncMock(return_value=ok(True))
    return SubjectService(repos.subject, repos.link, repos.year, mock_logger, mock_helper)


def dto(**kw):
    base = dict(
        id=1,
        name="Algo",
        code=" cs101 ",
        faculty_id="1",
        department_id="2",
        year_id="3",
        credits=3,
        details=None,
    )
    base.update(kw)
    return SimpleNamespace(**base)


def subject(id=1, faculty_id=1, department_id=2, year_id=10, users=None):
    return SimpleNamespace(
        id=id,
        faculty_id=faculty_id,
        department_id=department_id,
        year_id=year_id,
        users=users or [],
        name="n",
        code="C",
        credits=None,
        details=None,
    )


# ---------- basics ----------
async def test_transactions_delegate(svc, repos):
    await svc.begin_transaction()
    await svc.commit_transaction()
    await svc.rollback_transaction()
    repos.subject.begin_transaction.assert_awaited_once()
    repos.subject.commit_transaction.assert_awaited_once()
    repos.subject.rollback_transaction.assert_awaited_once()


async def test_find_one_and_find(svc, repos):
    repos.subject.find_one.return_value = ok(subject())
    assert (await svc.find_one()).success
    repos.subject.find_one.return_value = fail(404, "n")
    assert (await svc.find_one()).code == 404
    repos.subject.find_one.side_effect = RuntimeError
    assert (await svc.find_one()).code == 500
    repos.subject.find.return_value = ok([subject()], next_page=True)
    assert (await svc.find()).next_page is True
    repos.subject.find.return_value = fail(400, "b")
    assert (await svc.find()).code == 400
    repos.subject.find.side_effect = RuntimeError
    assert (await svc.find()).code == 500


# ---------- create ----------
async def test_create_normalizes_ids_and_code(svc, repos):
    repos.subject.find_one.return_value = ok(None)
    repos.subject.create.side_effect = lambda d: ok(d)
    d = dto()
    res = await svc.create(d)
    assert res.success and res.code == 201
    assert (d.faculty_id, d.department_id, d.year_id) == (1, 2, 3)
    assert d.code == "CS101"


async def test_create_duplicate_name_or_code(svc, repos):
    repos.subject.find_one.return_value = ok(subject())
    assert (await svc.create(dto())).code == 400
    repos.subject.create.assert_not_called()


async def test_create_missing_scope_ids_is_500(svc, repos):
    assert (await svc.create(dto(faculty_id=None))).code == 500
    assert (await svc.create(dto(year_id=""))).code == 500


async def test_create_access_failure_forwards_check_code(svc, repos, mock_helper):
    repos.subject.find_one.return_value = ok(None)
    mock_helper.verify_restricted_access.return_value = fail(403, "nope")
    res = await svc.create(dto())
    assert res.code == 403 and res.message == "nope"
    repos.subject.create.assert_not_called()


async def test_create_repo_failures(svc, repos):
    repos.subject.find_one.return_value = fail(500, "l")
    assert (await svc.create(dto())).message == "l"
    repos.subject.find_one.return_value = ok(None)
    repos.subject.create.return_value = fail(409, "c")
    assert (await svc.create(dto())).code == 409
    repos.subject.create.return_value = ok(None)
    assert (await svc.create(dto())).code == 500


# ---------- update ----------
def prime_update(repos, target=None, duplicate=None):
    repos.subject.find_one.side_effect = [ok(target or subject()), ok(duplicate)]
    repos.subject.update.side_effect = lambda s: ok(s)


async def test_update_not_found_and_lookup_failures(svc, repos):
    repos.subject.find_one.return_value = ok(None)
    assert (await svc.update(dto())).code == 404
    repos.subject.find_one.return_value = fail(500, "t")
    assert (await svc.update(dto())).message == "t"
    repos.subject.find_one.side_effect = [ok(subject()), fail(500, "d")]
    assert (await svc.update(dto())).message == "d"


async def test_update_duplicate_on_other_subject(svc, repos):
    prime_update(repos, duplicate=subject(id=99))
    assert (await svc.update(dto())).code == 400
    prime_update(repos, duplicate=subject(id=1))
    assert (await svc.update(dto())).success


async def test_update_checks_access_for_old_and_new_scope(svc, repos, mock_helper):
    target = subject(faculty_id=5, department_id=6, year_id=7)
    prime_update(repos, target=target)
    assert (await svc.update(dto())).success
    calls = mock_helper.verify_restricted_access.await_args_list
    assert [c.kwargs["faculty_id"] for c in calls] == [5, 1]


async def test_update_access_denied_on_either_scope(svc, repos, mock_helper):
    prime_update(repos)
    mock_helper.verify_restricted_access.return_value = fail(403, "old")
    assert (await svc.update(dto())).message == "old"
    prime_update(repos)
    mock_helper.verify_restricted_access.side_effect = [ok(True), fail(403, "new")]
    assert (await svc.update(dto())).message == "new"
    repos.subject.update.assert_not_called()


async def test_update_applies_fields(svc, repos):
    target = subject()
    prime_update(repos, target=target)
    assert (await svc.update(dto(credits=4, details={"a": 1}))).success
    assert (target.name, target.code, target.credits, target.details) == ("Algo", "CS101", 4, {"a": 1})
    assert (target.faculty_id, target.department_id, target.year_id) == (1, 2, 3)


async def test_update_repo_failure_and_empty(svc, repos):
    prime_update(repos)
    repos.subject.update.side_effect = None
    repos.subject.update.return_value = fail(409, "u")
    assert (await svc.update(dto())).code == 409
    prime_update(repos)
    repos.subject.update.side_effect = None
    repos.subject.update.return_value = ok(None)
    assert (await svc.update(dto())).code == 500


# ---------- delete ----------
async def test_delete_branches(svc, repos):
    d = SimpleNamespace(id=1)
    repos.subject.find_one.return_value = fail(500, "x")
    assert (await svc.delete(d)).code == 500
    repos.subject.find_one.return_value = ok(None)
    assert (await svc.delete(d)).code == 404
    repos.subject.find_one.return_value = ok(subject(users=[1, 2]))
    assert (await svc.delete(d)).code == 400
    repos.subject.delete.assert_not_called()
    repos.subject.find_one.return_value = ok(subject())
    repos.subject.delete.return_value = ok(None)
    assert (await svc.delete(d)).data is True
    repos.subject.delete.return_value = fail(409, "d")
    assert (await svc.delete(d)).code == 409
    repos.subject.delete.side_effect = RuntimeError
    assert (await svc.delete(d)).code == 500


# ---------- get_available ----------
async def test_get_available_requires_login(svc, mock_helper):
    d = SimpleNamespace(department_id=1, year_id=1, query=None)
    mock_helper.get_logged_in_user.return_value = fail(401, "x")
    assert (await svc.get_available(d)).code == 401
    mock_helper.get_logged_in_user.return_value = ok(None)
    assert (await svc.get_available(d)).code == 401


async def test_get_available_without_filters_returns_empty(svc, repos):
    res = await svc.get_available(SimpleNamespace(department_id=None, year_id=3, query=None))
    assert res.success and res.data == []
    repos.subject.execute_stored_function.assert_not_called()


async def test_get_available_calls_stored_function(svc, repos):
    repos.subject.execute_stored_function.return_value = ok([subject()])
    res = await svc.get_available(SimpleNamespace(department_id=2, year_id=3, query=None))
    assert len(res.data) == 1
    name, params = repos.subject.execute_stored_function.await_args.args
    assert name == "get_user_available_subjects"
    assert params == {"p_user_id": 7, "p_department_id": 2, "p_year_id": 3, "p_query": ""}


async def test_get_available_failure_and_none_result(svc, repos):
    d = SimpleNamespace(department_id=2, year_id=3, query="q")
    repos.subject.execute_stored_function.return_value = fail(500, "f")
    assert (await svc.get_available(d)).code == 500
    repos.subject.execute_stored_function.return_value = ok(None)
    assert (await svc.get_available(d)).data == []
    repos.subject.execute_stored_function.side_effect = RuntimeError
    assert (await svc.get_available(d)).code == 500


# ---------- get_enrolled / get_enrolled_one ----------
async def test_get_enrolled_skips_links_without_subject(svc, repos):
    repos.link.find.return_value = ok(
        [SimpleNamespace(subject="a"), SimpleNamespace(subject=None)]
    )
    assert (await svc.get_enrolled()).data == ["a"]
    repos.link.find.return_value = ok(None)
    assert (await svc.get_enrolled()).data == []


async def test_get_enrolled_failures(svc, repos, mock_helper):
    repos.link.find.return_value = fail(500, "f")
    assert (await svc.get_enrolled()).code == 500
    mock_helper.get_logged_in_user.return_value = ok(None)
    assert (await svc.get_enrolled()).code == 401
    mock_helper.get_logged_in_user.return_value = fail(403, "x")
    assert (await svc.get_enrolled()).code == 403
    repos.link.find.side_effect = RuntimeError
    mock_helper.get_logged_in_user.return_value = ok(SimpleNamespace(id=1))
    assert (await svc.get_enrolled()).code == 500


async def test_get_enrolled_one(svc, repos, mock_helper):
    repos.link.find_one.return_value = ok(SimpleNamespace(subject="S"))
    assert (await svc.get_enrolled_one(1)).data == "S"
    repos.link.find_one.return_value = ok(None)
    assert (await svc.get_enrolled_one(1)).code == 404
    repos.link.find_one.return_value = fail(500, "f")
    assert (await svc.get_enrolled_one(1)).code == 500
    mock_helper.get_logged_in_user.return_value = ok(None)
    assert (await svc.get_enrolled_one(1)).code == 401
    mock_helper.get_logged_in_user.return_value = fail(403, "x")
    assert (await svc.get_enrolled_one(1)).code == 403
    repos.link.find_one.side_effect = RuntimeError
    mock_helper.get_logged_in_user.return_value = ok(SimpleNamespace(id=1))
    assert (await svc.get_enrolled_one(1)).code == 500


# ---------- register ----------
def prime_register(repos, subject_year=2025, user_year=2024, **subject_kw):
    repos.subject.find_one.return_value = ok(subject(**subject_kw))
    repos.year.find_one.side_effect = [
        ok(SimpleNamespace(year=user_year)),
        ok(SimpleNamespace(year=subject_year)),
    ]
    repos.link.find_one.return_value = ok(None)
    repos.link.create.return_value = ok(None)


async def test_register_success_creates_link_and_drops_session_cache(svc, repos, cache):
    prime_register(repos, department_id=2, faculty_id=1)
    res = await svc.register(5)
    assert res.success
    link = repos.link.create.await_args.args[0]
    assert (link.user_id, link.subject_id) == (7, 5)
    cache.delete.assert_awaited_once_with("system:rt")


async def test_register_without_refresh_token_skips_cache(svc, repos, cache, mock_helper):
    mock_helper.get_logged_in_user.return_value = ok(
        SimpleNamespace(id=7, faculty_id=1, department_id=2, year_id=3, refresh_token=None)
    )
    prime_register(repos)
    assert (await svc.register(5)).success
    cache.delete.assert_not_called()


@pytest.mark.parametrize("subject_year", [2024, 2029])
async def test_register_allows_up_to_five_years_ahead(svc, repos, subject_year):
    prime_register(repos, subject_year=subject_year)
    assert (await svc.register(5)).success


@pytest.mark.parametrize("subject_year", [2023, 2030])
async def test_register_rejects_years_outside_window(svc, repos, subject_year):
    prime_register(repos, subject_year=subject_year)
    assert (await svc.register(5)).code == 400
    repos.link.create.assert_not_called()


@pytest.mark.parametrize("kw", [{"faculty_id": 9}, {"department_id": 9}])
async def test_register_rejects_other_faculty_or_department(svc, repos, kw):
    prime_register(repos, **kw)
    res = await svc.register(5)
    assert res.code == 400 and "academic data" in res.message


async def test_register_already_registered(svc, repos):
    prime_register(repos)
    repos.link.find_one.return_value = ok(SimpleNamespace())
    assert (await svc.register(5)).code == 400
    repos.link.create.assert_not_called()


async def test_register_lookup_failures(svc, repos, mock_helper):
    repos.subject.find_one.return_value = fail(500, "s")
    assert (await svc.register(5)).code == 500
    repos.subject.find_one.return_value = ok(None)
    assert (await svc.register(5)).code == 404

    repos.subject.find_one.return_value = ok(subject())
    repos.year.find_one.side_effect = [fail(500, "y")]
    assert (await svc.register(5)).code == 500
    repos.year.find_one.side_effect = [ok(None)]
    assert "missing" in (await svc.register(5)).message
    repos.year.find_one.side_effect = [ok(SimpleNamespace(year=1)), fail(500, "y2")]
    assert (await svc.register(5)).code == 500
    repos.year.find_one.side_effect = [ok(SimpleNamespace(year=1)), ok(None)]
    assert (await svc.register(5)).code == 400

    prime_register(repos)
    repos.link.find_one.return_value = fail(500, "l")
    assert (await svc.register(5)).code == 500
    prime_register(repos)
    repos.link.create.return_value = fail(409, "c")
    assert (await svc.register(5)).code == 409


async def test_register_login_failures_and_exception(svc, repos, mock_helper):
    mock_helper.get_logged_in_user.return_value = fail(401, "x")
    assert (await svc.register(5)).code == 401
    mock_helper.get_logged_in_user.return_value = ok(None)
    assert (await svc.register(5)).code == 401
    mock_helper.get_logged_in_user.return_value = ok(SimpleNamespace(id=1))
    repos.subject.find_one.side_effect = RuntimeError
    assert (await svc.register(5)).code == 500


# ---------- unregister ----------
async def test_unregister_success_drops_cache(svc, repos, cache):
    repos.link.find_one.return_value = ok(SimpleNamespace())
    repos.link.delete.return_value = ok(None)
    assert (await svc.unregister(5)).success
    cache.delete.assert_awaited_once_with("system:rt")


async def test_unregister_failures(svc, repos, mock_helper):
    repos.link.find_one.return_value = ok(None)
    assert (await svc.unregister(5)).code == 404
    repos.link.find_one.return_value = fail(500, "f")
    assert (await svc.unregister(5)).code == 500
    repos.link.find_one.return_value = ok(SimpleNamespace())
    repos.link.delete.return_value = fail(409, "d")
    assert (await svc.unregister(5)).code == 409
    mock_helper.get_logged_in_user.return_value = fail(401, "x")
    assert (await svc.unregister(5)).code == 401
    mock_helper.get_logged_in_user.return_value = ok(None)
    assert (await svc.unregister(5)).code == 401
    mock_helper.get_logged_in_user.return_value = ok(SimpleNamespace(id=1))
    repos.link.find_one.side_effect = RuntimeError
    assert (await svc.unregister(5)).code == 500
