from datetime import datetime, timezone

import pytest
from pydantic import BaseModel

from core.dtos.yearDtos import YearResponseDto, YearSearchDto
from core.entities.user import User
from core.entities.year import Year
from core.models.queryModel import QueryModel
from core.utils.generator import Generator
from core.utils.mapper import Mapper


@pytest.fixture(scope="module", autouse=True)
def resolved_dtos():
    """Response DTOs use forward references that the app resolves at startup."""
    from app import rebuild_response_dtos

    rebuild_response_dtos()


# ---------- Mapper ----------
class Src(BaseModel):
    a: int
    b: str
    extra: str = "ignored"


class Dst(BaseModel):
    a: int | None = None
    b: str | None = None
    missing: str | None = None


def test_map_pydantic_to_pydantic_copies_shared_fields_only():
    out = Mapper.map(Src(a=1, b="x"), Dst)
    assert (out.a, out.b, out.missing) == (1, "x", None)


def test_map_dict_source():
    out = Mapper.map({"a": 2, "b": "y", "zzz": 1}, Dst)
    assert (out.a, out.b) == (2, "y")


def test_map_to_dict_returns_json_safe_data():
    class WithDate(BaseModel):
        when: datetime | None = None

    out = Mapper.map({"when": datetime(2026, 1, 2, tzinfo=timezone.utc)}, WithDate, to_dict=True)
    assert out == {"when": "2026-01-02T00:00:00Z"}


def test_map_list_maps_every_item():
    out = Mapper.map_list([{"a": 1}, {"a": 2}], Dst)
    assert [d.a for d in out] == [1, 2]


def test_map_orm_entity_to_response_dto():
    year = Year(id=3, year=2026, details={"k": "v"})
    out = Mapper.map(year, YearResponseDto)
    assert (out.id, out.year, out.details) == (3, 2026, {"k": "v"})


def test_map_nested_collection_of_entities():
    year = Year(id=1, year=2026)
    user = User(id=9, name="Sara", email="s@x.com", phone="01012345678", gender="female")
    year.users = {user}
    out = Mapper.map(year, YearResponseDto)
    assert [u.id for u in out.users] == [9] and out.users[0].name == "Sara"


def test_map_survives_bidirectional_relationships():
    """year.users[0].year points back to year; mapping must not recurse forever."""
    year = Year(id=1, year=2026)
    user = User(id=9, name="Sara", email="s@x.com", phone="01012345678", gender="female")
    user.year = year  # back-reference (also adds user to year.users)
    out = Mapper.map(year, YearResponseDto)
    assert out.users[0].id == 9
    assert out.users[0].year is None  # the back-reference is dropped, not followed


def test_map_limit_nesting_truncates_collections():
    year = Year(id=1, year=2026)
    year.users = {
        User(id=i, name=f"u{i}", email=f"{i}@x.com", phone="01012345678", gender="male")
        for i in range(1, 6)
    }
    out = Mapper.map(year, YearResponseDto, limit_nesting=2)
    assert len(out.users) == 2


def test_map_reuses_one_dto_for_a_shared_entity():
    year = Year(id=1, year=2026)
    shared = User(id=9, name="S", email="s@x.com", phone="01012345678", gender="male")
    year.users = {shared}
    visited: dict = {}
    first = Mapper.map(year, YearResponseDto, visited=visited)
    assert visited and first.users[0].id == 9


def test_response_dto_resolution_is_cached_and_handles_unknown_entities():
    class Unmapped:
        pass

    assert Mapper._resolve_response_dto(Year) is YearResponseDto
    assert Mapper._resolve_response_dto(Unmapped) is None
    assert Mapper._resolve_response_dto(Unmapped) is None  # cached path


# ---------- Generator ----------
class Inner(BaseModel):
    n: int


class Outer(BaseModel):
    name: str
    required_inner: Inner | None = None
    items: list[Inner] | None = None
    tags: list[str] | None = None


class OuterBare(BaseModel):
    inner: Inner


def test_generate_empty_data_builds_an_empty_model():
    assert Generator.generate(YearSearchDto, {}).model_fields_set == set()


def test_generate_pydantic_tracks_which_fields_were_set():
    out = Generator.generate(YearSearchDto, {"id": 5})
    assert out.id == 5 and out.model_fields_set == {"id"}
    assert not hasattr(out, "created_at_from") or "created_at_from" not in out.model_fields_set


def test_generate_ignores_unknown_keys():
    out = Generator.generate(YearSearchDto, {"id": 1, "nope": 2})
    assert not hasattr(out, "nope")


def test_generate_builds_nested_lists_and_bare_nested_models():
    out = Generator.generate(Outer, {"name": "x", "items": [{"n": 2}, {"n": 3}], "tags": ["a", "b"]})
    assert [i.n for i in out.items] == [2, 3] and out.tags == ["a", "b"]
    assert Generator.generate(OuterBare, {"inner": {"n": 1}}).inner.n == 1


@pytest.mark.xfail(
    strict=True,
    raises=AttributeError,
    reason=(
        "KNOWN BUG (latent): a nested model declared Optional (`Inner | None`) is left as a plain "
        "dict because Generator only builds it when the annotation is a bare class. No current "
        "DTO has such a field, so it is not reachable today."
    ),
)
def test_generate_builds_optional_nested_models():
    out = Generator.generate(Outer, {"name": "x", "required_inner": {"n": 1}})
    assert out.required_inner.n == 1


def test_generate_skips_non_dict_items_in_nested_lists():
    out = Generator.generate(Outer, {"name": "x", "items": [{"n": 1}, "junk", 5]})
    assert [i.n for i in out.items] == [1]


def test_generate_sqlalchemy_entity_with_columns_and_relationships():
    user = Generator.generate(
        User,
        {
            "name": "Sara",
            "email": "s@x.com",
            "phone": "01012345678",
            "gender": "female",
            "year": {"year": 2026},
            "not_a_column": 1,
        },
    )
    assert isinstance(user, User) and user.name == "Sara"
    assert isinstance(user.year, Year) and user.year.year == 2026


@pytest.mark.xfail(
    strict=True,
    raises=TypeError,
    reason=(
        "KNOWN BUG (latent): relationships here use collection_class=set, but Generator passes a "
        "list, so SQLAlchemy raises 'list is not set-like'. Only {'id': ...} payloads are used "
        "today, so it is not reachable yet."
    ),
)
def test_generate_sqlalchemy_collection_relationship():
    year = Generator.generate(
        Year,
        {"year": 2026, "users": [{"name": "A", "email": "a@x.com", "phone": "01012345678", "gender": "male"}]},
    )
    assert len(year.users) == 1 and next(iter(year.users)).name == "A"


def test_generate_plain_class_fallback():
    class Plain:
        def __init__(self, a, b=0):
            self.a, self.b = a, b

    out = Generator.generate(Plain, {"a": 1, "b": 2})
    assert (out.a, out.b) == (1, 2)


def test_generate_from_query_without_data_gives_empty_object():
    assert Generator.generate_from_query(YearSearchDto, QueryModel[YearSearchDto]()).model_fields_set == set()
    assert Generator.generate_from_query(YearSearchDto, None).model_fields_set == set()


def test_generate_from_query_keeps_only_fields_the_client_sent():
    query = QueryModel[YearSearchDto].model_validate({"data": {"id": 4}})
    out = Generator.generate_from_query(YearSearchDto, query)
    assert out.id == 4 and out.model_fields_set == {"id"}


def test_generate_from_query_preserves_explicit_nulls():
    query = QueryModel[YearSearchDto].model_validate({"data": {"id": None}})
    out = Generator.generate_from_query(YearSearchDto, query)
    assert "id" in out.model_fields_set and out.id is None


def test_generate_from_query_with_dict_data():
    query = QueryModel.model_construct(data={"id": 8})
    assert Generator.generate_from_query(YearSearchDto, query).id == 8


def test_unwrap_list_type_helper():
    assert Generator._unwrap_list_type(list[int]) is int
    assert Generator._unwrap_list_type(list[int] | None) is int
    assert Generator._unwrap_list_type(int) is None
    assert Generator._unwrap_list_type(list) is None
