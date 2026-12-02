from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from business.services.roleService import RoleService
from core.entities.exactRole import ExactRole
from core.entities.role import Role
from tests.unit.helpers import fail, ok


@pytest.fixture
def repos():
    return SimpleNamespace(role=AsyncMock(), exact=AsyncMock())


@pytest.fixture
def svc(repos, mock_logger, mock_helper):
    mock_helper.get_logged_in_user_permissions = AsyncMock(
        return_value=ok(["View Years", "Add Years", "View Roles"])
    )
    return RoleService(repos.role, repos.exact, mock_logger, mock_helper)


def perm(name):
    return ExactRole(name=name)


def role(id=1, name="r", users=None, perms=()):
    return SimpleNamespace(
        id=id, name=name, users=users or [], exact_roles={perm(p) for p in perms}
    )


# ---------- transactions / find ----------
async def test_transactions_delegate(svc, repos):
    await svc.begin_transaction()
    await svc.commit_transaction()
    await svc.rollback_transaction()
    repos.role.begin_transaction.assert_awaited_once()
    repos.role.commit_transaction.assert_awaited_once()
    repos.role.rollback_transaction.assert_awaited_once()


async def test_find_one_branches(svc, repos, mock_logger):
    repos.role.find_one.return_value = ok(role())
    assert (await svc.find_one()).success
    repos.role.find_one.return_value = fail(404, "n")
    assert (await svc.find_one()).code == 404
    repos.role.find_one.side_effect = RuntimeError
    assert (await svc.find_one()).code == 500
    mock_logger.log.assert_awaited_once()


async def test_find_branches(svc, repos):
    repos.role.find.return_value = ok([role()], next_page=True)
    assert (await svc.find()).next_page is True
    repos.role.find.return_value = fail(400, "b")
    assert (await svc.find()).code == 400
    repos.role.find.side_effect = RuntimeError
    assert (await svc.find()).code == 500


# ---------- create ----------
async def test_create_success_forces_level_3(svc, repos):
    repos.role.find_one.return_value = ok(None)
    repos.role.create.return_value = ok(role())
    res = await svc.create(SimpleNamespace(name="New"))
    assert res.success and res.code == 201
    created = repos.role.create.await_args.args[0]
    assert created.name == "New" and created.level == 3


async def test_create_duplicate_name(svc, repos):
    repos.role.find_one.return_value = ok(role())
    assert (await svc.create(SimpleNamespace(name="x"))).code == 400
    repos.role.create.assert_not_called()


async def test_create_failure_branches(svc, repos):
    repos.role.find_one.return_value = fail(500, "l")
    assert (await svc.create(SimpleNamespace(name="x"))).message == "l"
    repos.role.find_one.return_value = ok(None)
    repos.role.create.return_value = fail(409, "c")
    assert (await svc.create(SimpleNamespace(name="x"))).code == 409
    repos.role.create.return_value = ok(None)
    assert (await svc.create(SimpleNamespace(name="x"))).code == 500
    repos.role.create.side_effect = RuntimeError
    assert (await svc.create(SimpleNamespace(name="x"))).code == 500


# ---------- update ----------
def upd(name="N", permissions=None):
    return SimpleNamespace(name=name, permissions=permissions)


def prime(repos, target=None, existing=None):
    repos.role.find_one.side_effect = [ok(target or role()), ok(existing)]


async def test_update_not_found(svc, repos):
    repos.role.find_one.return_value = ok(None)
    assert (await svc.update(1, upd())).code == 404


async def test_update_lookup_failures(svc, repos):
    repos.role.find_one.return_value = fail(500, "t")
    assert (await svc.update(1, upd())).message == "t"
    repos.role.find_one.side_effect = [ok(role()), fail(500, "e")]
    assert (await svc.update(1, upd())).message == "e"


async def test_update_name_taken_by_other_role(svc, repos):
    prime(repos, existing=role(id=2))
    assert (await svc.update(1, upd())).code == 400


async def test_update_rename_only(svc, repos):
    target = role(id=1, name="old")
    prime(repos, target=target, existing=role(id=1))
    repos.role.update.return_value = ok(target)
    res = await svc.update(1, upd("fresh"))
    assert res.success and target.name == "fresh"


async def test_update_permission_lookup_failure_or_empty_is_500(svc, repos, mock_helper):
    prime(repos)
    mock_helper.get_logged_in_user_permissions.return_value = fail(500, "p")
    assert (await svc.update(1, upd())).code == 500
    prime(repos)
    mock_helper.get_logged_in_user_permissions.return_value = ok([])
    assert (await svc.update(1, upd())).code == 500


async def test_update_cannot_assign_permissions_user_lacks(svc, repos):
    prime(repos)
    res = await svc.update(1, upd(permissions=["Delete Years"]))
    assert res.code == 403 and "assign" in res.message
    repos.role.update.assert_not_called()


async def test_update_cannot_edit_role_stronger_than_self(svc, repos):
    prime(repos, target=role(perms=["Delete Years"]))
    assert (await svc.update(1, upd())).code == 403


async def test_update_permissions_must_include_view(svc, repos):
    prime(repos)
    res = await svc.update(1, upd(permissions=["Add Years"]))
    assert res.code == 400 and "View" in res.message


async def test_update_replaces_permissions(svc, repos):
    target = role()
    prime(repos, target=target)
    repos.exact.find_one.side_effect = [ok(perm("View Years")), ok(perm("Add Years"))]
    repos.role.update.return_value = ok(target)
    res = await svc.update(1, upd(permissions=["View Years", "Add Years"]))
    assert res.success
    assert {p.name for p in target.exact_roles} == {"View Years", "Add Years"}


async def test_update_unknown_exact_role_is_404(svc, repos):
    prime(repos)
    repos.exact.find_one.return_value = ok(None)
    assert (await svc.update(1, upd(permissions=["View Years"]))).code == 404


async def test_update_exact_role_lookup_failure(svc, repos):
    prime(repos)
    repos.exact.find_one.return_value = fail(500, "x")
    assert (await svc.update(1, upd(permissions=["View Years"]))).message == "x"


async def test_update_repo_failure_empty_and_exception(svc, repos):
    prime(repos)
    repos.role.update.return_value = fail(422, "u")
    assert (await svc.update(1, upd())).code == 422
    prime(repos)
    repos.role.update.return_value = ok(None)
    assert (await svc.update(1, upd())).code == 500
    repos.role.find_one.side_effect = RuntimeError
    assert (await svc.update(1, upd())).code == 500


# ---------- delete ----------
async def test_delete_branches(svc, repos, mock_helper):
    d = SimpleNamespace(id=1)
    repos.role.find_one.return_value = ok(None)
    assert (await svc.delete(d)).code == 404
    repos.role.find_one.return_value = fail(500, "x")
    assert (await svc.delete(d)).code == 500

    repos.role.find_one.return_value = ok(role(users=[1]))
    assert (await svc.delete(d)).code == 400

    repos.role.find_one.return_value = ok(role())
    mock_helper.get_logged_in_user_permissions.return_value = fail(500, "p")
    assert (await svc.delete(d)).code == 500
    mock_helper.get_logged_in_user_permissions.return_value = ok([])
    assert (await svc.delete(d)).code == 500

    mock_helper.get_logged_in_user_permissions.return_value = ok(["View Years"])
    repos.role.find_one.return_value = ok(role(perms=["Delete Years"]))
    assert (await svc.delete(d)).code == 403
    repos.role.delete.assert_not_called()


async def test_delete_success_and_failures(svc, repos):
    d = SimpleNamespace(id=1)
    repos.role.find_one.return_value = ok(role(perms=["View Years"]))
    repos.role.delete.return_value = ok(None)
    assert (await svc.delete(d)).success
    repos.role.delete.return_value = fail(409, "d")
    assert (await svc.delete(d)).code == 409
    repos.role.delete.side_effect = RuntimeError
    assert (await svc.delete(d)).code == 500


# ---------- permissions ----------
async def test_count_permissions(svc, repos):
    repos.exact.count.return_value = ok(5)
    assert (await svc.count_permissions()).data == 5
    repos.exact.count.return_value = fail(500, "c")
    assert (await svc.count_permissions()).code == 500
    repos.exact.count.side_effect = RuntimeError
    assert (await svc.count_permissions()).code == 500


async def test_get_permissions(svc, repos):
    repos.exact.find.return_value = ok([perm("A"), perm("B")])
    assert (await svc.get_permissions()).data == ["A", "B"]
    repos.exact.find.return_value = ok([])
    assert (await svc.get_permissions()).code == 404
    repos.exact.find.return_value = fail(503, "x")
    assert (await svc.get_permissions()).code == 503
    repos.exact.find.side_effect = RuntimeError
    assert (await svc.get_permissions()).code == 500


# ---------- _validate_permissions ----------
async def test_validate_permissions(svc):
    assert (await svc._validate_permissions(["View Years", "Add Years"])).success
    assert (await svc._validate_permissions([])).success
    res = await svc._validate_permissions(["Edit Years", "View Roles"])
    assert res.code == 400 and "Years" in res.message


# ---------- reset_permissions ----------
ALL = Role.RoleConfig.ROLES


def exact_list(names):
    return [perm(n) for n in names]


async def test_reset_permissions_failures_on_listing(svc, repos):
    repos.exact.find.return_value = fail(500, "f")
    assert (await svc.reset_permissions()).message == "f"
    repos.exact.find.return_value = ok([])
    assert (await svc.reset_permissions()).code == 404
    repos.exact.find.side_effect = RuntimeError
    assert (await svc.reset_permissions()).code == 500


async def test_reset_permissions_creates_missing_exact_roles_and_roles(svc, repos):
    present = list(ALL)[:-1]
    missing = list(ALL)[-1]
    repos.exact.find.return_value = ok(exact_list(present))
    repos.exact.create.side_effect = lambda e: ok(e)
    repos.role.find_one.return_value = ok(None)  # no admin/student/etc yet
    repos.role.create.side_effect = lambda r: ok(r)
    res = await svc.reset_permissions()
    assert res.success
    assert repos.exact.create.await_args.args[0].name == missing
    assert repos.role.create.await_count == len(Role.RoleConfig.EXCLUSIONS)


async def test_reset_permissions_removes_obsolete_permissions(svc, repos):
    repos.exact.find.return_value = ok(exact_list(list(ALL) + ["Obsolete X"]))
    repos.exact.find_one.return_value = ok(perm("Obsolete X"))
    repos.exact.delete.return_value = ok(None)
    repos.role.find_one.return_value = ok(None)
    repos.role.create.side_effect = lambda r: ok(r)
    assert (await svc.reset_permissions()).success
    repos.exact.delete.assert_awaited_once()


async def test_reset_permissions_obsolete_lookup_failures(svc, repos):
    repos.exact.find.return_value = ok(exact_list(list(ALL) + ["Obsolete X"]))
    repos.exact.find_one.return_value = fail(500, "l")
    assert (await svc.reset_permissions()).message == "l"
    repos.exact.find_one.return_value = ok(None)
    assert (await svc.reset_permissions()).code == 404
    repos.exact.find_one.return_value = ok(perm("Obsolete X"))
    repos.exact.delete.return_value = fail(409, "d")
    assert (await svc.reset_permissions()).code == 409


async def test_reset_permissions_create_exact_role_failures(svc, repos):
    repos.exact.find.return_value = ok(exact_list(list(ALL)[:-1]))
    repos.exact.create.return_value = fail(409, "c")
    assert (await svc.reset_permissions()).code == 409
    repos.exact.create.return_value = ok(None)
    assert (await svc.reset_permissions()).code == 500


async def test_reset_permissions_updates_existing_roles(svc, repos):
    repos.exact.find.return_value = ok(exact_list(ALL))
    existing = SimpleNamespace(exact_roles=set())
    repos.role.find_one.return_value = ok(existing)
    repos.role.update.side_effect = lambda r, *_: ok(r)
    assert (await svc.reset_permissions()).success
    assert repos.role.update.await_count == len(Role.RoleConfig.EXCLUSIONS)
    assert existing.exact_roles  # permissions were added


async def test_reset_permissions_removes_excess_from_existing_role(svc, repos):
    exclusions = Role.RoleConfig.EXCLUSIONS
    name, excluded = next((n, e) for n, e in exclusions.items() if e)
    excess = perm(excluded[0])
    repos.exact.find.return_value = ok([excess] + exact_list(ALL))
    # make the real exact list contain `excess` by name
    exacts = {p.name: p for p in repos.exact.find.return_value.data}
    existing = SimpleNamespace(exact_roles={exacts[excluded[0]]})
    repos.role.find_one.return_value = ok(existing)
    repos.role.update.side_effect = lambda r, *_: ok(r)
    assert (await svc.reset_permissions()).success
    assert exacts[excluded[0]] not in existing.exact_roles


async def test_reset_permissions_role_repo_failures(svc, repos):
    repos.exact.find.return_value = ok(exact_list(ALL))
    repos.role.find_one.return_value = fail(500, "rf")
    assert (await svc.reset_permissions()).message == "rf"

    repos.role.find_one.return_value = ok(None)
    repos.role.create.return_value = fail(409, "rc")
    assert (await svc.reset_permissions()).code == 409
    repos.role.create.return_value = ok(None)
    assert (await svc.reset_permissions()).code == 500

    repos.role.find_one.return_value = ok(SimpleNamespace(exact_roles=set()))
    repos.role.update.return_value = fail(422, "ru")
    assert (await svc.reset_permissions()).code == 422
    repos.role.update.return_value = ok(None)
    assert (await svc.reset_permissions()).code == 500
