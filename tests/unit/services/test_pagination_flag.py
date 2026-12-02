"""Every list endpoint must tell the client whether another page exists.

BaseRepository.find computes `next_page`; each service's find() must forward it. When a
service drops it, the API always answers next_page=false and clients silently lose every
item after the first page.

Services are discovered automatically so a newly added service is checked too.
"""

import importlib
import inspect
import pkgutil
from unittest.mock import AsyncMock, MagicMock

import pytest

import business.services as services_pkg
from tests.unit.helpers import ok

# Known offenders: find() builds a fresh response without next_page.
KNOWN_BUG = {"NoteService", "WeekService", "EventService", "EventOrganizerService"}


def discover():
    found = []
    for module_info in pkgutil.iter_modules(services_pkg.__path__):
        module = importlib.import_module(f"business.services.{module_info.name}")
        for _, cls in inspect.getmembers(module, inspect.isclass):
            if cls.__module__ != module.__name__ or not cls.__name__.endswith("Service"):
                continue
            find = getattr(cls, "find", None)
            if find and "page" in inspect.signature(find).parameters:
                found.append(cls)
    return sorted(found, key=lambda c: c.__name__)


def build(cls):
    kwargs = {}
    repos = []
    for name in inspect.signature(cls.__init__).parameters:
        if name == "self":
            continue
        if name.endswith("_repository"):
            repo = AsyncMock()
            repo.find.return_value = ok([MagicMock()], next_page=True)
            repo.find_one.return_value = ok(MagicMock())
            kwargs[name] = repo
            repos.append(repo)
        elif name == "logger":
            kwargs[name] = AsyncMock()
        elif name == "helper_service":
            helper = AsyncMock()
            for sync in (
                "generate_dynamic_predicate",
                "generate_dynamic_includes",
                "generate_dynamic_selects",
                "generate_dynamic_order_by",
            ):
                setattr(helper, sync, MagicMock(return_value=None))
            kwargs[name] = helper
        else:
            kwargs[name] = MagicMock()
    return cls(**kwargs), repos


SERVICES = discover()


def test_discovery_found_the_list_services():
    names = {c.__name__ for c in SERVICES}
    assert {"YearService", "WeekService", "NoteService", "TaskService"} <= names
    assert KNOWN_BUG <= names, "a known offender disappeared; update KNOWN_BUG"


@pytest.mark.parametrize("cls", SERVICES, ids=lambda c: c.__name__)
async def test_find_forwards_next_page_from_the_repository(cls, request):
    if cls.__name__ in KNOWN_BUG:
        request.applymarker(
            pytest.mark.xfail(
                strict=True,
                raises=AssertionError,
                reason=(
                    f"KNOWN BUG: {cls.__name__}.find() drops next_page, so the list "
                    "endpoint can never report that another page exists"
                ),
            )
        )
    service, _ = build(cls)

    response = await service.find(data=MagicMock())

    assert response.success, f"{cls.__name__}.find failed: {response.message}"
    assert response.next_page is True
