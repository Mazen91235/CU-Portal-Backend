from types import SimpleNamespace

from core.entities.user import User
from core.utils.authCacheHandler import (
    build_auth_cache,
    deserialize_user_from_cache,
    serialize_user_for_cache,
)


def fake_user(role=True, avatar=True):
    return SimpleNamespace(
        id=5,
        name="Sara",
        email="s@x.com",
        phone="01012345678",
        gender="female",
        study_type="Credit",
        section=2,
        status=True,
        is_early_access=False,
        manages={},
        details={},
        google_id=None,
        google_name=None,
        google_email=None,
        google_avatar=None,
        google_refresh_token=None,
        ips=["1.1.1.1"],
        avatar_id=9 if avatar else None,
        year_id=3,
        department_id=2,
        faculty_id=1,
        role_id=4 if role else None,
        version=1,
        subjects=[SimpleNamespace(id=12), SimpleNamespace(id=11), SimpleNamespace(id=None)],
        avatar=(
            SimpleNamespace(
                id=9,
                is_file=True,
                url="u",
                details={},
                author_google_refresh_token=None,
                author_id=5,
                version=1,
            )
            if avatar
            else None
        ),
        role=(
            SimpleNamespace(
                id=4,
                name="student",
                level=4,
                version=1,
                exact_roles=[SimpleNamespace(id=1, name="View Years", version=1)],
            )
            if role
            else None
        ),
    )


def test_serialize_includes_sorted_subject_ids_and_skips_missing_ids():
    assert serialize_user_for_cache(fake_user())["registered_subjects"] == ["11", "12"]


def test_serialize_includes_role_permissions_and_avatar():
    data = serialize_user_for_cache(fake_user())
    assert data["role"]["role_links"][0]["exact_role"]["name"] == "View Years"
    assert data["avatar"]["id"] == 9


def test_serialize_omits_role_and_avatar_when_absent():
    data = serialize_user_for_cache(fake_user(role=False, avatar=False))
    assert "role" not in data and "avatar" not in data


def test_build_auth_cache_sorts_permissions():
    cached = build_auth_cache(fake_user(), {"b", "a"})
    assert cached["permissions"] == ["a", "b"] and cached["user"]["id"] == 5


def test_round_trip_restores_user_role_and_permissions():
    cached = build_auth_cache(fake_user(), {"View Years"})
    user = deserialize_user_from_cache(cached, "refresh-1")
    assert isinstance(user, User)
    assert user.id == 5 and user.refresh_token == "refresh-1"
    assert user.avatar.id == 9
    assert {link.exact_role.name for link in user.role.role_links} == {"View Years"}


def test_deserialize_rebuilds_links_from_permissions_when_links_missing():
    cached = build_auth_cache(fake_user(), {"A", "B"})
    cached["user"]["role"]["role_links"] = []
    user = deserialize_user_from_cache(cached, "t")
    assert {link.exact_role.name for link in user.role.role_links} == {"A", "B"}


def test_deserialize_skips_malformed_links():
    cached = build_auth_cache(fake_user(), set())
    cached["user"]["role"]["role_links"] = ["junk", {"exact_role": "junk"}, {}]
    user = deserialize_user_from_cache(cached, "t")
    assert user.role.role_links == set()


def test_deserialize_rejects_bad_payloads():
    assert deserialize_user_from_cache(None, "t") is None
    assert deserialize_user_from_cache({}, "t") is None
    assert deserialize_user_from_cache({"user": {"name": "no id"}}, "t") is None
    assert deserialize_user_from_cache({"user": "str"}, "t") is None
