"""Tasks belong to a subject; students only see tasks of subjects they registered in."""

from datetime import timedelta

import pytest

from core.utils.timezoneHandler import TimezoneHandler


def deadline(days=7):
    return (TimezoneHandler.now("UTC") + timedelta(days=days)).isoformat()


def body(seed, **over):
    data = {
        "name": "Assignment 1",
        "deadline": deadline(),
        "subject_id": seed.subject_ids[0],
    }
    data.update(over)
    return data


async def create_task(client, seed, **over):
    res = await client.post("/admin/tasks/", json=body(seed, **over))
    assert res.status_code == 201, res.text
    return res.json()["data"]


@pytest.mark.parametrize(
    "method,path",
    [
        ("GET", "/user/tasks/"),
        ("GET", "/user/tasks/1"),
        ("GET", "/admin/tasks/"),
        ("POST", "/admin/tasks/"),
        ("PATCH", "/admin/tasks/1"),
        ("DELETE", "/admin/tasks/1"),
    ],
)
async def test_anonymous_requests_are_rejected(anon_client, method, path):
    assert (await anon_client.request(method, path, json={})).status_code == 401


# ---------- create ----------
async def test_admin_creates_task(admin_client, seed):
    task = await create_task(admin_client, seed)
    assert task["name"] == "Assignment 1"


async def test_duplicate_task_is_rejected(admin_client, seed):
    await create_task(admin_client, seed)
    res = await admin_client.post("/admin/tasks/", json=body(seed))
    assert res.status_code in (400, 409)


async def test_create_with_unknown_subject_is_404(admin_client, seed):
    res = await admin_client.post("/admin/tasks/", json=body(seed, subject_id=9999))
    assert res.status_code == 404


async def test_create_with_invalid_url_is_400(admin_client, seed):
    res = await admin_client.post("/admin/tasks/", json=body(seed, url="not a url"))
    assert res.status_code == 400


@pytest.mark.parametrize("missing", ["name", "deadline", "subject_id"])
async def test_create_requires_fields(admin_client, seed, missing):
    data = body(seed)
    del data[missing]
    assert (await admin_client.post("/admin/tasks/", json=data)).status_code in (400, 422)


async def test_student_and_limited_roles_cannot_create(student_client, limited_client, seed):
    assert (await student_client.post("/admin/tasks/", json=body(seed))).status_code == 403
    assert (await limited_client.post("/admin/tasks/", json=body(seed))).status_code == 403


async def test_role_with_add_tasks_can_create(client_with, seed):
    client = await client_with("View Tasks", "Add Tasks")
    assert (await client.post("/admin/tasks/", json=body(seed))).status_code == 201


# ---------- read & visibility ----------
async def test_student_sees_tasks_of_registered_subjects(admin_client, student_client, seed):
    task = await create_task(admin_client, seed)
    res = await student_client.get("/user/tasks/")
    assert res.status_code == 200
    assert task["id"] in [t["id"] for t in res.json()["data"]]


async def test_student_does_not_see_tasks_of_unregistered_subjects(
    admin_client, student_client, seed
):
    hidden = await create_task(admin_client, seed, name="Hidden", subject_id=seed.subject_ids[1])
    listed = await student_client.get("/user/tasks/")
    assert hidden["id"] not in [t["id"] for t in listed.json()["data"]]
    direct = await student_client.get(f"/user/tasks/{hidden['id']}")
    assert direct.status_code == 404


async def test_get_task_by_id_and_missing(admin_client, student_client, seed):
    task = await create_task(admin_client, seed)
    assert (await student_client.get(f"/user/tasks/{task['id']}")).status_code == 200
    assert (await student_client.get("/user/tasks/9999")).status_code == 404


# ---------- update ----------
async def test_admin_updates_task(admin_client, seed):
    task = await create_task(admin_client, seed)
    res = await admin_client.patch(
        f"/admin/tasks/{task['id']}", json=body(seed, name="Assignment 1 (revised)")
    )
    assert res.status_code == 200, res.text
    assert res.json()["data"]["name"] == "Assignment 1 (revised)"


async def test_update_missing_task_is_404(admin_client, seed):
    assert (await admin_client.patch("/admin/tasks/9999", json=body(seed))).status_code == 404


async def test_student_cannot_update_task(admin_client, student_client, seed):
    task = await create_task(admin_client, seed)
    res = await student_client.patch(f"/admin/tasks/{task['id']}", json=body(seed, name="x"))
    assert res.status_code == 403


# ---------- delete ----------
async def test_admin_deletes_task(admin_client, seed):
    task = await create_task(admin_client, seed)
    assert (await admin_client.delete(f"/admin/tasks/{task['id']}")).status_code == 200
    assert (await admin_client.get(f"/admin/tasks/{task['id']}")).status_code == 404


async def test_delete_missing_task_is_404(admin_client):
    assert (await admin_client.delete("/admin/tasks/9999")).status_code == 404


async def test_student_cannot_delete_task(admin_client, student_client, seed):
    task = await create_task(admin_client, seed)
    assert (await student_client.delete(f"/admin/tasks/{task['id']}")).status_code == 403
