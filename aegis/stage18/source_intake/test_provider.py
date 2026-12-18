import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit

from source_intake.provider import (MAX_ARCHIVE_BYTES, SourceError, fetch_gitlab,
                                    load_connectors, public_connectors, safe_ref,
                                    safe_subpath, _NoRedirect)


class Reply(io.BytesIO):
    def __init__(self, value, headers=None):
        super().__init__(value)
        self.headers = headers or {}
        self.status = 200


class Opener:
    def __init__(self, replies):
        self.replies = list(replies)
        self.requests = []

    def open(self, request, timeout):
        self.requests.append((request, timeout))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


class ProviderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.token = Path(self.temp.name) / "token"
        self.token.write_text("fictional-private-token\n")
        self.config = {"id": "portal", "label": "Portal source", "base_url": "https://gitlab.example.test",
                       "project_id": 41, "token_file": str(self.token), "ca_file": None}
        self.sha = "a" * 40

    def error(self, code, function, *args, **kwargs):
        with self.assertRaises(SourceError) as caught:
            function(*args, **kwargs)
        self.assertEqual(caught.exception.code, code)
        self.assertEqual(str(caught.exception), code)

    def test_config_public_output_has_no_credentials_or_network_location(self):
        config_path = Path(self.temp.name) / "config.json"
        config_path.write_text(json.dumps({"schema_version": "kalisec.sources.v1", "connectors": [self.config]}))
        configs = load_connectors(str(config_path))
        self.assertEqual(public_connectors(configs), [{"id": "portal", "label": "Portal source", "provider": "gitlab"}])
        self.assertNotIn("fictional-private-token", repr(configs))

    def test_missing_and_empty_config_disable_fetch(self):
        self.assertEqual(load_connectors(str(Path(self.temp.name) / "absent")), {})
        empty = Path(self.temp.name) / "empty"
        empty.write_text(" \n")
        self.assertEqual(load_connectors(str(empty)), {})

    def test_unapproved_config_shapes_and_credentials_in_url_rejected(self):
        for changes in ({"base_url": "http://gitlab.example.test"},
                        {"base_url": "https://name:secret@gitlab.example.test"},
                        {"base_url": "https://gitlab.example.test/api/v4"},
                        {"base_url": "https://gitlab.example.test?redirect=x"},
                        {"project_id": True}, {"token_file": "relative/file"},
                        {"unexpected": "x"}):
            with self.subTest(changes=changes):
                path = Path(self.temp.name) / "bad.json"
                path.write_text(json.dumps({"schema_version": "kalisec.sources.v1", "connectors": [{**self.config, **changes}]}))
                self.error("SOURCE_CONFIG_INVALID", load_connectors, str(path))

    def test_duplicate_config_keys_rejected(self):
        path = Path(self.temp.name) / "duplicate.json"
        path.write_text('{"schema_version":"kalisec.sources.v1","connectors":[],"connectors":[]}')
        self.error("SOURCE_CONFIG_INVALID", load_connectors, str(path))

    def test_ref_is_resolved_once_then_archive_is_pinned(self):
        opener = Opener([Reply(json.dumps({"id": self.sha}).encode()), Reply(b"zip fixture")])
        ticks = []
        result = fetch_gitlab(self.config, "feature/code-intake", "backend/api", opener=opener,
                              progress=lambda: ticks.append(True))
        self.assertEqual(result["revision"], self.sha)
        self.assertEqual(result["archive"], b"zip fixture")
        self.assertNotIn("token", result)
        first, second = [request for request, _ in opener.requests]
        self.assertTrue(first.full_url.endswith("/commits/feature%2Fcode-intake?stats=false"))
        self.assertEqual(parse_qs(urlsplit(second.full_url).query),
                         {"sha": [self.sha], "include_lfs_blobs": ["false"], "path": ["backend/api"]})
        self.assertEqual(first.get_method(), "GET")
        self.assertEqual(second.get_method(), "GET")
        self.assertEqual(first.get_header("Private-token"), "fictional-private-token")
        self.assertTrue(ticks)

    def test_invalid_commit_never_downloads_archive(self):
        for payload in ({"id": "main"}, {"id": "../ref"}, {"id": "short"}, [], {"id": None}):
            with self.subTest(payload=payload):
                opener = Opener([Reply(json.dumps(payload).encode())])
                self.error("SOURCE_REMOTE_INVALID", fetch_gitlab, self.config, "main", opener=opener)
                self.assertEqual(len(opener.requests), 1)

    def test_scope_inputs_reject_paths_and_ref_injection(self):
        for ref in ("../main", "bad ref", "-main", "main\nHeader:x", "refs//main", "name~1"):
            self.error("SOURCE_REF_INVALID", safe_ref, ref)
        for path in ("../source", "/source", "a/../b", "a\\b", "a//b", "a:b"):
            self.error("SOURCE_SUBPATH_INVALID", safe_subpath, path)
        self.assertEqual(safe_subpath("services/api"), "services/api")

    def test_remote_errors_are_fixed_codes_and_never_echo_upstream_body(self):
        for status, code in ((401, "SOURCE_REMOTE_AUTH"), (403, "SOURCE_REMOTE_AUTH"),
                             (404, "SOURCE_REMOTE_NOT_FOUND"), (429, "SOURCE_REMOTE_BUSY"),
                             (500, "SOURCE_REMOTE_ERROR"), (302, "SOURCE_REDIRECT_REJECTED")):
            opener = Opener([HTTPError("https://gitlab.example.test", status, "secret remote text", {}, io.BytesIO(b"secret"))])
            self.error(code, fetch_gitlab, self.config, "main", opener=opener)

    def test_redirect_handler_never_forwards_token(self):
        self.error("SOURCE_REDIRECT_REJECTED", _NoRedirect().redirect_request,
                   None, None, 302, "redirect", {}, "https://external.example.test")

    def test_download_enforces_declared_and_actual_size(self):
        for reply in (Reply(b"", {"Content-Length": str(MAX_ARCHIVE_BYTES + 1)}),
                      Reply(b"x" * (MAX_ARCHIVE_BYTES + 1))):
            opener = Opener([Reply(json.dumps({"id": self.sha}).encode()), reply])
            self.error("SOURCE_ARCHIVE_LIMIT", fetch_gitlab, self.config, "main", opener=opener)

    def test_transport_timeout_is_classified(self):
        opener = Opener([URLError(TimeoutError("sensitive detail"))])
        self.error("SOURCE_FETCH_TIMEOUT", fetch_gitlab, self.config, "main", opener=opener)

    def test_bounded_read1_is_used_for_streaming_http_response(self):
        class SingleRead(Reply):
            calls = 0

            def read(self, *args):
                raise AssertionError("Accumulating read must not be used")

            def read1(self, count):
                self.calls += 1
                return io.BytesIO.read(self, min(count, 7))

        first = SingleRead(json.dumps({"id": self.sha}).encode())
        second = SingleRead(b"archive")
        result = fetch_gitlab(self.config, "main", opener=Opener([first, second]))
        self.assertEqual(result["archive"], b"archive")
        self.assertGreater(first.calls, 1)

    def test_bad_token_file_is_never_sent(self):
        self.token.write_text("token\r\nInjected: value")
        opener = Opener([])
        self.error("SOURCE_CREDENTIAL_UNAVAILABLE", fetch_gitlab, self.config, "main", opener=opener)
        self.assertEqual(opener.requests, [])

    def test_https_ca_and_proxy_free_opener_are_used(self):
        opener = Opener([Reply(json.dumps({"id": self.sha}).encode()), Reply(b"zip")])
        with patch("source_intake.provider.build_opener", return_value=opener) as builder:
            fetch_gitlab(self.config, "main")
        handlers = builder.call_args.args
        proxy = next(handler for handler in handlers if type(handler).__name__ == "ProxyHandler")
        self.assertEqual(proxy.proxies, {})
        tls = next(handler for handler in handlers if type(handler).__name__ == "HTTPSHandler")
        self.assertTrue(tls._context.check_hostname)
        self.assertEqual(tls._context.verify_mode, __import__("ssl").CERT_REQUIRED)


if __name__ == "__main__":
    unittest.main()
