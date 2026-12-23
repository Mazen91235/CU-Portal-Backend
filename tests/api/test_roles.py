"""Roles control permissions, so privilege escalation is tested explicitly."""

import pytest


async def create_role(client, name="Moderator"):
    res = await client.post("/admin/roles/", json={"name": name})
    assert res.status_code == 201, res.text
    return res.json()["data"]


@pytest.mark.parametrize(
    "method,path",
    [
        ("GET", "/admin/roles/"),
        ("GET", "/admin/roles/1"),
        ("GET", "/admin/roles/permissions"),
        ("POST", "/admin/roles/"),
        ("PATCH", "/admin/roles/1"),
        ("DELETE", "/admin/roles/1"),
    ],
)
async def test_anonymous_requests_are_rejected(anon_client, method, path):
    assert (await anon_client.request(method, path, json={"name": "x"})).status_code == 401


@pytest.mark.parametrize(
    "method,path,body",
    [
        ("GET", "/admin/roles/", None),
        ("GET", "/admin/roles/permissions", None),
        ("POST", "/admin/roles/", {"name": "x"}),
        ("PATCH", "/admin/roles/1", {"name": "x"}),
        ("DELETE", "/admin/roles/1", None),
    ],
)
async def test_student_without_permissions_is_forbidden(student_client, method, path, body):
    assert (await student_client.request(method, path, json=body)).status_code == 403


# ---------- read ----------
async def test_admin_lists_seeded_roles(admin_client):
    res = await admin_client.get("/admin/roles/")
    assert res.status_code == 200
    names = {r["name"] for r in res.json()["data"]}
    assert {"admin", "student", "limited admin"} <= names


async def test_admin_gets_role_by_id_and_missing_is_404(admin_client):
    created = await create_role(admin_client)
    ok = await admin_client.get(f"/admin/roles/{created['id']}")
    assert ok.status_code == 200 and ok.json()["data"]["name"] == "Moderator"
    assert (await admin_client.get("/admin/roles/9999")).status_code == 404


async def test_permissions_list_contains_known_permissions(admin_client):
    res = await admin_client.get("/admin/roles/permissions")
    assert res.status_code == 200
    names = {p["name"] if isinstance(p, dict) else p for p in res.json()["data"]}
    assert {"Add Years", "View Roles"} <= names


# ---------- create ----------
async def test_create_role_then_duplicate_is_400(admin_client):
    await create_role(admin_client, "Moderator")
    dup = await admin_client.post("/admin/roles/", json={"name": "moderator"})
    assert dup.status_code == 400


@pytest.mark.parametrize("body", [{}, {"name": ""}, {"name": "x" * 61}])
async def test_create_validates_name(admin_client, body):
    assert (await admin_client.post("/admin/roles/", json=body)).status_code in (400, 422)


# ---------- update ----------
async def test_admin_renames_role_and_assigns_permissions(admin_client):
    role = await create_role(admin_client)
    res = await admin_client.patch(
        f"/admin/roles/{role['id']}",
        json={"name": "Editor", "permissions": ["View Years", "Add Years"]},
    )
    assert res.status_code == 200
    fetched = (await admin_client.get(f"/admin/roles/{role['id']}")).json()["data"]
    assert fetched["name"] == "Editor"
    assert {e["name"] for e in fetched["exact_roles"]} == {"View Years", "Add Years"}


async def test_update_missing_role_is_404(admin_client):
    res = await admin_client.patch("/admin/roles/9999", json={"name": "Nope"})
    assert res.status_code == 404


async def test_rename_to_existing_name_is_400(admin_client):
    await create_role(admin_client, "Alpha")
    beta = await create_role(admin_client, "Beta")
    res = await admin_client.patch(f"/admin/roles/{beta['id']}", json={"name": "alpha"})
    assert res.status_code == 400


async def test_update_with_unknown_permission_is_rejected(admin_client):
    role = await create_role(admin_client)
    res = await admin_client.patch(
        f"/admin/roles/{role['id']}", json={"name": "X", "permissions": ["Fly To Moon"]}
    )
    # Not held by the caller, so the escalation guard (403) triggers before validation.
    assert res.status_code == 403


async def test_permission_without_matching_view_is_400(admin_client):
    role = await create_role(admin_client)
    res = await admin_client.patch(
        f"/admin/roles/{role['id']}", json={"name": "X", "permissions": ["Add Years"]}
    )
    assert res.status_code == 400
    assert "View" in res.json()["message"]


# ---------- privilege escalation ----------
async def test_cannot_grant_permissions_you_do_not_hold(admin_client, client_with):
    role = await create_role(admin_client)
    editor = await client_with("View Roles", "Edit Roles", "View Years", "Add Years")
    res = await editor.patch(
        f"/admin/roles/{role['id']}",
        json={"name": "Moderator", "permissions": ["View Years", "Add Years", "Delete Years"]},
    )
    assert res.status_code == 403
    after = (await admin_client.get(f"/admin/roles/{role['id']}")).json()["data"]
    assert not after["exact_roles"]  # nothing was granted


async def test_can_grant_a_subset_of_your_own_permissions(admin_client, client_with):
    role = await create_role(admin_client)
    editor = await client_with("View Roles", "Edit Roles", "View Years", "Add Years")
    res = await editor.patch(
        f"/admin/roles/{role['id']}",
        json={"name": "Moderator", "permissions": ["View Years", "Add Years"]},
    )
    assert res.status_code == 200


async def test_cannot_edit_a_role_that_holds_permissions_you_lack(client_with, seed):
    editor = await client_with("View Roles", "Edit Roles")
    admin_role_id = 1  # seeded first: "admin", which has every permission
    res = await editor.patch(f"/admin/roles/{admin_role_id}", json={"name": "Renamed admin"})
    assert res.status_code == 403


# ---------- delete ----------
async def test_admin_deletes_unused_role(admin_client):
    role = await create_role(admin_client)
    assert (await admin_client.delete(f"/admin/roles/{role['id']}")).status_code == 200
    assert (await admin_client.get(f"/admin/roles/{role['id']}")).status_code == 404


async def test_delete_role_in_use_by_users_is_rejected(admin_client):
    roles = (await admin_client.get("/admin/roles/")).json()["data"]
    student_role = next(r for r in roles if r["name"] == "student")
    res = await admin_client.delete(f"/admin/roles/{student_role['id']}")
    assert res.status_code in (400, 403, 409)


async def test_delete_missing_role_is_404(admin_client):
    assert (await admin_client.delete("/admin/roles/9999")).status_code == 404
