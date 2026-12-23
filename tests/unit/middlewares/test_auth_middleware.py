from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException

from api.middlewares.authMiddleware import AuthMiddleware
from business.contextVars.permissionsContext import permissions_context
from business.contextVars.userContext import user_context
from core.utils.timezoneHandler import TimezoneHandler
from tests.unit.helpers import fail, ok


@pytest.fixture
def mw(mock_logger):
    m = AuthMiddleware(
        user_service=AsyncMock(),
        token_repository=AsyncMock(),
        log_repository=AsyncMock(),
        logger=mock_logger,
        session_factory=MagicMock(),
    )
    m._track_user = AsyncMock()  # background task; irrelevant here
    return m


def make_request(path="/user/things", query=None):
    return SimpleNamespace(
        url=SimpleNamespace(path=path),
        query_params=query or {},
        state=SimpleNamespace(
            restrict_faculties=False,
            restrict_departments=False,
            restrict_years=False,
            restrict_courses=False,
        ),
    )


def token_record(days=30, user_id=5):
    return SimpleNamespace(
        user_id=user_id, expires_at=TimezoneHandler.now("UTC") + timedelta(days=days)
    )


def make_user(**kw):
    exact = [SimpleNamespace(name=n) for n in kw.pop("perms", [])]
    defaults = dict(
        id=5,
        status=True,
        faculty_id=1,
        department_id=2,
        year_id=3,
        study_type="Mainstream",
        role=SimpleNamespace(exact_roles=exact),
        subjects=[SimpleNamespace(id=11), SimpleNamespace(id=12)],
    )
    defaults.update(kw)
    return SimpleNamespace(**defaults)


@pytest.fixture
def ctxvars():
    def _set(user=None, perms=None):
        user_context.set(user)
        permissions_context.set(perms or set())

    yield _set
    # Async tests run in a different Context, so tokens can't be reset; clear instead.
    user_context.set(None)
    permissions_context.set(set())


async def status_of(coro):
    with pytest.raises(HTTPException) as exc:
        await coro
    return exc.value.status_code


# ---------- is_logged_in ----------
async def test_logged_in_without_token_raises_401(mw):
    assert await status_of(mw.is_logged_in(make_request(), None)) == 401


async def test_logged_in_without_token_returns_none_when_not_throwing(mw):
    assert await mw.is_logged_in(make_request(), None, throw_error=False) is None


async def test_logged_in_token_repo_failure_uses_its_code(mw):
    mw.token_repository.find_one.return_value = fail(503, "db")
    assert await status_of(mw.is_logged_in(make_request(), "tok")) == 503


async def test_logged_in_token_repo_failure_silent_when_not_throwing(mw):
    mw.token_repository.find_one.return_value = fail(503, "db")
    assert await mw.is_logged_in(make_request(), "tok", throw_error=False) is None


async def test_logged_in_unknown_or_expired_token_is_401(mw):
    mw.token_repository.find_one.return_value = ok(None)
    assert await status_of(mw.is_logged_in(make_request(), "tok")) == 401


async def test_logged_in_unknown_token_silent_when_not_throwing(mw):
    mw.token_repository.find_one.return_value = ok(None)
    assert await mw.is_logged_in(make_request(), "tok", throw_error=False) is None


async def test_logged_in_user_lookup_failure_uses_its_code(mw):
    mw.token_repository.find_one.return_value = ok(token_record())
    mw.user_service.find_one.return_value = fail(500, "x")
    assert await status_of(mw.is_logged_in(make_request(), "tok")) == 500


async def test_logged_in_user_missing_is_401(mw):
    mw.token_repository.find_one.return_value = ok(token_record())
    mw.user_service.find_one.return_value = ok(None)
    assert await status_of(mw.is_logged_in(make_request(), "tok")) == 401


async def test_logged_in_success_sets_user_permissions_and_restrictions(mw, ctxvars):
    ctxvars()
    user = make_user(perms=["View Years"])
    mw.token_repository.find_one.return_value = ok(token_record())
    mw.user_service.find_one.return_value = ok(user)
    req = make_request("/user/announcements")

    assert await mw.is_logged_in(req, "tok") is None

    assert req.state.user is user and user.refresh_token == "tok"
    assert req.state.user_permissions == {"View Years"}
    assert req.state.registered_subject_ids == {11, 12}
    # non-admin route -> every restriction is switched on
    assert all(
        [
            req.state.restrict_faculties,
            req.state.restrict_departments,
            req.state.restrict_years,
            req.state.restrict_courses,
        ]
    )
    mw.user_service.refresh_token.assert_not_called()


async def test_logged_in_admin_with_access_all_permissions_is_unrestricted(mw, ctxvars):
    ctxvars()
    user = make_user(
        perms=[
            "Access All Faculties",
            "Access All Departments",
            "Access All Years",
            "Access All Courses",
        ]
    )
    mw.token_repository.find_one.return_value = ok(token_record())
    mw.user_service.find_one.return_value = ok(user)
    req = make_request("/admin/tasks")

    await mw.is_logged_in(req, "tok")

    assert not any(
        [
            req.state.restrict_faculties,
            req.state.restrict_departments,
            req.state.restrict_years,
            req.state.restrict_courses,
        ]
    )


async def test_logged_in_admin_missing_one_access_all_stays_restricted(mw, ctxvars):
    ctxvars()
    user = make_user(perms=["Access All Faculties"])
    mw.token_repository.find_one.return_value = ok(token_record())
    mw.user_service.find_one.return_value = ok(user)
    req = make_request("/admin/tasks")

    await mw.is_logged_in(req, "tok")

    assert not req.state.restrict_faculties
    assert req.state.restrict_departments and req.state.restrict_years


@pytest.mark.parametrize("segment", ["faculties", "departments", "years", "courses", "materials"])
async def test_logged_in_reference_data_routes_skip_restrictions(mw, ctxvars, segment):
    ctxvars()
    mw.token_repository.find_one.return_value = ok(token_record())
    mw.user_service.find_one.return_value = ok(make_user())
    req = make_request(f"/user/{segment}/")

    await mw.is_logged_in(req, "tok")

    assert not req.state.restrict_faculties  # untouched default


async def test_logged_in_extends_token_close_to_expiry(mw, ctxvars):
    ctxvars()
    mw.token_repository.find_one.return_value = ok(token_record(days=2))
    mw.user_service.find_one.return_value = ok(make_user())
    mw.user_service.refresh_token.return_value = ok(True)
    session = AsyncMock()
    mw.session_factory.return_value.__aenter__.return_value = session

    await mw.is_logged_in(make_request(), "tok")

    mw.user_service.refresh_token.assert_awaited_once()
    session.commit.assert_awaited_once()  # persisted even if the request rolls back
    mw.logger.log.assert_awaited()  # logs the successful extension


@pytest.mark.parametrize("failure", ["refused", "crash"])
async def test_failed_extension_does_not_block_the_request(mw, ctxvars, failure):
    ctxvars()
    mw.token_repository.find_one.return_value = ok(token_record(days=2))
    mw.user_service.find_one.return_value = ok(make_user())
    session = AsyncMock()
    mw.session_factory.return_value.__aenter__.return_value = session
    mw.session_factory.return_value.__aexit__.return_value = False
    if failure == "crash":
        mw.user_service.refresh_token.side_effect = RuntimeError
    else:
        mw.user_service.refresh_token.return_value = fail(500, "x")
    req = make_request()

    await mw.is_logged_in(req, "tok")

    assert req.state.user is not None
    session.commit.assert_not_awaited()


async def test_logged_in_user_without_role_has_no_permissions(mw, ctxvars):
    ctxvars()
    mw.token_repository.find_one.return_value = ok(token_record())
    mw.user_service.find_one.return_value = ok(make_user(role=None))
    req = make_request()
    await mw.is_logged_in(req, "tok")
    assert req.state.user_permissions == set()


async def test_logged_in_unexpected_error_becomes_500(mw):
    mw.token_repository.find_one.side_effect = RuntimeError("boom")
    assert await status_of(mw.is_logged_in(make_request(), "tok")) == 500


# ---------- is_logged_out ----------
async def test_logged_out_without_token_passes(mw):
    assert await mw.is_logged_out(make_request(), None) is None


async def test_logged_out_with_valid_token_is_400(mw):
    mw.token_repository.find_one.return_value = ok(token_record())
    assert await status_of(mw.is_logged_out(make_request(), "tok")) == 400


async def test_logged_out_with_stale_token_passes(mw):
    mw.token_repository.find_one.return_value = ok(None)
    assert await mw.is_logged_out(make_request(), "tok") is None


async def test_logged_out_repo_failure_uses_its_code(mw):
    mw.token_repository.find_one.return_value = fail(502, "x")
    assert await status_of(mw.is_logged_out(make_request(), "tok")) == 502


async def test_logged_out_unexpected_error_becomes_500(mw):
    mw.token_repository.find_one.side_effect = RuntimeError
    assert await status_of(mw.is_logged_out(make_request(), "tok")) == 500


# ---------- is_authorized ----------
async def test_authorized_when_user_has_all_permissions(mw, ctxvars):
    ctxvars(perms={"Add Years", "Edit Years"})
    assert await mw.is_authorized(make_request(), "Add Years", "Edit Years") is None


async def test_authorized_with_no_required_permissions_passes(mw, ctxvars):
    ctxvars(perms=set())
    assert await mw.is_authorized(make_request()) is None


async def test_forbidden_when_any_permission_missing(mw, ctxvars):
    ctxvars(perms={"Add Years"})
    assert await status_of(mw.is_authorized(make_request(), "Add Years", "Edit Years")) == 403


async def test_authorized_unexpected_error_becomes_500(mw, ctxvars):
    ctxvars(perms=None)
    permissions_context.set(None)  # makes issubset() blow up
    assert await status_of(mw.is_authorized(make_request(), "Add Years")) == 500


# ---------- is_ready ----------
async def test_ready_without_user_is_401(mw, ctxvars):
    ctxvars(user=None)
    assert await status_of(mw.is_ready(make_request())) == 401


@pytest.mark.parametrize(
    "missing",
    [
        {"faculty_id": None},
        {"department_id": None},
        {"year_id": None},
        {"study_type": None},
        {"study_type": "   "},
    ],
)
async def test_ready_incomplete_profile_is_403(mw, ctxvars, missing):
    ctxvars(user=make_user(**missing))
    assert await status_of(mw.is_ready(make_request())) == 403


async def test_ready_unverified_user_is_403(mw, ctxvars):
    ctxvars(user=make_user(status=False))
    assert await status_of(mw.is_ready(make_request())) == 403


async def test_ready_complete_active_user_passes(mw, ctxvars):
    ctxvars(user=make_user())
    assert await mw.is_ready(make_request()) is None


# ---------- has_registered_subjects ----------
async def test_registered_subjects_without_user_is_401(mw, ctxvars):
    ctxvars(user=None)
    assert await status_of(mw.has_registered_subjects(make_request())) == 401


async def test_registered_subjects_uses_request_state_when_present(mw, ctxvars):
    ctxvars(user=make_user())
    req = make_request()
    req.state.registered_subject_ids = {1}
    assert await mw.has_registered_subjects(req) is None
    mw.user_service.find_one.assert_not_called()


async def test_registered_subjects_empty_set_is_403(mw, ctxvars):
    ctxvars(user=make_user())
    req = make_request()
    req.state.registered_subject_ids = set()
    assert await status_of(mw.has_registered_subjects(req)) == 403


async def test_registered_subjects_loaded_from_service_when_missing(mw, ctxvars):
    ctxvars(user=make_user())
    mw.user_service.find_one.return_value = ok(make_user())
    req = make_request()
    assert await mw.has_registered_subjects(req) is None
    assert req.state.registered_subject_ids == {11, 12}


async def test_registered_subjects_service_failure_uses_its_code(mw, ctxvars):
    ctxvars(user=make_user())
    mw.user_service.find_one.return_value = fail(500, "x")
    assert await status_of(mw.has_registered_subjects(make_request())) == 500


async def test_registered_subjects_none_user_record_is_403(mw, ctxvars):
    ctxvars(user=make_user())
    mw.user_service.find_one.return_value = ok(None)
    assert await status_of(mw.has_registered_subjects(make_request())) == 403
