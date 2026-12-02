import json
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from core.dtos.yearDtos import YearSearchDto
from core.models.queryModel import QueryModel
from core.utils.parser import Parser
from core.utils.responseHandler import ResponseHandler

ALLOWED = ["https://cu-portal.com", "http://localhost:5173"]


def body(response):
    return json.loads(response.body)


# ---------- generate_response ----------
def test_generate_response_shape():
    res = ResponseHandler.generate_response(True, 201, "made", {"id": 1}, next_page=True)
    assert res.status_code == 201
    assert body(res) == {"success": True, "message": "made", "data": {"id": 1}, "next_page": True}


def test_generate_response_defaults_status_from_success_flag():
    assert ResponseHandler.generate_response(True, None).status_code == 200
    assert ResponseHandler.generate_response(False, None).status_code == 500


def test_generate_response_serialises_pydantic_models():
    class M(BaseModel):
        a: int

    assert body(ResponseHandler.generate_response(True, 200, data=M(a=1)))["data"] == {"a": 1}


def test_generate_response_extra_kwargs_are_included():
    assert body(ResponseHandler.generate_response(False, 400, error="x"))["error"] == "x"


# ---------- streaming / redirect ----------
def test_streaming_response_sets_safe_content_disposition():
    res = ResponseHandler.generate_streaming_response(b"data", "résumé.pdf", "application/pdf")
    header = res.headers["content-disposition"]
    assert 'filename="rsum.pdf"' in header and "filename*=UTF-8''r%C3%A9sum%C3%A9.pdf" in header
    assert res.media_type == "application/pdf"


def test_streaming_response_non_ascii_only_name_falls_back_to_download():
    res = ResponseHandler.generate_streaming_response(b"x", "ملف")
    assert 'filename="download"' in res.headers["content-disposition"]


def test_redirect_requires_url_or_request():
    with pytest.raises(ValueError):
        ResponseHandler.generate_redirect_response()


def test_redirect_with_explicit_url():
    res = ResponseHandler.generate_redirect_response("https://example.com/x")
    assert res.status_code == 307 and res.headers["location"] == "https://example.com/x"


# ---------- CORS ----------
def cors_request(origin=None, referer=None):
    headers = {}
    if origin:
        headers["origin"] = origin
    if referer:
        headers["referer"] = referer
    return SimpleNamespace(headers=headers)


def test_preflight_allowed_origin():
    res = ResponseHandler.generate_preflight_response(cors_request("https://cu-portal.com"), ALLOWED)
    assert res.status_code == 204
    assert res.headers["access-control-allow-origin"] == "https://cu-portal.com"
    assert res.headers["access-control-allow-credentials"] == "true"
    assert "PATCH" in res.headers["access-control-allow-methods"]


def test_disallowed_origin_is_replaced_with_403():
    ok = JSONResponse({"ok": True})
    res = ResponseHandler.attach_cors_headers(cors_request("https://evil.example"), ok, ALLOWED)
    assert res.status_code == 403
    assert "not allowed" in body(res)["message"]


def test_missing_origin_falls_back_to_referer_and_is_checked():
    res = ResponseHandler.attach_cors_headers(
        cors_request(referer="https://evil.example/page/"), JSONResponse({}), ALLOWED
    )
    assert res.status_code == 403


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason=(
        "KNOWN BUG (security): attach_cors_headers waves through any origin whose text "
        "contains 'google' (`\"google\" not in real_origin`), so https://evil-google.com "
        "or https://google.attacker.net bypass the allow-list."
    ),
)
@pytest.mark.parametrize(
    "origin",
    [
        "https://evil-google.com",
        "https://google.attacker.net",
        "https://attacker.net/?google",
        "https://notgoogle.example",
    ],
)
def test_lookalike_google_origins_are_rejected(origin):
    res = ResponseHandler.attach_cors_headers(cors_request(origin), JSONResponse({}), ALLOWED)
    assert res.status_code == 403


def test_no_origin_or_referer_is_allowed_with_wildcard():
    res = ResponseHandler.attach_cors_headers(cors_request(), JSONResponse({}), ALLOWED)
    assert res.status_code == 200
    assert res.headers["access-control-allow-origin"] == "*"


def test_exception_is_converted_to_error_response_with_cors_headers():
    res = ResponseHandler.attach_cors_headers(
        cors_request("https://cu-portal.com"), HTTPException(status_code=418, detail="teapot"), ALLOWED
    )
    assert res.status_code == 418 and body(res)["message"] == "teapot"
    assert res.headers["access-control-allow-origin"] == "https://cu-portal.com"


def test_generic_exception_becomes_500():
    res = ResponseHandler.attach_cors_headers(
        cors_request("https://cu-portal.com"), RuntimeError("boom"), ALLOWED
    )
    assert res.status_code == 500


# ---------- Parser.parse_query ----------
QM = QueryModel[YearSearchDto]


def parse(query):
    return Parser.parse_query(QM)(query)


def test_parse_query_none_returns_defaults():
    result = parse(None)
    assert result.data is None and result.is_and is True and result.page is None


def test_parse_query_valid_json():
    result = parse(json.dumps({"data": {"id": 3}, "includes": ["users"], "page": 2, "limit": 10}))
    assert result.data.id == 3 and result.includes == ["users"] and result.page == 2


def test_parse_query_url_encoded_json():
    from urllib.parse import quote

    assert parse(quote(json.dumps({"descending": True}))).descending is True


def test_parse_query_double_encoded_json_string():
    assert parse(json.dumps(json.dumps({"is_exact": True}))).is_exact is True


@pytest.mark.parametrize("bad", ["{oops", "[1,2]", json.dumps({"page": 0}), json.dumps({"limit": "x"})])
def test_parse_query_rejects_invalid_input(bad):
    with pytest.raises(ValueError):
        parse(bad)


def test_parse_query_requires_a_class():
    with pytest.raises(ValueError):
        Parser.parse_query(None)("{}")
