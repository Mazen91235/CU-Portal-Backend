"""Announcements target a subject or a faculty/department/year; students see their own."""

import pytest


def body(seed, **over):
    data = {
        "title": "Midterm schedule",
        "content": "The midterm is next week.",
        "subject_id": seed.subject_ids[0],
    }
    data.update(over)
    return data


async def create_announcement(client, seed, **over):
    res = await client.post("/admin/announcements/", json=body(seed, **over))
    assert res.status_code == 201, res.text
    return res.json()["data"]


@pytest.mark.parametrize(
    "method,path",
    [
        ("GET", "/user/announcements/"),
        ("GET", "/user/announcements/1"),
        ("GET", "/admin/announcements/"),
        ("POST", "/admin/announcements/"),
        ("PATCH", "/admin/announcements/1"),
        ("DELETE", "/admin/announcements/1"),
    ],
)
async def test_anonymous_requests_are_rejected(anon_client, method, path):
    assert (await anon_client.request(method, path, json={})).status_code == 401


# ---------- create ----------
async def test_admin_creates_announcement(admin_client, seed):
    created = await create_announcement(admin_client, seed)
    assert created["title"] == "Midterm schedule"


async def test_duplicate_announcement_is_rejected(admin_client, seed):
    await create_announcement(admin_client, seed)
    res = await admin_client.post("/admin/announcements/", json=body(seed))
    assert res.status_code in (400, 409)


async def test_create_with_unknown_subject_is_404(admin_client, seed):
    res = await admin_client.post("/admin/announcements/", json=body(seed, subject_id=9999))
    assert res.status_code == 404


@pytest.mark.parametrize("missing", ["title", "content"])
async def test_create_requires_title_and_content(admin_client, seed, missing):
    data = body(seed)
    del data[missing]
    assert (await admin_client.post("/admin/announcements/", json=data)).status_code in (400, 422)


async def test_student_and_limited_roles_cannot_create(student_client, limited_client, seed):
    assert (await student_client.post("/admin/announcements/", json=body(seed))).status_code == 403
    assert (await limited_client.post("/admin/announcements/", json=body(seed))).status_code == 403


async def test_role_with_add_announcements_can_create(client_with, seed):
    client = await client_with("View Announcements", "Add Announcements")
    assert (await client.post("/admin/announcements/", json=body(seed))).status_code == 201


# ---------- read & visibility ----------
async def test_student_sees_announcement_of_registered_subject(admin_client, student_client, seed):
    created = await create_announcement(admin_client, seed)
    res = await student_client.get("/user/announcements/")
    assert res.status_code == 200
    assert created["id"] in [a["id"] for a in res.json()["data"]]


async def test_student_does_not_see_announcement_of_unregistered_subject(
    admin_client, student_client, seed
):
    hidden = await create_announcement(
        admin_client, seed, title="Other course", subject_id=seed.subject_ids[1]
    )
    listed = await student_client.get("/user/announcements/")
    assert hidden["id"] not in [a["id"] for a in listed.json()["data"]]
    assert (await student_client.get(f"/user/announcements/{hidden['id']}")).status_code == 404


async def test_get_by_id_and_missing(admin_client, student_client, seed):
    created = await create_announcement(admin_client, seed)
    assert (await student_client.get(f"/user/announcements/{created['id']}")).status_code == 200
    assert (await student_client.get("/user/announcements/9999")).status_code == 404


# ---------- update ----------
async def test_admin_updates_announcement(admin_client, seed):
    created = await create_announcement(admin_client, seed)
    res = await admin_client.patch(
        f"/admin/announcements/{created['id']}", json=body(seed, title="Midterm moved")
    )
    assert res.status_code == 200, res.text
    assert res.json()["data"]["title"] == "Midterm moved"


async def test_update_missing_announcement_is_404(admin_client, seed):
    res = await admin_client.patch("/admin/announcements/9999", json=body(seed))
    assert res.status_code == 404


async def test_student_cannot_update_announcement(admin_client, student_client, seed):
    created = await create_announcement(admin_client, seed)
    res = await student_client.patch(
        f"/admin/announcements/{created['id']}", json=body(seed, title="x")
    )
    assert res.status_code == 403


# ---------- delete ----------
async def test_admin_deletes_announcement(admin_client, seed):
    created = await create_announcement(admin_client, seed)
    assert (await admin_client.delete(f"/admin/announcements/{created['id']}")).status_code == 200
    assert (await admin_client.get(f"/admin/announcements/{created['id']}")).status_code == 404


async def test_delete_missing_announcement_is_404(admin_client):
    assert (await admin_client.delete("/admin/announcements/9999")).status_code == 404


async def test_student_cannot_delete_announcement(admin_client, student_client, seed):
    created = await create_announcement(admin_client, seed)
    res = await student_client.delete(f"/admin/announcements/{created['id']}")
    assert res.status_code == 403
