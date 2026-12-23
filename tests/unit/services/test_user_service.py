"""UserService: account administration, academic data, permissions and device registration.

(Registration, login and token flows are covered by tests/api/.)
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import business.services.userService as module
from business.services.userService import UserService
from tests.unit.helpers import fail, ok


@pytest.fixture
def repos():
    return SimpleNamespace(
        user=AsyncMock(),
        device=AsyncMock(),
        token=AsyncMock(),
        role=AsyncMock(),
        pending=AsyncMock(),
    )


@pytest.fixture
def cache(monkeypatch):
    handler = SimpleNamespace(delete=AsyncMock())
    monkeypatch.setattr(module, "caching_handler", handler)
    return handler


@pytest.fixture
def svc(repos, mock_logger, mock_helper, cache):
    me = SimpleNamespace(
        id=1, role_id=1, faculty_id=1, department_id=2, year_id=3, refresh_token="rt"
    )
    mock_helper.get_logged_in_user = AsyncMock(return_value=ok(me))
    mock_helper.get_logged_in_user_permissions = AsyncMock(
        return_value=ok(["Assign Roles", "View Users", "Add Years"])
    )
    mock_helper.send_email = AsyncMock(return_value=ok(True))
    mock_helper.delete_attachment = AsyncMock(return_value=ok(None))
    mock_helper.verify_academic_data = AsyncMock(return_value=ok(True))
    return UserService(
        repos.user, repos.device, repos.token, repos.role, repos.pending, mock_logger, mock_helper
    )


def perm(name):
    return SimpleNamespace(name=name)


def user(id=2, status=True, role_id=5, pending=None, avatar=None, perms=("View Users",)):
    return SimpleNamespace(
        id=id,
        name="U",
        email="u@x.io",
        status=status,
        role_id=role_id,
        pending_user=pending,
        avatar=avatar,
        role=SimpleNamespace(exact_roles=[perm(p) for p in perms]),
    )


# ---------- transactions ----------
async def test_transactions_delegate(svc, repos):
    await svc.begin_transaction()
    await svc.commit_transaction()
    await svc.rollback_transaction()
    repos.user.begin_transaction.assert_awaited_once()
    repos.user.commit_transaction.assert_awaited_once()
    repos.user.rollback_transaction.assert_awaited_once()


# ---------- get_statistics ----------
async def test_statistics_calls_stored_function(svc, repos):
    repos.user.execute_stored_function.return_value = ok({"total": 3})
    data = SimpleNamespace(faculty_id=1, department_id=None, year_id=3)
    res = await svc.get_statistics(data)
    assert res.success and res.data == {"total": 3}
    name, params = repos.user.execute_stored_function.await_args.args
    assert name == "get_user_statistics"
    assert params == {"p_faculty_id": 1, "p_department_id": None, "p_year_id": 3}


async def test_statistics_failure_empty_and_error(svc, repos):
    data = SimpleNamespace(faculty_id=1, department_id=1, year_id=1)
    repos.user.execute_stored_function.return_value = fail(500, "f")
    assert (await svc.get_statistics(data)).code == 500
    repos.user.execute_stored_function.return_value = ok(None)
    assert (await svc.get_statistics(data)).code == 404
    repos.user.execute_stored_function.side_effect = RuntimeError
    assert (await svc.get_statistics(data)).code == 500


# ---------- update_many ----------
def rec(id=2, approved=True, role_id=None):
    return SimpleNamespace(id=id, approved=approved, role_id=role_id)


def batch(*records):
    return SimpleNamespace(data_to_update=list(records))


async def test_update_many_requires_login_and_assign_roles(svc, mock_helper):
    mock_helper.get_logged_in_user.return_value = fail(401, "x")
    assert (await svc.update_many(batch(rec()))).code == 401
    mock_helper.get_logged_in_user.return_value = ok(None)
    assert (await svc.update_many(batch(rec()))).code == 404
    mock_helper.get_logged_in_user.return_value = ok(SimpleNamespace(id=1))
    mock_helper.get_logged_in_user_permissions.return_value = fail(500, "p")
    assert (await svc.update_many(batch(rec()))).code == 500
    mock_helper.get_logged_in_user_permissions.return_value = ok([])
    assert (await svc.update_many(batch(rec()))).code == 500
    mock_helper.get_logged_in_user_permissions.return_value = ok(["View Users"])
    assert (await svc.update_many(batch(rec()))).code == 403


async def test_update_many_cannot_touch_own_record(svc, repos):
    repos.user.find_one.return_value = ok(user(id=1, status=False, pending=object()))
    assert (await svc.update_many(batch(rec(id=1)))).code == 403
    repos.user.update.assert_not_called()


async def test_update_many_lookup_failures(svc, repos):
    repos.user.find_one.return_value = fail(500, "f")
    assert (await svc.update_many(batch(rec()))).code == 500
    repos.user.find_one.return_value = ok(None)
    assert (await svc.update_many(batch(rec()))).code == 404


async def test_update_many_approved_user_needs_a_new_role_to_be_touched(svc, repos):
    repos.user.find_one.return_value = ok(user(status=True, role_id=5))
    assert (await svc.update_many(batch(rec(role_id=None)))).code == 400
    assert (await svc.update_many(batch(rec(role_id=5)))).code == 400


async def test_update_many_suspended_user_is_not_pending(svc, repos):
    repos.user.find_one.return_value = ok(user(status=False, pending=None))
    assert (await svc.update_many(batch(rec()))).code == 400


async def test_update_many_approves_pending_user_and_emails_them(svc, repos, mock_helper):
    pending = SimpleNamespace(attachment=SimpleNamespace(id=9))
    target = user(status=False, pending=pending)
    repos.user.find_one.return_value = ok(target)
    repos.user.update.return_value = ok(target)
    repos.pending.delete.return_value = ok(None)
    res = await svc.update_many(batch(rec(approved=True)))
    assert res.success and res.data is True
    assert target.status is True
    assert repos.user.update.await_args.args[1] == ["status", "role_id"]
    repos.pending.delete.assert_awaited_once_with(pending)
    mock_helper.delete_attachment.assert_awaited_once_with(attachment=pending.attachment)
    assert mock_helper.send_email.await_args.kwargs["to_email"] == "u@x.io"


async def test_update_many_rejecting_a_pending_user_deletes_the_account(svc, repos, mock_helper):
    pending = SimpleNamespace(attachment=SimpleNamespace(id=9))
    target = user(status=False, pending=pending, avatar=SimpleNamespace(id=8))
    repos.user.find_one.return_value = ok(target)
    repos.user.delete.return_value = ok(None)
    assert (await svc.update_many(batch(rec(approved=False)))).success
    repos.user.delete.assert_awaited_once_with(target)
    repos.user.update.assert_not_called()
    assert mock_helper.delete_attachment.await_count == 2  # id document + avatar
    mock_helper.send_email.assert_not_called()


async def test_update_many_role_change_on_active_user_sends_no_email(svc, repos, mock_helper):
    target = user(status=True, role_id=5)
    repos.user.find_one.return_value = ok(target)
    repos.role.find_one.return_value = ok(SimpleNamespace(id=6, exact_roles=[perm("View Users")]))
    repos.user.update.return_value = ok(target)
    assert (await svc.update_many(batch(rec(role_id=6)))).success
    assert target.role_id == 6
    mock_helper.send_email.assert_not_called()


async def test_update_many_cannot_assign_a_role_stronger_than_own(svc, repos):
    repos.user.find_one.return_value = ok(user(status=True, role_id=5))
    repos.role.find_one.return_value = ok(SimpleNamespace(id=6, exact_roles=[perm("Delete Years")]))
    assert (await svc.update_many(batch(rec(role_id=6)))).code == 403
    repos.user.update.assert_not_called()


async def test_update_many_role_lookup_failures(svc, repos):
    repos.user.find_one.return_value = ok(user(status=True, role_id=5))
    repos.role.find_one.return_value = fail(500, "r")
    assert (await svc.update_many(batch(rec(role_id=6)))).code == 500
    repos.role.find_one.return_value = ok(None)
    assert (await svc.update_many(batch(rec(role_id=6)))).code == 404


async def test_update_many_write_failures(svc, repos):
    pending = SimpleNamespace(attachment=None)
    repos.user.find_one.return_value = ok(user(status=False, pending=pending))
    repos.user.update.return_value = fail(409, "u")
    assert (await svc.update_many(batch(rec()))).code == 409
    repos.user.update.return_value = ok(None)
    repos.pending.delete.return_value = fail(409, "p")
    repos.user.find_one.return_value = ok(user(status=False, pending=pending))
    assert (await svc.update_many(batch(rec()))).code == 409
    repos.user.find_one.return_value = ok(user(status=False, pending=pending))
    repos.user.delete.return_value = fail(409, "d")
    assert (await svc.update_many(batch(rec(approved=False)))).code == 409


async def test_update_many_email_failure_does_not_fail_the_batch(svc, repos, mock_helper):
    repos.user.find_one.return_value = ok(user(status=False, pending=SimpleNamespace(attachment=None)))
    repos.user.update.return_value = ok(None)
    repos.pending.delete.return_value = ok(None)
    mock_helper.send_email.return_value = fail(502, "smtp")
    assert (await svc.update_many(batch(rec()))).success


async def test_update_many_stops_at_first_bad_record_but_keeps_earlier_work(svc, repos):
    first = user(id=2, status=False, pending=SimpleNamespace(attachment=None))
    repos.user.find_one.side_effect = [ok(first), ok(None)]
    repos.user.update.return_value = ok(None)
    repos.pending.delete.return_value = ok(None)
    res = await svc.update_many(batch(rec(id=2), rec(id=3)))
    assert res.code == 404
    assert first.status is True
    repos.user.update.assert_awaited_once()


async def test_update_many_unexpected_error(svc, repos):
    repos.user.find_one.side_effect = RuntimeError
    assert (await svc.update_many(batch(rec()))).code == 500


# ---------- suspend ----------
async def test_suspend_happy_path_emails_user(svc, repos, mock_helper):
    target = user(status=True)
    repos.user.find_one.return_value = ok(target)
    repos.user.update.return_value = ok(target)
    res = await svc.suspend(2)
    assert res.success and target.status is False
    assert repos.user.update.await_args.args[1] == ["status"]
    assert "Suspension" in mock_helper.send_email.await_args.kwargs["subject"]


async def test_suspend_guards(svc, repos, mock_helper):
    assert (await svc.suspend(1)).code == 403  # self
    mock_helper.get_logged_in_user.return_value = fail(401, "x")
    assert (await svc.suspend(2)).code == 401
    mock_helper.get_logged_in_user.return_value = ok(None)
    assert (await svc.suspend(2)).code == 404
    mock_helper.get_logged_in_user.return_value = ok(SimpleNamespace(id=1))
    mock_helper.get_logged_in_user_permissions.return_value = fail(500, "p")
    assert (await svc.suspend(2)).code == 500
    mock_helper.get_logged_in_user_permissions.return_value = ok([])
    assert (await svc.suspend(2)).code == 500


async def test_suspend_target_checks(svc, repos, mock_helper):
    repos.user.find_one.return_value = fail(500, "f")
    assert (await svc.suspend(2)).code == 500
    repos.user.find_one.return_value = ok(None)
    assert (await svc.suspend(2)).code == 404
    repos.user.find_one.return_value = ok(user(perms=("Delete Years",)))
    assert (await svc.suspend(2)).code == 403
    repos.user.find_one.return_value = ok(user(status=False))
    assert (await svc.suspend(2)).code == 400


async def test_suspend_user_without_role_counts_as_no_permissions(svc, repos):
    target = user()
    target.role = None
    repos.user.find_one.return_value = ok(target)
    repos.user.update.return_value = ok(target)
    assert (await svc.suspend(2)).success


async def test_suspend_write_and_email_failures(svc, repos, mock_helper):
    repos.user.find_one.return_value = ok(user())
    repos.user.update.return_value = fail(409, "u")
    assert (await svc.suspend(2)).code == 409
    repos.user.find_one.return_value = ok(user())
    repos.user.update.return_value = ok(None)
    mock_helper.send_email.return_value = fail(502, "smtp")
    assert (await svc.suspend(2)).code == 502
    repos.user.find_one.side_effect = RuntimeError
    assert (await svc.suspend(2)).code == 500


# ---------- unsuspend ----------
async def test_unsuspend_happy_path(svc, repos, mock_helper):
    target = user(status=False, pending=None)
    repos.user.find_one.return_value = ok(target)
    repos.user.update.return_value = ok(target)
    assert (await svc.unsuspend(2)).success
    assert target.status is True
    assert "Unsuspension" in mock_helper.send_email.await_args.kwargs["subject"]


async def test_unsuspend_guards(svc, repos, mock_helper):
    mock_helper.get_logged_in_user_permissions.return_value = fail(500, "p")
    assert (await svc.unsuspend(2)).code == 500
    mock_helper.get_logged_in_user_permissions.return_value = ok([])
    assert (await svc.unsuspend(2)).code == 500
    mock_helper.get_logged_in_user_permissions.return_value = ok(["View Users"])
    repos.user.find_one.return_value = fail(500, "f")
    assert (await svc.unsuspend(2)).code == 500
    repos.user.find_one.return_value = ok(None)
    assert (await svc.unsuspend(2)).code == 404
    repos.user.find_one.return_value = ok(user(status=False, perms=("Delete Years",)))
    assert (await svc.unsuspend(2)).code == 403


async def test_unsuspend_rejects_active_and_pending_users(svc, repos):
    repos.user.find_one.return_value = ok(user(status=True))
    assert (await svc.unsuspend(2)).code == 400
    repos.user.find_one.return_value = ok(user(status=False, pending=object()))
    res = await svc.unsuspend(2)
    assert res.code == 400 and "pending" in res.message
    repos.user.update.assert_not_called()


async def test_unsuspend_write_and_email_failures(svc, repos, mock_helper):
    repos.user.find_one.return_value = ok(user(status=False))
    repos.user.update.return_value = fail(409, "u")
    assert (await svc.unsuspend(2)).code == 409
    repos.user.find_one.return_value = ok(user(status=False))
    repos.user.update.return_value = ok(None)
    mock_helper.send_email.return_value = fail(502, "smtp")
    assert (await svc.unsuspend(2)).code == 502
    repos.user.find_one.side_effect = RuntimeError
    assert (await svc.unsuspend(2)).code == 500


# ---------- update_academic_data ----------
def academic():
    return SimpleNamespace(faculty_id=9, department_id=8, year_id=7, study_type="Credit")


async def test_academic_data_updates_user_and_drops_session_cache(svc, repos, cache, mock_helper):
    repos.user.update.return_value = ok(None)
    res = await svc.update_academic_data(academic())
    assert res.success and res.data is True
    me = (await mock_helper.get_logged_in_user()).data
    assert (me.faculty_id, me.department_id, me.year_id, me.study_type) == (9, 8, 7, "Credit")
    assert repos.user.update.await_args.args[1] == ["faculty_id", "department_id", "year_id", "study_type"]
    cache.delete.assert_awaited_once_with("system:rt")


async def test_academic_data_without_refresh_token_skips_cache(svc, repos, cache, mock_helper):
    mock_helper.get_logged_in_user.return_value = ok(SimpleNamespace(id=1, refresh_token=None))
    repos.user.update.return_value = ok(None)
    assert (await svc.update_academic_data(academic())).success
    cache.delete.assert_not_called()


async def test_academic_data_failures(svc, repos, cache, mock_helper):
    mock_helper.get_logged_in_user.return_value = fail(401, "x")
    assert (await svc.update_academic_data(academic())).code == 401
    mock_helper.get_logged_in_user.return_value = ok(None)
    assert (await svc.update_academic_data(academic())).code == 404
    mock_helper.get_logged_in_user.return_value = ok(SimpleNamespace(id=1, refresh_token=None))
    mock_helper.verify_academic_data.return_value = fail(400, "bad combo")
    res = await svc.update_academic_data(academic())
    assert res.code == 400 and res.message == "bad combo"
    repos.user.update.assert_not_called()
    mock_helper.verify_academic_data.return_value = ok(True)
    repos.user.update.return_value = fail(409, "u")
    assert (await svc.update_academic_data(academic())).code == 409
    cache.delete.assert_not_called()
    repos.user.update.side_effect = RuntimeError
    assert (await svc.update_academic_data(academic())).code == 500


# ---------- current user / permissions ----------
async def test_get_current_user(svc, repos, mock_helper):
    repos.user.find_one.return_value = ok(user(id=1))
    assert (await svc.get_current_user(["role"])).data.id == 1
    repos.user.find_one.return_value = fail(500, "f")
    assert (await svc.get_current_user()).code == 500
    repos.user.find_one.return_value = ok(None)
    assert (await svc.get_current_user()).code == 404
    mock_helper.get_logged_in_user.return_value = ok(None)
    assert (await svc.get_current_user()).code == 404
    mock_helper.get_logged_in_user.return_value = fail(401, "x")
    assert (await svc.get_current_user()).code == 401
    repos.user.find_one.side_effect = RuntimeError
    mock_helper.get_logged_in_user.return_value = ok(SimpleNamespace(id=1))
    assert (await svc.get_current_user()).code == 500


async def test_get_current_user_id(svc, repos):
    repos.user.find_one.return_value = ok(user(id=1))
    assert (await svc.get_current_user_id()).data == 1
    repos.user.find_one.return_value = ok(None)
    assert (await svc.get_current_user_id()).code == 404
    svc.get_current_user = AsyncMock(return_value=ok(None))
    assert (await svc.get_current_user_id()).code == 404
    svc.get_current_user.side_effect = RuntimeError
    assert (await svc.get_current_user_id()).code == 500


async def test_get_user_permissions(svc, repos, mock_helper):
    repos.role.find_one.return_value = ok(SimpleNamespace(exact_roles=[perm("A"), perm("B")]))
    assert (await svc.get_user_permissions()).data == ["A", "B"]
    repos.role.find_one.return_value = fail(500, "f")
    assert (await svc.get_user_permissions()).code == 500
    repos.role.find_one.return_value = ok(None)
    assert (await svc.get_user_permissions()).code == 404
    mock_helper.get_logged_in_user.return_value = ok(None)
    assert (await svc.get_user_permissions()).code == 404
    mock_helper.get_logged_in_user.return_value = fail(401, "x")
    assert (await svc.get_user_permissions()).code == 401
    mock_helper.get_logged_in_user.return_value = ok(SimpleNamespace(id=1, role_id=1))
    repos.role.find_one.side_effect = RuntimeError
    assert (await svc.get_user_permissions()).code == 500


def need(perms, is_and):
    return SimpleNamespace(required_permissions=perms, is_and=is_and)


@pytest.mark.parametrize(
    "required,is_and,expected",
    [
        (["A", "B"], True, True),
        (["A", "C"], True, False),
        (["A", "C"], False, True),
        (["C", "D"], False, False),
        ([], True, True),
        ([], False, False),
    ],
)
async def test_has_permissions_and_or_semantics(svc, repos, required, is_and, expected):
    repos.role.find_one.return_value = ok(SimpleNamespace(exact_roles=[perm("A"), perm("B")]))
    res = await svc.has_permissions(need(required, is_and))
    assert res.success and res.data is expected


async def test_has_permissions_failures(svc, repos):
    repos.role.find_one.return_value = fail(500, "f")
    assert (await svc.has_permissions(need(["A"], True))).code == 500
    svc.get_user_permissions = AsyncMock(return_value=ok(None))
    assert (await svc.has_permissions(need(["A"], True))).code == 404
    svc.get_user_permissions.side_effect = RuntimeError
    assert (await svc.has_permissions(need(["A"], True))).code == 500


# ---------- devices ----------
async def test_register_new_device_creates_it(svc, repos):
    repos.device.find_one.return_value = ok(None)
    repos.device.create.return_value = ok(None)
    assert (await svc.register_device("d1", "tok")).success
    created = repos.device.create.await_args.args[0]
    assert (created.device_id, created.user_id, created.device_token) == ("d1", 1, "tok")


async def test_register_existing_device_reassigns_owner_and_token(svc, repos):
    existing = SimpleNamespace(user_id=99, device_token="old")
    repos.device.find_one.return_value = ok(existing)
    repos.device.update.return_value = ok(None)
    assert (await svc.register_device("d1", "new")).success
    assert (existing.user_id, existing.device_token) == (1, "new")
    assert repos.device.update.await_args.args[1] == ["user_id", "device_token"]
    repos.device.create.assert_not_called()


async def test_register_device_failures(svc, repos, mock_helper):
    mock_helper.get_logged_in_user.return_value = fail(401, "x")
    assert (await svc.register_device("d", "t")).code == 401
    mock_helper.get_logged_in_user.return_value = ok(None)
    assert (await svc.register_device("d", "t")).code == 404
    mock_helper.get_logged_in_user.return_value = ok(SimpleNamespace(id=1))
    repos.device.find_one.return_value = fail(500, "f")
    assert (await svc.register_device("d", "t")).code == 500
    repos.device.find_one.return_value = ok(SimpleNamespace(user_id=1))
    repos.device.update.return_value = fail(409, "u")
    assert (await svc.register_device("d", "t")).code == 409
    repos.device.find_one.return_value = ok(None)
    repos.device.create.return_value = fail(409, "c")
    assert (await svc.register_device("d", "t")).code == 409
    repos.device.find_one.side_effect = RuntimeError
    assert (await svc.register_device("d", "t")).code == 500


async def test_unregister_own_device(svc, repos):
    device = SimpleNamespace(user_id=1)
    repos.device.find_one.return_value = ok(device)
    repos.device.delete.return_value = ok(None)
    assert (await svc.unregister_device("d")).success
    repos.device.delete.assert_awaited_once_with(device)


async def test_unregister_unknown_device_is_idempotent(svc, repos):
    repos.device.find_one.return_value = ok(None)
    assert (await svc.unregister_device("d")).success
    repos.device.delete.assert_not_called()


async def test_unregister_someone_elses_device_is_forbidden(svc, repos):
    repos.device.find_one.return_value = ok(SimpleNamespace(user_id=99))
    assert (await svc.unregister_device("d")).code == 403
    repos.device.delete.assert_not_called()


async def test_unregister_device_failures(svc, repos, mock_helper):
    mock_helper.get_logged_in_user.return_value = fail(401, "x")
    assert (await svc.unregister_device("d")).code == 401
    mock_helper.get_logged_in_user.return_value = ok(None)
    assert (await svc.unregister_device("d")).code == 404
    mock_helper.get_logged_in_user.return_value = ok(SimpleNamespace(id=1))
    repos.device.find_one.return_value = fail(500, "f")
    assert (await svc.unregister_device("d")).code == 500
    repos.device.find_one.return_value = ok(SimpleNamespace(user_id=1))
    repos.device.delete.return_value = fail(409, "d")
    assert (await svc.unregister_device("d")).code == 409
    repos.device.find_one.side_effect = RuntimeError
    assert (await svc.unregister_device("d")).code == 500
