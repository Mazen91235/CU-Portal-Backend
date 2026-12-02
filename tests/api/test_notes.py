"""Notes are private to their author: /user/notes only ever exposes your own."""

import pytest

NOTE = {"title": "Study plan", "content": "Chapter 1 and 2"}


async def create_note(client, **over):
    res = await client.post("/user/notes/", json={**NOTE, **over})
    assert res.status_code == 201, res.text
    return res.json()["data"]


@pytest.mark.parametrize(
    "method,path",
    [
        ("GET", "/user/notes/"),
        ("GET", "/user/notes/1"),
        ("POST", "/user/notes/"),
        ("PATCH", "/user/notes/1"),
        ("DELETE", "/user/notes/1"),
    ],
)
async def test_anonymous_requests_are_rejected(anon_client, method, path):
    assert (await anon_client.request(method, path, json=NOTE)).status_code == 401


# ---------- create ----------
async def test_create_note_belongs_to_the_caller(student_client):
    note = await create_note(student_client)
    assert note["title"] == "Study plan" and note["content"] == "Chapter 1 and 2"


async def test_create_exact_duplicate_is_409(student_client):
    await create_note(student_client)
    res = await student_client.post("/user/notes/", json=NOTE)
    assert res.status_code == 409


async def test_duplicate_check_is_case_insensitive(student_client):
    await create_note(student_client)
    res = await student_client.post(
        "/user/notes/", json={"title": "STUDY PLAN", "content": "chapter 1 AND 2"}
    )
    assert res.status_code == 409


async def test_two_users_can_have_identical_notes(student_client, admin_client):
    await create_note(student_client)
    await create_note(admin_client)  # same text, different author -> fine


@pytest.mark.parametrize(
    "body",
    [
        {"content": "x"},
        {"title": "x"},
        {"title": "", "content": "x"},
        {"title": "t" * 101, "content": "x"},
        {"title": "t", "content": "c" * 1001},
    ],
)
async def test_create_validates_fields(student_client, body):
    res = await student_client.post("/user/notes/", json=body)
    assert res.status_code in (400, 422)


# ---------- read & isolation ----------
async def test_list_returns_only_own_notes(student_client, admin_client):
    await create_note(student_client, title="mine")
    await create_note(admin_client, title="theirs")
    titles = [n["title"] for n in (await student_client.get("/user/notes/")).json()["data"]]
    assert titles == ["mine"]


async def test_get_own_note(student_client):
    note = await create_note(student_client)
    res = await student_client.get(f"/user/notes/{note['id']}")
    assert res.status_code == 200 and res.json()["data"]["id"] == note["id"]


async def test_cannot_read_someone_elses_note(student_client, admin_client):
    note = await create_note(admin_client)
    res = await student_client.get(f"/user/notes/{note['id']}")
    assert res.status_code == 404


async def test_get_missing_note_is_404(student_client):
    assert (await student_client.get("/user/notes/9999")).status_code == 404


# ---------- update ----------
async def test_update_own_note(student_client):
    note = await create_note(student_client)
    res = await student_client.patch(
        f"/user/notes/{note['id']}", json={"title": "New title", "content": "New body"}
    )
    assert res.status_code == 200
    assert res.json()["data"]["title"] == "New title"
    again = await student_client.get(f"/user/notes/{note['id']}")
    assert again.json()["data"]["content"] == "New body"


async def test_cannot_update_someone_elses_note(student_client, admin_client):
    note = await create_note(admin_client)
    res = await student_client.patch(
        f"/user/notes/{note['id']}", json={"title": "hijack", "content": "x"}
    )
    assert res.status_code in (403, 404)
    unchanged = await admin_client.get(f"/user/notes/{note['id']}")
    assert unchanged.json()["data"]["title"] == "Study plan"


async def test_update_missing_note_is_404(student_client):
    res = await student_client.patch("/user/notes/9999", json={"title": "t", "content": "c"})
    assert res.status_code == 404


# ---------- delete ----------
async def test_delete_own_note(student_client):
    note = await create_note(student_client)
    assert (await student_client.delete(f"/user/notes/{note['id']}")).status_code == 200
    assert (await student_client.get(f"/user/notes/{note['id']}")).status_code == 404


async def test_cannot_delete_someone_elses_note(student_client, admin_client):
    note = await create_note(admin_client)
    res = await student_client.delete(f"/user/notes/{note['id']}")
    assert res.status_code in (403, 404)
    assert (await admin_client.get(f"/user/notes/{note['id']}")).status_code == 200


async def test_delete_missing_note_is_404(student_client):
    assert (await student_client.delete("/user/notes/9999")).status_code == 404


@pytest.mark.xfail(
    strict=True,
    reason=(
        "KNOWN BUG: NoteService.find drops next_page, so GET /user/notes never reports "
        "that another page exists and clients cannot paginate."
    ),
)
async def test_list_reports_next_page_when_more_notes_exist(student_client):
    import json

    await create_note(student_client, title="one")
    await create_note(student_client, title="two")
    res = await student_client.get("/user/notes/", params={"query": json.dumps({"limit": 1})})
    assert res.status_code == 200
    assert len(res.json()["data"]) == 1
    assert res.json()["next_page"] is True
