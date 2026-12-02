"""The access check must not hide "not found" behind a 403.

HelperService.verify_restricted_access answers 404 when the referenced faculty /
department / year / subject does not exist, and 403 when it exists but the user may
not touch it. Services must forward that code. Several hard-code 403 instead, so a
request that references a non-existent id is reported as "forbidden": misleading to
clients and impossible to tell apart from a real permission problem.

Cases marked KNOWN_BUG are xfail(strict=True): they document the wrong behaviour and
turn the build red (XPASS) the moment someone fixes it, prompting removal of the marker.

Each case arranges the mocked repositories so execution really reaches the access
check; if it does not, the test FAILS (it is not swallowed by the xfail marker).
"""

from unittest.mock import AsyncMock, MagicMock

import pytest

from business.services.announcementService import AnnouncementService
from business.services.departmentService import DepartmentService
from business.services.eventService import EventService
from business.services.examService import ExamService
from business.services.materialService import MaterialService
from business.services.subjectService import SubjectService
from business.services.taskService import TaskService
from tests.unit.helpers import fail, ok

KNOWN_BUG = pytest.mark.xfail(
    strict=True,
    reason="KNOWN BUG: access-check 404 (resource not found) is reported as 403",
    raises=AssertionError,
)


def stub():
    return ok(MagicMock())


def nothing():
    return ok(None)


# ---- arrangements: repos[i].find_one results, in call order ----
def default(repos):
    pass


def create_flow(existing_repo=0):
    """create(): the 'already exists?' lookup must come back empty."""

    def arrange(repos):
        repos[existing_repo].find_one.side_effect = [nothing()] + [stub()] * 10

    return arrange


def update_flow(repo=0):
    """update(): target found, then the 'duplicate?' lookup comes back empty."""

    def arrange(repos):
        repos[repo].find_one.side_effect = [stub(), nothing()] + [stub()] * 10

    return arrange


# (service class, number of repositories, method, arrangement)
FORWARDS_CORRECTLY = [
    pytest.param(SubjectService, 3, "create", create_flow(), id="subject-create"),
    pytest.param(SubjectService, 3, "update", update_flow(), id="subject-update"),
]
HARD_CODES_403 = [
    pytest.param(DepartmentService, 2, "create", default, id="department-create"),
    pytest.param(DepartmentService, 2, "update", default, id="department-update"),
    pytest.param(AnnouncementService, 2, "create", create_flow(), id="announcement-create"),
    pytest.param(AnnouncementService, 2, "update", update_flow(), id="announcement-update"),
    pytest.param(AnnouncementService, 2, "delete", default, id="announcement-delete"),
    pytest.param(EventService, 3, "create", default, id="event-create"),
    pytest.param(EventService, 3, "update", default, id="event-update"),
    pytest.param(EventService, 3, "delete", default, id="event-delete"),
    pytest.param(ExamService, 2, "create", create_flow(), id="exam-create"),
    pytest.param(ExamService, 2, "update", update_flow(), id="exam-update"),
    pytest.param(ExamService, 2, "delete", default, id="exam-delete"),
    pytest.param(TaskService, 2, "create", create_flow(), id="task-create"),
    pytest.param(TaskService, 2, "update", update_flow(), id="task-update"),
    pytest.param(TaskService, 2, "delete", default, id="task-delete"),
]


def build(service_cls, repo_count, arrange):
    repos = []
    for _ in range(repo_count):
        repo = AsyncMock()
        repo.find_one.return_value = stub()  # permissive stand-in entity
        repo.find.return_value = ok([MagicMock()])
        repos.append(repo)
    arrange(repos)
    helper = AsyncMock()
    for sync_method in (
        "generate_dynamic_predicate",
        "generate_dynamic_includes",
        "generate_dynamic_selects",
        "generate_dynamic_order_by",
    ):
        setattr(helper, sync_method, MagicMock(return_value=None))
    return service_cls(*repos, AsyncMock(), helper), helper


def make_data():
    data = MagicMock()
    data.url = None  # tasks validate the URL before the access check
    return data


async def call_with_access_result(service_cls, repo_count, method, arrange, result):
    service, helper = build(service_cls, repo_count, arrange)
    helper.verify_restricted_access.return_value = result
    response = await getattr(service, method)(make_data())
    if helper.verify_restricted_access.await_count < 1:
        # pytest.fail is not an AssertionError, so xfail(raises=AssertionError)
        # cannot mask a harness problem.
        pytest.fail(
            f"{service_cls.__name__}.{method} never reached the access check "
            f"(returned {response.code}: {response.message}); fix the arrangement"
        )
    return response


# ---------- not found must surface as 404 ----------
@pytest.mark.parametrize("service_cls,repo_count,method,arrange", FORWARDS_CORRECTLY)
async def test_missing_reference_is_404_when_service_forwards_the_code(
    service_cls, repo_count, method, arrange
):
    response = await call_with_access_result(
        service_cls, repo_count, method, arrange, fail(404, "Faculty with ID 9 not found")
    )
    assert response.success is False and response.code == 404


@KNOWN_BUG
@pytest.mark.parametrize("service_cls,repo_count,method,arrange", HARD_CODES_403)
async def test_missing_reference_is_reported_as_404_not_403(
    service_cls, repo_count, method, arrange
):
    response = await call_with_access_result(
        service_cls, repo_count, method, arrange, fail(404, "Faculty with ID 9 not found")
    )
    assert response.success is False
    assert response.code == 404, (
        f"{service_cls.__name__}.{method} returned {response.code} "
        "for a referenced resource that does not exist"
    )


# ---------- a real denial must stay 403 ----------
@pytest.mark.parametrize(
    "service_cls,repo_count,method,arrange", FORWARDS_CORRECTLY + HARD_CODES_403
)
async def test_genuine_access_denial_is_403(service_cls, repo_count, method, arrange):
    response = await call_with_access_result(
        service_cls,
        repo_count,
        method,
        arrange,
        fail(403, "User does not have access to the specified faculty"),
    )
    assert response.success is False and response.code == 403
