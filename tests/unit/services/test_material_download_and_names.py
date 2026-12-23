"""MaterialService: unique naming and the streamed ZIP download.

The ZIP writer is hand-rolled (ZIP64 + data descriptors), so the strongest check is to feed
its output to the standard library's reader.
"""

import io
import zipfile
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from business.services.materialService import MaterialService
from core.models.fileModels import DownloadedFileModel
from tests.unit.helpers import fail, ok

WHEN = datetime(2024, 5, 17, 13, 45, 30, tzinfo=timezone.utc)


@pytest.fixture
def repos():
    return SimpleNamespace(material=AsyncMock(), subject=AsyncMock(), user=AsyncMock(), week=AsyncMock())


@pytest.fixture
def svc(repos, mock_logger, mock_helper):
    return MaterialService(repos.material, repos.subject, repos.user, repos.week, mock_logger, mock_helper)


def material(id=1, name="m", type="file", parent_id=None, url="https://drive/x", details=None, attachment=True):
    att = SimpleNamespace(id=id, url=url, details=details or {}) if attachment else None
    return SimpleNamespace(
        id=id,
        name=name,
        material_type=type,
        parent_id=parent_id,
        attachment=att,
        updated_at=WHEN,
        created_at=WHEN,
    )


def node(mat, children=()):
    return {"material": mat, "children": list(children)}


async def collect(gen):
    return b"".join([chunk async for chunk in gen])


# ---------- _sanitize_zip_name ----------
@pytest.mark.parametrize(
    "raw,expected",
    [
        ("report.pdf", "report.pdf"),
        ("a/b\\c", "a_b_c"),
        ('we:ird*na?me"<>|', "we_ird_na_me_"),
        ("  .hidden. ", "hidden"),
        ("...", "unnamed"),
        ("", "unnamed"),
        (123, "123"),
    ],
)
def test_sanitize_zip_name(raw, expected):
    assert MaterialService._sanitize_zip_name(raw) == expected


# ---------- _zip_dos_datetime ----------
def test_dos_datetime_packs_fields():
    dos_time, dos_date = MaterialService._zip_dos_datetime(WHEN)
    assert dos_time == (13 << 11) | (45 << 5) | 15
    assert dos_date == ((2024 - 1980) << 9) | (5 << 5) | 17


def test_dos_datetime_clamps_year_range():
    assert MaterialService._zip_dos_datetime(datetime(1970, 1, 1))[1] >> 9 == 0
    assert MaterialService._zip_dos_datetime(datetime(2300, 1, 1))[1] >> 9 == 2107 - 1980


def test_dos_datetime_converts_to_utc():
    from datetime import timedelta

    local = datetime(2024, 5, 17, 15, 0, tzinfo=timezone(timedelta(hours=2)))
    assert MaterialService._zip_dos_datetime(local)[0] >> 11 == 13


# ---------- _get_attachment_file_name ----------
@pytest.mark.parametrize(
    "mime,expected",
    [
        ("application/vnd.google-apps.document", "Doc.docx"),
        ("application/vnd.google-apps.spreadsheet", "Doc.xlsx"),
        ("application/vnd.google-apps.presentation", "Doc.pptx"),
        ("application/pdf; charset=binary", "Doc.pdf"),
        ("", "Doc"),
        ("application/x-unknown-thing", "Doc"),
    ],
)
def test_attachment_file_name_gets_extension_from_mime(svc, mime, expected):
    mat = material(name="ignored")
    mat.attachment.details = {"file_data": {"name": "Doc", "mime_type": mime}}
    assert svc._get_attachment_file_name(mat, mat.attachment) == expected


def test_attachment_file_name_does_not_double_the_extension(svc):
    mat = material()
    mat.attachment.details = {"file_data": {"name": "Doc.PDF", "mime_type": "application/pdf"}}
    assert svc._get_attachment_file_name(mat, mat.attachment) == "Doc.PDF"


def test_attachment_file_name_falls_back_to_material_name_then_id(svc):
    assert svc._get_attachment_file_name(material(name="Slides"), material().attachment) == "Slides"
    nameless = material(id=7, name=None)
    assert svc._get_attachment_file_name(nameless, nameless.attachment) == "material-7"


# ---------- _generate_unique_name ----------
async def test_unique_name_defaults_and_trims(svc, repos):
    repos.material.find_one.return_value = ok(None)
    assert (await svc._generate_unique_name(None, 1, None, "file")).data == "Untitled"
    assert (await svc._generate_unique_name("  Notes  ", 1, None, "file")).data == "Notes"


async def test_unique_name_counts_up_past_taken_names(svc, repos):
    taken = {"Notes", "Notes (1)", "Notes (2)"}

    async def find_one(predicate):
        name = predicate.clauses[0].right.value
        return ok(SimpleNamespace(id=99) if name in taken else None)

    repos.material.find_one.side_effect = find_one
    assert (await svc._generate_unique_name("Notes", 1, None, "file")).data == "Notes (3)"


async def test_unique_name_restarts_numbering_from_a_numbered_input(svc, repos):
    taken = {"Notes", "Notes (1)"}

    async def find_one(predicate):
        name = predicate.clauses[0].right.value
        return ok(SimpleNamespace(id=99) if name in taken else None)

    repos.material.find_one.side_effect = find_one
    assert (await svc._generate_unique_name("Notes (5)", 1, None, "file")).data == "Notes (2)"


async def test_unique_name_keeps_non_numeric_parentheses(svc, repos):
    repos.material.find_one.return_value = ok(None)
    assert (await svc._generate_unique_name("Notes (final)", 1, None, "file")).data == "Notes (final)"


async def test_unique_name_ignores_the_material_being_renamed(svc, repos):
    repos.material.find_one.return_value = ok(SimpleNamespace(id=5))
    assert (await svc._generate_unique_name("Notes", 1, None, "file", material_id=5)).data == "Notes"
    repos.material.find_one.side_effect = [ok(SimpleNamespace(id=6)), ok(None)]
    assert (await svc._generate_unique_name("Notes", 1, None, "file", material_id=5)).data == "Notes (1)"


async def test_unique_name_failures(svc, repos):
    repos.material.find_one.return_value = fail(500, "db")
    assert (await svc._generate_unique_name("N", 1, None, "file")).code == 500
    repos.material.find_one.side_effect = RuntimeError
    assert (await svc._generate_unique_name("N", 1, None, "file")).code == 500


# ---------- _has_selected_ancestor ----------
async def test_selected_ancestor_detection(svc, repos):
    chain = {2: material(id=2, parent_id=1), 1: material(id=1, parent_id=None)}
    repos.material.find_one.side_effect = lambda predicate: ok(chain[predicate.right.value])
    child = material(id=3, parent_id=2)
    assert await svc._has_selected_ancestor(child, {1}) is True
    assert await svc._has_selected_ancestor(child, {2}) is True
    assert await svc._has_selected_ancestor(child, {9}) is False
    assert await svc._has_selected_ancestor(material(parent_id=None), {1}) is False


async def test_selected_ancestor_survives_cycles_and_lookup_failures(svc, repos):
    a, b = material(id=1, parent_id=2), material(id=2, parent_id=1)
    chain = {1: a, 2: b}
    repos.material.find_one.side_effect = lambda predicate: ok(chain[predicate.right.value])
    assert await svc._has_selected_ancestor(material(id=3, parent_id=1), {99}) is False
    repos.material.find_one.side_effect = None
    repos.material.find_one.return_value = fail(500, "x")
    assert await svc._has_selected_ancestor(material(id=3, parent_id=1), {99}) is False
    repos.material.find_one.return_value = ok(None)
    assert await svc._has_selected_ancestor(material(id=3, parent_id=1), {99}) is False


# ---------- _build_download_tree ----------
async def test_tree_for_a_plain_file(svc):
    res = await svc._build_download_tree(material())
    assert res.success and res.data["children"] == []


@pytest.mark.parametrize("kind", ["youtube", "drive", "external", "file"])
async def test_tree_accepts_downloadable_types(svc, kind):
    assert (await svc._build_download_tree(material(type=kind))).success


async def test_tree_rejects_unknown_types_and_missing_attachments(svc):
    assert (await svc._build_download_tree(material(type="weird"))).code == 400
    assert (await svc._build_download_tree(material(attachment=False))).code == 400
    assert (await svc._build_download_tree(material(url=None))).code == 400


async def test_tree_walks_nested_folders(svc, repos):
    leaf = material(id=3, name="leaf")
    sub = material(id=2, type="folder", name="sub")
    root = material(id=1, type="folder", name="root")
    children = {1: [sub], 2: [leaf]}
    repos.material.find.side_effect = lambda predicate, *a, **k: ok(children[predicate.right.value])
    res = await svc._build_download_tree(root)
    assert res.success
    assert res.data["children"][0]["children"][0]["material"] is leaf


async def test_tree_propagates_errors(svc, repos):
    folder = material(type="folder")
    repos.material.find.return_value = fail(500, "f")
    assert (await svc._build_download_tree(folder)).code == 500
    repos.material.find.return_value = ok([material(type="weird")])
    assert (await svc._build_download_tree(folder)).code == 400
    repos.material.find.side_effect = RuntimeError
    assert (await svc._build_download_tree(folder)).code == 500


# ---------- _stream_attachment_file ----------
def stream_of(chunks):
    async def gen():
        for chunk in chunks:
            yield chunk

    return gen()


async def test_attachment_stream_uses_stored_file_id(svc, mock_helper):
    mock_helper.download_file_from_drive = AsyncMock(
        return_value=ok(DownloadedFileModel(name="n", size="1", content=stream_of([b"ab", b"", b"cd"])))
    )
    att = SimpleNamespace(id=1, url="u", details={"file_data": {"id": "FID"}})
    assert await collect(svc._stream_attachment_file(att)) == b"abcd"
    mock_helper.download_file_from_drive.assert_awaited_once_with("FID")


async def test_attachment_stream_falls_back_to_url_id(svc, mock_helper):
    mock_helper.get_file_id_from_url = MagicMock(return_value="FROM_URL")
    mock_helper.download_file_from_drive = AsyncMock(
        return_value=ok(DownloadedFileModel(name="n", size="1", content=stream_of([b"x"])))
    )
    await collect(svc._stream_attachment_file(SimpleNamespace(id=1, url="u", details=None)))
    mock_helper.download_file_from_drive.assert_awaited_once_with("FROM_URL")


async def test_attachment_stream_errors(svc, mock_helper):
    mock_helper.get_file_id_from_url = MagicMock(return_value=None)
    with pytest.raises(ValueError, match="file ID"):
        await collect(svc._stream_attachment_file(SimpleNamespace(id=1, url="u", details={})))
    att = SimpleNamespace(id=1, url="u", details={"file_data": {"id": "F"}})
    mock_helper.download_file_from_drive = AsyncMock(return_value=fail(403, "no access"))
    with pytest.raises(ValueError, match="no access"):
        await collect(svc._stream_attachment_file(att))
    mock_helper.download_file_from_drive.return_value = ok(None)
    with pytest.raises(ValueError, match="No download stream"):
        await collect(svc._stream_attachment_file(att))


# ---------- _iter_links_content ----------
async def test_links_file_content(svc):
    mats = [
        material(id=1, name="Video", type="youtube", url="https://y/1"),
        material(id=2, name="Titled", type="external", url="https://e/2", details={"link_title": "Nice title"}),
        material(id=3, type="drive", attachment=False),
        material(id=4, type="drive", url=None),
    ]
    text = (await collect(svc._iter_links_content(mats))).decode()
    assert text == "Video: https://y/1\nNice title: https://e/2\n"


# ---------- _iter_download_members ----------
async def members(svc, tree):
    return [m async for m in svc._iter_download_members(tree)]


async def test_folder_members_list_dirs_files_and_links(svc, mock_helper):
    mock_helper.download_file_from_drive = AsyncMock()
    folder = material(id=1, type="folder", name="Week 1")
    f = material(id=2, name="slides", details={"file_data": {"name": "slides.pdf"}})
    link = material(id=3, type="youtube", name="vid", url="https://y")
    inner = material(id=4, type="folder", name="extra")
    tree = node(folder, [node(f), node(link), node(inner)])
    out = await members(svc, tree)
    assert [m[0] for m in out] == ["Week 1/", "Week 1/slides.pdf", "Week 1/extra/", "Week 1/links.txt"]
    assert out[0][2] & 0o40000  # directory mode
    assert out[1][3] is not None


async def test_member_names_are_sanitized_and_nested(svc):
    folder = material(id=1, type="folder", name="a/b")
    inner = material(id=2, type="folder", name="c:d")
    tree = node(folder, [node(inner)])
    assert [m[0] for m in await members(svc, tree)] == ["a_b/", "a_b/c_d/"]


async def test_root_link_material_produces_no_member(svc):
    assert await members(svc, node(material(type="drive"))) == []


async def test_file_without_attachment_is_an_error(svc):
    with pytest.raises(ValueError, match="downloadable"):
        await members(svc, node(material(attachment=False)))


async def test_roots_collect_links_into_top_level_links_txt(svc):
    roots = [
        node(material(id=1, type="youtube", name="v", url="https://y")),
        node(material(id=2, type="folder", name="F")),
    ]
    names = [m[0] async for m in svc._iter_download_zip_members(roots)]
    assert names == ["F/", "links.txt"]


# ---------- real ZIP round trip ----------
async def build_zip(svc, roots):
    return await collect(svc._stream_download_zip(roots))


async def test_zip_round_trip_with_nested_folders_and_links(svc, mock_helper):
    payloads = {"F1": b"hello world" * 1000, "F2": b"second"}

    async def download(file_id):
        return ok(DownloadedFileModel(name="n", size="1", content=stream_of([payloads[file_id][:5], payloads[file_id][5:]])))

    mock_helper.download_file_from_drive = download
    folder = material(id=1, type="folder", name="Course")
    a = material(id=2, name="a", details={"file_data": {"id": "F1", "name": "a.txt"}})
    b = material(id=3, name="b", details={"file_data": {"id": "F2", "name": "b.txt"}})
    link = material(id=4, type="external", name="site", url="https://site.io")
    standalone = material(id=5, name="solo", details={"file_data": {"id": "F2", "name": "solo.txt"}})
    roots = [node(folder, [node(a), node(link), node(b)]), node(standalone)]

    blob = await build_zip(svc, roots)
    archive = zipfile.ZipFile(io.BytesIO(blob))
    assert archive.testzip() is None
    assert sorted(archive.namelist()) == ["Course/", "Course/a.txt", "Course/b.txt", "Course/links.txt", "solo.txt"]
    assert archive.read("Course/a.txt") == payloads["F1"]
    assert archive.read("Course/b.txt") == payloads["F2"]
    assert archive.read("solo.txt") == payloads["F2"]
    assert archive.read("Course/links.txt").decode() == "site: https://site.io\n"
    assert archive.getinfo("Course/a.txt").file_size == len(payloads["F1"])
    assert archive.getinfo("Course/a.txt").compress_size < len(payloads["F1"])  # actually deflated
    assert archive.getinfo("Course/").is_dir()


async def test_zip_keeps_unicode_names(svc, mock_helper):
    mock_helper.download_file_from_drive = AsyncMock(
        return_value=ok(DownloadedFileModel(name="n", size="1", content=stream_of([b"x"])))
    )
    mat = material(id=1, name="محاضرة", details={"file_data": {"id": "F", "name": "محاضرة ١.pdf", "mime_type": "application/pdf"}})
    archive = zipfile.ZipFile(io.BytesIO(await build_zip(svc, [node(mat)])))
    assert archive.namelist() == ["محاضرة ١.pdf"]


async def test_zip_of_nothing_is_a_valid_empty_archive(svc):
    archive = zipfile.ZipFile(io.BytesIO(await build_zip(svc, [])))
    assert archive.namelist() == []


async def test_zip_skips_empty_chunks_and_empty_files(svc, mock_helper):
    mock_helper.download_file_from_drive = AsyncMock(
        return_value=ok(DownloadedFileModel(name="n", size="0", content=stream_of([b"", b""])))
    )
    mat = material(id=1, details={"file_data": {"id": "F", "name": "empty.bin"}})
    archive = zipfile.ZipFile(io.BytesIO(await build_zip(svc, [node(mat)])))
    assert archive.read("empty.bin") == b""


async def test_zip_rejects_absurdly_long_names(svc, mock_helper):
    mat = material(id=1, details={"file_data": {"id": "F", "name": "x" * 70000}})
    mock_helper.download_file_from_drive = AsyncMock()
    with pytest.raises(ValueError, match="too long"):
        await build_zip(svc, [node(mat)])


# ---------- download_many ----------
def dto(*ids):
    return SimpleNamespace(material_ids=list(ids))


async def test_download_many_builds_a_named_zip_stream(svc, repos, mock_helper):
    repos.material.find_one.return_value = ok(material(id=1))
    res = await svc.download_many(dto(1))
    assert res.success
    assert res.data["filename"].startswith("archive_") and res.data["filename"].endswith(".zip")
    assert hasattr(res.data["stream"], "__aiter__")


async def test_download_many_skips_items_inside_selected_folders(svc, repos):
    parent = material(id=1, type="folder")
    child = material(id=2, parent_id=1)
    repos.material.find_one.side_effect = [ok(parent), ok(child)]
    repos.material.find.return_value = ok([child])
    svc._has_selected_ancestor = AsyncMock(side_effect=[False, True])
    roots_seen = []

    def spy(roots):
        roots_seen.extend(roots)
        return "STREAM"

    svc._stream_download_zip = spy
    res = await svc.download_many(dto(1, 2))
    assert res.success and res.data["stream"] == "STREAM"
    assert [r["material"].id for r in roots_seen] == [1]


async def test_download_many_failures(svc, repos):
    repos.material.find_one.return_value = fail(500, "f")
    assert (await svc.download_many(dto(1))).code == 500
    repos.material.find_one.return_value = ok(None)
    assert (await svc.download_many(dto(1))).code == 404
    repos.material.find_one.return_value = ok(material(type="weird"))
    assert (await svc.download_many(dto(1))).code == 400
    repos.material.find_one.return_value = ok(material(id=2, parent_id=1))
    svc._has_selected_ancestor = AsyncMock(return_value=True)
    assert (await svc.download_many(dto(2))).code == 404  # nothing left to download
    repos.material.find_one.side_effect = RuntimeError
    assert (await svc.download_many(dto(1))).code == 500
