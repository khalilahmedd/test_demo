import hashlib
import io
import json
import os
import stat
import struct
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from source_intake.analyzer import (MAX_CAPTURE_BYTES, MAX_EXPANDED_BYTES,
                                    MAX_FILE_BYTES, analyze_archive, retrieve_ranges)
from source_intake.provider import SourceError


def zipped(entries):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, content in entries:
            archive.writestr(name, content)
    return stream.getvalue()


def analyze(raw, **kwargs):
    return analyze_archive(raw, "Fictional portal", "a" * 40, "Synthetic fixture",
                           "2026-12-18T12:00:00Z", **kwargs)


class AnalyzerTests(unittest.TestCase):
    def error(self, code, function, *args, **kwargs):
        with self.assertRaises(SourceError) as caught:
            function(*args, **kwargs)
        self.assertEqual(caught.exception.code, code)

    def test_python_source_bytes_decorators_and_imports_are_preserved(self):
        source = b"from .model import Person\r\n\r\n@decorator\r\ndef find_person(name):\r\n    return Person(name)\r\n"
        result = analyze(zipped([("portal/api.py", source), ("portal/model.py", "class Person:\n    pass\n")]))
        files = {file["path"]: file for file in result["files"]}
        self.assertEqual(files["portal/api.py"]["text"].encode(), source)
        self.assertEqual(files["portal/api.py"]["sha256"], hashlib.sha256(source).hexdigest())
        symbol = files["portal/api.py"]["symbols"][0]
        self.assertEqual((symbol["line"], symbol["end_line"], symbol["evidence"]), (3, 5, "static"))
        self.assertEqual(result["coverage"]["files_analyzed"], 2)
        imports = [edge for edge in result["snapshot"]["edges"] if edge["kind"] == "imports"]
        self.assertEqual(len(imports), 1)
        self.assertEqual(imports[0]["target"], files["portal/model.py"]["id"])
        self.assertTrue(all("excerpt" not in node for node in result["snapshot"]["nodes"]))

    def test_java_method_ranges_are_lexical_and_text_exact(self):
        source = 'package demo;\npublic class MemberService {\n  public String findMember(String id) {\n    String brace = "}";\n    // a brace in a comment }\n    return id;\n  }\n}\n'
        result = analyze(zipped([("MemberService.java", source)]))
        symbols = result["files"][0]["symbols"]
        method = next(item for item in symbols if item["name"] == "findMember")
        self.assertEqual((method["line"], method["end_line"]), (3, 7))
        self.assertEqual(method["evidence"], "inferred")
        node = next(node for node in result["snapshot"]["nodes"] if node["id"] == method["node_id"])
        ranges = retrieve_ranges(result["files"], node, "Explain member lookup")
        self.assertEqual(ranges[0]["text"], "".join(source.splitlines(keepends=True)[2:7]))
        self.assertFalse(ranges[0]["truncated"])

    def test_js_relative_import_and_function_declaration(self):
        result = analyze(zipped([("src/app.js", "import { lookup } from './lookup.js';\nexport function run() {\n return lookup();\n}\n"),
                                 ("src/lookup.js", "export function lookup() { return 3; }\n")]))
        self.assertEqual(len([edge for edge in result["snapshot"]["edges"] if edge["kind"] == "imports"]), 1)
        self.assertTrue(any(node["label"] == "run" and node["evidence"] == "inferred"
                            for node in result["snapshot"]["nodes"]))

    def test_gitlab_wrapper_is_removed_and_upload_root_is_not(self):
        raw = zipped([("portal-sha/", b""), ("portal-sha/service/app.py", "value = 1\n")])
        self.assertEqual(analyze(raw, strip_root=True)["files"][0]["path"], "service/app.py")
        self.assertEqual(analyze(raw)["files"][0]["path"], "portal-sha/service/app.py")
        self.error("SOURCE_ARCHIVE_ROOT_INVALID", analyze, zipped([("app.py", "pass")]), strip_root=True)

    def test_local_subpath_does_not_rewrite_repository_paths(self):
        result = analyze(zipped([("api/app.py", "pass"), ("web/app.js", "const x = 1;")]), subpath="api")
        self.assertEqual([file["path"] for file in result["files"]], ["api/app.py"])

    def test_common_secret_build_binary_and_non_utf8_files_are_excluded(self):
        result = analyze(zipped([("app.py", "pass\n"), (".env", "PASSWORD=fictional"),
                                 ("node_modules/pkg/index.js", "value"), ("private.pem", "secret"),
                                 ("image.png", b"binary"), ("legacy.java", b"\xff\xfe"),
                                 ("nul.py", b"hello\x00"), (".docker/config.json", "credential")]))
        self.assertEqual([file["path"] for file in result["files"]], ["app.py"])
        self.assertEqual(result["coverage"]["files_total"], 8)
        self.assertEqual(len(result["coverage"]["excluded"]), 7)

    def test_source_is_never_executed(self):
        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / "executed"
            source = f"from pathlib import Path\nPath({str(marker)!r}).write_text('executed')\n"
            analyze(zipped([("app.py", source)]))
            self.assertFalse(marker.exists())

    def test_traversal_absolute_and_backslash_paths_are_rejected_even_if_excluded(self):
        for path in ("../app.py", "/app.py", "folder/../app.py", "folder\\app.py", "C:/app.py", ".git/../app.py"):
            with self.subTest(path=path):
                self.error("SOURCE_ARCHIVE_PATH_INVALID", analyze, zipped([(path, "pass")]))

    def test_duplicate_and_symlink_entries_are_rejected(self):
        with __import__("warnings").catch_warnings():
            __import__("warnings").simplefilter("ignore")
            duplicate = zipped([("app.py", "pass"), ("app.py", "different")])
        self.error("SOURCE_ARCHIVE_DUPLICATE", analyze, duplicate)
        link = zipfile.ZipInfo("app.py")
        link.create_system = 3
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        self.error("SOURCE_ARCHIVE_LINK_REJECTED", analyze, zipped([(link, "outside.py")]))

    def test_encrypted_and_bomb_metadata_rejected_before_read(self):
        raw = bytearray(zipped([("app.py", "pass")]))
        central = raw.index(b"PK\x01\x02")
        struct.pack_into("<H", raw, central + 8, 1)
        self.error("SOURCE_ARCHIVE_UNSUPPORTED", analyze, bytes(raw))
        raw = bytearray(zipped([("app.py", "pass")]))
        central = raw.index(b"PK\x01\x02")
        struct.pack_into("<I", raw, central + 24, MAX_EXPANDED_BYTES + 1)
        self.error("SOURCE_EXPANDED_LIMIT", analyze, bytes(raw))

    def test_file_count_and_size_limits_fail_without_partial_capture(self):
        self.error("SOURCE_FILE_LIMIT", analyze, zipped([("large.py", b"x" * (MAX_FILE_BYTES + 1))]))
        self.error("SOURCE_CAPTURE_LIMIT", analyze, zipped([(f"f{i}.py", "pass") for i in range(501)]))
        self.error("SOURCE_ENTRY_LIMIT", analyze, zipped([(f"f{i}.txt", "a") for i in range(2001)]))

    def test_retrieval_finds_relevant_function_later_in_file(self):
        source = "# front matter\n" * 300 + "def unrelated():\n    return None\n\ndef verify_membership(user):\n    return user.active\n"
        result = analyze(zipped([("app.py", source), ("other.py", "def verify_membership():\n    return False\n")]))
        node = next(node for node in result["snapshot"]["nodes"] if node["kind"] == "file" and node["path"] == "app.py")
        ranges = retrieve_ranges(result["files"], node, "How is membership verified?")
        self.assertEqual(len(ranges), 1)
        self.assertEqual(ranges[0]["start_line"], 304)
        self.assertEqual(ranges[0]["text"], "def verify_membership(user):\n    return user.active\n")
        self.assertEqual(ranges[0]["path"], "app.py")

    def test_large_function_ranges_are_explicitly_truncated_on_whole_lines(self):
        source = "def large():\n" + "    value = '\u0627\u062e\u062a\u0628\u0627\u0631'\n" * 5000 + "    return value\n"
        result = analyze(zipped([("app.py", source)]))
        node = next(node for node in result["snapshot"]["nodes"] if node["kind"] == "function")
        ranges = retrieve_ranges(result["files"], node, "Explain selected function", max_bytes=1000)
        self.assertTrue(ranges[0]["truncated"])
        self.assertTrue(ranges[0]["text"].endswith("\n"))
        self.assertLessEqual(len(json.dumps(ranges, ensure_ascii=False, separators=(",", ":")).encode()), 1000)
        self.assertEqual(ranges[0]["text"], "".join(source.splitlines(keepends=True)[:ranges[0]["end_line"]]))

    def test_graph_limits_and_native_coverage_are_explicit(self):
        raw = zipped([(f"module{i}.py", "".join(f"def fn{j}():\n    return {j}\n" for j in range(10))) for i in range(100)])
        result = analyze(raw)
        self.assertEqual(len(result["snapshot"]["nodes"]), 1000)
        self.assertTrue(any("1000-node limit" in line for line in result["coverage"]["limitations"]))
        self.assertEqual(sum(len(file["symbols"]) for file in result["files"]), 1000)

    def test_stage17_graph_contract_accepts_real_generated_snapshot(self):
        try:
            from code_explorer import validate_snapshot
        except ImportError:
            self.skipTest("Stage17 validation module is not on PYTHONPATH")
        result = analyze(zipped([("src/a.py", "def load_member():\n    return {}\n"),
                                 ("src/B.java", "public class B {\n public void call() {}\n}\n"),
                                 ("config/app.yaml", "mode: fixture\n")]))
        self.assertEqual(validate_snapshot(result["snapshot"]), result["snapshot"])


if __name__ == "__main__":
    unittest.main()
