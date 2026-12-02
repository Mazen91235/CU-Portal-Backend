"""Department endpoints. Creating with study_type=Both makes a Mainstream AND a Credit row."""

import pytest


def payload(seed, **over):
    body = {
        "name": "Physics",
        "code": "PHY",
        "faculty_id": seed.faculty_id,
        "study_type": "Mainstream",
    }
    body.update(over)
    return body


async def all_departments(client):
    res = await client.get("/admin/departments/")
    assert res.status_code == 200
    return res.json()["data"]


@pytest.mark.parametrize(
    "method,path",
    [
        ("GET", "/user/departments/"),
        ("GET", "/user/departments/1"),
        ("GET", "/admin/departments/"),
        ("POST", "/admin/departments/"),
        ("PATCH", "/admin/departments/1"),
        ("DELETE", "/admin/departments/1"),
    ],
)
async def test_anonymous_requests_are_rejected(anon_client, method, path):
    res = await anon_client.request(method, path, json={})
    assert res.status_code == 401


# ---------- read ----------
async def test_student_lists_seeded_department(student_client):
    res = await student_client.get("/user/departments/")
    assert res.status_code == 200
    assert [d["name"] for d in res.json()["data"]] == ["Computer Science"]


async def test_get_department_by_id_and_missing(student_client, seed):
    ok = await student_client.get(f"/user/departments/{seed.department_id}")
    assert ok.status_code == 200 and ok.json()["data"]["name"] == "Computer Science"
    assert (await student_client.get("/user/departments/9999")).status_code == 404


# ---------- create ----------
async def test_admin_creates_department(admin_client, seed):
    res = await admin_client.post("/admin/departments/", json=payload(seed))
    assert res.status_code == 201
    data = res.json()["data"]
    assert data["code"] == "PHY" and data["study_type"] == "Mainstream"


@pytest.mark.xfail(
    strict=True,
    reason=(
        "KNOWN BUG: study_type=Both stores a single Credit row. DepartmentService "
        "mutates and re-adds the same entity instead of creating two, and the unique "
        "index on (faculty_id, lower(name)) would also forbid two same-named rows."
    ),
)
async def test_create_both_study_types_makes_two_rows(admin_client, seed):
    before = len(await all_departments(admin_client))
    res = await admin_client.post(
        "/admin/departments/", json=payload(seed, study_type="Both")
    )
    assert res.status_code == 201
    rows = await all_departments(admin_client)
    assert len(rows) == before + 2
    assert {r["study_type"] for r in rows if r["code"] == "PHY"} == {"Mainstream", "Credit"}


async def test_duplicate_name_in_same_faculty_and_study_type_is_400(admin_client, seed):
    first = await admin_client.post("/admin/departments/", json=payload(seed))
    assert first.status_code == 201
    dup = await admin_client.post(
        "/admin/departments/", json=payload(seed, code="OTHER", name="physics")
    )
    assert dup.status_code == 400


async def test_duplicate_code_in_same_faculty_is_400(admin_client, seed):
    await admin_client.post("/admin/departments/", json=payload(seed))
    dup = await admin_client.post(
        "/admin/departments/", json=payload(seed, name="Other", code="phy")
    )
    assert dup.status_code == 400


async def test_same_name_for_other_study_type_is_rejected_by_unique_index(admin_client, seed):
    # The service only compares within a study type, but the DB index
    # (faculty_id, lower(name)) makes names unique per faculty regardless.
    await admin_client.post("/admin/departments/", json=payload(seed))
    res = await admin_client.post(
        "/admin/departments/", json=payload(seed, study_type="Credit")
    )
    assert res.status_code == 400


@pytest.mark.xfail(
    strict=True,
    reason=(
        "KNOWN BUG: the access check runs first and DepartmentService hard-codes 403, so "
        "a non-existent faculty_id is reported as 'forbidden' instead of 404. See "
        "tests/unit/services/test_access_check_status_codes.py for the full list."
    ),
)
async def test_create_with_unknown_faculty_is_404(admin_client, seed):
    res = await admin_client.post(
        "/admin/departments/", json=payload(seed, faculty_id=9999)
    )
    assert res.status_code == 404


@pytest.mark.parametrize(
    "override",
    [{"study_type": "Night"}, {"code": "x" * 11}, {"name": "x" * 41}],
)
async def test_create_rejects_invalid_fields(admin_client, seed, override):
    res = await admin_client.post("/admin/departments/", json=payload(seed, **override))
    assert res.status_code == 422


@pytest.mark.parametrize("missing", ["name", "code", "faculty_id", "study_type"])
async def test_create_requires_all_fields(admin_client, seed, missing):
    body = payload(seed)
    del body[missing]
    res = await admin_client.post("/admin/departments/", json=body)
    assert res.status_code in (400, 422)


async def test_student_and_limited_roles_cannot_create(student_client, limited_client, seed):
    assert (await student_client.post("/admin/departments/", json=payload(seed))).status_code == 403
    assert (await limited_client.post("/admin/departments/", json=payload(seed))).status_code == 403


# ---------- update ----------
async def test_admin_updates_department(admin_client, seed):
    res = await admin_client.patch(
        f"/admin/departments/{seed.department_id}",
        json=payload(seed, name="Computer Science & AI", code="CSAI", study_type="Mainstream"),
    )
    assert res.status_code == 200
    assert res.json()["data"]["name"] == "Computer Science & AI"


async def test_update_missing_department_is_404(admin_client, seed):
    res = await admin_client.patch("/admin/departments/9999", json=payload(seed))
    assert res.status_code == 404


async def test_update_into_existing_name_is_400(admin_client, seed):
    other = await admin_client.post("/admin/departments/", json=payload(seed))
    res = await admin_client.patch(
        f"/admin/departments/{other.json()['data']['id']}",
        json=payload(seed, name="Computer Science", code="NEWCODE"),
    )
    assert res.status_code == 400


async def test_student_cannot_update_department(student_client, seed):
    res = await student_client.patch(
        f"/admin/departments/{seed.department_id}", json=payload(seed)
    )
    assert res.status_code == 403


# ---------- delete ----------
async def test_delete_department_with_users_is_400(admin_client, seed):
    res = await admin_client.delete(f"/admin/departments/{seed.department_id}")
    assert res.status_code == 400


async def test_admin_deletes_unused_department(admin_client, seed):
    created = await admin_client.post("/admin/departments/", json=payload(seed))
    dept_id = created.json()["data"]["id"]
    assert (await admin_client.delete(f"/admin/departments/{dept_id}")).status_code == 200
    assert (await admin_client.get(f"/admin/departments/{dept_id}")).status_code == 404


async def test_delete_missing_department_is_404(admin_client):
    assert (await admin_client.delete("/admin/departments/9999")).status_code == 404


async def test_student_cannot_delete_department(student_client, seed):
    res = await student_client.delete(f"/admin/departments/{seed.department_id}")
    assert res.status_code == 403
