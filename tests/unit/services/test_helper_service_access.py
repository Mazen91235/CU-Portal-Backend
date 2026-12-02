"""The two gates every admin write passes through: who may touch which faculty / department /
year / subject (verify_restricted_access) and whether the ids are consistent
(verify_academic_data). Entities are looked up through mocked repositories."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from business.contextVars.permissionsContext import permissions_context
from business.contextVars.userContext import user_context
from business.services.helperService import HelperService
from tests.unit.helpers import fail, ok

# the logged-in user belongs to faculty 1 / department 10 / year 100
USER = SimpleNamespace(id=5, faculty_id=1, department_id=10, year_id=100)


@pytest.fixture
def repos():
    names = ["notification", "user_notification", "user", "device", "user_completion", "role",
             "faculty", "department", "year", "subject", "attachment", "log"]
    return {n: AsyncMock() for n in names}


@pytest.fixture
def helper(repos):
    h = HelperService(*[repos[n] for n in repos])
    # sensible defaults: everything exists and is consistent with the user's own placement
    repos["faculty"].find_one.return_value = ok(SimpleNamespace(id=1))
    repos["department"].find_one.return_value = ok(SimpleNamespace(id=10, faculty_id=1))
    repos["year"].find_one.return_value = ok(SimpleNamespace(id=100))
    repos["subject"].find_one.return_value = ok(
        SimpleNamespace(id=50, faculty_id=1, department_id=10, year_id=100, users=[USER])
    )
    return h


@pytest.fixture
def as_user():
    def _set(user=USER, permissions=("View Years",)):
        user_context.set(user)
        permissions_context.set(set(permissions))

    yield _set
    user_context.set(None)
    permissions_context.set(set())


async def check(helper, **ids):
    return await helper.verify_restricted_access(**ids)


# ================= verify_restricted_access: who is asking =================
async def test_requires_a_logged_in_user(helper):
    user_context.set(None)
    res = await check(helper, faculty_id=1)
    assert not res.success and res.code == 401


async def test_a_user_without_any_permission_is_refused_everything(helper, as_user):
    as_user(permissions=())
    res = await check(helper, faculty_id=1)
    assert not res.success and res.code == 403 and "no permissions" in res.message


async def test_no_ids_means_nothing_to_check(helper, as_user):
    as_user()
    res = await check(helper)
    assert res.success and res.data is True


# ================= faculty =================
async def test_own_faculty_is_allowed(helper, as_user):
    as_user()
    assert (await check(helper, faculty_id=1)).success


async def test_other_faculty_is_forbidden_without_access_all(helper, as_user, repos):
    as_user()
    res = await check(helper, faculty_id=2)
    assert res.code == 403 and "faculty" in res.message
    repos["faculty"].find_one.assert_not_called()  # refused before touching the database


async def test_access_all_faculties_allows_any_existing_faculty(helper, as_user):
    as_user(permissions=("Access All Faculties",))
    assert (await check(helper, faculty_id=2)).success


async def test_access_all_faculties_still_requires_the_faculty_to_exist(helper, as_user, repos):
    as_user(permissions=("Access All Faculties",))
    repos["faculty"].find_one.return_value = ok(None)
    res = await check(helper, faculty_id=2)
    assert res.code == 404 and "Faculty with ID 2" in res.message


async def test_faculty_lookup_failure_is_forwarded(helper, as_user, repos):
    as_user()
    repos["faculty"].find_one.return_value = fail(503, "db down")
    res = await check(helper, faculty_id=1)
    assert res.code == 503 and res.message == "db down"


# ================= department =================
async def test_own_department_is_allowed(helper, as_user):
    as_user()
    assert (await check(helper, faculty_id=1, department_id=10)).success


async def test_other_department_is_forbidden_without_access_all(helper, as_user):
    as_user()
    res = await check(helper, faculty_id=1, department_id=11)
    assert res.code == 403 and "department" in res.message


async def test_department_requires_its_faculty(helper, as_user):
    as_user(permissions=("Access All Departments",))
    res = await check(helper, department_id=10)
    assert res.code == 400 and "without corresponding Faculty" in res.message


async def test_department_must_exist(helper, as_user, repos):
    as_user(permissions=("Access All Departments",))
    repos["department"].find_one.return_value = ok(None)
    res = await check(helper, faculty_id=1, department_id=10)
    assert res.code == 404


async def test_department_must_belong_to_the_given_faculty(helper, as_user, repos):
    as_user(permissions=("Access All Departments",))
    repos["department"].find_one.return_value = ok(SimpleNamespace(id=10, faculty_id=2))
    res = await check(helper, faculty_id=1, department_id=10)
    assert res.code == 400 and "does not belong" in res.message


async def test_department_of_a_foreign_faculty_needs_access_all_faculties(helper, as_user, repos):
    # the user may see every department, but only inside their own faculty
    as_user(permissions=("Access All Departments", "Access All Faculties"))
    repos["department"].find_one.return_value = ok(SimpleNamespace(id=11, faculty_id=2))
    assert (await check(helper, faculty_id=2, department_id=11)).success

    as_user(permissions=("Access All Departments",))
    res = await check(helper, faculty_id=1, department_id=11)  # faculty arg is own, dept is not
    assert not res.success


async def test_department_lookup_failure_is_forwarded(helper, as_user, repos):
    as_user()
    repos["department"].find_one.return_value = fail(500, "boom")
    assert (await check(helper, faculty_id=1, department_id=10)).code == 500


# ================= year =================
async def test_own_year_is_allowed(helper, as_user):
    as_user()
    assert (await check(helper, year_id=100)).success


async def test_other_year_is_forbidden_without_access_all(helper, as_user, repos):
    as_user()
    res = await check(helper, year_id=101)
    assert res.code == 403 and "year" in res.message
    repos["year"].find_one.assert_not_called()


async def test_access_all_years_requires_the_year_to_exist(helper, as_user, repos):
    as_user(permissions=("Access All Years",))
    assert (await check(helper, year_id=101)).success
    repos["year"].find_one.return_value = ok(None)
    assert (await check(helper, year_id=101)).code == 404


async def test_year_lookup_failure_is_forwarded(helper, as_user, repos):
    as_user()
    repos["year"].find_one.return_value = fail(502, "x")
    assert (await check(helper, year_id=100)).code == 502


# ================= subject =================
async def test_subject_the_user_is_enrolled_in_is_allowed(helper, as_user):
    as_user()
    assert (await check(helper, subject_id=50)).success


async def test_subject_the_user_is_not_enrolled_in_is_forbidden(helper, as_user, repos):
    as_user()
    repos["subject"].find_one.return_value = ok(
        SimpleNamespace(id=50, faculty_id=1, department_id=10, year_id=100, users=[SimpleNamespace(id=99)])
    )
    res = await check(helper, subject_id=50)
    assert res.code == 403 and "subject" in res.message


async def test_subject_with_no_enrolled_users_is_forbidden_without_access_all_courses(helper, as_user, repos):
    as_user()
    repos["subject"].find_one.return_value = ok(
        SimpleNamespace(id=50, faculty_id=1, department_id=10, year_id=100, users=[])
    )
    assert (await check(helper, subject_id=50)).code == 403


async def test_access_all_courses_bypasses_enrolment(helper, as_user, repos):
    as_user(permissions=("Access All Courses",))
    repos["subject"].find_one.return_value = ok(
        SimpleNamespace(id=50, faculty_id=1, department_id=10, year_id=100, users=[])
    )
    assert (await check(helper, subject_id=50)).success


async def test_missing_subject_is_404(helper, as_user, repos):
    as_user()
    repos["subject"].find_one.return_value = ok(None)
    assert (await check(helper, subject_id=50)).code == 404


@pytest.mark.parametrize(
    "ids,field",
    [
        ({"faculty_id": 1}, "faculty_id"),
        ({"faculty_id": 1, "department_id": 10}, "department_id"),
        ({"year_id": 100}, "year_id"),
    ],
)
async def test_subject_must_match_the_other_given_ids(helper, as_user, repos, ids, field):
    as_user(permissions=("Access All Courses",))
    placement = dict(faculty_id=1, department_id=10, year_id=100)
    placement[field] = 999  # the subject lives somewhere else
    repos["subject"].find_one.return_value = ok(SimpleNamespace(id=50, users=[], **placement))
    res = await check(helper, subject_id=50, **ids)
    assert res.code == 400 and "does not belong" in res.message


async def test_subject_lookup_failure_is_forwarded(helper, as_user, repos):
    as_user()
    repos["subject"].find_one.return_value = fail(500, "x")
    assert (await check(helper, subject_id=50)).code == 500


async def test_everything_at_once(helper, as_user):
    as_user()
    res = await check(helper, faculty_id=1, department_id=10, year_id=100, subject_id=50)
    assert res.success and res.message.startswith("User has access")


async def test_unexpected_errors_become_500(helper, as_user, repos):
    as_user()
    repos["faculty"].find_one.side_effect = RuntimeError("boom")
    res = await check(helper, faculty_id=1)
    assert res.code == 500 and not res.success


# ================= verify_academic_data (consistency only, no permissions) =================
async def consistent(helper, **ids):
    return await helper.verify_academic_data(**ids)


async def test_academic_data_with_no_ids_is_valid(helper):
    assert (await consistent(helper)).success


async def test_academic_data_that_exists_and_matches_is_valid(helper):
    res = await consistent(helper, faculty_id=1, department_id=10, year_id=100, subject_id=50)
    assert res.success and "consistent" in res.message


async def test_academic_data_does_not_depend_on_who_is_logged_in(helper):
    user_context.set(None)
    assert (await consistent(helper, faculty_id=2)).code in (200, 404)  # no 401: it never asks who you are


@pytest.mark.parametrize(
    "repo,ids,message",
    [
        ("faculty", {"faculty_id": 1}, "Faculty with ID 1"),
        ("department", {"faculty_id": 1, "department_id": 10}, "Department with ID 10"),
        ("year", {"year_id": 100}, "Year with ID 100"),
        ("subject", {"subject_id": 50}, "Subject with ID 50"),
    ],
)
async def test_academic_data_reports_which_entity_is_missing(helper, repos, repo, ids, message):
    repos[repo].find_one.return_value = ok(None)
    res = await consistent(helper, **ids)
    assert res.code == 404 and message in res.message


@pytest.mark.parametrize(
    "repo,ids",
    [
        ("faculty", {"faculty_id": 1}),
        ("department", {"faculty_id": 1, "department_id": 10}),
        ("year", {"year_id": 100}),
        ("subject", {"subject_id": 50}),
    ],
)
async def test_academic_data_forwards_lookup_failures(helper, repos, repo, ids):
    repos[repo].find_one.return_value = fail(503, "db")
    res = await consistent(helper, **ids)
    assert res.code == 503 and res.message == "db"


async def test_academic_data_department_needs_a_faculty(helper):
    assert (await consistent(helper, department_id=10)).code == 400


async def test_academic_data_department_must_belong_to_faculty(helper, repos):
    repos["department"].find_one.return_value = ok(SimpleNamespace(id=10, faculty_id=2))
    assert (await consistent(helper, faculty_id=1, department_id=10)).code == 400


@pytest.mark.parametrize("field", ["faculty_id", "department_id", "year_id"])
async def test_academic_data_subject_must_match(helper, repos, field):
    placement = dict(faculty_id=1, department_id=10, year_id=100)
    placement[field] = 999
    repos["subject"].find_one.return_value = ok(SimpleNamespace(id=50, **placement))
    res = await consistent(helper, faculty_id=1, department_id=10, year_id=100, subject_id=50)
    assert res.code == 400 and "does not belong" in res.message


async def test_academic_data_unexpected_error_is_500(helper, repos):
    repos["faculty"].find_one.side_effect = RuntimeError
    assert (await consistent(helper, faculty_id=1)).code == 500
