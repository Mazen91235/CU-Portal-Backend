"""Fault-injection harness shared by the failure-propagation tests.

For one service method, repository calls are numbered in the order they happen. A run
makes the k-th call fail (return an error response, or raise) while every other call
returns a permissive stand-in, and reports how the service reacted.
"""

import importlib
import inspect
import pkgutil
from dataclasses import dataclass
from unittest.mock import AsyncMock, MagicMock

import business.services as services_pkg
from tests.unit.helpers import fail, ok

METHODS = ("create", "update", "delete", "find_one", "find", "count")
REPO_METHODS = (
    "find_one",
    "find",
    "count",
    "find_distinct",
    "create",
    "update",
    "delete",
    "execute_sql",
    "execute_stored_function",
)


class Stub(MagicMock):
    """Permissive stand-in entity/DTO: every `id` / `*_id` attribute is the same number, so
    ownership checks (author_id == user.id) and 'is this the same record?' checks line up
    and the flow continues instead of exiting early."""

    def __getattr__(self, name):
        if name == "id" or name.endswith("_id"):
            return 7
        return super().__getattr__(name)


def discover():
    found = []
    for module_info in pkgutil.iter_modules(services_pkg.__path__):
        module = importlib.import_module(f"business.services.{module_info.name}")
        for _, cls in inspect.getmembers(module, inspect.isclass):
            if cls.__module__ != module.__name__ or not cls.__name__.endswith("Service"):
                continue
            if cls.__name__ == "HelperService":
                continue
            for name in METHODS:
                if inspect.iscoroutinefunction(getattr(cls, name, None)):
                    found.append((cls, name))
    return sorted(found, key=lambda pair: (pair[0].__name__, pair[1]))


@dataclass
class Outcome:
    raised: BaseException | None
    response: object | None
    calls: int
    reached_fault: bool


# Which find_one calls "find" something (True) or nothing (False), in call order; calls
# past the end of a pattern find something. Different shapes steer create / update /
# delete flows past their early exits ("already exists", "not found") to deeper calls.
PROFILES = {
    "all-found": (),
    "none-found": (False,) * 8,
    "first-empty": (False,),
    "second-empty": (True, False),
    "third-empty": (True, True, False),
}


class Faults:
    def __init__(self, fail_at=None, mode="fail", profile="all-found"):
        self.fail_at = fail_at
        self.mode = mode
        self.pattern = PROFILES[profile]
        self.count = 0
        self.find_one_count = 0
        self.reached = False

    def wrap(self, name):
        async def call(*args, **kwargs):
            index = self.count
            self.count += 1
            found_index = self.find_one_count
            if name == "find_one":
                self.find_one_count += 1
            if index == self.fail_at:
                self.reached = True
                if self.mode == "raise":
                    raise RuntimeError("injected failure")
                return fail(503, "injected failure")
            if name == "find_one" and found_index < len(self.pattern) and not self.pattern[found_index]:
                return ok(None)
            return ok(Stub())

        return call


def build(cls, faults):
    kwargs = {}
    for name in inspect.signature(cls.__init__).parameters:
        if name == "self":
            continue
        if name.endswith("_repository"):
            repo = AsyncMock()
            for method in REPO_METHODS:
                setattr(repo, method, faults.wrap(method))
            kwargs[name] = repo
        elif name == "logger":
            kwargs[name] = AsyncMock()
        elif name == "helper_service":
            helper = AsyncMock()
            helper.get_logged_in_user.return_value = ok(Stub())
            helper.get_logged_in_user_permissions.return_value = ok({"Access All Faculties"})
            helper.verify_restricted_access.return_value = ok(True)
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
    return cls(**kwargs)


def make_data():
    data = Stub()
    data.url = None
    return data


async def run(cls, method, fail_at=None, mode="fail", profile="all-found") -> Outcome:
    faults = Faults(fail_at, mode, profile)
    service = build(cls, faults)
    data = make_data()
    try:
        if method in ("create", "update", "delete"):
            params = [p for p in inspect.signature(getattr(service, method)).parameters]
            args = (1, data) if params[:1] == ["id"] else (data,)  # e.g. RoleService.update(id, data)
            response = await getattr(service, method)(*args)
        else:
            response = await getattr(service, method)(data=data)
        raised = None
    except BaseException as ex:  # noqa: BLE001 - we want to see everything
        response, raised = None, ex
    return Outcome(raised, response, faults.count, faults.reached)


async def violations(cls, method):
    """Return (problems, deepest call count) for this service method across all profiles."""
    problems = []
    deepest = 0
    for profile in PROFILES:
        baseline = await run(cls, method, profile=profile)
        deepest = max(deepest, baseline.calls)
        if baseline.raised is not None:
            if isinstance(baseline.raised, NotImplementedError):
                continue
            problems.append(f"[{profile}] baseline raised {baseline.raised!r}")
            continue
        for k in range(baseline.calls):
            for mode in ("fail", "raise"):
                out = await run(cls, method, fail_at=k, mode=mode, profile=profile)
                if not out.reached_fault:
                    continue  # the path changed before this call; nothing to judge
                where = f"[{profile}] repo call #{k} {mode}"
                if out.raised is not None:
                    problems.append(f"{where}: exception escaped: {out.raised!r}")
                elif getattr(out.response, "success", None) is not False:
                    problems.append(f"{where}: reported success despite the failure")
                elif mode == "raise" and out.response.code != 500:
                    problems.append(f"{where}: code {out.response.code}, expected 500")
    return problems, deepest
