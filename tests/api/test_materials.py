"""Materials: folders and link-type materials (YouTube / external). Drive-backed files are
not created here because they would call Google Drive."""

import pytest


@pytest.fixture(autouse=True)
def run_as_background_worker(monkeypatch):
    """Material writes are normally redirected to the worker host (see the redirect test
    below). HOSTED=true makes every host count as the worker so they run in-process."""
    monkeypatch.setenv("HOSTED", "true")


def folder(seed, name="Lectures", **over):
    data = {"name": name, "material_type": "folder", "subject_id": seed.subject_ids[0]}
    data.update(over)
    return data


def youtube(seed, name="Intro video", url="https://www.youtube.com/watch?v=abc123", **over):
    data = {
        "name": name,
        "material_type": "youtube",
        "subject_id": seed.subject_ids[0],
        "details": {"url": url},
    }
    data.update(over)
    return data


async def create(client, payload):
    res = await client.post("/admin/materials/", json=payload)
    assert res.status_code == 201, res.text
    return res.json()["data"]


@pytest.mark.parametrize(
    "method,path",
    [
        ("GET", "/user/materials/"),
        ("GET", "/user/materials/1"),
        ("GET", "/admin/materials/"),
        ("POST", "/admin/materials/"),
        ("PATCH", "/admin/materials/1"),
        ("PATCH", "/admin/materials/move"),
        ("DELETE", "/admin/materials/"),
    ],
)
async def test_anonymous_requests_are_rejected(anon_client, method, path):
    assert (await anon_client.request(method, path, json={})).status_code == 401


# ---------- worker redirect (by design) ----------
async def test_writes_are_redirected_to_the_background_worker_with_a_one_time_token(
    admin_client, seed, monkeypatch
):
    monkeypatch.setenv("HOSTED", "false")
    res = await admin_client.post("/admin/materials/", json=folder(seed), follow_redirects=False)
    assert res.status_code == 307
    location = res.headers["location"]
    assert location.startswith("http://127.0.0.1:9/admin/materials/")  # BACKGROUND_WORKER_URL
    assert "token=" in location
    # nothing was created on the API host
    monkeypatch.setenv("HOSTED", "true")
    assert (await admin_client.get("/admin/materials/")).json()["data"] == []


async def test_reads_are_never_redirected(student_client, monkeypatch):
    monkeypatch.setenv("HOSTED", "false")
    assert (await student_client.get("/user/materials/")).status_code == 200


# ---------- create ----------
async def test_admin_creates_folder_and_youtube_material(admin_client, seed):
    assert (await create(admin_client, folder(seed)))["material_type"] == "folder"
    assert (await create(admin_client, youtube(seed)))["material_type"] == "youtube"


async def test_duplicate_names_are_auto_renamed_at_the_top_level(admin_client, seed):
    names = [(await create(admin_client, folder(seed)))["name"] for _ in range(3)]
    assert names == ["Lectures", "Lectures (1)", "Lectures (2)"]


async def test_duplicate_names_are_auto_renamed_inside_a_folder(admin_client, seed):
    parent = await create(admin_client, folder(seed, "Parent"))
    first = await create(admin_client, folder(seed, "Child", parent_id=parent["id"]))
    second = await create(admin_client, folder(seed, "Child", parent_id=parent["id"]))
    assert (first["name"], second["name"]) == ("Child", "Child (1)")


async def test_same_name_is_fine_in_a_different_folder(admin_client, seed):
    parent = await create(admin_client, folder(seed, "Week 1"))
    await create(admin_client, folder(seed, "Notes"))
    nested = await admin_client.post("/admin/materials/", json=folder(seed, "Notes", parent_id=parent["id"]))
    assert nested.status_code == 201


@pytest.mark.parametrize(
    "payload_factory,expected",
    [
        (lambda s: folder(s, material_type="spreadsheet"), 400),  # unknown type
        (lambda s: youtube(s, url="https://vimeo.com/123"), 400),  # wrong host for type
        (lambda s: {**youtube(s), "details": {}}, 400),  # url missing for non-folder
        (lambda s: {**folder(s), "subject_id": 9999}, 404),  # unknown subject
        (lambda s: folder(s, parent_id=9999), 404),  # unknown parent folder
    ],
    ids=["bad-type", "wrong-url-host", "missing-url", "unknown-subject", "unknown-parent"],
)
async def test_create_rejects_invalid_requests(admin_client, seed, payload_factory, expected):
    res = await admin_client.post("/admin/materials/", json=payload_factory(seed))
    assert res.status_code == expected, res.text


@pytest.mark.parametrize("missing", ["name", "material_type", "subject_id"])
async def test_create_requires_fields(admin_client, seed, missing):
    data = folder(seed)
    del data[missing]
    assert (await admin_client.post("/admin/materials/", json=data)).status_code in (400, 422)


async def test_student_and_limited_roles_cannot_create(student_client, limited_client, seed):
    assert (await student_client.post("/admin/materials/", json=folder(seed))).status_code == 403
    assert (await limited_client.post("/admin/materials/", json=folder(seed))).status_code == 403


async def test_role_with_add_materials_can_create(client_with, seed):
    client = await client_with("View Materials", "Add Materials")
    assert (await client.post("/admin/materials/", json=folder(seed))).status_code == 201


# ---------- read & visibility ----------
async def test_students_can_browse_materials_of_other_subjects(admin_client, student_client, seed):
    """Current behaviour: /materials (like /courses) is exempt from the registered-subject
    restriction in AuthMiddleware, so students can browse every subject's materials."""
    mine = await create(admin_client, folder(seed, "Mine"))
    other = await create(admin_client, folder(seed, "Other course", subject_id=seed.subject_ids[1]))
    ids = [m["id"] for m in (await student_client.get("/user/materials/")).json()["data"]]
    assert mine["id"] in ids and other["id"] in ids
    assert (await student_client.get(f"/user/materials/{other['id']}")).status_code == 200


async def test_get_missing_material_is_404(student_client):
    assert (await student_client.get("/user/materials/9999")).status_code == 404


async def test_parents_endpoint_returns_the_folder_chain(admin_client, student_client, seed):
    top = await create(admin_client, folder(seed, "Top"))
    child = await create(admin_client, folder(seed, "Child", parent_id=top["id"]))
    res = await student_client.get(f"/user/materials/{child['id']}/parents")
    assert res.status_code == 200, res.text
    assert top["id"] in [m["id"] for m in res.json()["data"]]


# ---------- update ----------
async def test_admin_renames_material(admin_client, seed):
    mat = await create(admin_client, folder(seed))
    res = await admin_client.patch(
        f"/admin/materials/{mat['id']}",
        json={"name": "Lectures 2026", "material_type": "folder"},
    )
    assert res.status_code == 200, res.text
    assert res.json()["data"]["name"] == "Lectures 2026"


async def test_update_missing_material_is_404(admin_client):
    res = await admin_client.patch("/admin/materials/9999", json={"name": "x", "material_type": "folder"})
    assert res.status_code == 404


async def test_student_cannot_update_material(admin_client, student_client, seed):
    mat = await create(admin_client, folder(seed))
    res = await student_client.patch(
        f"/admin/materials/{mat['id']}", json={"name": "x", "material_type": "folder"}
    )
    assert res.status_code == 403


# ---------- move ----------
async def test_admin_moves_material_into_a_folder(admin_client, student_client, seed):
    dest = await create(admin_client, folder(seed, "Archive"))
    item = await create(admin_client, youtube(seed))
    res = await admin_client.patch(
        "/admin/materials/move",
        json={"material_ids": [item["id"]], "subject_id": seed.subject_ids[0], "destination_id": dest["id"]},
    )
    assert res.status_code == 200, res.text
    parents = await student_client.get(f"/user/materials/{item['id']}/parents")
    assert dest["id"] in [m["id"] for m in parents.json()["data"]]


async def test_move_requires_material_ids(admin_client, seed):
    res = await admin_client.patch("/admin/materials/move", json={"subject_id": seed.subject_ids[0]})
    assert res.status_code in (400, 422)


async def test_student_cannot_move_materials(student_client, seed):
    res = await student_client.patch(
        "/admin/materials/move", json={"material_ids": [1], "subject_id": seed.subject_ids[0]}
    )
    assert res.status_code == 403


# ---------- delete ----------
async def test_admin_deletes_materials(admin_client, seed):
    a = await create(admin_client, folder(seed, "A"))
    b = await create(admin_client, folder(seed, "B"))
    res = await admin_client.request("DELETE", "/admin/materials/", json=[a["id"], b["id"]])
    assert res.status_code == 200, res.text
    assert (await admin_client.get(f"/admin/materials/{a['id']}")).status_code == 404
    assert (await admin_client.get(f"/admin/materials/{b['id']}")).status_code == 404


async def test_delete_unknown_material_is_404(admin_client):
    res = await admin_client.request("DELETE", "/admin/materials/", json=[9999])
    assert res.status_code == 404


async def test_student_cannot_delete_materials(admin_client, student_client, seed):
    mat = await create(admin_client, folder(seed))
    res = await student_client.request("DELETE", "/admin/materials/", json=[mat["id"]])
    assert res.status_code == 403
