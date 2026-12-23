"""Event organizers and events (with student registration)."""

from datetime import timedelta

import pytest

from core.utils.timezoneHandler import TimezoneHandler


def future(days=10):
    return (TimezoneHandler.now("UTC") + timedelta(days=days)).isoformat()


async def make_organizer(client, name="Robotics Club"):
    res = await client.post("/admin/event-organizers/", json={"name": name})
    assert res.status_code == 201, res.text
    return res.json()["data"]


def event_body(organizer_id, **over):
    data = {
        "title": "Hack Night",
        "start_date": future(),
        "price": 0,
        "location_type": "Online",
        "location": "https://meet.example.com/hack",
        "event_organizer_id": organizer_id,
    }
    data.update(over)
    return data


async def make_event(client, organizer_id, **over):
    res = await client.post("/admin/events/", json=event_body(organizer_id, **over))
    assert res.status_code == 201, res.text
    return res.json()["data"]


# ================= event organizers =================
@pytest.mark.parametrize(
    "method,path",
    [
        ("GET", "/user/event-organizers/"),
        ("GET", "/admin/event-organizers/"),
        ("POST", "/admin/event-organizers/"),
        ("PATCH", "/admin/event-organizers/1"),
        ("DELETE", "/admin/event-organizers/1"),
        ("GET", "/user/events/"),
        ("POST", "/admin/events/"),
        ("POST", "/user/events/register"),
    ],
)
async def test_anonymous_requests_are_rejected(anon_client, method, path):
    assert (await anon_client.request(method, path, json={})).status_code == 401


async def test_organizer_crud_round_trip(admin_client, student_client):
    org = await make_organizer(admin_client)
    assert (await admin_client.post("/admin/event-organizers/", json={"name": "robotics club"})).status_code in (400, 409)

    seen = await student_client.get(f"/user/event-organizers/{org['id']}")
    assert seen.status_code == 200 and seen.json()["data"]["name"] == "Robotics Club"

    upd = await admin_client.patch(f"/admin/event-organizers/{org['id']}", json={"name": "AI Society"})
    assert upd.status_code == 200 and upd.json()["data"]["name"] == "AI Society"

    assert (await admin_client.delete(f"/admin/event-organizers/{org['id']}")).status_code == 200
    assert (await admin_client.get(f"/admin/event-organizers/{org['id']}")).status_code == 404


async def test_organizer_missing_ids_are_404(admin_client):
    assert (await admin_client.get("/admin/event-organizers/9999")).status_code == 404
    assert (await admin_client.patch("/admin/event-organizers/9999", json={"name": "x"})).status_code == 404
    assert (await admin_client.delete("/admin/event-organizers/9999")).status_code == 404


async def test_organizer_requires_name_and_permission(admin_client, student_client):
    assert (await admin_client.post("/admin/event-organizers/", json={})).status_code in (400, 422)
    assert (await student_client.post("/admin/event-organizers/", json={"name": "x"})).status_code == 403


async def test_organizer_with_events_cannot_be_deleted(admin_client):
    org = await make_organizer(admin_client)
    await make_event(admin_client, org["id"])
    res = await admin_client.delete(f"/admin/event-organizers/{org['id']}")
    assert res.status_code in (400, 409)


# ================= events =================
async def test_admin_creates_event_and_student_reads_it(admin_client, student_client):
    org = await make_organizer(admin_client)
    event = await make_event(admin_client, org["id"])
    res = await student_client.get(f"/user/events/{event['id']}")
    assert res.status_code == 200 and res.json()["data"]["title"] == "Hack Night"
    assert event["id"] in [e["id"] for e in (await student_client.get("/user/events/")).json()["data"]]


async def test_duplicate_event_title_is_rejected(admin_client):
    org = await make_organizer(admin_client)
    await make_event(admin_client, org["id"])
    res = await admin_client.post("/admin/events/", json=event_body(org["id"], title="hack night"))
    assert res.status_code in (400, 409)


async def test_event_with_unknown_organizer_is_404(admin_client):
    res = await admin_client.post("/admin/events/", json=event_body(9999))
    assert res.status_code == 404


@pytest.mark.parametrize("override", [{"location_type": "Mars"}, {"price": "free"}, {"start_date": "soon"}])
async def test_event_validates_fields(admin_client, override):
    org = await make_organizer(admin_client)
    res = await admin_client.post("/admin/events/", json=event_body(org["id"], **override))
    assert res.status_code in (400, 422)


async def test_student_cannot_create_update_or_delete_events(admin_client, student_client):
    org = await make_organizer(admin_client)
    event = await make_event(admin_client, org["id"])
    assert (await student_client.post("/admin/events/", json=event_body(org["id"]))).status_code == 403
    assert (await student_client.patch(f"/admin/events/{event['id']}", json=event_body(org["id"]))).status_code == 403
    assert (await student_client.delete(f"/admin/events/{event['id']}")).status_code == 403


async def test_admin_updates_and_deletes_event(admin_client):
    org = await make_organizer(admin_client)
    event = await make_event(admin_client, org["id"])
    upd = await admin_client.patch(f"/admin/events/{event['id']}", json=event_body(org["id"], title="Hack Day"))
    assert upd.status_code == 200 and upd.json()["data"]["title"] == "Hack Day"
    assert (await admin_client.delete(f"/admin/events/{event['id']}")).status_code == 200
    assert (await admin_client.get(f"/admin/events/{event['id']}")).status_code == 404


async def test_update_and_delete_missing_event_is_404(admin_client):
    org = await make_organizer(admin_client)
    assert (await admin_client.patch("/admin/events/9999", json=event_body(org["id"]))).status_code == 404
    assert (await admin_client.delete("/admin/events/9999")).status_code == 404


# ================= registration =================
async def test_student_registers_and_unregisters_for_event(admin_client, student_client):
    org = await make_organizer(admin_client)
    event = await make_event(admin_client, org["id"])
    reg = await student_client.post("/user/events/register", json={"event_id": event["id"]})
    assert reg.status_code in (200, 201), reg.text
    again = await student_client.post("/user/events/register", json={"event_id": event["id"]})
    assert again.status_code in (400, 409)
    unreg = await student_client.post("/user/events/unregister", json={"event_id": event["id"]})
    assert unreg.status_code == 200, unreg.text


async def test_register_for_unknown_event_is_404(student_client):
    assert (await student_client.post("/user/events/register", json={"event_id": 9999})).status_code == 404


async def test_unregister_when_not_registered_is_rejected(admin_client, student_client):
    org = await make_organizer(admin_client)
    event = await make_event(admin_client, org["id"])
    res = await student_client.post("/user/events/unregister", json={"event_id": event["id"]})
    assert res.status_code in (400, 404)
