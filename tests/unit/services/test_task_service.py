from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from business.services.taskService import TaskService
from tests.unit.helpers import fail, ok

BAD_URL = "not a url"


@pytest.fixture
def repos():
    return SimpleNamespace(task=AsyncMock(), subject=AsyncMock())


@pytest.fixture
def svc(repos, mock_logger, mock_helper):
    mock_helper.get_logged_in_user = AsyncMock(return_value=ok(SimpleNamespace(id=7)))
    mock_helper.get_logged_in_user_permissions = AsyncMock(return_value=ok(["View Tasks"]))
    mock_helper.verify_restricted_access = AsyncMock(return_value=ok(True))
    mock_helper.create_attachment = AsyncMock(return_value=ok(SimpleNamespace(id=1)))
    mock_helper.update_attachment = AsyncMock(return_value=ok(None))
    mock_helper.delete_attachment = AsyncMock(return_value=ok(None))
    mock_helper.send_notification = AsyncMock(return_value=ok(None))
    return TaskService(repos.task, repos.subject, mock_logger, mock_helper)


def dto(**kw):
    base = dict(
        id=1,
        name="HW",
        subject_id=3,
        deadline=datetime(2030, 1, 1, 12),
        url=None,
        details=None,
        author_id=None,
        due_date=None,
        task_type=None,
    )
    base.update(kw)
    return SimpleNamespace(**base)


def task(id=1, author_id=7, attachments=None):
    return SimpleNamespace(
        id=id,
        name="HW",
        author_id=author_id,
        subject_id=3,
        attachments=attachments or set(),
        deadline=None,
        due_date=None,
        url=None,
        details=None,
    )


class Att:
    def __init__(self, url, is_file):
        self.url, self.is_file, self.details = url, is_file, {}


def attachment(url, is_file=True):
    return Att(url, is_file)


# ---------- basics ----------
async def test_transactions_delegate(svc, repos):
    await svc.begin_transaction()
    await svc.commit_transaction()
    await svc.rollback_transaction()
    repos.task.begin_transaction.assert_awaited_once()
    repos.task.commit_transaction.assert_awaited_once()
    repos.task.rollback_transaction.assert_awaited_once()


async def test_find_one_and_find_branches(svc, repos):
    repos.task.find_one.return_value = ok(task())
    assert (await svc.find_one()).success
    repos.task.find_one.return_value = fail(404, "n")
    assert (await svc.find_one()).code == 404
    repos.task.find_one.side_effect = RuntimeError
    assert (await svc.find_one()).code == 500
    repos.task.find.return_value = ok([task()], next_page=True)
    assert (await svc.find()).next_page is True
    repos.task.find.return_value = fail(400, "b")
    assert (await svc.find()).code == 400
    repos.task.find.side_effect = RuntimeError
    assert (await svc.find()).code == 500


# ---------- create ----------
def prime_create(repos, existing=None):
    repos.task.find_one.return_value = ok(existing)
    repos.subject.find_one.return_value = ok(SimpleNamespace(name="CS"))
    repos.task.create.side_effect = lambda d: ok(SimpleNamespace(id=10, name=d.name, subject_id=d.subject_id))


async def test_create_success_sets_author_type_and_notifies(svc, repos, mock_helper):
    prime_create(repos)
    d = dto()
    res = await svc.create(d)
    assert res.success and res.code == 201
    assert d.author_id == 7 and d.task_type == "task" and d.due_date is not None
    args = mock_helper.send_notification.await_args
    assert args.args[3] == "/user/tasks/10" and args.kwargs["subject_id"] == 3


async def test_create_without_deadline_has_no_due_date(svc, repos):
    prime_create(repos)
    d = dto(deadline=None)
    assert (await svc.create(d)).success
    assert d.due_date is None


async def test_create_duplicate_name_in_subject(svc, repos):
    prime_create(repos, existing=task())
    assert (await svc.create(dto())).code == 400
    repos.task.create.assert_not_called()


async def test_create_missing_subject_and_lookup_failures(svc, repos):
    repos.task.find_one.return_value = ok(None)
    repos.subject.find_one.return_value = ok(None)
    assert (await svc.create(dto())).code == 404
    repos.subject.find_one.return_value = fail(500, "s")
    assert (await svc.create(dto())).message == "s"
    repos.task.find_one.return_value = fail(500, "t")
    assert (await svc.create(dto())).message == "t"


async def test_create_rejects_bad_submission_url(svc, repos):
    prime_create(repos)
    res = await svc.create(dto(url=BAD_URL))
    assert res.code == 400 and BAD_URL in res.message
    repos.task.create.assert_not_called()


async def test_create_requires_logged_in_user(svc, repos, mock_helper):
    prime_create(repos)
    mock_helper.get_logged_in_user.return_value = fail(401, "x")
    assert (await svc.create(dto())).code == 500
    mock_helper.get_logged_in_user.return_value = ok(None)
    assert (await svc.create(dto())).code == 500


async def test_create_access_denied(svc, repos, mock_helper):
    prime_create(repos)
    mock_helper.verify_restricted_access.return_value = fail(403, "no")
    assert (await svc.create(dto())).code == 403
    repos.task.create.assert_not_called()


async def test_create_repo_failure_and_empty(svc, repos):
    prime_create(repos)
    repos.task.create.side_effect = None
    repos.task.create.return_value = fail(409, "c")
    assert (await svc.create(dto())).code == 409
    repos.task.create.return_value = ok(None)
    assert (await svc.create(dto())).code == 500


async def test_create_extracts_urls_and_links_into_attachments(svc, repos, mock_helper):
    prime_create(repos)
    d = dto(
        details={
            "keep": 1,
            "urls": ["https://drive/a"],
            "links": [{"name": "Site", "url": "https://x.io"}, {"url": "https://y.io"}],
        }
    )
    assert (await svc.create(d)).success
    assert d.details == {"keep": 1}
    calls = mock_helper.create_attachment.await_args_list
    assert [c.kwargs["is_file"] for c in calls] == [True, False, False]
    assert calls[1].kwargs["link_title"] == "Site"
    assert calls[2].kwargs["link_title"] == "Untitled Link"
    assert all(c.kwargs["source_name"] == "task_id" for c in calls)


@pytest.mark.parametrize("details", [{"urls": ["u"]}, {"links": [{"url": "u"}]}])
async def test_create_attachment_failures(svc, repos, mock_helper, details):
    prime_create(repos)
    mock_helper.create_attachment.return_value = fail(422, "att")
    res = await svc.create(dto(details=dict(details)))
    assert res.code == 422 and res.message == "att"
    mock_helper.create_attachment.return_value = ok(None)
    res = await svc.create(dto(details=dict(details)))
    assert res.code == 500
    mock_helper.send_notification.assert_not_called()


async def test_create_exception_is_500(svc, repos):
    repos.task.find_one.side_effect = RuntimeError
    assert (await svc.create(dto())).code == 500


# ---------- update ----------
def prime_update(repos, target=None, existing=None):
    repos.task.find_one.side_effect = [ok(target or task()), ok(existing)]
    repos.subject.find_one.return_value = ok(SimpleNamespace(name="CS"))
    repos.task.update.side_effect = lambda t: ok(t)


async def test_update_not_found_and_lookup_failures(svc, repos):
    repos.task.find_one.return_value = ok(None)
    assert (await svc.update(dto())).code == 404
    repos.task.find_one.return_value = fail(500, "t")
    assert (await svc.update(dto())).message == "t"
    repos.task.find_one.side_effect = [ok(task()), fail(500, "e")]
    assert (await svc.update(dto())).message == "e"


async def test_update_name_clash_with_other_task(svc, repos):
    prime_update(repos, existing=task(id=99))
    assert (await svc.update(dto())).code == 400


async def test_update_missing_subject(svc, repos):
    prime_update(repos)
    repos.subject.find_one.return_value = ok(None)
    assert (await svc.update(dto())).code == 404
    repos.subject.find_one.return_value = fail(500, "s")
    prime_update(repos)
    repos.subject.find_one.return_value = fail(500, "s")
    assert (await svc.update(dto())).message == "s"


async def test_update_login_and_permission_failures(svc, repos, mock_helper):
    prime_update(repos)
    mock_helper.get_logged_in_user.return_value = fail(500, "x")
    assert (await svc.update(dto())).code == 500
    prime_update(repos)
    mock_helper.get_logged_in_user.return_value = ok(None)
    assert (await svc.update(dto())).code == 500
    mock_helper.get_logged_in_user.return_value = ok(SimpleNamespace(id=7))
    prime_update(repos)
    mock_helper.get_logged_in_user_permissions.return_value = fail(500, "p")
    assert (await svc.update(dto())).code == 500
    prime_update(repos)
    mock_helper.get_logged_in_user_permissions.return_value = ok([])
    assert (await svc.update(dto())).code == 500


async def test_update_access_denied(svc, repos, mock_helper):
    prime_update(repos)
    mock_helper.verify_restricted_access.return_value = fail(403, "no")
    assert (await svc.update(dto())).code == 403


async def test_update_only_author_or_manage_all(svc, repos, mock_helper):
    prime_update(repos, target=task(author_id=99))
    res = await svc.update(dto())
    assert res.code == 403
    repos.task.update.assert_not_called()

    prime_update(repos, target=task(author_id=99))
    mock_helper.get_logged_in_user_permissions.return_value = ok(["Manage All Tasks"])
    assert (await svc.update(dto())).success


async def test_update_bad_url(svc, repos):
    prime_update(repos)
    assert (await svc.update(dto(url=BAD_URL))).code == 400


async def test_update_applies_fields_and_notifies(svc, repos, mock_helper):
    target = task()
    prime_update(repos, target=target)
    d = dto(name="New", subject_id=4, url="https://ok.io")
    res = await svc.update(d)
    assert res.success and res.code == 200
    assert (target.name, target.subject_id, target.url) == ("New", 4, "https://ok.io")
    assert target.author_id == 7
    assert mock_helper.send_notification.await_args.args[3] == "/user/tasks/1"


async def test_update_repo_failure_and_empty(svc, repos):
    prime_update(repos)
    repos.task.update.side_effect = None
    repos.task.update.return_value = fail(409, "u")
    assert (await svc.update(dto())).code == 409
    prime_update(repos)
    repos.task.update.side_effect = None
    repos.task.update.return_value = ok(None)
    assert (await svc.update(dto())).code == 500


async def test_update_syncs_attachments(svc, repos, mock_helper):
    keep_file = attachment("https://drive/keep")
    drop_file = attachment("https://drive/drop")
    keep_link = attachment("https://l.io/keep", is_file=False)
    drop_link = attachment("https://l.io/drop", is_file=False)
    prime_update(repos, target=task(attachments={keep_file, drop_file, keep_link, drop_link}))
    d = dto(
        details={
            "urls": ["https://drive/keep", "https://drive/new"],
            "links": [
                {"url": "https://l.io/keep", "name": "Renamed"},
                {"url": "https://l.io/new"},
            ],
        }
    )
    assert (await svc.update(d)).success
    deleted = {c.kwargs["attachment"] for c in mock_helper.delete_attachment.await_args_list}
    assert deleted == {drop_file, drop_link}
    created = [(c.kwargs["is_file"], c.kwargs["url"]) for c in mock_helper.create_attachment.await_args_list]
    assert created == [(True, "https://drive/new"), (False, "https://l.io/new")]
    assert keep_link.details["link_title"] == "Renamed"
    mock_helper.update_attachment.assert_awaited_once()


async def test_update_attachment_failures(svc, repos, mock_helper):
    prime_update(repos)
    mock_helper.create_attachment.return_value = fail(422, "a")
    assert (await svc.update(dto(details={"urls": ["u"]}))).code == 422
    prime_update(repos)
    mock_helper.create_attachment.return_value = ok(None)
    assert (await svc.update(dto(details={"urls": ["u"]}))).code == 500
    prime_update(repos)
    mock_helper.create_attachment.return_value = fail(422, "a")
    assert (await svc.update(dto(details={"links": [{"url": "u"}]}))).code == 422
    prime_update(repos)
    mock_helper.create_attachment.return_value = ok(None)
    assert (await svc.update(dto(details={"links": [{"url": "u"}]}))).code == 500

    link = attachment("l", is_file=False)
    prime_update(repos, target=task(attachments={link}))
    mock_helper.update_attachment.return_value = fail(500, "ua")
    res = await svc.update(dto(details={"links": [{"url": "l"}]}))
    assert res.message == "ua"


async def test_update_exception_is_500(svc, repos):
    repos.task.find_one.side_effect = RuntimeError
    assert (await svc.update(dto())).code == 500


# ---------- delete ----------
async def test_delete_not_found_and_failures(svc, repos, mock_helper):
    repos.task.find_one.return_value = ok(None)
    assert (await svc.delete(dto())).code == 404
    repos.task.find_one.return_value = fail(500, "t")
    assert (await svc.delete(dto())).message == "t"

    repos.task.find_one.return_value = ok(task())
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
    repos.task.find_one.return_value = ok(task(author_id=99))
    assert (await svc.delete(dto())).code == 403
    repos.task.delete.assert_not_called()
    mock_helper.get_logged_in_user_permissions.return_value = ok(["Manage All Tasks"])
    repos.task.delete.return_value = ok(None)
    assert (await svc.delete(dto())).success


async def test_delete_removes_attachments_after_row(svc, repos, mock_helper):
    a, b = attachment("a"), attachment("b", is_file=False)
    repos.task.find_one.return_value = ok(task(attachments={a, b}))
    repos.task.delete.return_value = ok(None)
    assert (await svc.delete(dto())).success
    assert mock_helper.delete_attachment.await_count == 2


async def test_delete_repo_failure_keeps_attachments(svc, repos, mock_helper):
    repos.task.find_one.return_value = ok(task(attachments={attachment("a")}))
    repos.task.delete.return_value = fail(409, "d")
    assert (await svc.delete(dto())).code == 409
    mock_helper.delete_attachment.assert_not_called()


async def test_delete_exception_is_500(svc, repos):
    repos.task.find_one.side_effect = RuntimeError
    assert (await svc.delete(dto())).code == 500
