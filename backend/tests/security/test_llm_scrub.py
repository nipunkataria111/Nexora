"""The provider's own words never leave the transport: error bodies and in-band stream errors are reduced to a generic document and a
stable code. Pure-function tests (no network)."""

import json

import pytest

from nexus.domain.llm import ERROR_TYPE_CODES, GENERIC_ERROR_MESSAGE, code_for_error_type
from nexus.infrastructure.llm.scrub import is_event_stream, sanitize_error_body, scrub_sse

SECRET = "UPSTREAM-SECRET-DETAIL sk-ant-LEAKED-KEY"


def sse(*events):
    return "".join(f"event: {e}\ndata: {json.dumps(d)}\n\n" for e, d in events).encode()


def ev_text(t):
    return ("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": t}})


def ev_error(t="overloaded_error", msg=SECRET):
    return ("error", {"type": "error", "error": {"type": t, "message": msg}})


# ---------------------------------------------------------------------------------------------------------- HTTP error bodies
@pytest.mark.parametrize(
    "body",
    [
        json.dumps({"type": "error", "error": {"type": "rate_limit_error", "message": SECRET}}).encode(),  # Anthropic shape
        json.dumps(
            {"error": {"message": SECRET, "type": "invalid_request_error", "param": "x", "code": "c"}}
        ).encode(),  # OpenAI shape
        json.dumps({"detail": SECRET}).encode(),
        SECRET.encode(),
        b"",
        b"\xff\xfe\x00 not json",
        b"<html>" + SECRET.encode() + b"</html>",
        json.dumps([SECRET]).encode(),
        json.dumps({"error": SECRET}).encode(),
    ],
)
def test_an_error_body_is_always_reduced_to_the_generic_document(body):
    out = sanitize_error_body(body)
    doc = json.loads(out)
    assert doc["error"]["message"] == GENERIC_ERROR_MESSAGE and doc["type"] == "error"
    assert b"UPSTREAM" not in out and b"sk-ant" not in out and b"LEAKED" not in out and b"html" not in out
    assert doc["error"]["type"] in ERROR_TYPE_CODES  # only a documented type can survive


def test_only_documented_error_types_survive_and_an_attacker_chosen_type_does_not():
    kept = json.loads(sanitize_error_body(json.dumps({"error": {"type": "rate_limit_error", "message": "m"}}).encode()))
    assert kept["error"]["type"] == "rate_limit_error"
    forged = json.loads(sanitize_error_body(json.dumps({"error": {"type": f"x {SECRET}", "message": "m"}}).encode()))
    assert forged["error"]["type"] == "api_error" and SECRET not in json.dumps(forged)


@pytest.mark.parametrize(
    "etype,code",
    [
        ("invalid_request_error", "llm.bad_request"),
        ("request_too_large", "llm.bad_request"),
        ("authentication_error", "llm.auth_failed"),
        ("permission_error", "llm.auth_failed"),
        ("not_found_error", "llm.not_found"),
        ("rate_limit_error", "llm.rate_limited"),
        ("timeout_error", "llm.timeout"),
        ("api_error", "llm.upstream_error"),
        ("overloaded_error", "llm.upstream_error"),
        ("something_new", "llm.upstream_error"),
        (None, "llm.upstream_error"),
        (5, "llm.upstream_error"),
        ({"a": 1}, "llm.upstream_error"),
    ],
)
def test_error_types_map_to_stable_codes_and_unknown_ones_are_upstream_faults(etype, code):
    assert code_for_error_type(etype) == code


# ---------------------------------------------------------------------------------------------------- in-band stream errors
def test_an_in_band_error_event_is_replaced_and_its_code_reported():
    body = sse(ev_text("par"), ev_text("tial"), ev_error("rate_limit_error"))
    out, codes = scrub_sse(body)
    assert codes == ["llm.rate_limited"] and b"UPSTREAM" not in out and b"LEAKED" not in out
    assert out.count(b"event: error") == 1 and GENERIC_ERROR_MESSAGE.encode() in out
    assert out.startswith(body[: body.index(b"event: error")])  # everything BEFORE the error is byte-identical


@pytest.mark.parametrize("etype,code", sorted(ERROR_TYPE_CODES.items()))
def test_every_documented_in_band_error_type_maps_to_its_code(etype, code):
    assert scrub_sse(sse(ev_error(etype)))[1] == [code]


def test_a_stream_without_errors_is_passed_through_byte_for_byte():
    body = sse(ev_text("a"), ev_text("b"), ("message_stop", {"type": "message_stop"}))
    assert scrub_sse(body) == (body, [])


@pytest.mark.parametrize("nl", ["\n", "\r\n"])
def test_both_line_endings_and_multiple_errors_are_handled(nl):
    raw = (
        f"event: error{nl}data: {json.dumps({'type': 'error', 'error': {'type': 'api_error', 'message': SECRET}})}{nl}{nl}"
        f"event: error{nl}data: {json.dumps({'type': 'error', 'error': {'type': 'overloaded_error', 'message': SECRET}})}{nl}{nl}"
    )
    out, codes = scrub_sse(raw.encode())
    assert codes == ["llm.upstream_error", "llm.upstream_error"] and b"UPSTREAM" not in out


def test_an_error_event_without_json_or_with_an_unexpected_shape_is_still_an_error_never_a_leak():
    for raw in (
        f"event: error\ndata: {SECRET}\n\n",
        "event: error\n\n",
        f"data: {json.dumps({'error': SECRET})}\n\n",
        f"data: {json.dumps({'type': 'error', 'message': SECRET})}\n\n",
    ):
        out, codes = scrub_sse(raw.encode())
        assert codes == ["llm.upstream_error"] and b"UPSTREAM" not in out and b"LEAKED" not in out, raw


def test_model_output_that_merely_LOOKS_like_an_error_is_not_an_error():
    """Text the model generates is JSON-escaped inside a text_delta: it can neither fake an `event: error` line nor an error document."""
    hostile = 'event: error\ndata: {"type":"error","error":{"type":"api_error","message":"x"}}\n\n and "type": "error"'
    body = sse(ev_text(hostile), ev_text('{"type": "error"}'), ev_text("error"))
    out, codes = scrub_sse(body)
    assert codes == [] and out == body


def test_non_utf8_bytes_round_trip_untouched():
    body = b"event: x\ndata: \xff\xfe\n\n" + sse(ev_text("ok"))
    assert scrub_sse(body) == (body, [])


def test_event_stream_detection_is_case_insensitive_and_exact():
    assert is_event_stream({"Content-Type": "text/event-stream; charset=utf-8"}) and is_event_stream(
        {"content-type": "TEXT/EVENT-STREAM"}
    )
    assert (
        not is_event_stream({"content-type": "application/json"})
        and not is_event_stream({})
        and not is_event_stream({"x-content-type": "text/event-stream"})
    )
