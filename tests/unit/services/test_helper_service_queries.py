"""HelperService query builders: includes / selects / order_by / predicate.

The predicate also enforces per-user data restrictions, so it is tested by
compiling the SQLAlchemy expression to SQL text and asserting on it.
"""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.dialects import postgresql

from business.contextVars.requestContext import request_context
from business.contextVars.userContext import user_context
from business.services.helperService import HelperService
from core.dtos.yearDtos import YearSearchDto
from core.entities.announcement import Announcement
from core.entities.faculty import Faculty
from core.entities.note import Note
from core.entities.task import Task
from core.entities.user import User
from core.entities.year import Year


def sql(expr) -> str:
    return str(
        expr.compile(
            dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
        )
    )


@pytest.fixture
def helper():
    return HelperService(*[MagicMock() for _ in range(12)])


@pytest.fixture
def ctx():
    """Set request/user context vars for restriction tests, then reset them."""

    def _set(path="/user/x", restrict=None, user=None):
        restrict = restrict or {}
        request = SimpleNamespace(
            url=SimpleNamespace(path=path),
            state=SimpleNamespace(
                restrict_courses=restrict.get("courses", False),
                restrict_faculties=restrict.get("faculties", False),
                restrict_departments=restrict.get("departments", False),
                restrict_years=restrict.get("years", False),
            ),
        )
        user = user or SimpleNamespace(id=7, faculty_id=1, department_id=2, year_id=3)
        request_context.set(request)
        user_context.set(user)
        return request

    yield _set
    # Async tests run in a different Context, so tokens can't be reset; clear instead.
    request_context.set(None)
    user_context.set(None)


# ---------- includes ----------
def test_includes_empty_returns_empty_list(helper):
    assert helper.generate_dynamic_includes(Year, None) == []
    assert helper.generate_dynamic_includes(Year, []) == []


def test_includes_valid_relationship(helper):
    assert len(helper.generate_dynamic_includes(Year, ["users"])) == 1


def test_includes_accepts_class_prefixed_path(helper):
    assert len(helper.generate_dynamic_includes(Year, ["Year.users"])) == 1


def test_includes_nested_path(helper):
    assert len(helper.generate_dynamic_includes(User, ["role.role_links"])) == 1


def test_includes_ignores_unknown_blank_and_non_strings(helper):
    result = helper.generate_dynamic_includes(
        Year, ["nope", "", "   ", None, 5, "id"]  # 'id' is a column, not a relation
    )
    assert result == []


def test_includes_stops_at_unknown_nested_attribute(helper):
    # first hop valid, second invalid -> keeps the valid prefix only
    assert len(helper.generate_dynamic_includes(User, ["role.bogus"])) == 1


# ---------- selects ----------
def test_selects_empty(helper):
    assert helper.generate_dynamic_selects("Year", None) == []


def test_selects_known_and_unknown_columns(helper):
    result = helper.generate_dynamic_selects("Year", ["id", "year", "bogus", "", None])
    assert [c.key for c in result] == ["id", "year"]


def test_selects_with_entity_prefix(helper):
    result = helper.generate_dynamic_selects("Year", ["Faculty.name"])
    assert [c.key for c in result] == ["name"]


# ---------- order_by ----------
def test_order_by_empty(helper):
    assert helper.generate_dynamic_order_by("Year", None) == []


def test_order_by_ascending_and_descending(helper):
    asc_sql = sql(helper.generate_dynamic_order_by("Year", ["year"])[0])
    desc_sql = sql(helper.generate_dynamic_order_by("Year", ["year"], True)[0])
    assert "ASC" in asc_sql and "DESC" in desc_sql


def test_order_by_skips_invalid_entries(helper):
    assert helper.generate_dynamic_order_by("Year", ["bogus", "", None]) == []


def test_order_by_nearest_expands_to_two_clauses(helper):
    result = helper.generate_dynamic_order_by("Year", ["created_at_nearest"])
    assert len(result) == 2


def test_order_by_nearest_unknown_column_is_skipped(helper):
    assert helper.generate_dynamic_order_by("Year", ["bogus_nearest"]) == []


# ---------- predicate: filters ----------
def test_predicate_without_class_or_data_returns_none(helper):
    assert helper.generate_dynamic_predicate(None, {}, [], True, True, True) is None
    assert helper.generate_dynamic_predicate(Year, None, [], True, True, True) is None


def test_predicate_rejects_unsupported_data_type(helper):
    assert helper.generate_dynamic_predicate(Year, 5, [], True, True, True) is None


def test_predicate_equality_on_int_column(helper):
    expr = helper.generate_dynamic_predicate(Year, {"year": 2025}, [], True, True, True)
    text = sql(expr)
    assert "years.year = 2025" in text and "IS NOT NULL" in text


def test_predicate_accepts_pydantic_dto_and_ignores_unset_fields(helper):
    expr = helper.generate_dynamic_predicate(
        Year, YearSearchDto(id=3), ["year"], True, True, True
    )
    assert "years.id = 3" in sql(expr)


def test_predicate_none_value_matches_is_null(helper):
    expr = helper.generate_dynamic_predicate(
        Faculty, {"name": None}, [], True, True, True
    )
    assert "faculties.name IS NULL" in sql(expr)


def test_predicate_blank_string_is_ignored(helper):
    assert (
        helper.generate_dynamic_predicate(
            Faculty, {"name": "   "}, [], True, True, True
        )
        is None
    )


def test_predicate_unknown_field_is_ignored(helper):
    assert (
        helper.generate_dynamic_predicate(Year, {"bogus": 1}, [], True, True, True)
        is None
    )


@pytest.mark.parametrize(
    "starts_with,is_exact,fragment",
    [
        (True, False, "lower('sci%%')"),
        (False, True, "faculties.name = 'sci'"),
        (False, False, "lower('%%sci%%')"),
    ],
)
def test_predicate_string_match_modes(helper, starts_with, is_exact, fragment):
    expr = helper.generate_dynamic_predicate(
        Faculty, {"name": "sci"}, [], True, starts_with, is_exact
    )
    assert fragment in sql(expr)


def test_predicate_allow_nulls_switches_to_is_null_or(helper):
    expr = helper.generate_dynamic_predicate(
        Year, {"year": 2025}, [], True, True, True, allow_nulls=True
    )
    text = sql(expr)
    assert "years.year IS NULL OR years.year = 2025" in text


def test_predicate_free_text_query_searches_each_field(helper):
    expr = helper.generate_dynamic_predicate(
        Faculty, {"query": "sci"}, ["name"], True, True, True
    )
    assert "ilike" in sql(expr).lower()


def test_predicate_free_text_query_without_fields_is_ignored(helper):
    # 'query' is not a column and no query_fields were provided
    assert (
        helper.generate_dynamic_predicate(Faculty, {"query": "x"}, [], True, True, True)
        is None
    )


def test_predicate_date_range_bounds(helper):
    expr = helper.generate_dynamic_predicate(
        Year,
        {
            "created_at_from": "2025-01-01T00:00:00+00:00",
            "created_at_to": "2025-12-31T00:00:00+00:00",
        },
        [],
        True,
        True,
        True,
    )
    text = sql(expr)
    assert "years.created_at >=" in text and "years.created_at <=" in text


def test_predicate_and_vs_or_combination(helper):
    data = {"id": 1, "year": 2025}
    and_sql = sql(helper.generate_dynamic_predicate(Year, data, [], True, True, True))
    or_sql = sql(helper.generate_dynamic_predicate(Year, data, [], False, True, True))
    assert " AND " in and_sql and " OR " in or_sql


def test_predicate_faculty_filter_on_subject_scoped_entity_uses_subquery(helper):
    expr = helper.generate_dynamic_predicate(
        Task, {"faculty_id": 4}, [], True, True, True
    )
    text = sql(expr)
    assert "subject_id IN (SELECT subjects.id" in text
    assert "subjects.faculty_id = 4" in text


# ---------- predicate: access restrictions ----------
def test_no_restrictions_without_request_or_user(helper):
    assert helper.generate_dynamic_predicate(Year, {}, [], True, True, True) is None


def test_course_restriction_limits_to_registered_subjects(helper, ctx):
    ctx(restrict={"courses": True})
    text = sql(helper.generate_dynamic_predicate(Announcement, {}, [], True, True, True))
    assert "announcements.subject_id IS NULL" in text
    assert "user_subject_links.user_id = 7" in text


def test_course_restriction_off_leaves_entity_unfiltered(helper, ctx):
    ctx(restrict={"courses": False})
    assert (
        helper.generate_dynamic_predicate(Announcement, {}, [], True, True, True)
        is None
    )


def test_faculty_department_year_restrictions_scope_to_user(helper, ctx):
    ctx(restrict={"faculties": True, "departments": True, "years": True})
    text = sql(helper.generate_dynamic_predicate(User, {}, [], True, True, True))
    assert "users.faculty_id = 1" in text
    assert "users.department_id = 2" in text
    assert "users.year_id = 3" in text


def test_restriction_is_combined_with_user_filters(helper, ctx):
    ctx(restrict={"years": True})
    text = sql(
        helper.generate_dynamic_predicate(User, {"name": "ali"}, [], True, True, True)
    )
    assert "users.name" in text and "users.year_id = 3" in text and " AND " in text


def test_user_notes_are_limited_to_their_author_on_user_routes(helper, ctx):
    ctx(path="/user/notes")
    text = sql(helper.generate_dynamic_predicate(Note, {}, [], True, True, True))
    assert "notes.author_id = 7" in text


def test_notes_are_not_author_limited_on_admin_routes(helper, ctx):
    ctx(path="/admin/notes")
    assert helper.generate_dynamic_predicate(Note, {}, [], True, True, True) is None


async def test_missing_request_state_attributes_skip_restrictions(helper, ctx):
    request = ctx()
    del request.state.restrict_courses  # simulate an incomplete request state
    helper._log = AsyncMock()  # scheduled as a background task; keep it off the DB

    result = helper.generate_dynamic_predicate(User, {}, [], True, True, True)

    assert result is None  # restrictions skipped rather than crashing
    await asyncio.sleep(0)  # let the scheduled _log task run
    helper._log.assert_awaited_once()
