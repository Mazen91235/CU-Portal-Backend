"""Profile (/user/...), admin user management (/admin/users) and device registration."""

import uuid

import pytest


# ---------- authentication ----------
@pytest.mark.parametrize(
    "method,path",
    [
        ("GET", "/user/me"),
        ("GET", "/user/permissions"),
        ("POST", "/user/has-permissions"),
        ("PATCH", "/user/"),
        ("PATCH", "/user/academic-data"),
        ("POST", "/user/devices/register"),
        ("GET", "/admin/users/"),
        ("GET", "/admin/users/statistics"),
        ("PATCH", "/admin/users/1/suspend"),
        ("PATCH", "/admin/users/"),
    ],
)
async def test_anonymous_requests_are_rejected(anon_client, method, path):
    assert (await anon_client.request(method, path, json={})).status_code == 401


# ---------- /user/me & permissions ----------
async def test_me_returns_the_logged_in_user(student_client, seed):
    res = await student_client.get("/user/me")
    assert res.status_code == 200, res.text
    data = res.json()["data"]
    assert data["id"] == seed.users["student"]
    assert data["email"].endswith("@test.example") and data["status"] is True


async def test_admin_and_student_see_different_permissions(admin_client, student_client):
    admin_perms = (await admin_client.get("/user/permissions")).json()["data"]
    student_perms = (await student_client.get("/user/permissions")).json()["data"]
    assert "Add Years" in admin_perms and "Is Admin" in admin_perms
    assert student_perms == [] or "Add Years" not in student_perms


@pytest.mark.parametrize(
    "required,is_and,expected",
    [
        (["Add Years"], True, True),
        (["Add Years", "Not A Permission"], True, False),
        (["Add Years", "Not A Permission"], False, True),
        (["Not A Permission"], False, False),
    ],
)
async def test_has_permissions_and_or_semantics(admin_client, required, is_and, expected):
    res = await admin_client.post(
        "/user/has-permissions", json={"required_permissions": required, "is_and": is_and}
    )
    assert res.status_code == 200, res.text
    assert res.json()["data"] is expected


@pytest.mark.xfail(
    strict=True,
    reason=(
        "KNOWN BUG: UserService.has_permissions treats an EMPTY permission set as 'user not "
        "found' and answers 404 'please log in again' instead of data=false. Any logged-in "
        "user whose role has no permissions (e.g. a plain student) is told they are logged out."
    ),
)
async def test_user_without_permissions_gets_false_not_404(student_client):
    res = await student_client.post(
        "/user/has-permissions", json={"required_permissions": ["Add Years"], "is_and": True}
    )
    assert res.status_code == 200 and res.json()["data"] is False


@pytest.mark.xfail(
    strict=True,
    reason=(
        "KNOWN BUG: the route validates that `is_and` is present although "
        "UserHasPermissionsDto defaults it to True, so omitting it answers 400."
    ),
)
async def test_is_and_is_optional_as_the_dto_declares(admin_client):
    res = await admin_client.post("/user/has-permissions", json={"required_permissions": ["Add Years"]})
    assert res.status_code == 200 and res.json()["data"] is True


# ---------- profile update ----------
async def test_user_updates_own_name(student_client):
    res = await student_client.patch("/user/", json={"name": "Sara Ahmed"})
    assert res.status_code == 200, res.text
    assert (await student_client.get("/user/me")).json()["data"]["name"] == "Sara Ahmed"


async def test_update_name_is_required(student_client):
    assert (await student_client.patch("/user/", json={})).status_code in (400, 422)


async def test_user_changes_academic_data_within_a_valid_year(student_client, seed):
    res = await student_client.patch(
        "/user/academic-data",
        json={
            "faculty_id": seed.faculty_id,
            "department_id": seed.department_id,
            "year_id": seed.year_ids[1],
            "study_type": "Credit",
        },
    )
    assert res.status_code == 200, res.text


async def test_academic_data_with_unknown_faculty_is_rejected(student_client, seed):
    res = await student_client.patch(
        "/user/academic-data",
        json={
            "faculty_id": 9999,
            "department_id": seed.department_id,
            "year_id": seed.year_ids[0],
            "study_type": "Mainstream",
        },
    )
    assert res.status_code in (400, 403, 404)


async def test_academic_data_with_invalid_study_type_is_422(student_client, seed):
    res = await student_client.patch(
        "/user/academic-data",
        json={
            "faculty_id": seed.faculty_id,
            "department_id": seed.department_id,
            "year_id": seed.year_ids[0],
            "study_type": "Night",
        },
    )
    assert res.status_code == 422


# ---------- devices ----------
async def test_device_register_and_unregister(student_client):
    payload = {"device_id": str(uuid.uuid4()), "device_token": "fcm-token-123"}
    reg = await student_client.post("/user/devices/register", json=payload)
    assert reg.status_code in (200, 201), reg.text
    unreg = await student_client.post("/user/devices/unregister", json=payload)
    assert unreg.status_code == 200, unreg.text


async def test_device_id_must_be_a_uuid(student_client):
    res = await student_client.post(
        "/user/devices/register", json={"device_id": "not-a-uuid", "device_token": "t"}
    )
    assert res.status_code == 422


# ---------- admin: read ----------
async def test_admin_lists_users(admin_client, seed):
    res = await admin_client.get("/admin/users/")
    assert res.status_code == 200
    assert {u["id"] for u in res.json()["data"]} >= set(seed.users.values())


async def test_admin_gets_user_and_missing_is_404(admin_client, seed):
    ok = await admin_client.get(f"/admin/users/{seed.users['student']}")
    assert ok.status_code == 200 and ok.json()["data"]["id"] == seed.users["student"]
    assert (await admin_client.get("/admin/users/9999")).status_code == 404


async def test_admin_statistics(admin_client):
    res = await admin_client.get("/admin/users/statistics")
    assert res.status_code == 200, res.text  # exercises the get_user_statistics SQL function


async def test_student_cannot_use_admin_user_endpoints(student_client, seed):
    assert (await student_client.get("/admin/users/")).status_code == 403
    assert (await student_client.get(f"/admin/users/{seed.users['admin']}")).status_code == 403
    assert (await student_client.get("/admin/users/statistics")).status_code == 403


# ---------- admin: suspend / unsuspend / manage ----------
async def test_admin_suspends_and_unsuspends_user(admin_client, student_client, seed):
    uid = seed.users["student"]
    assert (await admin_client.patch(f"/admin/users/{uid}/suspend")).status_code == 200
    suspended = (await admin_client.get(f"/admin/users/{uid}")).json()["data"]
    assert suspended["status"] is False
    # a suspended user is locked out of ready-only endpoints
    assert (await student_client.get("/user/tasks/")).status_code == 403

    assert (await admin_client.patch(f"/admin/users/{uid}/unsuspend")).status_code == 200
    assert (await admin_client.get(f"/admin/users/{uid}")).json()["data"]["status"] is True


async def test_suspend_unknown_user_is_404(admin_client):
    assert (await admin_client.patch("/admin/users/9999/suspend")).status_code == 404


async def test_student_cannot_suspend_users(student_client, seed):
    assert (await student_client.patch(f"/admin/users/{seed.users['admin']}/suspend")).status_code == 403


async def test_approving_an_already_approved_user_is_rejected(admin_client, seed):
    res = await admin_client.patch(
        "/admin/users/",
        json={"data_to_update": [{"id": seed.users["limited"], "approved": True}]},
    )
    assert res.status_code == 400
    assert "already been approved" in res.json()["message"]


async def test_admin_approves_a_pending_user_and_assigns_a_role(admin_client, seed, db):
    from tests.api import factories

    roles = (await admin_client.get("/admin/roles/")).json()["data"]
    student_role = next(r for r in roles if r["name"] == "student")
    pending = await factories.make_pending_user(
        db,
        "pending",
        faculty_id=seed.faculty_id,
        department_id=seed.department_id,
        year_id=seed.year_ids[0],
    )
    res = await admin_client.patch(
        "/admin/users/",
        json={"data_to_update": [{"id": pending.id, "approved": True, "role_id": student_role["id"]}]},
    )
    assert res.status_code == 200, res.text
    after = (await admin_client.get(f"/admin/users/{pending.id}")).json()["data"]
    assert after["status"] is True and after["role"]["id"] == student_role["id"]


async def test_update_many_requires_data(admin_client):
    assert (await admin_client.patch("/admin/users/", json={})).status_code in (400, 422)
