"""Weeks: numbered study weeks with a start date."""

import pytest


def body(**over):
    data = {"week_number": 1, "start_date": "2026-09-20T00:00:00+00:00"}
    data.update(over)
    return data


async def create_week(client, **over):
    res = await client.post("/admin/weeks/", json=body(**over))
    assert res.status_code == 201, res.text
    return res.json()["data"]


@pytest.mark.parametrize(
    "method,path",
    [
        ("GET", "/user/weeks/"),
        ("GET", "/user/weeks/1"),
        ("GET", "/admin/weeks/"),
        ("POST", "/admin/weeks/"),
        ("PATCH", "/admin/weeks/1"),
        ("DELETE", "/admin/weeks/1"),
    ],
)
async def test_anonymous_requests_are_rejected(anon_client, method, path):
    assert (await anon_client.request(method, path, json={})).status_code == 401


# ---------- create ----------
async def test_admin_creates_week(admin_client):
    week = await create_week(admin_client)
    assert week["week_number"] == 1


async def test_duplicate_week_number_is_rejected(admin_client):
    await create_week(admin_client)
    res = await admin_client.post("/admin/weeks/", json=body())
    assert res.status_code in (400, 409)


@pytest.mark.parametrize("override", [{"week_number": 0}, {"week_number": -3}, {"start_date": "nope"}])
async def test_create_validates_fields(admin_client, override):
    assert (await admin_client.post("/admin/weeks/", json=body(**override))).status_code in (400, 422)


@pytest.mark.parametrize("missing", ["week_number", "start_date"])
async def test_create_requires_fields(admin_client, missing):
    data = body()
    del data[missing]
    assert (await admin_client.post("/admin/weeks/", json=data)).status_code in (400, 422)


async def test_student_and_limited_roles_cannot_create(student_client, limited_client):
    assert (await student_client.post("/admin/weeks/", json=body())).status_code == 403
    assert (await limited_client.post("/admin/weeks/", json=body())).status_code == 403


# ---------- read ----------
async def test_student_lists_and_gets_week(admin_client, student_client):
    week = await create_week(admin_client)
    listed = await student_client.get("/user/weeks/")
    assert listed.status_code == 200
    assert week["id"] in [w["id"] for w in listed.json()["data"]]
    assert (await student_client.get(f"/user/weeks/{week['id']}")).status_code == 200


async def test_get_missing_week_is_404(student_client):
    assert (await student_client.get("/user/weeks/9999")).status_code == 404


# ---------- update ----------
async def test_admin_updates_week(admin_client):
    week = await create_week(admin_client)
    res = await admin_client.patch(
        f"/admin/weeks/{week['id']}", json=body(start_date="2026-09-27T00:00:00+00:00")
    )
    assert res.status_code == 200, res.text


async def test_update_to_taken_week_number_is_rejected(admin_client):
    await create_week(admin_client, week_number=1)
    other = await create_week(admin_client, week_number=2, start_date="2026-09-27T00:00:00+00:00")
    res = await admin_client.patch(f"/admin/weeks/{other['id']}", json=body(week_number=1))
    assert res.status_code in (400, 409)


async def test_update_missing_week_is_404(admin_client):
    assert (await admin_client.patch("/admin/weeks/9999", json=body())).status_code == 404


async def test_student_cannot_update_week(admin_client, student_client):
    week = await create_week(admin_client)
    assert (await student_client.patch(f"/admin/weeks/{week['id']}", json=body())).status_code == 403


# ---------- delete ----------
async def test_admin_deletes_week(admin_client):
    week = await create_week(admin_client)
    assert (await admin_client.delete(f"/admin/weeks/{week['id']}")).status_code == 200
    assert (await admin_client.get(f"/admin/weeks/{week['id']}")).status_code == 404


async def test_delete_missing_week_is_404(admin_client):
    assert (await admin_client.delete("/admin/weeks/9999")).status_code == 404


async def test_student_cannot_delete_week(admin_client, student_client):
    week = await create_week(admin_client)
    assert (await student_client.delete(f"/admin/weeks/{week['id']}")).status_code == 403


@pytest.mark.xfail(
    strict=True,
    reason=(
        "KNOWN BUG: WeekService.find drops next_page, so GET /user/weeks never reports "
        "that another page exists and clients cannot paginate."
    ),
)
async def test_list_reports_next_page_when_more_weeks_exist(admin_client, student_client):
    import json

    await create_week(admin_client, week_number=1)
    await create_week(admin_client, week_number=2, start_date="2026-10-20T00:00:00+00:00")
    res = await student_client.get("/user/weeks/", params={"query": json.dumps({"limit": 1})})
    assert res.status_code == 200
    assert len(res.json()["data"]) == 1
    assert res.json()["next_page"] is True
