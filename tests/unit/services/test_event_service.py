from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from business.services.eventService import EventService
from core.utils.timezoneHandler import TimezoneHandler
from tests.unit.helpers import fail, ok

ONLINE_OK = "https://meet.example.com/room"
ONLINE_BAD = "not a url"


@pytest.fixture
def repos():
    return SimpleNamespace(event=AsyncMock(), user_event=AsyncMock(), organizer=AsyncMock())


@pytest.fixture
def svc(repos, mock_logger, mock_helper):
    mock_helper.get_logged_in_user = AsyncMock(return_value=ok(SimpleNamespace(id=7)))
    mock_helper.get_logged_in_user_permissions = AsyncMock(return_value=ok(["View Events"]))
    mock_helper.verify_restricted_access = AsyncMock(return_value=ok(True))
    mock_helper.create_attachment = AsyncMock(return_value=ok(SimpleNamespace(id=55)))
    mock_helper.update_attachment = AsyncMock(return_value=ok(None))
    mock_helper.delete_attachment = AsyncMock(return_value=ok(None))
    mock_helper.send_notification = AsyncMock(return_value=ok(None))
    return EventService(repos.event, repos.user_event, repos.organizer, mock_logger, mock_helper)


def future(days=2):
    return TimezoneHandler.now() + timedelta(days=days)


def dto(**kw):
    base = dict(
        id=1,
        title="Hack",
        start_date=future(2),
        end_date=future(3),
        price=None,
        location_type="Onsite",
        location="Hall",
        details=None,
        faculty_id=1,
        department_id=2,
        year_id=3,
        event_organizer_id=4,
        author_id=None,
    )
    base.update(kw)
    return SimpleNamespace(**base)


class Att:
    def __init__(self, url, is_file=True, id=1):
        self.url, self.is_file, self.id, self.details = url, is_file, id, {}


def event(id=1, author_id=7, start=None, logo=None, attachments=None):
    return SimpleNamespace(
        id=id,
        title="Hack",
        author_id=author_id,
        start_date=start or future(),
        faculty_id=1,
        department_id=2,
        year_id=3,
        logo=logo,
        logo_id=None,
        attachments=attachments if attachments is not None else [],
    )


# ---------- basics ----------
async def test_transactions_and_finds(svc, repos):
    await svc.begin_transaction()
    await svc.commit_transaction()
    await svc.rollback_transaction()
    repos.event.begin_transaction.assert_awaited_once()
    repos.event.find_one.return_value = ok(event())
    assert (await svc.find_one()).success
    repos.event.find_one.return_value = fail(404, "n")
    assert (await svc.find_one()).code == 404
    repos.event.find_one.side_effect = RuntimeError
    assert (await svc.find_one()).code == 500
    repos.event.find.return_value = ok([event()])
    assert (await svc.find()).success
    repos.event.find.return_value = fail(400, "b")
    assert (await svc.find()).code == 400
    repos.event.find.side_effect = RuntimeError
    assert (await svc.find()).code == 500


# ---------- create ----------
def prime_create(repos, existing=None):
    repos.organizer.find_one.return_value = ok(SimpleNamespace(id=4))
    repos.event.find_one.return_value = ok(existing)
    repos.event.create.side_effect = lambda d: ok(
        SimpleNamespace(id=10, title=d.title, faculty_id=1, department_id=2, year_id=3, logo_id=None)
    )
    repos.event.update.side_effect = lambda e, *a: ok(e)


async def test_create_success_and_notification(svc, repos, mock_helper):
    prime_create(repos)
    d = dto()
    res = await svc.create(d)
    assert res.success and res.code == 201
    assert d.author_id == 7
    args = mock_helper.send_notification.await_args
    assert args.args[2] == "New Event 'Hack' has been posted."
    assert args.args[3] == "/user/events/10"
    assert args.kwargs["year_id"] == 3


async def test_create_access_and_organizer_checks(svc, repos, mock_helper):
    prime_create(repos)
    mock_helper.verify_restricted_access.return_value = fail(404, "x")
    assert (await svc.create(dto())).code == 403
    mock_helper.verify_restricted_access.return_value = ok(True)
    repos.organizer.find_one.return_value = ok(None)
    assert (await svc.create(dto())).code == 404
    repos.organizer.find_one.return_value = fail(500, "o")
    assert (await svc.create(dto())).message == "o"
    repos.event.create.assert_not_called()


async def test_create_login_failures(svc, repos, mock_helper):
    prime_create(repos)
    mock_helper.get_logged_in_user.return_value = fail(401, "x")
    assert (await svc.create(dto())).code == 500
    mock_helper.get_logged_in_user.return_value = ok(None)
    assert (await svc.create(dto())).code == 500


async def test_create_online_location_must_be_valid_url(svc, repos):
    prime_create(repos)
    assert (await svc.create(dto(location_type="Online", location=ONLINE_BAD))).code == 400
    assert (await svc.create(dto(location_type="Online", location=ONLINE_OK))).success
    # on-site locations are free text
    assert (await svc.create(dto(location_type="Onsite", location=ONLINE_BAD))).success


async def test_create_end_must_follow_start(svc, repos):
    prime_create(repos)
    start = future(2)
    assert (await svc.create(dto(start_date=start, end_date=start))).code == 400
    assert (await svc.create(dto(start_date=start, end_date=start - timedelta(hours=1)))).code == 400
    assert (await svc.create(dto(end_date=None))).success


async def test_create_duplicate_title(svc, repos):
    prime_create(repos, existing=event())
    assert (await svc.create(dto())).code == 400
    repos.event.find_one.return_value = fail(500, "d")
    assert (await svc.create(dto())).message == "d"


async def test_create_repo_failure_and_empty(svc, repos):
    prime_create(repos)
    repos.event.create.side_effect = None
    repos.event.create.return_value = fail(409, "c")
    assert (await svc.create(dto())).code == 409
    repos.event.create.return_value = ok(None)
    assert (await svc.create(dto())).code == 500


async def test_create_logo_url_creates_attachment_and_sets_logo_id(svc, repos, mock_helper):
    prime_create(repos)
    d = dto(details={"url": "https://drive/logo", "keep": 1})
    assert (await svc.create(d)).success
    assert d.details == {"keep": 1}
    call = mock_helper.create_attachment.await_args
    assert call.kwargs["source_name"] == "event_logo_id"
    updated = repos.event.update.await_args
    assert updated.args[0].logo_id == 55 and updated.args[1] == ["logo_id"]


async def test_create_logo_failures(svc, repos, mock_helper):
    d = lambda: dto(details={"url": "u"})
    prime_create(repos)
    mock_helper.create_attachment.return_value = fail(422, "a")
    assert (await svc.create(d())).code == 422
    mock_helper.create_attachment.return_value = ok(None)
    assert (await svc.create(d())).code == 500
    mock_helper.create_attachment.return_value = ok(SimpleNamespace(id=1))
    repos.event.update.side_effect = None
    repos.event.update.return_value = fail(409, "u")
    assert (await svc.create(d())).code == 409
    repos.event.update.return_value = ok(None)
    assert (await svc.create(d())).code == 500


async def test_create_extra_attachments(svc, repos, mock_helper):
    prime_create(repos)
    d = dto(details={"urls": ["f1"], "links": [{"name": "N", "url": "l1"}, {"url": "l2"}]})
    assert (await svc.create(d)).success
    calls = mock_helper.create_attachment.await_args_list
    assert [(c.kwargs["is_file"], c.kwargs["source_name"]) for c in calls] == [(True, "event_id"), (False, "event_id"), (False, "event_id")]
    assert [c.kwargs.get("link_title") for c in calls] == [None, "N", "Untitled Link"]


@pytest.mark.parametrize("details", [{"urls": ["u"]}, {"links": [{"url": "u"}]}])
async def test_create_extra_attachment_failures(svc, repos, mock_helper, details):
    prime_create(repos)
    mock_helper.create_attachment.return_value = fail(422, "a")
    assert (await svc.create(dto(details=dict(details)))).code == 422
    mock_helper.create_attachment.return_value = ok(None)
    assert (await svc.create(dto(details=dict(details)))).code == 500
    mock_helper.send_notification.assert_not_called()


async def test_create_exception_is_500(svc, repos):
    repos.event.find_one.side_effect = RuntimeError
    repos.organizer.find_one.side_effect = RuntimeError
    assert (await svc.create(dto())).code == 500


# ---------- update ----------
def prime_update(repos, target=None, existing=None):
    repos.event.find_one.side_effect = [ok(target or event()), ok(existing)]
    repos.organizer.find_one.return_value = ok(SimpleNamespace(id=4))
    repos.event.update.side_effect = lambda e, *a: ok(e)


async def test_update_not_found_and_failures(svc, repos):
    repos.event.find_one.return_value = ok(None)
    assert (await svc.update(dto())).code == 404
    repos.event.find_one.return_value = fail(500, "t")
    assert (await svc.update(dto())).message == "t"


async def test_update_access_checked_for_old_and_new_scope(svc, repos, mock_helper):
    prime_update(repos)
    mock_helper.verify_restricted_access.return_value = fail(403, "old")
    assert (await svc.update(dto())).code == 403
    prime_update(repos)
    mock_helper.verify_restricted_access.side_effect = [ok(True), fail(403, "new")]
    assert (await svc.update(dto())).code == 403
    repos.event.update.assert_not_called()


async def test_update_organizer_login_and_permission_failures(svc, repos, mock_helper):
    prime_update(repos)
    repos.organizer.find_one.return_value = ok(None)
    assert (await svc.update(dto())).code == 404
    repos.organizer.find_one.return_value = fail(500, "o")
    prime_update(repos)
    repos.organizer.find_one.return_value = fail(500, "o")
    assert (await svc.update(dto())).message == "o"

    for bad in (fail(401, "x"), ok(None)):
        prime_update(repos)
        mock_helper.get_logged_in_user.return_value = bad
        assert (await svc.update(dto())).code == 500
    mock_helper.get_logged_in_user.return_value = ok(SimpleNamespace(id=7))
    for bad in (fail(500, "p"), ok([])):
        prime_update(repos)
        mock_helper.get_logged_in_user_permissions.return_value = bad
        assert (await svc.update(dto())).code == 500


async def test_update_only_author_or_manage_all(svc, repos, mock_helper):
    prime_update(repos, target=event(author_id=99))
    assert (await svc.update(dto())).code == 403
    prime_update(repos, target=event(author_id=99))
    mock_helper.get_logged_in_user_permissions.return_value = ok(["Manage All Events"])
    assert (await svc.update(dto())).success


async def test_update_validations(svc, repos):
    start = future(2)
    prime_update(repos)
    assert (await svc.update(dto(start_date=start, end_date=start))).code == 400
    prime_update(repos)
    assert (await svc.update(dto(location_type="Online", location=ONLINE_BAD))).code == 400
    prime_update(repos, existing=event(id=99))
    assert (await svc.update(dto())).code == 400
    prime_update(repos, existing=event(id=1))
    assert (await svc.update(dto())).success


async def test_update_applies_fields_and_notifies(svc, repos, mock_helper):
    target = event()
    prime_update(repos, target=target)
    assert (await svc.update(dto(title="New", price=5))).success
    assert (target.title, target.price, target.event_organizer_id) == ("New", 5, 4)
    assert target.author_id == 7
    assert mock_helper.send_notification.await_args.args[3] == "/user/events/1"


async def test_update_repo_failure_and_empty(svc, repos):
    prime_update(repos)
    repos.event.update.side_effect = None
    repos.event.update.return_value = fail(409, "u")
    assert (await svc.update(dto())).code == 409
    prime_update(repos)
    repos.event.update.side_effect = None
    repos.event.update.return_value = ok(None)
    assert (await svc.update(dto())).code == 500


async def test_update_removes_logo_when_url_dropped(svc, repos, mock_helper):
    logo = Att("old")
    prime_update(repos, target=event(logo=logo))
    assert (await svc.update(dto())).success
    mock_helper.delete_attachment.assert_awaited_once_with(attachment=logo)
    mock_helper.create_attachment.assert_not_called()


async def test_update_replaces_logo_when_url_changes(svc, repos, mock_helper):
    logo = Att("old")
    prime_update(repos, target=event(logo=logo))
    assert (await svc.update(dto(details={"url": "new"}))).success
    mock_helper.delete_attachment.assert_awaited_once_with(attachment=logo)
    assert mock_helper.create_attachment.await_args.kwargs["source_name"] == "event_logo_id"
    assert repos.event.update.await_args.args[1] == ["logo_id"]


async def test_update_keeps_logo_when_url_unchanged(svc, repos, mock_helper):
    prime_update(repos, target=event(logo=Att("same")))
    assert (await svc.update(dto(details={"url": "same"}))).success
    mock_helper.delete_attachment.assert_not_called()
    mock_helper.create_attachment.assert_not_called()


async def test_update_adds_first_logo(svc, repos, mock_helper):
    prime_update(repos, target=event(logo=None))
    assert (await svc.update(dto(details={"url": "new"}))).success
    mock_helper.delete_attachment.assert_not_called()
    mock_helper.create_attachment.assert_awaited_once()


async def test_update_logo_failures(svc, repos, mock_helper):
    prime_update(repos)
    mock_helper.create_attachment.return_value = fail(422, "a")
    assert (await svc.update(dto(details={"url": "n"}))).code == 422
    prime_update(repos)
    mock_helper.create_attachment.return_value = ok(None)
    assert (await svc.update(dto(details={"url": "n"}))).code == 500
    mock_helper.create_attachment.return_value = ok(SimpleNamespace(id=1))
    prime_update(repos)
    repos.event.update.side_effect = [ok(event()), fail(409, "l")]
    assert (await svc.update(dto(details={"url": "n"}))).code == 409
    prime_update(repos)
    repos.event.update.side_effect = [ok(event()), ok(None)]
    assert (await svc.update(dto(details={"url": "n"}))).code == 500


async def test_update_syncs_attachments(svc, repos, mock_helper):
    keep_f, drop_f, keep_l, drop_l = Att("k"), Att("d"), Att("lk", False), Att("ld", False)
    prime_update(repos, target=event(attachments=[keep_f, drop_f, keep_l, drop_l]))
    d = dto(details={"urls": ["k", "new"], "links": [{"url": "lk", "title": "Ren"}, {"url": "ln"}]})
    assert (await svc.update(d)).success
    deleted = {c.kwargs["attachment"] for c in mock_helper.delete_attachment.await_args_list}
    assert deleted == {drop_f, drop_l}
    created = [(c.kwargs["is_file"], c.kwargs["url"]) for c in mock_helper.create_attachment.await_args_list]
    assert created == [(True, "new"), (False, "ln")]
    assert keep_l.details["link_title"] == "Ren"


@pytest.mark.parametrize("details", [{"urls": ["u"]}, {"links": [{"url": "u"}]}], ids=["url", "link"])
async def test_update_attachment_failures(svc, repos, mock_helper, details):
    prime_update(repos)
    mock_helper.create_attachment.return_value = fail(422, "a")
    assert (await svc.update(dto(details=dict(details)))).code == 422
    prime_update(repos)
    mock_helper.create_attachment.return_value = ok(None)
    assert (await svc.update(dto(details=dict(details)))).code == 500


async def test_update_existing_link_update_failure_and_exception(svc, repos, mock_helper):
    prime_update(repos, target=event(attachments=[Att("l", False)]))
    mock_helper.update_attachment.return_value = fail(500, "ua")
    assert (await svc.update(dto(details={"links": [{"url": "l"}]}))).message == "ua"
    repos.event.find_one.side_effect = RuntimeError
    assert (await svc.update(dto())).code == 500


# ---------- delete ----------
async def test_delete_precondition_failures(svc, repos, mock_helper):
    repos.event.find_one.return_value = ok(None)
    assert (await svc.delete(dto())).code == 404
    repos.event.find_one.return_value = fail(500, "t")
    assert (await svc.delete(dto())).message == "t"
    repos.event.find_one.return_value = ok(event())
    mock_helper.verify_restricted_access.return_value = fail(403, "x")
    assert (await svc.delete(dto())).code == 403
    mock_helper.verify_restricted_access.return_value = ok(True)
    for bad in (fail(500, "u"), ok(None)):
        mock_helper.get_logged_in_user.return_value = bad
        assert (await svc.delete(dto())).code == 500
    mock_helper.get_logged_in_user.return_value = ok(SimpleNamespace(id=7))
    for bad in (fail(500, "p"), ok([])):
        mock_helper.get_logged_in_user_permissions.return_value = bad
        assert (await svc.delete(dto())).code == 500


async def test_delete_only_author_or_manage_all(svc, repos, mock_helper):
    repos.event.find_one.return_value = ok(event(author_id=99))
    assert (await svc.delete(dto())).code == 403
    repos.event.delete.assert_not_called()
    mock_helper.get_logged_in_user_permissions.return_value = ok(["Manage All Events"])
    repos.event.delete.return_value = ok(None)
    assert (await svc.delete(dto())).success


async def test_delete_removes_logo_and_attachments_after_row(svc, repos, mock_helper):
    repos.event.find_one.return_value = ok(event(logo=Att("logo"), attachments=[Att("a"), Att("b")]))
    repos.event.delete.return_value = fail(409, "d")
    assert (await svc.delete(dto())).code == 409
    mock_helper.delete_attachment.assert_not_called()
    repos.event.find_one.return_value = ok(event(logo=Att("logo"), attachments=[Att("a"), Att("b")]))
    repos.event.delete.return_value = ok(None)
    assert (await svc.delete(dto())).success
    assert mock_helper.delete_attachment.await_count == 3


async def test_delete_exception_is_500(svc, repos):
    repos.event.find_one.side_effect = RuntimeError
    assert (await svc.delete(dto())).code == 500


# ---------- register / unregister ----------
@pytest.mark.parametrize("method", ["register", "unregister"])
async def test_registration_precondition_failures(svc, repos, mock_helper, method):
    fn = getattr(svc, method)
    mock_helper.get_logged_in_user.return_value = fail(401, "x")
    assert (await fn(1)).code == 401
    mock_helper.get_logged_in_user.return_value = ok(None)
    assert (await fn(1)).code == 401
    mock_helper.get_logged_in_user.return_value = ok(SimpleNamespace(id=7))
    repos.event.find_one.return_value = fail(500, "e")
    assert (await fn(1)).code == 500
    repos.event.find_one.return_value = ok(None)
    assert (await fn(1)).code == 404
    repos.event.find_one.return_value = ok(event(start=future(-1)))
    assert (await fn(1)).code == 400
    repos.event.find_one.return_value = ok(event())
    repos.user_event.find_one.return_value = fail(500, "u")
    assert (await fn(1)).code == 500
    repos.event.find_one.side_effect = RuntimeError
    assert (await fn(1)).code == 500


async def test_register_creates_link(svc, repos):
    repos.event.find_one.return_value = ok(event(id=3))
    repos.user_event.find_one.return_value = ok(None)
    repos.user_event.create.side_effect = lambda r: ok(r)
    assert (await svc.register(3)).success
    link = repos.user_event.create.await_args.args[0]
    assert (link.user_id, link.event_id) == (7, 3)


async def test_register_twice_is_rejected(svc, repos):
    repos.event.find_one.return_value = ok(event())
    repos.user_event.find_one.return_value = ok(SimpleNamespace())
    assert (await svc.register(1)).code == 400
    repos.user_event.create.assert_not_called()


async def test_register_repo_failure_and_empty(svc, repos):
    repos.event.find_one.return_value = ok(event())
    repos.user_event.find_one.return_value = ok(None)
    repos.user_event.create.return_value = fail(409, "c")
    assert (await svc.register(1)).code == 409
    repos.user_event.create.return_value = ok(None)
    assert (await svc.register(1)).code == 500


async def test_unregister_deletes_link(svc, repos):
    repos.event.find_one.return_value = ok(event())
    repos.user_event.find_one.return_value = ok(SimpleNamespace())
    repos.user_event.delete.return_value = ok(None)
    assert (await svc.unregister(1)).success
    repos.user_event.delete.assert_awaited_once()


async def test_unregister_when_not_registered_or_delete_fails(svc, repos):
    repos.event.find_one.return_value = ok(event())
    repos.user_event.find_one.return_value = ok(None)
    assert (await svc.unregister(1)).code == 400
    repos.user_event.find_one.return_value = ok(SimpleNamespace())
    repos.user_event.delete.return_value = fail(409, "d")
    assert (await svc.unregister(1)).code == 409
