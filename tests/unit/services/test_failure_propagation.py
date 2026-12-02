"""Every service method must survive a failing repository.

For each service method (discovered automatically) and several lookup shapes, the k-th
repository call is made to (a) return an error response and (b) raise. The method must
then report failure and never let an exception escape; a raised error must surface as 500.
See fault_injection.py for the harness.
"""

import pytest

from tests.unit.services.fault_injection import discover, violations

CASES = discover()


def test_discovery_covers_the_crud_services():
    names = {cls.__name__ for cls, _ in CASES}
    assert {
        "YearService",
        "FacultyService",
        "DepartmentService",
        "TaskService",
        "ExamService",
        "AnnouncementService",
        "EventService",
        "MaterialService",
        "NoteService",
        "RoleService",
        "SubjectService",
        "UserService",
        "WeekService",
    } <= names
    assert len(CASES) >= 80


@pytest.mark.parametrize(
    "cls,method", CASES, ids=[f"{cls.__name__}.{name}" for cls, name in CASES]
)
async def test_repository_failures_are_reported_not_swallowed_or_leaked(cls, method):
    problems, _ = await violations(cls, method)
    assert not problems, f"{cls.__name__}.{method}:\n  " + "\n  ".join(problems)
