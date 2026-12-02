from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from business.services.announcementService import AnnouncementService
from tests.unit.helpers import fail, ok


@pytest.fixture
def repos():
    return SimpleNamespace(ann=AsyncMock(), subject=AsyncMock())


@pytest.fixture
def svc(repos, mock_logger, mock_helper):
    user = SimpleNamespace(id=7, faculty_id=1, department_id=2, year_id=3)
    mock_helper.get_logged_in_user = AsyncMock(return_value=ok(user))
    mock_helper.get_logged_in_user_permissions = AsyncMock(return_value=ok(["View Announcements"]))
    mock_helper.verify_restricted_access = AsyncMock(return_value=ok(True))
    mock_helper.create_attachment = AsyncMock(return_value=ok(SimpleNamespace(id=1)))
    mock_helper.update_attachment = AsyncMock(return_value=ok(None))
    mock_helper.delete_attachment = AsyncMock(return_value=ok(None))
    mock_helper.send_notification = AsyncMock(return_value=ok(None))
    return AnnouncementService(repos.ann, repos.subject, mock_logger, mock_helper)


def dto(**kw):
    base = dict(
        id=1,
        title="T",
        content="c",
        date=None,
        subject_id=None,
        faculty_id=None,
        department_id=None,
        year_id=None,
        details=None,
        author_id=None,
    )
    base.update(kw)
    return SimpleNamespace(**base)


class Att:
    def __init__(self, url, is_file):
        self.url, self.is_file, self.details = url, is_file, {}


def ann(id=1, author_id=7, attachments=None):
    return SimpleNamespace(
        id=id,
        title="T",
        author_id=author_id,
        subject_id=None,
        attachments=attachments or set(),
        content=None,
        date=None,
        faculty_id=None,
        department_id=None,
        year_id=None,
        details=None,
    )


# ---------- basics ----------
async def test_transactions_and_finds(svc, repos):
    await svc.begin_transaction()
    await svc.commit_transaction()
    await svc.rollback_transaction()
    repos.ann.begin_transaction.assert_awaited_once()
    repos.ann.find_one.return_value = ok(ann())
    assert (await svc.find_one()).success
    repos.ann.find_one.return_value = fail(404, "n")
    assert (await svc.find_one()).code == 404
    repos.ann.find_one.side_effect = RuntimeError
    assert (await svc.find_one()).code == 500
    repos.ann.find.return_value = ok([ann()], next_page=True)
    assert (await svc.find()).next_page is True
    repos.ann.find.return_value = fail(400, "b")
    assert (await svc.find()).code == 400
    repos.ann.find.side_effect = RuntimeError
    assert (await svc.find()).code == 500


# ---------- create ----------
def prime_create(repos, existing=None):
    repos.ann.find_one.return_value = ok(existing)
    repos.subject.find_one.return_value = ok(SimpleNamespace(name="CS"))
    repos.ann.create.side_effect = lambda d: ok(
        SimpleNamespace(id=10, title=d.title, subject_id=d.subject_id)
    )


async def test_create_defaults_scope_from_user(svc, repos, mock_helper):
    prime_create(repos)
    d = dto()
    res = await svc.create(d)
    assert res.success and res.code == 201
    assert (d.author_id, d.faculty_id, d.department_id, d.year_id) == (7, 1, 2, 3)
    args = mock_helper.send_notification.await_args
    assert args.args[2] == "New announcement 'T' has been created."
    assert args.args[3] == "/user/announcements/10"


async def test_create_explicit_scope_wins_and_names_subject(svc, repos, mock_helper):
    prime_create(repos)
    d = dto(faculty_id=9, subject_id=4)
    assert (await svc.create(d)).success
    assert d.faculty_id == 9
    assert "for subject CS" in mock_helper.send_notification.await_args.args[2]
    assert mock_helper.verify_restricted_access.await_args.kwargs["subject_id"] == 4


async def test_create_login_failures(svc, repos, mock_helper):
    mock_helper.get_logged_in_user.return_value = fail(401, "x")
    assert (await svc.create(dto())).code == 500
    mock_helper.get_logged_in_user.return_value = ok(None)
    assert (await svc.create(dto())).code == 500


async def test_create_duplicate_and_lookup_failure(svc, repos):
    prime_create(repos, existing=ann())
    assert (await svc.create(dto())).code == 400
    repos.ann.find_one.return_value = fail(500, "l")
    assert (await svc.create(dto())).message == "l"


async def test_create_subject_missing_or_failing(svc, repos):
    prime_create(repos)
    repos.subject.find_one.return_value = ok(None)
    assert (await svc.create(dto(subject_id=4))).code == 404
    repos.subject.find_one.return_value = fail(500, "s")
    assert (await svc.create(dto(subject_id=4))).message == "s"


async def test_create_access_denied(svc, repos, mock_helper):
    prime_create(repos)
    mock_helper.verify_restricted_access.return_value = fail(403, "no")
    assert (await svc.create(dto())).code == 403
    repos.ann.create.assert_not_called()


async def test_create_repo_failure_and_empty(svc, repos):
    prime_create(repos)
    repos.ann.create.side_effect = None
    repos.ann.create.return_value = fail(409, "c")
    assert (await svc.create(dto())).code == 409
    repos.ann.create.return_value = ok(None)
    assert (await svc.create(dto())).code == 500


async def test_create_attachments_from_details(svc, repos, mock_helper):
    prime_create(repos)
    d = dto(details={"k": 1, "urls": ["u1"], "links": [{"title": "T1", "url": "l1"}, {"url": "l2"}]})
    assert (await svc.create(d)).success
    assert d.details == {"k": 1}
    calls = mock_helper.create_attachment.await_args_list
    assert [c.kwargs["is_file"] for c in calls] == [True, False, False]
    assert [c.kwargs.get("link_title") for c in calls] == [None, "T1", "Untitled Link"]
    assert all(c.kwargs["source_name"] == "announcement_id" for c in calls)


@pytest.mark.parametrize("details", [{"urls": ["u"]}, {"links": [{"url": "u"}]}])
async def test_create_attachment_failures_stop_before_notification(svc, repos, mock_helper, details):
    prime_create(repos)
    mock_helper.create_attachment.return_value = fail(422, "att")
    res = await svc.create(dto(details=dict(details)))
    assert res.code == 422
    mock_helper.create_attachment.return_value = ok(None)
    res = await svc.create(dto(details=dict(details)))
    assert res.code == 400
    mock_helper.send_notification.assert_not_called()


async def test_create_exception_is_500(svc, repos):
    repos.ann.find_one.side_effect = RuntimeError
    assert (await svc.create(dto())).code == 500


# ---------- update ----------
def prime_update(repos, target=None, existing=None):
    repos.ann.find_one.side_effect = [ok(target or ann()), ok(existing)]
    repos.subject.find_one.return_value = ok(SimpleNamespace(name="CS"))
    repos.ann.update.side_effect = lambda t: ok(t)


async def test_update_not_found_and_lookup_failures(svc, repos):
    repos.ann.find_one.return_value = ok(None)
    assert (await svc.update(dto())).code == 404
    repos.ann.find_one.return_value = fail(500, "t")
    assert (await svc.update(dto())).message == "t"
    repos.ann.find_one.side_effect = [ok(ann()), fail(500, "e")]
    assert (await svc.update(dto())).message == "e"


async def test_update_login_failures(svc, repos, mock_helper):
    prime_update(repos)
    mock_helper.get_logged_in_user.return_value = fail(500, "x")
    assert (await svc.update(dto())).code == 500
    prime_update(repos)
    mock_helper.get_logged_in_user.return_value = ok(None)
    assert (await svc.update(dto())).code == 500


async def test_update_subject_missing_or_failing(svc, repos):
    prime_update(repos)
    repos.subject.find_one.return_value = ok(None)
    assert (await svc.update(dto(subject_id=4))).code == 404
    prime_update(repos)
    repos.subject.find_one.return_value = fail(500, "s")
    assert (await svc.update(dto(subject_id=4))).message == "s"


async def test_update_title_clash_with_other(svc, repos):
    prime_update(repos, existing=ann(id=99))
    assert (await svc.update(dto())).code == 400
    prime_update(repos, existing=ann(id=1))
    assert (await svc.update(dto())).success


async def test_update_access_and_permission_failures(svc, repos, mock_helper):
    prime_update(repos)
    mock_helper.verify_restricted_access.return_value = fail(403, "x")
    assert (await svc.update(dto())).code == 403
    mock_helper.verify_restricted_access.return_value = ok(True)
    prime_update(repos)
    mock_helper.get_logged_in_user_permissions.return_value = fail(500, "p")
    assert (await svc.update(dto())).code == 500
    prime_update(repos)
    mock_helper.get_logged_in_user_permissions.return_value = ok([])
    assert (await svc.update(dto())).code == 500


async def test_update_only_author_or_manage_all(svc, repos, mock_helper):
    prime_update(repos, target=ann(author_id=99))
    assert (await svc.update(dto())).code == 403
    repos.ann.update.assert_not_called()
    prime_update(repos, target=ann(author_id=99))
    mock_helper.get_logged_in_user_permissions.return_value = ok(["Manage All Announcements"])
    assert (await svc.update(dto())).success


async def test_update_applies_fields_and_notifies(svc, repos, mock_helper):
    target = ann()
    prime_update(repos, target=target)
    d = dto(title="New", content="body", subject_id=4)
    res = await svc.update(d)
    assert res.success and res.code == 200
    assert (target.title, target.content, target.subject_id) == ("New", "body", 4)
    assert (target.faculty_id, target.department_id, target.year_id) == (1, 2, 3)
    msg = mock_helper.send_notification.await_args.args[2]
    assert msg == "Announcement 'New' has been updated for subject CS."


async def test_update_repo_failure_and_empty(svc, repos):
    prime_update(repos)
    repos.ann.update.side_effect = None
    repos.ann.update.return_value = fail(409, "u")
    assert (await svc.update(dto())).code == 409
    prime_update(repos)
    repos.ann.update.side_effect = None
    repos.ann.update.return_value = ok(None)
    assert (await svc.update(dto())).code == 500


async def test_update_syncs_attachments(svc, repos, mock_helper):
    keep_f, drop_f = Att("keep", True), Att("drop", True)
    keep_l, drop_l = Att("lk", False), Att("ld", False)
    prime_update(repos, target=ann(attachments={keep_f, drop_f, keep_l, drop_l}))
    d = dto(details={"urls": ["keep", "new"], "links": [{"url": "lk", "name": "Ren"}, {"url": "ln"}]})
    assert (await svc.update(d)).success
    deleted = {c.kwargs["attachment"] for c in mock_helper.delete_attachment.await_args_list}
    assert deleted == {drop_f, drop_l}
    created = [(c.kwargs["is_file"], c.kwargs["url"]) for c in mock_helper.create_attachment.await_args_list]
    assert created == [(True, "new"), (False, "ln")]
    assert keep_l.details["link_title"] == "Ren"
    mock_helper.update_attachment.assert_awaited_once()


@pytest.mark.parametrize(
    "details", [{"urls": ["u"]}, {"links": [{"url": "u"}]}], ids=["url", "link"]
)
async def test_update_new_attachment_failures(svc, repos, mock_helper, details):
    prime_update(repos)
    mock_helper.create_attachment.return_value = fail(422, "a")
    assert (await svc.update(dto(details=dict(details)))).code == 422
    prime_update(repos)
    mock_helper.create_attachment.return_value = ok(None)
    assert (await svc.update(dto(details=dict(details)))).code == 500
    mock_helper.send_notification.assert_not_called()


async def test_update_existing_link_update_failure(svc, repos, mock_helper):
    prime_update(repos, target=ann(attachments={Att("l", False)}))
    mock_helper.update_attachment.return_value = fail(500, "ua")
    assert (await svc.update(dto(details={"links": [{"url": "l"}]}))).message == "ua"


async def test_update_exception_is_500(svc, repos):
    repos.ann.find_one.side_effect = RuntimeError
    assert (await svc.update(dto())).code == 500


# ---------- delete ----------
async def test_delete_precondition_failures(svc, repos, mock_helper):
    repos.ann.find_one.return_value = ok(None)
    assert (await svc.delete(dto())).code == 404
    repos.ann.find_one.return_value = fail(500, "t")
    assert (await svc.delete(dto())).message == "t"

    repos.ann.find_one.return_value = ok(ann())
    mock_helper.get_logged_in_user.return_value = fail(500, "u")
    assert (await svc.delete(dto())).code == 500
    mock_helper.get_logged_in_user.return_value = ok(None)
    assert (await svc.delete(dto())).code == 500
    mock_helper.get_logged_in_user.return_value = ok(SimpleNamespace(id=7))
    mock_helper.verify_restricted_access.return_value = fail(403, "x")
    assert (await svc.delete(dto())).code == 403
    mock_helper.verify_restricted_access.return_value = ok(True)
    mock_helper.get_logged_in_user_permissions.return_value = fail(500, "p")
    assert (await svc.delete(dto())).code == 500
    mock_helper.get_logged_in_user_permissions.return_value = ok([])
    assert (await svc.delete(dto())).code == 500


async def test_delete_only_author_or_manage_all(svc, repos, mock_helper):
    repos.ann.find_one.return_value = ok(ann(author_id=99))
    assert (await svc.delete(dto())).code == 403
    repos.ann.delete.assert_not_called()
    mock_helper.get_logged_in_user_permissions.return_value = ok(["Manage All Announcements"])
    repos.ann.delete.return_value = ok(None)
    assert (await svc.delete(dto())).success


async def test_delete_cleans_attachments_only_after_row_removed(svc, repos, mock_helper):
    repos.ann.find_one.return_value = ok(ann(attachments={Att("a", True), Att("b", False)}))
    repos.ann.delete.return_value = fail(409, "d")
    assert (await svc.delete(dto())).code == 409
    mock_helper.delete_attachment.assert_not_called()
    repos.ann.delete.return_value = ok(None)
    assert (await svc.delete(dto())).success
    assert mock_helper.delete_attachment.await_count == 2


async def test_delete_exception_is_500(svc, repos):
    repos.ann.find_one.side_effect = RuntimeError
    assert (await svc.delete(dto())).code == 500
