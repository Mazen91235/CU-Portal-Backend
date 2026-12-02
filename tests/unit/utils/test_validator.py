import pytest

from core.utils.validator import Validator


@pytest.mark.parametrize(
    "phone,expected",
    [
        ("01012345678", True),  # local 11 digits
        ("+201012345678", True),  # +20 + 10 digits = 12 digits
        ("201012345678", False),  # 12 digits without '+'
        ("", False),
        ("0101234567a", False),  # non-digit
        ("1012345678", False),  # 10 digits, no country code
        ("11012345678", False),  # 11 digits not starting with 0
        ("+301012345678", False),  # 12 digits, wrong country code
        ("+20101234567", False),  # too short with code
        ("0101+2345678", False),  # '+' not at the start
        ("0101234567890123", False),  # too long
    ],
)
def test_is_valid_phone_number(phone, expected):
    assert Validator.is_valid_phone_number(phone) is expected


@pytest.mark.parametrize(
    "domain,expected",
    [
        ("stud.cu.edu.eg", True),
        ("cu.edu.eg", True),
        ("gmail.com", False),
        ("cu.edu.eg.evil.com", False),
    ],
)
def test_is_allowed_domain(domain, expected):
    assert Validator.is_allowed_domain(domain) is expected


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason=(
        "KNOWN BUG (security): is_allowed_domain uses a plain str.endswith, so any domain that merely "
        "ENDS with 'cu.edu.eg' (e.g. 'evilcu.edu.eg', 'notcu.edu.eg') is treated as a university "
        "domain and skips the manual-approval step. It must match the domain or a '.'-separated "
        "subdomain of it."
    ),
)
@pytest.mark.parametrize("domain", ["evilcu.edu.eg", "notstud.cu.edu.eg", "xcu.edu.eg"])
def test_lookalike_domains_are_not_university_domains(domain):
    assert Validator.is_allowed_domain(domain) is False


def test_allowed_file_type_prefix_match():
    assert Validator.is_allowed_file_type("image/png")
    assert Validator.is_allowed_file_type("pdf")
    assert not Validator.is_allowed_file_type("exe")


def test_allowed_file_type_respects_exclusions():
    assert not Validator.is_allowed_file_type("video/mp4", excluded_types=["video"])
    assert Validator.is_allowed_file_type("image/png", excluded_types=["video"])


@pytest.mark.parametrize(
    "value,expected",
    [("file", True), ("youtube", True), ("folder", True), ("zip", False), ("", False)],
)
def test_is_allowed_type(value, expected):
    assert Validator.is_allowed_type(value) is expected


@pytest.mark.parametrize(
    "url,expected",
    [
        ("https://www.youtube.com/watch?v=abc", True),
        ("https://youtu.be/abc", True),
        ("youtube.com/watch", True),
        ("https://vimeo.com/123", False),
        ("https://evil.com/youtube.com/", False),
    ],
)
def test_is_valid_youtube_url(url, expected):
    assert Validator.is_valid_youtube_url(url) is expected


@pytest.mark.parametrize(
    "url,expected",
    [
        ("https://drive.google.com/file/d/1/view", True),
        ("https://docs.google.com/document/d/1", True),
        ("https://example.com/file", False),
    ],
)
def test_is_valid_drive_url(url, expected):
    assert Validator.is_valid_drive_url(url) is expected


@pytest.mark.parametrize(
    "url,expected",
    [
        ("https://example.com", True),
        ("http://sub.example.org/path?q=1", True),
        ("example.com", False),  # scheme required
        ("ftp://example.com", False),
        ("https://localhost", False),  # needs a TLD
    ],
)
def test_is_valid_external_url(url, expected):
    assert Validator.is_valid_external_url(url) is expected


@pytest.mark.parametrize(
    "url,type_,expected",
    [
        ("https://youtu.be/x", "youtube", True),
        ("https://drive.google.com/x", "drive", True),
        ("https://drive.google.com/x", "file", True),
        ("https://example.com", "external", True),
        ("https://example.com", "folder", False),  # unknown type
        ("https://example.com", "youtube", False),  # wrong host for type
    ],
)
def test_is_valid_url_based_on_type(url, type_, expected):
    assert Validator.is_valid_url_based_on_type(url, type_) is expected


@pytest.mark.parametrize(
    "value,is_int,is_number",
    [
        ("12", True, True),
        ("-3", True, True),
        ("1.5", False, True),
        ("abc", False, False),
        ("", False, False),
    ],
)
def test_is_int_and_is_number(value, is_int, is_number):
    assert Validator.is_int(value) is is_int
    assert Validator.is_number(value) is is_number


def test_background_worker_hostname_when_not_hosted(monkeypatch):
    monkeypatch.setenv("HOSTED", "false")
    assert Validator.validate_hostname_is_background_worker("bg-worker.cu-portal.com")
    assert Validator.validate_hostname_is_background_worker("my.onrender.com")
    assert Validator.validate_hostname_is_background_worker("LOCALHOST")
    assert not Validator.validate_hostname_is_background_worker("evil.com")


def test_background_worker_hostname_when_hosted_allows_any(monkeypatch):
    monkeypatch.setenv("HOSTED", "true")
    assert Validator.validate_hostname_is_background_worker("anything.example")


def test_validate_email_invalid_returns_400(monkeypatch):
    # Avoid DNS lookups: make the library reject the address syntactically.
    res = Validator.validate_email("not-an-email")
    assert not res.success and res.code == 400


def test_validate_email_success_lowercases(monkeypatch):
    import core.utils.validator as mod

    class Validated:
        normalized = "User@Example.COM"

    monkeypatch.setattr(mod, "validate_email", lambda email, **kw: Validated())
    res = Validator.validate_email("User@Example.COM")
    assert res.success and res.data == "user@example.com"
    raw = Validator.validate_email("User@Example.COM", return_validated=True)
    assert isinstance(raw.data, Validated)


def test_validate_email_unexpected_error_returns_500(monkeypatch):
    import core.utils.validator as mod

    def boom(*a, **k):
        raise RuntimeError("dns down")

    monkeypatch.setattr(mod, "validate_email", boom)
    res = Validator.validate_email("a@b.com")
    assert not res.success and res.code == 500
