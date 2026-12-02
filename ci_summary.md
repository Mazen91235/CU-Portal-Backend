# CI & Test Suite — Handoff Summary

> Read this first in a new session. It explains the goal, what exists, how it works, what is
> finished, what is left, and the working rules the owner asked for. Branch: `development`.
> Nothing here has been pushed yet; the GitHub workflow has never run on GitHub.

## 1. Goal and plan

The backend (FastAPI + SQLAlchemy async + PostgreSQL, layers: routes → controllers → services →
`BaseRepository`, DI via `dependency_injector`) had CD (`.github/workflows/deploy.yml`) but **no CI
and no tests**. The agreed plan:

1. **Unit tests** that cover each meaningful *branch/outcome* of the logic (not one test per function),
   with every dependency mocked.
2. **API tests** that run the real app against a **real, disposable PostgreSQL** built by the Alembic
   migrations + stored functions, reset and re-seeded with dummy data before every test.
3. **CI pipeline** (lint → unit → api → combined coverage gate) and **gate the deploy** on it.
4. Raise the coverage gate as tests are added; flag real app bugs as tests (see §6) instead of fixing them.

## 2. Status snapshot

| Item | State |
|---|---|
| Tests | **1,213 passed + 42 expected failures** (strict `xfail` = known bugs), last full run ~12 min |
| Coverage | **65 %** combined (unit + API); CI gate set to **60 %** in `.github/workflows/ci.yml` |
| Lint | `ruff check src tests` passes (minimal ruleset in `ruff.toml`) |
| CI workflow | `.github/workflows/ci.yml` written, **not yet run on GitHub** |
| Deploy gate | `deploy.yml` now triggers via `workflow_run` of "CI" and only if it succeeded on `master` |
| Branch protection | **Not done** (GitHub setting, owner must enable: require CI checks on `master`) |
| Git | Everything committed on `development` (latest feature commit `736493b`); the final burned-token
tests / gate change / this file may be uncommitted — run `git status` and commit them |

## 3. Safety rules (important)

* **The `.env` contains `DIRECT_URL` for the REAL Supabase database.** `src/infrastructure/alembic/env.py`
  prefers `DIRECT_URL` over `DATABASE_URL` and calls `load_dotenv()`. Early in the session
  `alembic upgrade head` was run by mistake and hit the real DB (it was silent, so we cannot tell if
  anything was applied). **The owner was asked to verify** with `SELECT version_num FROM alembic_version;`
  against the newest file in `src/infrastructure/alembic/versions` — **confirm this was done.**
* Guards now exist: `scripts/ci_db_setup.sh` forces `DIRECT_URL=$DATABASE_URL` and refuses non-local hosts;
  `tests/conftest.py` raises if `DATABASE_URL`'s host is not `localhost`/`127.0.0.1`/`postgres`.
  The API tests `TRUNCATE` every table, so never weaken these guards.
* Tests must never reach Google, Firebase, Brevo, Drive or the background worker (see §5 for how).

## 4. How to run locally (Windows, venv at `.venv`)

```powershell
# one-off: a throwaway Postgres (adjust paths; the one used in-session lived in the scratchpad dir)
& "C:\Program Files\PostgreSQL\17\bin\initdb.exe" -D .\pgdata -U postgres -A trust -E UTF8
& "C:\Program Files\PostgreSQL\17\bin\pg_ctl.exe" -D .\pgdata -o "-p 55432" -l pg.log start
& "C:\Program Files\PostgreSQL\17\bin\psql.exe" -h 127.0.0.1 -p 55432 -U postgres -c "create database cu_portal_test;"

$env:DATABASE_URL = "postgresql+asyncpg://postgres@127.0.0.1:55432/cu_portal_test"
# schema (migrations + stored functions) — bash script, run from Git Bash with .venv + psql on PATH:
#   bash scripts/ci_db_setup.sh
.venv\Scripts\python.exe -m pytest tests/unit                 # fast, no DB (~10 s)
.venv\Scripts\python.exe -m pytest tests/api                  # needs the DB (~10 min)
.venv\Scripts\python.exe -m pytest tests --cov --cov-report=term-missing
.venv\Scripts\ruff.exe check src tests
```

Notes: a full run exceeds the 10-minute tool limit — run it in the background. If a test hangs, a previous
test probably left an open transaction on the `db` fixture session (read through `db_engine.connect()`
instead; see `expiry_of` in `tests/api/test_auth_tokens.py`). Windows tip: write big test files with the
editor tool; very long bash heredocs sometimes fail to parse.

## 5. Test architecture

```
pytest.ini / .coveragerc / ruff.toml / requirements-dev.txt   (fakeredis pinned 2.41.0: 2.28 breaks with redis 8)
scripts/ci_db_setup.sh                    alembic upgrade head + psql storedProcedures/*.sql
tests/conftest.py                         env defaults (TESTING=true, secrets, local DB guard, REDIS_URL dead),
                                          autouse stub of FirebaseHandler, mock_repo/mock_logger/mock_helper,
                                          folder-based markers (unit / api)
tests/unit/helpers.py                     ok(data) / fail(code, msg) -> BaseResponseDto
tests/unit/utils|services|middlewares     unit tests (see list below)
tests/unit/services/fault_injection.py    harness: make the k-th repo call fail/raise for every service method
tests/api/conftest.py                     db (TRUNCATE all + session), seed, app, anon/student/admin/limited
                                          clients, client_with(*permissions) factory
tests/api/factories.py                    faculty/department/year/role(+permissions)/user/pending user/token/
                                          subject/registration builders
```

**Seed (`seed` fixture)**: 1 faculty, 1 department (study_type NULL), years 2024 & 2025, roles `admin` (all
permissions), `student` (none), `limited admin` (only "Add Years"); users admin/student/limited in
faculty/department/year[0]; each has a refresh `Token` (cookie `token`); subjects `CS101` (everyone
registered) and `CS102` (nobody). The seeded **`user` role does NOT exist** — registration tests create it.

**Key mechanisms**
* **Worker-host redirect (by design):** `customRoute._check_for_redirect` 307-redirects writes to the
  `material`/`file`/`attachment` modules (and bodies with Drive URLs) to `BACKGROUND_WORKER_URL` unless the
  host counts as the worker. Notifications are likewise forwarded over HTTP. Tests that need the work to
  run in-process set `monkeypatch.setenv("HOSTED", "true")` (see `test_materials.py`,
  `test_registration.py`, `test_notifications_auth_public.py`, `test_google_login.py`).
* **Email DNS check** (`Validator.validate_email`) is monkeypatched in tests that register/send messages.
* **Google** is stubbed at exactly two seams: `OAuthHandler.authorize_google_redirect/access_token` and
  `HelperService.get_google_access_token`; Drive/HTTP are tested with a fake `aiohttp.ClientSession`.
* **Verification code** after `/auth/register` is in the `saved_token` cookie (JSON, Fernet-encrypted code),
  not in the body.
* Uses `asyncio` session-scoped loop (`pytest.ini`); never call `asyncio.run()` in tests (it breaks later ones);
  ContextVars can't be `reset(token)` across async tests — set them back to `None`.

**Unit test files**: `utils/` (validator, jwt/fernet, time/strings/json, caching w/ fakeredis, response+CORS+
parser, auth cache, mapper+generator, db/cookie/firebase); `middlewares/` (auth all branches, validation,
rate limit); `services/` (year, faculty, message, note, week, helper pure fns, helper query builders,
helper access gates, helper Drive/HTTP, helper attachments, failure-propagation harness, pagination-flag
discovery, access-check status codes).

**API test files** (`tests/api/`): system, years, faculties, departments, subjects, tasks, exams,
announcements, weeks, notes, roles, events(+organizers+registration), releases/messages/logs, materials,
users, calendar/completions, notifications/auth/CORS, registration, auth_tokens, google_login.

## 6. Working conventions the owner asked for

* **Known app bugs → write the test for the CORRECT behaviour and mark it
  `@pytest.mark.xfail(strict=True, reason="KNOWN BUG: …")`.** CI stays green now and turns red (XPASS) when the
  bug is fixed, reminding us to remove the marker. **Do not change app code unless asked.**
* If `strict` xfail unexpectedly passes while writing a test, the claim was probably wrong — re-check and
  retract it honestly (this happened 3 times, see §8).
* Make "harness never reached the code under test" fail via `pytest.fail` (not `AssertionError`), so
  `xfail(raises=AssertionError)` cannot mask it.
* Intended behaviours the owner confirmed (tests document them, not bugs): other-department course lookup
  returns `[]` for students; materials auto-rename duplicates (`Name (1)`).

## 7. Known bugs flagged as strict xfail (42 expected failures)

| # | Bug | Where tested |
|---|---|---|
| 1 | CORS allow-list accepts any origin containing `"google"` (`evil-google.com`) — security | `unit/utils/test_response_and_parser.py` |
| 2 | `is_allowed_domain` is a suffix match (`evilcu.edu.eg` skips approval) — security | `unit/utils/test_validator.py` |
| 3 | `get_abs_diff_in_days/hours` depend on argument order (floor before abs) | `unit/utils/test_time_and_strings.py` |
| 4 | 14 service methods turn "referenced faculty/dept/year/subject not found" (404) into 403 (department, announcement, event, exam, task × create/update/delete) | `unit/services/test_access_check_status_codes.py`, `api/test_departments.py` |
| 5 | `study_type: "Both"` creates ONE `Credit` department (entity mutated & re-added; unique index would also block it) | `api/test_departments.py` |
| 6 | `get_user_available_subjects` returns `[]` for a student's OWN department when the faculty has no "General" department (`IF NOT FOUND` tests the wrong query) | `api/test_subjects.py` |
| 7 | `GET /user/courses/available` without the filter → 500 (AttributeError) instead of 4xx | `api/test_subjects.py` |
| 8 | `has_permissions` returns 404 "log in again" for a logged-in user with an empty permission set | `api/test_users.py` |
| 9 | `/user/has-permissions` demands `is_and` although the DTO defaults it | `api/test_users.py` |
| 10 | `NoteService/WeekService/EventService/EventOrganizerService.find` drop `next_page` (no pagination) | `unit/services/test_pagination_flag.py`, `api/test_notes.py`, `api/test_weeks.py` |
| 11 | Sliding session expiry is only persisted on WRITE requests; GET requests roll it back, so read-only users are logged out ~30 days after login | `api/test_auth_tokens.py` |
| 12 | `get_file_type` never returns `"folder"` (`"gdrive"` matches first) | `unit/services/test_helper_service_pure.py` |
| 13 | Drive folder URLs keep their query string in the id (`FOLDER?usp=sharing`) | same file |
| 14 | `Generator`: Optional nested models stay dicts; list payloads break set-based relationships (latent, not reachable today) | `unit/utils/test_mapper_generator.py` |

## 8. Claims that were investigated and retracted (don't re-raise)

* "Duplicate materials allowed at top level" — false; the service auto-renames.
* "Login nonce not stored" — false; `login_with_google` stores it (I had filtered the line out while reading).
* "Google token is burned on a validation error" — the service does expire it first, but the controller
  rolls the transaction back on every failure, so a corrected retry works. Now covered by **passing**
  regression tests in `tests/api/test_registration.py` (the owner believed it was unintended; it does not
  manifest). The service ordering is still worth a cleanup but is not user-visible.

## 9. Still to confirm with the owner

* Materials/courses are exempt from the registered-subject restriction in `AuthMiddleware` (students can
  browse every subject's materials) — documented as current behaviour; confirm it is intended.
* Real-DB migration check from §3.
* Enable branch protection + decide when to push (first GitHub run is the real test of `ci.yml`'s
  Postgres service job and the artifact/coverage-combine steps).

## 10. Remaining work (priority order)

Weakest areas by coverage (all still partly covered through API tests):
1. **`userService`** (~3.8k lines): `update_academic_data` edge cases, `get_statistics`, `update_many`
   suspend/unsuspend branches, device register/unregister, `change_google_account` error paths.
2. **`materialService`** (~4k lines): copy, `fetch_materials_from_drive`, `download_many`, move edge cases,
   week-item linking, update/overwrite rules. (Drive must stay faked — see §5.)
3. **`helperService`**: `_send_notification` (push + email fallback), `_send_push_notifications`,
   `_send_notification_to_background_worker`, `send_email` (Brevo/SMTP), Drive writes (`upload`, `copy`,
   `set_file_public`, `delete`, `remove_files_from_drive`), `delete_attachment`/`update_attachment`.
4. **`eventService`, `roleService`, `releaseService`, `notificationService`, `taskService`,
   `announcementService`, `subjectService`, `eventOrganizerService`**: add per-branch unit tests like
   `test_year_service.py` (the failure-propagation harness already proves error handling is sound).
5. **Controllers** (`userController` ~27 %, `materialController`, `subjectController`) and
   **`BaseRepository`** error/rollback branches.
6. Cache job: a small API subset with `TESTING=false` + real Redis (CustomRoute response caching,
   invalidation, request-limit middleware) as an extra CI job.
7. After pushing: verify the GitHub run end-to-end, enable branch protection, keep raising `--fail-under`
   (currently 60, actual 65), consider widening `ruff.toml`, optionally add Codecov/PR comment.

## 11. Useful facts

* Permissions list: `Role.RoleConfig.ROLES` (`src/core/entities/role.py`); roles need a matching "View X"
  for every "Add/Edit/Delete X".
* Auth: refresh-token cookie `token` ↔ `Token` row (type 2); verification token type 0; Google token type 1.
* Unit-suite runtime ≈ 10 s; API suite ≈ 10 min (≈9 s/test on Windows → much faster on Linux CI).
* Attribution for commits: end messages with `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>`.
