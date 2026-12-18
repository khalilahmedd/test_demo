import base64
import copy
import hashlib
import json
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch
from xml.sax.saxutils import escape

from assessment_context import burp_xml as bx


REQUEST = (b"GET /v1/groups/demo-group-01/members?access_token=sample-query-credential&limit=2 HTTP/1.1\r\n"
           b"Host: api.example.test\r\nAuthorization: Bearer sample-header-credential\r\n"
           b"Cookie: session=sample-cookie-credential\r\n\r\n")
RESPONSE = (b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
            b"Set-Cookie: session=sample-new-cookie\r\n\r\n"
            b'{"members":[{"id":"demo-member-01","name":"Fictional User"}],"access_token":"sample-body-credential"}')
BURP_DTD = b'''<!DOCTYPE items [
<!ELEMENT items (item*)>
<!ATTLIST items burpVersion CDATA "">
<!ATTLIST items exportTime CDATA "">
<!ELEMENT item (time, url, host, port, protocol, method, path, extension, request, status, responselength, mimetype, response, comment)>
<!ELEMENT time (#PCDATA)>
<!ELEMENT url (#PCDATA)>
<!ELEMENT host (#PCDATA)>
<!ATTLIST host ip CDATA "">
<!ELEMENT port (#PCDATA)>
<!ELEMENT protocol (#PCDATA)>
<!ELEMENT method (#PCDATA)>
<!ELEMENT path (#PCDATA)>
<!ELEMENT extension (#PCDATA)>
<!ELEMENT request (#PCDATA)>
<!ATTLIST request base64 (true|false) "false">
<!ELEMENT status (#PCDATA)>
<!ELEMENT responselength (#PCDATA)>
<!ELEMENT mimetype (#PCDATA)>
<!ELEMENT response (#PCDATA)>
<!ATTLIST response base64 (true|false) "false">
<!ELEMENT comment (#PCDATA)>
]>'''


def item(request=REQUEST, response=RESPONSE, *, method="GET", when="2026-12-18T12:00:00Z", encoded=True):
    def message(value):
        if encoded:
            return base64.b64encode(value).decode()
        return escape(value.decode())
    flag = "true" if encoded else "false"
    return (f"<item><time>{when}</time><method>{method}</method>"
            f'<request base64="{flag}">{message(request)}</request>'
            f'<response base64="{flag}">{message(response)}</response></item>')


def document(*items):
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            '<items burpVersion="fictional" exportTime="2026-12-18">'
            + "".join(items or [item()]) + "</items>").encode()


def with_dtd(raw, dtd=BURP_DTD):
    declaration, body = raw.split(b"\n", 1)
    return declaration + b"\n" + dtd + b"\n" + body


class BurpXmlTests(unittest.TestCase):
    def rejects(self, raw, code=None):
        with self.assertRaises(bx.BurpParseError) as caught:
            bx.parse_burp_xml(raw)
        if code:
            self.assertEqual(caught.exception.code, code)
        self.assertNotIn("sample-header-credential", str(caught.exception))

    def test_duplicates_retained_and_message_digests_match_exact_bytes(self):
        parsed = bx.parse_burp_xml(document(item(), item()))
        self.assertEqual(parsed["parser_version"], bx.PARSER_VERSION)
        self.assertEqual([x["index"] for x in parsed["records"]], [1, 2])
        first, second = parsed["records"]
        self.assertEqual(first["request_sha256"], hashlib.sha256(REQUEST).hexdigest())
        self.assertEqual(first["response_sha256"], hashlib.sha256(RESPONSE).hexdigest())
        self.assertEqual(first["request_sha256"], second["request_sha256"])
        self.assertEqual(first["path"], "/v1/groups/demo-group-01/members")
        self.assertEqual(first["status"], 200)
        self.assertNotIn("id", first)

    def test_header_query_cookie_json_credentials_removed(self):
        parsed = bx.parse_burp_xml(document())
        dumped = json.dumps(parsed)
        for credential in ("sample-query-credential", "sample-header-credential",
                           "sample-cookie-credential", "sample-new-cookie", "sample-body-credential"):
            self.assertNotIn(credential, dumped)
        self.assertIn("demo-member-01", dumped)
        self.assertIn("limit=2", dumped)
        self.assertIn("[REDACTED]", dumped)

    def test_nested_json_and_header_objects_and_textplain_json_redact(self):
        data = {"nested": {"password": "nested-credential", "safe": 4},
                "headers": [{"name": "Authorization", "value": "opaque-credential"}],
                "sessionId": "session-credential"}
        for media in ("application/json", "text/plain", "application/problem+json"):
            response = b"HTTP/1.1 200 OK\r\nContent-Type: " + media.encode() + b"\r\n\r\n" + json.dumps(data).encode()
            shown = bx.parse_burp_xml(document(item(response=response)))["records"][0]["response_preview"]
            self.assertNotIn("nested-credential", shown)
            self.assertNotIn("opaque-credential", shown)
            self.assertNotIn("session-credential", shown)
            self.assertIn('"safe":4', shown)

    def test_form_credentials_and_location_userinfo_redact(self):
        request = (b"POST /v1/login HTTP/1.1\r\nContent-Type: application/x-www-form-urlencoded\r\n\r\n"
                   b"username=fictional&password=hidden-form&otp=hidden-code&note=hello")
        response = (b"HTTP/1.1 302 Found\r\nLocation: https://user:hidden-userinfo@example.test/cb?code=hidden-oauth&ok=yes\r\n\r\n")
        result = bx.parse_burp_xml(document(item(request, response, method="POST")))["records"][0]
        shown = result["request_preview"] + result["response_preview"]
        for value in ("hidden-form", "hidden-code", "hidden-userinfo", "hidden-oauth"):
            self.assertNotIn(value, shown)
        self.assertIn("note=hello", shown)

    def test_common_token_text_redaction(self):
        values = ["Bearer abcdef-token", "Basic YWJjOmRlZg==",
                  'password="secret-string"', '"access_token": "secret-string"',
                  "eyJhbGciOiJIUzI1NiJ9.abcdefgh.signature"]
        for value in values:
            shown = bx.redact_text(value)
            self.assertIn(bx.REDACTED, shown)
            self.assertNotIn("secret-string", shown)
        self.assertEqual(bx.sanitize_target('/v1/a?%74oken=hidden&limit=3'), '/v1/a?token=%5BREDACTED%5D&limit=3')

    def test_encoded_and_binary_bodies_are_omitted_without_decompression(self):
        variants = [
            (b"Content-Type: application/json\r\nContent-Encoding: gzip", b"fake compressed", "content_encoding"),
            (b"Content-Type: application/json\r\nTransfer-Encoding: chunked", b"4\r\ntest\r\n0\r\n\r\n", "transfer_encoding"),
            (b"Content-Type: text/plain", b"\xff\xfe\x00", "non_utf8"),
            (b"Content-Type: application/octet-stream", b"private binary string", "unsupported_media_type"),
            (b"Content-Type: text/plain", b"<token>hidden-markup</token>", "markup"),
        ]
        for headers, body, reason in variants:
            response = b"HTTP/1.1 200 OK\r\n" + headers + b"\r\n\r\n" + body
            record = bx.parse_burp_xml(document(item(response=response)))["records"][0]
            self.assertIn("response_body_omitted_" + reason, record["limitations"])
            self.assertNotIn("hidden-markup", record["response_preview"])
            self.assertNotIn("private binary string", record["response_preview"])

    def test_bad_or_ambiguous_json_is_omitted(self):
        for body in [b'{"password":"secret-1", "password":"secret-2"}', b'{"password":"unfinished',
                     b'{"value":NaN}', b'{"value":"\\ud800"}']:
            response = b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n\r\n" + body
            record = bx.parse_burp_xml(document(item(response=response)))["records"][0]
            self.assertIn("response_body_omitted_invalid_or_complex_json", record["limitations"])
            self.assertNotIn("secret-", record["response_preview"])

    def test_utf16_non_utf8_and_other_declared_encodings_rejected(self):
        self.rejects(document().decode().encode("utf-16"), "EVIDENCE_XML_ENCODING")
        self.rejects(document().replace(b"UTF-8", b"ISO-8859-1"), "EVIDENCE_XML_ENCODING")
        self.rejects(b"\xff" + document(), "EVIDENCE_XML_ENCODING")
        self.assertEqual(len(bx.parse_burp_xml(b"\xef\xbb\xbf" + document())["records"]), 1)

    def test_entity_declarations_and_depth_rejected(self):
        self.rejects(b'<!DOCTYPE items [<!ENTITY x "sample">]>' + document(), "EVIDENCE_XML_UNSAFE")
        self.rejects(b'<items><item><request><nested/></request><response/></item></items>', "EVIDENCE_XML_STRUCTURE_LIMIT")
        self.rejects(b'<items><item><request>&undefined;</request><response/></item></items>')

    def test_native_burp_structural_dtd_is_ignored_without_changing_records(self):
        ordinary = document(item(), item(when="2026-12-18T12:00:05Z"))
        raw = with_dtd(ordinary)
        parsed = bx.parse_burp_xml(raw)
        self.assertEqual(parsed["records"], bx.parse_burp_xml(ordinary)["records"])
        self.assertIn("structural DTD", parsed["limitations"][-1])
        sanitized, has_dtd = bx._structural_xml(raw.decode())
        self.assertTrue(has_dtd)
        self.assertNotIn("<!DOCTYPE", sanitized)
        self.assertEqual(sanitized.encode().replace(b"\n\n", b"\n", 1), ordinary)
        self.assertEqual(bx.parse_isolated(raw), parsed)

    def test_structural_dtd_subset_and_whitespace_are_supported(self):
        for dtd in [b"<!DOCTYPE items [<!ELEMENT items (item*)>]>",
                    BURP_DTD.replace(b"(true|false)", b"(true | false)").replace(b"\n", b"\r\n")]:
            self.assertEqual(bx.parse_burp_xml(with_dtd(document(), dtd))["records"],
                             bx.parse_burp_xml(document())["records"])

    def test_dtd_external_identifiers_entities_and_notations_are_rejected(self):
        variants = [
            b'<!DOCTYPE items SYSTEM "https://invalid.example.test/burp.dtd">',
            b'<!DOCTYPE items PUBLIC "private" "file:///nonexistent">',
            b'<!DOCTYPE items [<!ENTITY private "hidden">]>',
            b'<!DOCTYPE items [<!ENTITY private SYSTEM "file:///nonexistent">]>',
            b'<!DOCTYPE items [<!ENTITY % external SYSTEM "https://invalid.example.test/a.dtd"> %external;]>',
            b'<!DOCTYPE items [%undeclared;]>',
            b'<!DOCTYPE items [<!NOTATION image SYSTEM "private">]>',
            b'<!DOCTYPE other [<!ELEMENT other (#PCDATA)>]>',
        ]
        for dtd in variants:
            with self.subTest(dtd=dtd):
                self.rejects(with_dtd(document(), dtd), "EVIDENCE_XML_UNSAFE")
        with self.assertRaises(bx.BurpParseError) as caught:
            bx.parse_isolated(with_dtd(document(), variants[0]))
        self.assertEqual(caught.exception.code, "EVIDENCE_XML_UNSAFE")

    def test_unrecognized_or_duplicate_dtd_declarations_are_rejected(self):
        variants = [
            b'<!DOCTYPE items [<!ELEMENT items ANY>]>',
            b'<!DOCTYPE items [<!ELEMENT unknown (#PCDATA)>]>',
            b'<!DOCTYPE items [<!ATTLIST request base64 (true|false) "true">]>',
            b'<!DOCTYPE items [<!ATTLIST request private CDATA "">]>',
            b'<!DOCTYPE items [<!ELEMENT items (item*)><!ELEMENT items (item*)>]>',
            b'<!DOCTYPE items [<!ATTLIST host ip CDATA ""><!ATTLIST host ip CDATA "">]>',
            b'<!DOCTYPE items [<!-- unrelated markup -->]>',
            b'<!DOCTYPE items [<?unsupported markup?>]>',
            b'<!DOCTYPE items>',
        ]
        for dtd in variants:
            with self.subTest(dtd=dtd):
                self.rejects(with_dtd(document(), dtd), "EVIDENCE_XML_UNSAFE")
        self.rejects(with_dtd(document(), b'<!DOCTYPE items [' + b" " * bx.MAX_DTD_BYTES + b']>'),
                     "EVIDENCE_XML_STRUCTURE_LIMIT")

    def test_native_style_saved_items_fixture(self):
        path = Path(__file__).resolve().parent.parent / "samples" / "fictional-burp-native-dtd.xml"
        raw = path.read_bytes()
        parsed = bx.parse_isolated(raw)
        self.assertEqual(len(parsed["records"]), 2)
        self.assertTrue(all(record["request_sha256"] == hashlib.sha256(REQUEST).hexdigest()
                            for record in parsed["records"]))
        self.assertNotIn("sample-header-credential", json.dumps(parsed))

    def test_duplicate_fields_roots_unknown_fields_and_nested_content_rejected(self):
        self.rejects(document(item().replace("</item>", "<request/></item>")))
        self.rejects(document().replace(b"<items ", b"<other ").replace(b"</items>", b"</other>"))
        self.rejects(document(item().replace("</item>", "<unknown>value</unknown></item>")))
        self.rejects(document().replace(b"<item>", b"unexpected<item>"))

    def test_invalid_base64_and_unsupported_attributes_fail_whole_import(self):
        bad = item().replace('base64="true">', 'base64="true">!', 1)
        self.rejects(document(item(), bad))
        self.rejects(document(item().replace('base64="true"', 'base64="maybe"', 1)))
        self.rejects(document(item().replace('<request ', '<request encoding="utf8" ', 1)))

    def test_missing_response_is_explicit_without_becoming_success(self):
        record = bx.parse_burp_xml(document(item(response=b"")))["records"][0]
        self.assertIsNone(record["status"])
        self.assertEqual(record["response_sha256"], hashlib.sha256(b"").hexdigest())
        self.assertIn("response_unavailable", record["limitations"])
        self.assertNotIn("success", record)

    def test_item_and_message_limits(self):
        self.rejects(document(*[item()] * 101), "EVIDENCE_ITEM_LIMIT")
        self.rejects(document(item(request=b"a" * (bx.MAX_MESSAGE_BYTES + 1))), "EVIDENCE_MESSAGE_LIMIT")
        self.rejects(b"x" * (bx.MAX_XML_BYTES + 1), "EVIDENCE_XML_LIMIT")

    def test_preview_truncation_is_visible(self):
        response = b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n\r\n" + json.dumps({"safe": "x" * 2000}).encode()
        record = bx.parse_burp_xml(document(item(response=response)))["records"][0]
        self.assertLessEqual(len(record["response_preview"]), bx.MAX_PREVIEW_CHARS)
        self.assertIn("response_preview_truncated", record["limitations"])
        self.assertTrue(record["response_preview"].endswith("[preview truncated]"))

    def test_export_metadata_does_not_override_actual_http(self):
        record = bx.parse_burp_xml(document(item(method="POST").replace("</item>", "<status>404</status></item>")))["records"][0]
        self.assertEqual(record["method"], "GET")
        self.assertEqual(record["status"], 200)
        self.assertIn("request_metadata_method_mismatch", record["limitations"])
        self.assertIn("response_metadata_status_mismatch", record["limitations"])

    def test_plain_xml_newline_normalization_is_explicit(self):
        record = bx.parse_burp_xml(document(item(encoded=False)))["records"][0]
        self.assertIn("plain_xml_message_newlines_normalized_by_xml", record["limitations"])

    def test_malformed_http_headers_fail_atomically(self):
        for request in [b"GET / HTTP/1.1\r\nAuthorization: secret", b"GET / HTTP/1.1\r\n folded: credential\r\n\r\n",
                        b"GET / HTTP/1.1\r\nContent-Type: text/plain\r\nContent-Type: application/json\r\n\r\n"]:
            self.rejects(document(item(), item(request=request)), "EVIDENCE_HTTP_INVALID")

    def test_isolated_child_matches_parser(self):
        expected = bx.parse_burp_xml(document())
        self.assertEqual(bx.parse_isolated(document()), expected)

    def test_isolated_child_reports_fixed_error(self):
        with self.assertRaises(bx.BurpParseError) as caught:
            bx.parse_isolated(b"<wrong>private secret</wrong>")
        self.assertEqual(caught.exception.code, "EVIDENCE_XML_INVALID")
        self.assertNotIn("private secret", str(caught.exception))

    def test_concurrent_child_rejected_and_slot_released_after_failure(self):
        self.assertTrue(bx.PARSER_SLOT.acquire(blocking=False))
        try:
            with patch.object(bx.subprocess, "run") as run:
                with self.assertRaises(bx.BurpParseError) as caught:
                    bx.parse_isolated(document())
                self.assertEqual(caught.exception.code, "EVIDENCE_IMPORT_BUSY")
                self.assertEqual(caught.exception.status, 429)
                run.assert_not_called()
        finally:
            bx.PARSER_SLOT.release()
        with patch.object(bx.subprocess, "run", side_effect=subprocess.TimeoutExpired("parser", 20)):
            with self.assertRaises(bx.BurpParseError) as caught:
                bx.parse_isolated(document())
            self.assertEqual(caught.exception.code, "EVIDENCE_PARSE_TIMEOUT")
        self.assertTrue(bx.PARSER_SLOT.acquire(blocking=False))
        bx.PARSER_SLOT.release()


if __name__ == "__main__":
    unittest.main()
