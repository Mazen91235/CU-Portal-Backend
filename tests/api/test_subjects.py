"""Courses (subjects): student browsing/registration and admin CRUD."""

import pytest


def body(seed, **over):
    data = {
        "name": "Networks",
        "code": "cs201",
        "faculty_id": seed.faculty_id,
        "department_id": seed.department_id,
        "year_id": seed.year_ids[0],
    }
    data.update(over)
    return data


@pytest.mark.parametrize(
    "method,path",
    [
        ("GET", "/user/courses/"),
        ("GET", "/user/courses/enrolled"),
        ("POST", "/user/courses/register"),
        ("GET", "/admin/courses/"),
        ("POST", "/admin/courses/"),
        ("PATCH", "/admin/courses/1"),
        ("DELETE", "/admin/courses/1"),
    ],
)
async def test_anonymous_requests_are_rejected(anon_client, method, path):
    assert (await anon_client.request(method, path, json={})).status_code == 401


# ---------- student: browse & enrol ----------
async def test_student_sees_enrolled_course(student_client, seed):
    res = await student_client.get("/user/courses/enrolled")
    assert res.status_code == 200
    assert [c["id"] for c in res.json()["data"]] == [seed.subject_ids[0]]


def available_query(seed, department_id=None):
    import json

    return {
        "query": json.dumps(
            {
                "data": {
                    "department_id": department_id or seed.department_id,
                    "year_id": seed.year_ids[0],
                }
            }
        )
    }


async def test_student_sees_available_course_not_yet_enrolled(student_client, seed, db):
    # The stored function only works for faculties that own a "General" department.
    from tests.api import factories

    await factories.make_department(
        db, seed.faculty_id, "General Studies", study_type="Mainstream", code="GEN"
    )
    res = await student_client.get("/user/courses/available", params=available_query(seed))
    assert res.status_code == 200, res.text
    ids = [c["id"] for c in res.json()["data"]]
    assert seed.subject_ids[1] in ids and seed.subject_ids[0] not in ids


async def test_available_courses_outside_own_or_general_department_is_empty(
    student_client, seed, db
):
    """Intended: a student may only list courses of their own (or the General) department.
    Asking for another department id quietly yields an empty list rather than a 403."""
    from tests.api import factories

    await factories.make_department(
        db, seed.faculty_id, "General Studies", study_type="Mainstream", code="GEN"
    )
    other = await factories.make_department(db, seed.faculty_id, "Mathematics", code="MTH")
    await factories.make_subject(
        db,
        "Calculus",
        "MTH101",
        faculty_id=seed.faculty_id,
        department_id=other.id,
        year_id=seed.year_ids[0],
    )
    res = await student_client.get(
        "/user/courses/available",
        params=available_query(seed, department_id=other.id),
    )
    assert res.status_code == 200 and res.json()["data"] == []


@pytest.mark.xfail(
    strict=True,
    reason=(
        "KNOWN BUG (get_user_available_subjects, subjectProcedures.sql): `IF NOT FOUND` is "
        "evaluated after the 'General' department lookup, so FOUND reflects THAT query. In a "
        "faculty without a 'General' department the function returns [] even when a student "
        "asks for their OWN department's unregistered courses."
    ),
)
async def test_students_own_department_courses_do_not_depend_on_a_general_department(
    student_client, seed
):
    res = await student_client.get("/user/courses/available", params=available_query(seed))
    assert res.status_code == 200
    assert seed.subject_ids[1] in [c["id"] for c in res.json()["data"]]


@pytest.mark.xfail(
    strict=True,
    reason=(
        "KNOWN BUG: GET /user/courses/available without the required department/year "
        "filter crashes with AttributeError and answers 500 instead of a 4xx "
        "(SubjectService.get_available reads data.department_id on an object where the "
        "unset field does not exist)."
    ),
)
async def test_available_courses_without_filter_is_a_client_error_not_500(student_client):
    res = await student_client.get("/user/courses/available")
    assert 400 <= res.status_code < 500


async def test_student_registers_then_unregisters(student_client, seed):
    target = seed.subject_ids[1]
    reg = await student_client.post("/user/courses/register", json={"subject_id": target})
    assert reg.status_code in (200, 201), reg.text
    enrolled = await student_client.get("/user/courses/enrolled")
    assert target in [c["id"] for c in enrolled.json()["data"]]

    unreg = await student_client.post("/user/courses/unregister", json={"subject_id": target})
    assert unreg.status_code == 200, unreg.text
    enrolled = await student_client.get("/user/courses/enrolled")
    assert target not in [c["id"] for c in enrolled.json()["data"]]


async def test_registering_twice_is_rejected(student_client, seed):
    res = await student_client.post(
        "/user/courses/register", json={"subject_id": seed.subject_ids[0]}
    )
    assert res.status_code in (400, 409)


async def test_register_unknown_course_is_404(student_client):
    res = await student_client.post("/user/courses/register", json={"subject_id": 9999})
    assert res.status_code == 404


async def test_register_requires_subject_id(student_client):
    res = await student_client.post("/user/courses/register", json={})
    assert res.status_code in (400, 422)


# ---------- admin: read ----------
async def test_admin_lists_courses(admin_client):
    res = await admin_client.get("/admin/courses/")
    assert res.status_code == 200
    assert {c["code"] for c in res.json()["data"]} == {"CS101", "CS102"}


async def test_admin_gets_course_and_missing_is_404(admin_client, seed):
    ok = await admin_client.get(f"/admin/courses/{seed.subject_ids[0]}")
    assert ok.status_code == 200 and ok.json()["data"]["name"] == "Algorithms"
    assert (await admin_client.get("/admin/courses/9999")).status_code == 404


async def test_student_cannot_use_admin_course_endpoints(student_client, seed):
    assert (await student_client.get("/admin/courses/")).status_code == 403
    assert (await student_client.post("/admin/courses/", json=body(seed))).status_code == 403


# ---------- admin: create ----------
async def test_admin_creates_course_and_code_is_uppercased(admin_client, seed):
    res = await admin_client.post("/admin/courses/", json=body(seed))
    assert res.status_code == 201, res.text
    assert res.json()["data"]["code"] == "CS201"


async def test_duplicate_course_code_is_rejected(admin_client, seed):
    res = await admin_client.post("/admin/courses/", json=body(seed, name="Other", code="cs101"))
    assert res.status_code in (400, 409)


@pytest.mark.parametrize("missing", ["name", "code", "faculty_id", "department_id", "year_id"])
async def test_create_requires_all_fields(admin_client, seed, missing):
    data = body(seed)
    del data[missing]
    assert (await admin_client.post("/admin/courses/", json=data)).status_code in (400, 422)


async def test_create_with_unknown_year_is_not_found(admin_client, seed):
    res = await admin_client.post("/admin/courses/", json=body(seed, year_id=9999))
    assert res.status_code == 404


# ---------- admin: update / delete ----------
async def test_admin_updates_course(admin_client, seed):
    res = await admin_client.patch(
        f"/admin/courses/{seed.subject_ids[1]}", json=body(seed, name="Advanced DB", code="cs102")
    )
    assert res.status_code == 200, res.text
    assert res.json()["data"]["name"] == "Advanced DB"


async def test_update_missing_course_is_404(admin_client, seed):
    assert (await admin_client.patch("/admin/courses/9999", json=body(seed))).status_code == 404


async def test_admin_deletes_course(admin_client, seed):
    sid = seed.subject_ids[1]
    assert (await admin_client.delete(f"/admin/courses/{sid}")).status_code == 200
    assert (await admin_client.get(f"/admin/courses/{sid}")).status_code == 404


async def test_delete_missing_course_is_404(admin_client):
    assert (await admin_client.delete("/admin/courses/9999")).status_code == 404


async def test_limited_role_cannot_create_or_delete_courses(limited_client, seed):
    assert (await limited_client.post("/admin/courses/", json=body(seed))).status_code == 403
    assert (await limited_client.delete(f"/admin/courses/{seed.subject_ids[1]}")).status_code == 403
