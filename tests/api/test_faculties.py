"""Faculty endpoints: /user/faculties (read) and /admin/faculties (CRUD, permission-gated)."""

import pytest


@pytest.mark.parametrize(
    "method,path",
    [
        ("GET", "/user/faculties/"),
        ("GET", "/user/faculties/1"),
        ("GET", "/admin/faculties/"),
        ("POST", "/admin/faculties/"),
        ("PATCH", "/admin/faculties/1"),
        ("DELETE", "/admin/faculties/1"),
    ],
)
async def test_anonymous_requests_are_rejected(anon_client, method, path):
    res = await anon_client.request(method, path, json={"name": "X"})
    assert res.status_code == 401


# ---------- read ----------
async def test_student_lists_seeded_faculty(student_client):
    res = await student_client.get("/user/faculties/")
    assert res.status_code == 200
    assert [f["name"] for f in res.json()["data"]] == ["Faculty of Science"]


async def test_student_gets_faculty_by_id(student_client, seed):
    res = await student_client.get(f"/user/faculties/{seed.faculty_id}")
    assert res.status_code == 200
    assert res.json()["data"]["name"] == "Faculty of Science"


async def test_get_missing_faculty_is_404(student_client):
    assert (await student_client.get("/user/faculties/9999")).status_code == 404


# ---------- create ----------
async def test_admin_creates_faculty_and_reads_it_back(admin_client):
    res = await admin_client.post("/admin/faculties/", json={"name": "Engineering"})
    assert res.status_code == 201
    new_id = res.json()["data"]["id"]
    fetched = await admin_client.get(f"/admin/faculties/{new_id}")
    assert fetched.json()["data"]["name"] == "Engineering"


async def test_create_trims_the_name(admin_client):
    res = await admin_client.post("/admin/faculties/", json={"name": "  Law  "})
    assert res.status_code == 201 and res.json()["data"]["name"] == "Law"


async def test_create_duplicate_name_is_400_case_insensitive(admin_client):
    res = await admin_client.post("/admin/faculties/", json={"name": "FACULTY OF SCIENCE"})
    assert res.status_code == 400


async def test_student_cannot_create_faculty(student_client):
    res = await student_client.post("/admin/faculties/", json={"name": "Arts"})
    assert res.status_code == 403


async def test_limited_role_without_add_faculties_cannot_create(limited_client):
    res = await limited_client.post("/admin/faculties/", json={"name": "Arts"})
    assert res.status_code == 403


@pytest.mark.parametrize("payload", [{}, {"name": ""}, {"name": "   "}])
async def test_create_requires_a_name(admin_client, payload):
    res = await admin_client.post("/admin/faculties/", json=payload)
    assert res.status_code in (400, 422)


async def test_create_name_longer_than_40_chars_is_422(admin_client):
    res = await admin_client.post("/admin/faculties/", json={"name": "x" * 41})
    assert res.status_code == 422


# ---------- update ----------
async def test_admin_renames_faculty(admin_client, seed):
    res = await admin_client.patch(
        f"/admin/faculties/{seed.faculty_id}", json={"name": "Faculty of Sciences"}
    )
    assert res.status_code == 200
    assert res.json()["data"]["name"] == "Faculty of Sciences"


async def test_rename_to_name_of_another_faculty_is_400(admin_client):
    other = await admin_client.post("/admin/faculties/", json={"name": "Medicine"})
    res = await admin_client.patch(
        f"/admin/faculties/{other.json()['data']['id']}",
        json={"name": "Faculty of Science"},
    )
    assert res.status_code == 400


async def test_update_missing_faculty_is_404(admin_client):
    res = await admin_client.patch("/admin/faculties/9999", json={"name": "Nope"})
    assert res.status_code == 404


async def test_student_cannot_update_faculty(student_client, seed):
    res = await student_client.patch(
        f"/admin/faculties/{seed.faculty_id}", json={"name": "Hacked"}
    )
    assert res.status_code == 403


# ---------- delete ----------
async def test_delete_faculty_with_users_is_400(admin_client, seed):
    res = await admin_client.delete(f"/admin/faculties/{seed.faculty_id}")
    assert res.status_code == 400


async def test_admin_deletes_unused_faculty(admin_client):
    created = await admin_client.post("/admin/faculties/", json={"name": "Temp"})
    faculty_id = created.json()["data"]["id"]
    assert (await admin_client.delete(f"/admin/faculties/{faculty_id}")).status_code == 200
    assert (await admin_client.get(f"/admin/faculties/{faculty_id}")).status_code == 404


async def test_delete_missing_faculty_is_404(admin_client):
    assert (await admin_client.delete("/admin/faculties/9999")).status_code == 404


async def test_student_cannot_delete_faculty(student_client, seed):
    res = await student_client.delete(f"/admin/faculties/{seed.faculty_id}")
    assert res.status_code == 403
