import asyncio
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from business.services.notificationService import NotificationService
from core.utils.timezoneHandler import TimezoneHandler
from tests.unit.helpers import fail, ok


class FakeSessionFactory:
    def __init__(self):
        self.session = AsyncMock()

    def __call__(self):
        factory = self

        class Ctx:
            async def __aenter__(self):
                return factory.session

            async def __aexit__(self, *a):
                return False

        return Ctx()


@pytest.fixture
def repos():
    return SimpleNamespace(
        un=AsyncMock(), notif=AsyncMock(), task=AsyncMock(), event=AsyncMock()
    )


@pytest.fixture
def sessions():
    return FakeSessionFactory()


@pytest.fixture
def svc(repos, mock_logger, mock_helper, sessions):
    mock_helper.get_logged_in_user = AsyncMock(return_value=ok(SimpleNamespace(id=5)))
    mock_helper.send_notification = AsyncMock(return_value=ok(None))
    return NotificationService(
        repos.un, repos.notif, repos.task, repos.event, mock_logger, mock_helper, sessions
    )


def un(seen=False, notification=object()):
    return SimpleNamespace(seen=seen, notification=SimpleNamespace(seen=None) if notification else None)


# ---------- basics ----------
async def test_transactions_delegate(svc, repos):
    await svc.begin_transaction()
    await svc.commit_transaction()
    await svc.rollback_transaction()
    repos.notif.begin_transaction.assert_awaited_once()
    repos.notif.commit_transaction.assert_awaited_once()
    repos.notif.rollback_transaction.assert_awaited_once()


async def test_find_one_is_not_implemented(svc):
    with pytest.raises(NotImplementedError):
        await svc.find_one()


# ---------- find ----------
async def test_find_requires_login(svc, mock_helper):
    mock_helper.get_logged_in_user.return_value = fail(401, "no")
    assert (await svc.find(data=SimpleNamespace())).code == 401
    mock_helper.get_logged_in_user.return_value = ok(None)
    assert (await svc.find(data=SimpleNamespace())).code == 401


async def test_find_requires_data(svc):
    assert (await svc.find(data=None)).code == 400


async def test_find_sets_user_and_copies_seen_flag(svc, repos):
    rows = [un(seen=True), un(seen=False)]
    repos.un.find.return_value = ok(rows, next_page=True)
    data = SimpleNamespace(user_id=None)
    res = await svc.find(data=data)
    assert data.user_id == 5
    assert [n.seen for n in res.data] == [True, False]
    assert res.next_page is True


async def test_find_adds_notification_include(svc, repos, mock_helper):
    repos.un.find.return_value = ok([])
    await svc.find(data=SimpleNamespace(), includes=["x"])
    assert mock_helper.generate_dynamic_includes.call_args.args[1] == ["x", "notification"]


async def test_find_empty_or_orphan_rows_return_empty_list(svc, repos):
    repos.un.find.return_value = ok([])
    assert (await svc.find(data=SimpleNamespace())).data == []
    repos.un.find.return_value = ok([un(notification=None)])
    assert (await svc.find(data=SimpleNamespace())).data == []


async def test_find_repo_failure_and_exception(svc, repos, mock_logger):
    repos.un.find.return_value = fail(503, "x")
    assert (await svc.find(data=SimpleNamespace())).code == 503
    repos.un.find.side_effect = RuntimeError
    assert (await svc.find(data=SimpleNamespace())).code == 500
    assert mock_logger.log.await_count >= 1


# ---------- create ----------
def create_dto(**kw):
    base = dict(
        notification_type="task",
        parent_id=1,
        content="c",
        url="/u",
        faculty_id=None,
        department_id=None,
        year_id=None,
        subject_id=None,
        user_ids=None,
    )
    base.update(kw)
    return SimpleNamespace(**base)


async def test_create_validates_type_and_parent(svc, mock_helper):
    assert (await svc.create(create_dto(notification_type=None))).code == 400
    assert (await svc.create(create_dto(parent_id=None))).code == 400
    mock_helper.send_notification.assert_not_called()


async def test_create_delegates_to_helper(svc, mock_helper):
    res = await svc.create(create_dto(subject_id=9))
    assert res.code == 201
    assert mock_helper.send_notification.await_args.kwargs["subject_id"] == 9


async def test_create_exception_is_500(svc, mock_helper):
    mock_helper.send_notification.side_effect = RuntimeError
    assert (await svc.create(create_dto())).code == 500


# ---------- mark_notifications_as_seen ----------
async def test_mark_seen_requires_login(svc, mock_helper):
    mock_helper.get_logged_in_user.return_value = fail(401, "no")
    assert (await svc.mark_notifications_as_seen(SimpleNamespace(notification_ids=[1]))).code == 401
    mock_helper.get_logged_in_user.return_value = ok(None)
    assert (await svc.mark_notifications_as_seen(SimpleNamespace(notification_ids=[1]))).code == 401


async def test_mark_seen_updates_only_unseen(svc, repos):
    a, b = un(seen=False), un(seen=True)
    repos.un.find_one.side_effect = [ok(a), ok(b)]
    repos.un.update.return_value = ok(a)
    res = await svc.mark_notifications_as_seen(SimpleNamespace(notification_ids=[1, 2]))
    assert res.success and a.seen is True
    repos.un.update.assert_awaited_once()


async def test_mark_seen_missing_notification_is_404(svc, repos):
    repos.un.find_one.return_value = ok(None)
    assert (await svc.mark_notifications_as_seen(SimpleNamespace(notification_ids=[1]))).code == 404


async def test_mark_seen_repo_failures(svc, repos):
    repos.un.find_one.return_value = fail(500, "f")
    assert (await svc.mark_notifications_as_seen(SimpleNamespace(notification_ids=[1]))).message == "f"
    repos.un.find_one.return_value = ok(un())
    repos.un.update.return_value = fail(409, "u")
    assert (await svc.mark_notifications_as_seen(SimpleNamespace(notification_ids=[1]))).code == 409
    repos.un.find_one.side_effect = RuntimeError
    assert (await svc.mark_notifications_as_seen(SimpleNamespace(notification_ids=[1]))).code == 500


# ---------- send_reminders / _send_reminders ----------
async def test_send_reminders_schedules_background_task(svc, monkeypatch):
    called = asyncio.Event()

    async def fake():
        called.set()

    monkeypatch.setattr(svc, "_send_reminders", fake)
    res = await svc.send_reminders()
    assert res.success
    await asyncio.wait_for(called.wait(), 1)
    await asyncio.sleep(0)
    assert not svc._background_tasks


async def test_send_reminders_scheduling_error(svc, monkeypatch):
    def boom(coro):
        coro.close()
        raise RuntimeError

    monkeypatch.setattr(asyncio, "create_task", boom)
    assert (await svc.send_reminders()).code == 500


def due(hours=5):
    return TimezoneHandler.now() + timedelta(hours=hours)


def task(id=1, kind="task", subject=True):
    return SimpleNamespace(
        id=id,
        name=f"n{id}",
        task_type=kind,
        deadline=due(),
        subject=SimpleNamespace(name="CS") if subject else None,
        subject_id=3,
    )


def event(id=1, users=(1, 2)):
    return SimpleNamespace(
        id=id,
        title="e",
        start_date=due(),
        user_events=[SimpleNamespace(user_id=u) for u in users],
    )


async def test_reminders_notify_tasks_exams_and_events(svc, repos, mock_helper, sessions):
    repos.task.find.return_value = ok([task(1, "task"), task(2, "exam")])
    repos.event.find.return_value = ok([event()])
    bg = asyncio.ensure_future(asyncio.sleep(0))
    mock_helper.send_notification.return_value = ok(bg)
    res = await svc._send_reminders()
    assert res.success
    assert mock_helper.send_notification.await_count == 3
    kinds = [c.kwargs["url"] for c in mock_helper.send_notification.await_args_list]
    assert kinds == ["/user/tasks/1", "/user/exams/2", "/user/events/1"]
    sessions.session.commit.assert_awaited_once()


async def test_reminders_skip_items_without_subject_or_users(svc, repos, mock_helper):
    repos.task.find.return_value = ok([task(1, subject=False)])
    repos.event.find.return_value = ok([event(users=())])
    assert (await svc._send_reminders()).success
    mock_helper.send_notification.assert_not_called()


async def test_reminders_failure_branches(svc, repos, sessions, mock_logger):
    repos.task.find.return_value = fail(500, "t")
    assert (await svc._send_reminders()).message == "t"
    sessions.session.rollback.assert_awaited()

    repos.task.find.return_value = ok([])
    repos.event.find.return_value = fail(500, "e")
    assert (await svc._send_reminders()).message == "e"

    repos.event.find.side_effect = RuntimeError
    assert (await svc._send_reminders()).code == 500


async def test_reminders_session_close_error_is_swallowed(svc, repos, sessions):
    repos.task.find.return_value = ok([])
    repos.event.find.return_value = ok([])
    sessions.session.close.side_effect = RuntimeError
    assert (await svc._send_reminders()).success
