"""Exams mirror tasks: subject-scoped, visible only to students registered in the subject."""

from datetime import timedelta

import pytest

from core.utils.timezoneHandler import TimezoneHandler


def body(seed, **over):
    data = {
        "name": "Midterm",
        "deadline": (TimezoneHandler.now("UTC") + timedelta(days=14)).isoformat(),
        "subject_id": seed.subject_ids[0],
    }
    data.update(over)
    return data


async def create_exam(client, seed, **over):
    res = await client.post("/admin/exams/", json=body(seed, **over))
    assert res.status_code == 201, res.text
    return res.json()["data"]


@pytest.mark.parametrize(
    "method,path",
    [
        ("GET", "/user/exams/"),
        ("GET", "/user/exams/1"),
        ("GET", "/admin/exams/"),
        ("POST", "/admin/exams/"),
        ("PATCH", "/admin/exams/1"),
        ("DELETE", "/admin/exams/1"),
    ],
)
async def test_anonymous_requests_are_rejected(anon_client, method, path):
    assert (await anon_client.request(method, path, json={})).status_code == 401


async def test_admin_creates_exam_and_duplicate_is_rejected(admin_client, seed):
    exam = await create_exam(admin_client, seed)
    assert exam["name"] == "Midterm"
    assert (await admin_client.post("/admin/exams/", json=body(seed))).status_code in (400, 409)


async def test_create_with_unknown_subject_is_404(admin_client, seed):
    assert (await admin_client.post("/admin/exams/", json=body(seed, subject_id=9999))).status_code == 404


@pytest.mark.parametrize("missing", ["name", "deadline", "subject_id"])
async def test_create_requires_fields(admin_client, seed, missing):
    data = body(seed)
    del data[missing]
    assert (await admin_client.post("/admin/exams/", json=data)).status_code in (400, 422)


async def test_student_and_limited_cannot_create(student_client, limited_client, seed):
    assert (await student_client.post("/admin/exams/", json=body(seed))).status_code == 403
    assert (await limited_client.post("/admin/exams/", json=body(seed))).status_code == 403


async def test_student_sees_only_exams_of_registered_subjects(admin_client, student_client, seed):
    visible = await create_exam(admin_client, seed)
    hidden = await create_exam(admin_client, seed, name="Hidden", subject_id=seed.subject_ids[1])
    ids = [e["id"] for e in (await student_client.get("/user/exams/")).json()["data"]]
    assert visible["id"] in ids and hidden["id"] not in ids
    assert (await student_client.get(f"/user/exams/{hidden['id']}")).status_code == 404
    assert (await student_client.get(f"/user/exams/{visible['id']}")).status_code == 200


async def test_admin_updates_and_deletes_exam(admin_client, seed):
    exam = await create_exam(admin_client, seed)
    upd = await admin_client.patch(f"/admin/exams/{exam['id']}", json=body(seed, name="Final"))
    assert upd.status_code == 200 and upd.json()["data"]["name"] == "Final"
    assert (await admin_client.delete(f"/admin/exams/{exam['id']}")).status_code == 200
    assert (await admin_client.get(f"/admin/exams/{exam['id']}")).status_code == 404


async def test_update_and_delete_missing_exam_is_404(admin_client, seed):
    assert (await admin_client.patch("/admin/exams/9999", json=body(seed))).status_code == 404
    assert (await admin_client.delete("/admin/exams/9999")).status_code == 404


async def test_student_cannot_update_or_delete_exam(admin_client, student_client, seed):
    exam = await create_exam(admin_client, seed)
    assert (await student_client.patch(f"/admin/exams/{exam['id']}", json=body(seed))).status_code == 403
    assert (await student_client.delete(f"/admin/exams/{exam['id']}")).status_code == 403
