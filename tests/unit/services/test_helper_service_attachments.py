"""create_attachment: which sources are accepted, deduplication, Drive vs external-link rules."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from business.services.helperService import HelperService
from core.models.fileModels import FileModel
from tests.unit.helpers import fail, ok

DRIVE_URL = "https://drive.google.com/file/d/F1/view"
FILE = FileModel(
    id="F1", name="a.pdf", mime_type="application/pdf", size="2.00 KB",
    web_content_link="c", web_view_link="v", file_type="pdf",
)


@pytest.fixture
def repos():
    names = ["notification", "user_notification", "user", "device", "user_completion", "role",
             "faculty", "department", "year", "subject", "attachment", "log"]
    return {n: AsyncMock() for n in names}


@pytest.fixture
def helper(repos):
    h = HelperService(*[repos[n] for n in repos])
    repos["user"].find_one.return_value = ok(SimpleNamespace(id=5, google_refresh_token="enc-refresh"))
    repos["attachment"].find_one.return_value = ok(None)  # nothing identical exists yet
    repos["attachment"].create.side_effect = lambda a: ok(a)
    h.verify_file_exists_on_drive = AsyncMock(return_value=ok(FILE))
    return h


async def create(helper, **over):
    args = dict(is_file=True, url=DRIVE_URL, author_id=5, source_name="task_id", source_id=9)
    args.update(over)
    return await helper.create_attachment(**args)


# ---------- file attachments (Google Drive) ----------
async def test_drive_file_is_verified_and_stored_with_its_metadata(helper, repos):
    res = await create(helper)
    assert res.success and res.code == 201
    attachment = res.data
    assert attachment.is_file is True and attachment.url == DRIVE_URL
    assert attachment.task_id == 9 and attachment.author_id == 5
    assert attachment.author_google_refresh_token == "enc-refresh"  # so the file can be managed later
    assert attachment.details["file_data"]["name"] == "a.pdf"
    helper.verify_file_exists_on_drive.assert_awaited_once_with(DRIVE_URL)


async def test_fetched_folder_info_is_kept_in_the_details(helper):
    res = await create(helper, fetched=True)
    assert res.data.details["fetched"] is True


async def test_non_drive_url_is_refused_for_a_file(helper):
    res = await create(helper, url="https://example.com/a.pdf")
    assert res.code == 400 and "Drive" in res.message
    helper.verify_file_exists_on_drive.assert_not_called()


async def test_drive_errors_are_forwarded(helper):
    helper.verify_file_exists_on_drive.return_value = fail(404, "File not found on Google Drive")
    res = await create(helper)
    assert res.code == 404


async def test_drive_returning_nothing_is_a_404(helper):
    helper.verify_file_exists_on_drive.return_value = ok(None)
    assert (await create(helper)).code == 404


# ---------- link attachments ----------
async def test_external_link_keeps_its_title_and_skips_drive(helper):
    res = await create(helper, is_file=False, url="https://example.com/page", link_title="Reading")
    assert res.success and res.data.details == {"link_title": "Reading"}
    helper.verify_file_exists_on_drive.assert_not_called()


async def test_link_without_a_title_gets_an_empty_one(helper):
    res = await create(helper, is_file=False, url="https://example.com/page")
    assert res.data.details["link_title"] == ""


async def test_invalid_external_url_is_refused(helper):
    res = await create(helper, is_file=False, url="not a url")
    assert res.code == 400 and res.message == "Invalid URL"


# ---------- input validation ----------
async def test_url_is_required(helper):
    assert (await create(helper, url="")).code == 400


async def test_unknown_source_names_are_refused(helper):
    res = await create(helper, source_name="no_such_column")
    assert res.code == 400 and "Invalid source name" in res.message


@pytest.mark.parametrize("source", ["user_id", "event_logo_id", "event_organizer_logo_id"])
async def test_special_sources_do_not_set_a_column_on_the_attachment(helper, source):
    res = await create(helper, source_name=source, source_id=3)
    assert res.success and res.code == 201
    assert getattr(res.data, source, None) is None  # linked from the owning side instead


async def test_unknown_author_is_a_404(helper, repos):
    repos["user"].find_one.return_value = ok(None)
    res = await create(helper)
    assert res.code == 404 and res.message == "Author not found"


async def test_author_lookup_failure_is_forwarded(helper, repos):
    repos["user"].find_one.return_value = fail(503, "db")
    assert (await create(helper)).code == 503


# ---------- deduplication ----------
async def test_identical_attachment_is_reused_not_duplicated(helper, repos):
    existing = SimpleNamespace(id=77)
    repos["attachment"].find_one.return_value = ok(existing)
    res = await create(helper)
    assert res.success and res.code == 200 and res.data is existing
    repos["attachment"].create.assert_not_called()
    helper.verify_file_exists_on_drive.assert_not_called()  # no Drive call for a known file


async def test_duplicate_lookup_failure_is_forwarded(helper, repos):
    repos["attachment"].find_one.return_value = fail(500, "x")
    assert (await create(helper)).code == 500


# ---------- persistence ----------
async def test_repository_failure_is_forwarded(helper, repos):
    repos["attachment"].create.side_effect = None
    repos["attachment"].create.return_value = fail(409, "conflict")
    assert (await create(helper)).code == 409


async def test_repository_returning_nothing_is_a_500(helper, repos):
    repos["attachment"].create.side_effect = None
    repos["attachment"].create.return_value = ok(None)
    assert (await create(helper)).code == 500


async def test_unexpected_exception_is_a_500(helper, repos):
    repos["user"].find_one.side_effect = RuntimeError("boom")
    res = await create(helper)
    assert res.code == 500 and "boom" in res.error
