from types import SimpleNamespace

import pytest

import business.services.messageService as mod
from business.services.messageService import MessageService
from core.dtos.baseDtos import BaseResponseDto
from tests.unit.helpers import fail, ok


@pytest.fixture
def svc(mock_repo, mock_logger, mock_helper):
    return MessageService(mock_repo, mock_logger, mock_helper)


def message(email="User@Example.com", phone="01012345678"):
    return SimpleNamespace(name="Sam", email=email, phone=phone, content="hi")


@pytest.fixture
def email_ok(monkeypatch):
    """Skip the real (DNS-based) email validation."""
    validated = SimpleNamespace(normalized="User@Example.com")
    monkeypatch.setattr(
        mod.Validator,
        "validate_email",
        staticmethod(lambda email, return_validated=False: BaseResponseDto(success=True, code=200, data=validated)),
    )


# ---------- create ----------
async def test_create_success_normalises_email(svc, mock_repo, email_ok):
    mock_repo.create.return_value = ok(message())
    data = message()
    res = await svc.create(data)
    assert res.success and res.code == 201
    assert data.email == "user@example.com"


async def test_create_invalid_email_returns_validator_code(svc, mock_repo, mock_logger, monkeypatch):
    monkeypatch.setattr(
        mod.Validator,
        "validate_email",
        staticmethod(
            lambda email, return_validated=False: BaseResponseDto(
                success=False, code=400, message="Invalid email address provided", error="e"
            )
        ),
    )
    res = await svc.create(message())
    assert not res.success and res.code == 400
    mock_repo.create.assert_not_called()
    mock_logger.log.assert_awaited_once()


async def test_create_email_validated_but_empty_is_400(svc, mock_repo, monkeypatch):
    monkeypatch.setattr(
        mod.Validator,
        "validate_email",
        staticmethod(lambda email, return_validated=False: BaseResponseDto(success=True, code=200, data=None)),
    )
    res = await svc.create(message())
    assert res.code == 400
    mock_repo.create.assert_not_called()


@pytest.mark.parametrize("phone", ["", None, "123", "abc", "+3012345678901"])
async def test_create_invalid_phone_is_400(svc, mock_repo, email_ok, phone):
    res = await svc.create(message(phone=phone))
    assert res.code == 400 and "phone" in res.message.lower()
    mock_repo.create.assert_not_called()


async def test_create_repo_failure_propagates(svc, mock_repo, email_ok):
    mock_repo.create.return_value = fail(503, "db")
    res = await svc.create(message())
    assert res.code == 503 and res.message == "db"


async def test_create_repo_returns_nothing_is_500(svc, mock_repo, email_ok):
    mock_repo.create.return_value = ok(None)
    assert (await svc.create(message())).code == 500


async def test_create_exception_is_500(svc, mock_repo, email_ok):
    mock_repo.create.side_effect = RuntimeError
    assert (await svc.create(message())).code == 500


# ---------- find_one / find ----------
async def test_find_one_success_searches_message_fields(svc, mock_repo, mock_helper):
    mock_repo.find_one.return_value = ok(message())
    assert (await svc.find_one()).success
    _cls, _data, fields, *_ = mock_helper.generate_dynamic_predicate.call_args.args
    assert fields == ["name", "email", "phone", "content"]


async def test_find_one_failure_propagates(svc, mock_repo):
    mock_repo.find_one.return_value = fail(404, "x")
    assert (await svc.find_one()).code == 404


async def test_find_one_exception_is_500(svc, mock_repo):
    mock_repo.find_one.side_effect = RuntimeError
    assert (await svc.find_one()).code == 500


async def test_find_success_with_next_page(svc, mock_repo):
    mock_repo.find.return_value = ok([message()], next_page=True)
    res = await svc.find()
    assert res.success and res.next_page is True


async def test_find_failure_propagates(svc, mock_repo):
    mock_repo.find.return_value = fail(503, "x")
    assert (await svc.find()).code == 503


async def test_find_exception_is_500(svc, mock_repo):
    mock_repo.find.side_effect = RuntimeError
    assert (await svc.find()).code == 500


@pytest.mark.parametrize(
    "name", ["begin_transaction", "commit_transaction", "rollback_transaction"]
)
async def test_transactions_delegate(svc, mock_repo, name):
    await getattr(svc, name)()
    getattr(mock_repo, name).assert_awaited_once()
