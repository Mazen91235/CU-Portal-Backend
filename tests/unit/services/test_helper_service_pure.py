"""HelperService functions that need no I/O: file/MIME helpers, URL helpers, notification text."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from business.services.helperService import HelperService
from core.entities.notification import Notification


@pytest.fixture
def helper():
    return HelperService(*[MagicMock() for _ in range(12)])


# ---------- Drive URL <-> id ----------
@pytest.mark.parametrize(
    "url,expected",
    [
        ("https://drive.google.com/file/d/ABC123/view?usp=sharing", "ABC123"),
        ("https://drive.google.com/drive/folders/FOLDER9", "FOLDER9"),
        ("https://drive.google.com/drive/folders/FOLDER9/", "FOLDER9"),
        ("https://drive.google.com/open?id=XYZ&usp=sharing", "XYZ"),
        ("https://drive.google.com/uc?export=view&id=QQQ", "QQQ"),
        ("  https://drive.google.com/file/d/PAD/view  ", "PAD"),
        ("https://example.com/file/d/ABC/view", None),  # not a Drive host
        ("https://drive.google.com/", None),  # no id
        ("", None),
        (None, None),
    ],
)
def test_get_file_id_from_url(helper, url, expected):
    assert helper.get_file_id_from_url(url) == expected


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason=(
        "KNOWN BUG: for /folders/ URLs get_file_id_from_url only splits on '/', so the query "
        "string stays attached ('FOLDER9?usp=sharing'). The 'Share' button always produces "
        "that suffix, so the resulting id is invalid for the Drive API. (/file/d/ and id= "
        "URLs are handled correctly.)"
    ),
)
@pytest.mark.parametrize(
    "url",
    [
        "https://drive.google.com/drive/folders/FOLDER9?usp=sharing",
        "https://drive.google.com/drive/folders/FOLDER9?usp=drive_link&x=1",
    ],
)
def test_folder_url_with_query_string_yields_a_clean_id(helper, url):
    assert helper.get_file_id_from_url(url) == "FOLDER9"


@pytest.mark.parametrize(
    "file_id,expected",
    [
        ("ABC", "https://drive.google.com/uc?export=view&id=ABC"),
        ("  ABC  ", "https://drive.google.com/uc?export=view&id=ABC"),
        ("", None),
        ("   ", None),
        (None, None),
    ],
)
def test_get_file_url_from_id(helper, file_id, expected):
    assert helper.get_file_url_from_id(file_id) == expected


def test_file_id_round_trips_through_url(helper):
    assert helper.get_file_id_from_url(helper.get_file_url_from_id("R0und-Trip_1")) == "R0und-Trip_1"


# ---------- MIME classification ----------
@pytest.mark.parametrize(
    "mime,expected_type,result",
    [
        ("image/png", "image", True),
        ("application/pdf", "pdf", True),
        ("application/msword", "doc", True),
        ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", "docx", True),
        ("application/vnd.google-apps.document", "doc", True),
        ("application/vnd.ms-excel", "sheet", True),
        ("application/vnd.google-apps.spreadsheet", "xlsx", True),
        ("application/vnd.ms-powerpoint", "ppt", True),
        ("application/vnd.google-apps.presentation", "presentation", True),
        ("video/mp4", "video", True),
        ("audio/mpeg", "audio", True),
        ("text/plain", "text", True),
        ("application/json", "json", True),
        ("application/zip", "zip", True),
        ("application/x-7z-compressed", "archive", True),
        ("application/vnd.google-apps.folder", "folder", True),
        ("application/vnd.google-apps.form", "gdrive", True),
        ("image/png", "pdf", False),
        ("application/pdf", "image", False),
        ("video/mp4", "audio", False),
        ("anything", "not-a-type", False),
        ("  IMAGE/PNG  ", " Image ", True),  # trimmed and case-insensitive
    ],
)
def test_verify_file_type(helper, mime, expected_type, result):
    assert helper.verify_file_type(mime, expected_type) is result


@pytest.mark.parametrize(
    "mime,expected",
    [
        ("image/jpeg", "image"),
        ("application/pdf", "pdf"),
        ("application/msword", "doc"),
        ("application/vnd.ms-excel", "sheet"),
        ("application/vnd.ms-powerpoint", "ppt"),
        ("video/webm", "video"),
        ("audio/wav", "audio"),
        ("text/csv", "text"),
        ("application/zip", "archive"),
        ("application/vnd.google-apps.document", "doc"),
        ("application/vnd.google-apps.form", "gdrive"),
        ("application/x-unknown-thing", "archive"),
        ("application/something-else", "unknown"),
        ("", "unknown"),
    ],
)
def test_get_file_type(helper, mime, expected):
    assert helper.get_file_type(mime) == expected


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason=(
        "KNOWN BUG: get_file_type tests 'gdrive' before 'folder', and every Drive folder MIME "
        "type contains 'vnd.google-apps', so a folder is classified 'gdrive' and 'folder' is "
        "unreachable (dead branch)."
    ),
)
def test_drive_folder_is_classified_as_folder(helper):
    assert helper.get_file_type("application/vnd.google-apps.folder") == "folder"


# ---------- sizes ----------
@pytest.mark.parametrize(
    "raw,expected",
    [
        ("0", "0.00 B"),
        ("512", "512.00 B"),
        ("1024", "1.00 KB"),
        ("1536", "1.50 KB"),
        ("1048576", "1.00 MB"),
        ("5368709120", "5.00 GB"),
        ("1125899906842624", "1.00 PB"),
        ("12 MB", "12 MB"),  # already formatted -> returned unchanged
        ("", "Unknown"),
        ("abc", "Unknown"),
    ],
)
def test_format_size(helper, raw, expected):
    assert helper._format_size(raw) == expected


@pytest.mark.parametrize(
    "size,limit,expected",
    [
        ("5 MB", 10 * 1024**2, True),
        ("10 MB", 10 * 1024**2, True),  # boundary is inclusive
        ("10.1 MB", 10 * 1024**2, False),
        ("512 KB", 1024**2, True),
        ("2 GB", 1024**3, False),
        ("100 B", 100, True),
        ("100B", 99, False),
        ("", 1000, False),
        (None, 1000, False),
        ("lots", 1000, False),
        ("5 XB", 1000, False),
    ],
)
def test_verify_file_size(helper, size, limit, expected):
    assert helper.verify_file_size(size, limit) is expected


def test_format_file_model_maps_drive_metadata(helper):
    model = helper._format_file_model(
        {"id": "F1", "name": "notes.pdf", "mimeType": "application/pdf", "size": "2048"}
    )
    assert (model.id, model.name, model.size, model.file_type) == ("F1", "notes.pdf", "2.00 KB", "pdf")
    assert model.web_view_link.endswith("export=view&id=F1")
    assert model.web_content_link.endswith("export=download&id=F1")


def test_format_file_model_with_empty_metadata(helper):
    model = helper._format_file_model({})
    assert model.size == "0.00 B" and model.file_type == "unknown"  # size defaults to "0"


# ---------- notification text ----------
@pytest.mark.parametrize(
    "kind,body,title",
    [
        ("announcement", "New announcement: Midterm", "New Announcement has been posted"),
        ("task", "New task added", "New Task has been assigned"),
        ("exam", "New exam", "New Exam has been scheduled"),
        ("event", "new event", "New Event has been created"),
        ("material", "New material", "New Material has been added"),
        ("announcement", "Announcement updated", "Announcement has been updated"),
        ("task", "Task updated", "Task has been updated"),
        ("exam", "Exam updated", "Exam has been updated"),
        ("event", "event updated", "Event has been updated"),
        ("material", "Material updated", "Material has been updated"),
        ("task", "Reminder: due tomorrow", "New Notification"),
        ("unknown", "New thing", "New Notification"),
    ],
)
def test_notification_title(helper, kind, body, title):
    assert helper._get_notification_title(kind, body) == title


def test_notification_title_accepts_the_enum(helper):
    assert (
        helper._get_notification_title(Notification.NotificationType.TASK, "New task")
        == "New Task has been assigned"
    )


def test_new_wins_over_updated_when_both_appear(helper):
    assert helper._get_notification_title("task", "New task updated") == "New Task has been assigned"


# ---------- frontend URLs & email body ----------
@pytest.mark.parametrize(
    "url,expected",
    [
        (None, "https://app.example/"),
        ("", "https://app.example/"),
        ("/tasks/4", "https://app.example/tasks/4"),
        ("tasks/4", "https://app.example/tasks/4"),
        ("https://other.example/x", "https://other.example/x"),
        ("http://other.example/x", "http://other.example/x"),
    ],
)
def test_absolute_frontend_url(helper, monkeypatch, url, expected):
    monkeypatch.setenv("FRONTEND_URL", "https://app.example/")
    assert helper._get_absolute_frontend_url(url) == expected


def test_absolute_frontend_url_defaults_to_localhost(helper, monkeypatch):
    monkeypatch.delenv("FRONTEND_URL", raising=False)
    assert helper._get_absolute_frontend_url("/x") == "http://localhost:5173/x"


def test_notification_email_escapes_user_controlled_text(helper, monkeypatch):
    monkeypatch.setenv("FRONTEND_URL", "https://app.example")
    user = SimpleNamespace(name='<script>alert("x")</script>')
    html = helper._build_notification_email(
        user, "<b>Title</b>", "line1\n<img src=x onerror=alert(1)>", '/p?a="><script>'
    )
    assert "<script>" not in html and "<img src=x" not in html and "<b>Title</b>" not in html
    assert "&lt;script&gt;" in html and "&lt;img" in html
    assert "line1<br>" in html  # newlines become <br>
    assert 'href="https://app.example/p?a=&quot;&gt;&lt;script&gt;"' in html


def test_notification_email_falls_back_to_generic_greeting(helper):
    html = helper._build_notification_email(SimpleNamespace(name=None), "T", "B", None)
    assert "Hello there," in html
