from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from business.services.eventOrganizerService import EventOrganizerService
from tests.unit.helpers import fail, ok


@pytest.fixture
def repo():
    return AsyncMock()


@pytest.fixture
def svc(repo, mock_logger, mock_helper):
    mock_helper.get_logged_in_user = AsyncMock(return_value=ok(SimpleNamespace(id=7)))
    mock_helper.create_attachment = AsyncMock(return_value=ok(SimpleNamespace(id=55)))
    mock_helper.update_attachment = AsyncMock(return_value=ok(None))
    mock_helper.delete_attachment = AsyncMock(return_value=ok(None))
    return EventOrganizerService(repo, mock_logger, mock_helper)


class Att:
    def __init__(self, url, is_file=True):
        self.url, self.is_file, self.details = url, is_file, {}


def dto(**kw):
    base = dict(id=1, name="Club", details=None)
    base.update(kw)
    return SimpleNamespace(**base)


def org(id=1, logo=None, attachments=None, events=None):
    return SimpleNamespace(
        id=id,
        name="Club",
        logo=logo,
        logo_id=None,
        attachments=attachments if attachments is not None else [],
        events=events or [],
    )


# ---------- basics ----------
async def test_transactions_and_finds(svc, repo):
    await svc.begin_transaction()
    await svc.commit_transaction()
    await svc.rollback_transaction()
    repo.rollback_transaction.assert_awaited_once()
    repo.find_one.return_value = ok(org())
    assert (await svc.find_one()).success
    repo.find_one.return_value = fail(404, "n")
    assert (await svc.find_one()).code == 404
    repo.find_one.side_effect = RuntimeError
    assert (await svc.find_one()).code == 500
    repo.find.return_value = ok([org()])
    assert (await svc.find()).success
    repo.find.return_value = fail(400, "b")
    assert (await svc.find()).code == 400
    repo.find.side_effect = RuntimeError
    assert (await svc.find()).code == 500


# ---------- create ----------
def prime_create(repo, existing=None):
    repo.find_one.return_value = ok(existing)
    repo.create.side_effect = lambda d: ok(org(id=10))
    repo.update.side_effect = lambda o, *a: ok(o)


async def test_create_plain(svc, repo, mock_helper):
    prime_create(repo)
    res = await svc.create(dto())
    assert res.success and res.code == 201
    mock_helper.create_attachment.assert_not_called()


async def test_create_login_failures(svc, repo, mock_helper):
    prime_create(repo)
    mock_helper.get_logged_in_user.return_value = fail(401, "x")
    assert (await svc.create(dto())).code == 500
    mock_helper.get_logged_in_user.return_value = ok(None)
    assert (await svc.create(dto())).code == 500


async def test_create_duplicate_name_and_lookup_failure(svc, repo):
    prime_create(repo, existing=org())
    assert (await svc.create(dto())).code == 400
    repo.find_one.return_value = fail(500, "l")
    assert (await svc.create(dto())).message == "l"


async def test_create_repo_failure_and_empty(svc, repo):
    prime_create(repo)
    repo.create.side_effect = None
    repo.create.return_value = fail(409, "c")
    assert (await svc.create(dto())).code == 409
    repo.create.return_value = ok(None)
    assert (await svc.create(dto())).code == 500


async def test_create_logo_sets_logo_id(svc, repo, mock_helper):
    prime_create(repo)
    assert (await svc.create(dto(details={"url": "logo"}))).success
    assert mock_helper.create_attachment.await_args.kwargs["source_name"] == "event_organizer_logo_id"
    assert repo.update.await_args.args[0].logo_id == 55
    assert repo.update.await_args.args[1] == ["logo_id"]


async def test_create_logo_failures(svc, repo, mock_helper):
    prime_create(repo)
    mock_helper.create_attachment.return_value = fail(422, "a")
    assert (await svc.create(dto(details={"url": "u"}))).code == 422
    mock_helper.create_attachment.return_value = ok(None)
    assert (await svc.create(dto(details={"url": "u"}))).code == 500
    mock_helper.create_attachment.return_value = ok(SimpleNamespace(id=1))
    repo.update.side_effect = None
    repo.update.return_value = fail(409, "u")
    assert (await svc.create(dto(details={"url": "u"}))).code == 409
    repo.update.return_value = ok(None)
    assert (await svc.create(dto(details={"url": "u"}))).code == 500


async def test_create_extra_attachments(svc, repo, mock_helper):
    prime_create(repo)
    d = dto(details={"urls": ["f"], "links": [{"title": "T", "url": "l"}, {"url": "l2"}]})
    assert (await svc.create(d)).success
    calls = mock_helper.create_attachment.await_args_list
    assert [c.kwargs["is_file"] for c in calls] == [True, False, False]
    assert [c.kwargs.get("link_title") for c in calls] == [None, "T", "Untitled Link"]
    assert all(c.kwargs["source_name"] == "event_organizer_id" for c in calls)


@pytest.mark.parametrize("details", [{"urls": ["u"]}, {"links": [{"url": "u"}]}])
async def test_create_extra_attachment_failures(svc, repo, mock_helper, details):
    prime_create(repo)
    mock_helper.create_attachment.return_value = fail(422, "a")
    assert (await svc.create(dto(details=dict(details)))).code == 422
    mock_helper.create_attachment.return_value = ok(None)
    assert (await svc.create(dto(details=dict(details)))).code == 500


async def test_create_exception_is_500(svc, repo):
    repo.find_one.side_effect = RuntimeError
    assert (await svc.create(dto())).code == 500


# ---------- update ----------
def prime_update(repo, target=None, existing=None):
    repo.find_one.side_effect = [ok(target or org()), ok(existing)]
    repo.update.side_effect = lambda o, *a: ok(o)


async def test_update_not_found_and_failures(svc, repo, mock_helper):
    repo.find_one.return_value = ok(None)
    assert (await svc.update(dto())).code == 404
    repo.find_one.return_value = fail(500, "t")
    assert (await svc.update(dto())).message == "t"
    for bad in (fail(401, "x"), ok(None)):
        prime_update(repo)
        mock_helper.get_logged_in_user.return_value = bad
        assert (await svc.update(dto())).code == 500
    mock_helper.get_logged_in_user.return_value = ok(SimpleNamespace(id=7))
    repo.find_one.side_effect = [ok(org()), fail(500, "e")]
    assert (await svc.update(dto())).message == "e"


async def test_update_name_clash(svc, repo):
    prime_update(repo, existing=org(id=99))
    assert (await svc.update(dto())).code == 400
    prime_update(repo, existing=org(id=1))
    assert (await svc.update(dto())).success


async def test_update_renames(svc, repo):
    target = org()
    prime_update(repo, target=target)
    assert (await svc.update(dto(name="New"))).success
    assert target.name == "New"


async def test_update_repo_failure_and_empty(svc, repo):
    prime_update(repo)
    repo.update.side_effect = None
    repo.update.return_value = fail(409, "u")
    assert (await svc.update(dto())).code == 409
    prime_update(repo)
    repo.update.side_effect = None
    repo.update.return_value = ok(None)
    assert (await svc.update(dto())).code == 500


async def test_update_logo_lifecycle(svc, repo, mock_helper):
    logo = Att("old")
    # dropped
    prime_update(repo, target=org(logo=logo))
    assert (await svc.update(dto())).success
    mock_helper.delete_attachment.assert_awaited_once_with(attachment=logo)
    mock_helper.create_attachment.assert_not_called()
    mock_helper.delete_attachment.reset_mock()
    # replaced
    prime_update(repo, target=org(logo=logo))
    assert (await svc.update(dto(details={"url": "new"}))).success
    mock_helper.delete_attachment.assert_awaited_once_with(attachment=logo)
    mock_helper.create_attachment.assert_awaited_once()
    mock_helper.delete_attachment.reset_mock()
    mock_helper.create_attachment.reset_mock()
    # unchanged
    prime_update(repo, target=org(logo=logo))
    assert (await svc.update(dto(details={"url": "old"}))).success
    mock_helper.delete_attachment.assert_not_called()
    mock_helper.create_attachment.assert_not_called()
    # first logo
    prime_update(repo, target=org(logo=None))
    assert (await svc.update(dto(details={"url": "new"}))).success
    mock_helper.delete_attachment.assert_not_called()
    mock_helper.create_attachment.assert_awaited_once()


async def test_update_logo_failures(svc, repo, mock_helper):
    prime_update(repo)
    mock_helper.create_attachment.return_value = fail(422, "a")
    assert (await svc.update(dto(details={"url": "n"}))).code == 422
    prime_update(repo)
    mock_helper.create_attachment.return_value = ok(None)
    assert (await svc.update(dto(details={"url": "n"}))).code == 500
    mock_helper.create_attachment.return_value = ok(SimpleNamespace(id=1))
    prime_update(repo)
    repo.update.side_effect = [ok(org()), fail(409, "l")]
    assert (await svc.update(dto(details={"url": "n"}))).code == 409
    prime_update(repo)
    repo.update.side_effect = [ok(org()), ok(None)]
    assert (await svc.update(dto(details={"url": "n"}))).code == 500


async def test_update_syncs_attachments(svc, repo, mock_helper):
    keep_f, drop_f, keep_l, drop_l = Att("k"), Att("d"), Att("lk", False), Att("ld", False)
    prime_update(repo, target=org(attachments=[keep_f, drop_f, keep_l, drop_l]))
    d = dto(details={"urls": ["k", "new"], "links": [{"url": "lk", "name": "Ren"}, {"url": "ln"}]})
    assert (await svc.update(d)).success
    deleted = {c.kwargs["attachment"] for c in mock_helper.delete_attachment.await_args_list}
    assert deleted == {drop_f, drop_l}
    created = [(c.kwargs["is_file"], c.kwargs["url"]) for c in mock_helper.create_attachment.await_args_list]
    assert created == [(True, "new"), (False, "ln")]
    assert keep_l.details["link_title"] == "Ren"


@pytest.mark.parametrize("details", [{"urls": ["u"]}, {"links": [{"url": "u"}]}], ids=["url", "link"])
async def test_update_attachment_failures(svc, repo, mock_helper, details):
    prime_update(repo)
    mock_helper.create_attachment.return_value = fail(422, "a")
    assert (await svc.update(dto(details=dict(details)))).code == 422
    prime_update(repo)
    mock_helper.create_attachment.return_value = ok(None)
    assert (await svc.update(dto(details=dict(details)))).code == 500


async def test_update_existing_link_update_failure_and_exception(svc, repo, mock_helper):
    prime_update(repo, target=org(attachments=[Att("l", False)]))
    mock_helper.update_attachment.return_value = fail(500, "ua")
    assert (await svc.update(dto(details={"links": [{"url": "l"}]}))).message == "ua"
    repo.find_one.side_effect = RuntimeError
    assert (await svc.update(dto())).code == 500


# ---------- delete ----------
async def test_delete_branches(svc, repo, mock_helper):
    repo.find_one.return_value = ok(None)
    assert (await svc.delete(dto())).code == 404
    repo.find_one.return_value = fail(500, "t")
    assert (await svc.delete(dto())).message == "t"
    repo.find_one.return_value = ok(org(events=[1]))
    assert (await svc.delete(dto())).code == 400
    repo.delete.assert_not_called()


async def test_delete_removes_files_only_after_row_removed(svc, repo, mock_helper):
    def fresh():
        return ok(org(logo=Att("logo"), attachments=[Att("a")]))

    repo.find_one.return_value = fresh()
    repo.delete.return_value = fail(409, "d")
    assert (await svc.delete(dto())).code == 409
    mock_helper.delete_attachment.assert_not_called()
    repo.find_one.return_value = fresh()
    repo.delete.return_value = ok(None)
    assert (await svc.delete(dto())).success
    assert mock_helper.delete_attachment.await_count == 2


async def test_delete_exception_is_500(svc, repo):
    repo.find_one.side_effect = RuntimeError
    assert (await svc.delete(dto())).code == 500
