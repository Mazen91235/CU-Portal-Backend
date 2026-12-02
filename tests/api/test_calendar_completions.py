"""Calendar (uses the get_calendar stored function) and task completions."""

from datetime import timedelta

import pytest

from core.utils.timezoneHandler import TimezoneHandler


def iso(days):
    return (TimezoneHandler.now("UTC") + timedelta(days=days)).isoformat()


async def make_task(client, seed, name="Lab report", days=3, subject=0):
    res = await client.post(
        "/admin/tasks/",
        json={"name": name, "deadline": iso(days), "subject_id": seed.subject_ids[subject]},
    )
    assert res.status_code == 201, res.text
    return res.json()["data"]


def calendar_params(start=-1, end=10):
    return {"date_from": iso(start), "date_to": iso(end)}


@pytest.mark.parametrize(
    "method,path",
    [
        ("GET", "/user/calendar/"),
        ("GET", "/user/completions/"),
        ("POST", "/user/completions/"),
        ("DELETE", "/user/completions/1"),
    ],
)
async def test_anonymous_requests_are_rejected(anon_client, method, path):
    assert (await anon_client.request(method, path, json={})).status_code == 401


# ---------- calendar ----------
async def test_calendar_lists_registered_subject_tasks_on_their_day(admin_client, student_client, seed):
    task = await make_task(admin_client, seed, days=3)
    res = await student_client.get("/user/calendar/", params=calendar_params())
    assert res.status_code == 200, res.text
    events = res.json()["data"]["events"]
    titles = [t["title"] for day in events.values() for t in day["tasks"]]
    assert "Lab report" in titles
    ids = [t["id"] for day in events.values() for t in day["tasks"]]
    assert task["id"] in ids


async def test_calendar_hides_tasks_of_unregistered_subjects(admin_client, student_client, seed):
    await make_task(admin_client, seed, name="Other course task", subject=1)
    res = await student_client.get("/user/calendar/", params=calendar_params())
    titles = [t["title"] for day in res.json()["data"]["events"].values() for t in day["tasks"]]
    assert "Other course task" not in titles


async def test_calendar_excludes_items_outside_the_range(admin_client, student_client, seed):
    await make_task(admin_client, seed, name="Far away", days=60)
    res = await student_client.get("/user/calendar/", params=calendar_params(-1, 10))
    titles = [t["title"] for day in res.json()["data"]["events"].values() for t in day["tasks"]]
    assert "Far away" not in titles


async def test_calendar_includes_the_users_own_notes(student_client):
    await student_client.post(
        "/user/notes/", json={"title": "Remember", "content": "bring laptop", "date": iso(2)}
    )
    res = await student_client.get("/user/calendar/", params=calendar_params())
    notes = [n["title"] for day in res.json()["data"]["events"].values() for n in day["notes"]]
    assert "Remember" in notes


@pytest.mark.parametrize("params", [{}, {"date_from": "2026-01-01T00:00:00+00:00"}, {"date_to": "2026-01-01T00:00:00+00:00"}])
async def test_calendar_requires_both_dates(student_client, params):
    assert (await student_client.get("/user/calendar/", params=params)).status_code == 422


async def test_calendar_with_empty_range_returns_no_items(student_client):
    res = await student_client.get("/user/calendar/", params=calendar_params(500, 501))
    assert res.status_code == 200
    assert all(not day["tasks"] for day in res.json()["data"]["events"].values())


# ---------- completions ----------
async def test_user_completes_and_uncompletes_a_task(admin_client, student_client, seed):
    task = await make_task(admin_client, seed)
    done = await student_client.post("/user/completions/", json={"task_id": task["id"]})
    assert done.status_code == 201, done.text
    completion_id = done.json()["data"]["id"]

    listed = await student_client.get("/user/completions/")
    assert completion_id in [c["id"] for c in listed.json()["data"]]

    assert (await student_client.delete(f"/user/completions/{completion_id}")).status_code == 200
    after = await student_client.get("/user/completions/")
    assert completion_id not in [c["id"] for c in after.json()["data"]]


async def test_completing_twice_is_rejected(admin_client, student_client, seed):
    task = await make_task(admin_client, seed)
    await student_client.post("/user/completions/", json={"task_id": task["id"]})
    again = await student_client.post("/user/completions/", json={"task_id": task["id"]})
    assert again.status_code in (400, 409)


async def test_completing_unknown_task_is_404(student_client):
    assert (await student_client.post("/user/completions/", json={"task_id": 9999})).status_code == 404


async def test_completion_needs_a_target(student_client):
    assert (await student_client.post("/user/completions/", json={})).status_code in (400, 422)


async def test_completions_are_private_to_each_user(admin_client, student_client, seed):
    task = await make_task(admin_client, seed)
    done = await student_client.post("/user/completions/", json={"task_id": task["id"]})
    completion_id = done.json()["data"]["id"]
    # the admin (also registered in the subject) cannot see or delete the student's completion
    assert completion_id not in [c["id"] for c in (await admin_client.get("/user/completions/")).json()["data"]]
    assert (await admin_client.delete(f"/user/completions/{completion_id}")).status_code in (403, 404)
    assert completion_id in [c["id"] for c in (await student_client.get("/user/completions/")).json()["data"]]


async def test_delete_missing_completion_is_404(student_client):
    assert (await student_client.delete("/user/completions/9999")).status_code == 404
