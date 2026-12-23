"""Year endpoints: /user/years (read) and /admin/years (CRUD, permission-gated)."""

import pytest


# ---------- authentication ----------
@pytest.mark.parametrize(
    "method,path",
    [
        ("GET", "/user/years/"),
        ("GET", "/user/years/1"),
        ("GET", "/admin/years/"),
        ("POST", "/admin/years/"),
        ("PATCH", "/admin/years/1"),
        ("DELETE", "/admin/years/1"),
    ],
)
async def test_anonymous_requests_are_rejected(anon_client, method, path):
    res = await anon_client.request(method, path, json={"year": 2030})
    assert res.status_code == 401


# ---------- read ----------
async def test_student_lists_seeded_years(student_client):
    res = await student_client.get("/user/years/")
    assert res.status_code == 200
    assert sorted(y["year"] for y in res.json()["data"]) == [2024, 2025]


async def test_student_gets_year_by_id(student_client, seed):
    res = await student_client.get(f"/user/years/{seed.year_ids[0]}")
    assert res.status_code == 200
    assert res.json()["data"]["year"] == 2024


async def test_get_missing_year_is_404(student_client):
    res = await student_client.get("/user/years/9999")
    assert res.status_code == 404


# ---------- create ----------
async def test_admin_creates_year_and_it_is_readable(admin_client):
    res = await admin_client.post("/admin/years/", json={"year": 2030})
    assert res.status_code == 201
    new_id = res.json()["data"]["id"]

    fetched = await admin_client.get(f"/admin/years/{new_id}")
    assert fetched.status_code == 200
    assert fetched.json()["data"]["year"] == 2030


async def test_create_duplicate_year_is_400(admin_client):
    first = await admin_client.post("/admin/years/", json={"year": 2031})
    assert first.status_code == 201
    dup = await admin_client.post("/admin/years/", json={"year": 2031})
    assert dup.status_code == 400


async def test_create_with_limited_role_that_has_permission(limited_client):
    res = await limited_client.post("/admin/years/", json={"year": 2032})
    assert res.status_code == 201


async def test_student_cannot_create_year(student_client):
    res = await student_client.post("/admin/years/", json={"year": 2033})
    assert res.status_code == 403


async def test_create_missing_field_is_rejected(admin_client):
    res = await admin_client.post("/admin/years/", json={})
    assert res.status_code in (400, 422)


async def test_create_out_of_range_year_is_422(admin_client):
    res = await admin_client.post("/admin/years/", json={"year": 5})
    assert res.status_code == 422


# ---------- update ----------
async def test_admin_updates_year(admin_client, seed):
    year_id = seed.year_ids[1]
    res = await admin_client.patch(f"/admin/years/{year_id}", json={"year": 2040})
    assert res.status_code == 200
    assert res.json()["data"]["year"] == 2040


async def test_update_to_existing_value_is_400(admin_client, seed):
    res = await admin_client.patch(
        f"/admin/years/{seed.year_ids[1]}", json={"year": 2024}
    )
    assert res.status_code == 400


async def test_update_missing_year_is_404(admin_client):
    res = await admin_client.patch("/admin/years/9999", json={"year": 2041})
    assert res.status_code == 404


async def test_limited_role_without_edit_permission_gets_403(limited_client, seed):
    res = await limited_client.patch(
        f"/admin/years/{seed.year_ids[1]}", json={"year": 2042}
    )
    assert res.status_code == 403


# ---------- delete ----------
async def test_delete_year_with_users_is_400(admin_client, seed):
    # year_ids[0] holds the seeded users
    res = await admin_client.delete(f"/admin/years/{seed.year_ids[0]}")
    assert res.status_code == 400


async def test_admin_deletes_unused_year(admin_client, seed):
    year_id = seed.year_ids[1]
    res = await admin_client.delete(f"/admin/years/{year_id}")
    assert res.status_code == 200
    assert (await admin_client.get(f"/admin/years/{year_id}")).status_code == 404


async def test_delete_missing_year_is_404(admin_client):
    res = await admin_client.delete("/admin/years/9999")
    assert res.status_code == 404


async def test_student_cannot_delete_year(student_client, seed):
    res = await student_client.delete(f"/admin/years/{seed.year_ids[1]}")
    assert res.status_code == 403
