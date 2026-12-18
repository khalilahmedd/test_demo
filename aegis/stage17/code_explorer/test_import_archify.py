"""Offline-import boundary and provenance regression tests; no target execution."""

import copy
import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import import_archify as importer


SAMPLES = Path(__file__).parent / "samples" / "archify"


class ArchifyImportTests(unittest.TestCase):
    def setUp(self):
        self.raw = json.loads((SAMPLES / "raw-facts.json").read_text(encoding="utf-8"))
        self.graph = json.loads((SAMPLES / "module-graph.json").read_text(encoding="utf-8"))

    def normalize(self, **kwargs):
        return importer.normalize_artifacts(
            self.raw, self.graph, application="Fictional demonstration",
            source_label="Synthetic fixture; no analyzer executed",
            artifact_sha256s={"raw_facts": "a" * 64, "module_graph": "b" * 64},
            captured_at="2026-12-18T12:00:00Z", **kwargs,
        )

    def reject(self):
        with self.assertRaises(importer.ImportValidationError):
            self.normalize()

    def test_working_tree_uses_snapshot_not_contextual_commit(self):
        for document in (self.raw, self.graph):
            document["repository"]["baseRevision"] = "c" * 40
        result = self.normalize()
        self.assertEqual(result["source"]["revision"], "sha256:" + "1" * 64)
        self.assertEqual(result["source"]["provenance"]["base_revision"], "c" * 40)
        self.assertEqual(result["source"]["provenance"]["profile_commit"], importer.PROFILE_COMMIT)
        self.assertTrue(all(node["line"] is None and node["end_line"] is None for node in result["nodes"]))
        self.assertEqual(result["edges"][0]["path"], "demo/api/handler.py")
        self.assertEqual(result["edges"][0]["line"], 2)

    def test_git_tree_keeps_commit_and_snapshot(self):
        for document in (self.raw, self.graph):
            document["repository"].update(sourceKind="git-tree", revision="c" * 40)
        result = self.normalize()
        self.assertEqual(result["source"]["revision"], "git:" + "c" * 40 + ";sha256:" + "1" * 64)

    def test_missing_git_tree_revision_is_explicitly_unknown(self):
        for document in (self.raw, self.graph):
            document["repository"]["sourceKind"] = "git-tree"
        result = self.normalize()
        self.assertEqual(result["source"]["revision"], "sha256:" + "1" * 64)
        self.assertTrue(any("no commit revision" in item for item in result["coverage"]["limitations"]))

    def test_full_repository_identity_must_match(self):
        for field, value in (("snapshotId", "2" * 64), ("adapter", "another parser"), ("root", "subtree"), ("language", "ts"), ("baseRevision", "e" * 40)):
            with self.subTest(field=field):
                original = copy.deepcopy(self.graph["repository"])
                self.graph["repository"][field] = value
                self.reject()
                self.graph["repository"] = original

    def test_null_adapter_revision_not_valid_in_raw_profile(self):
        for document in (self.raw, self.graph):
            document["repository"]["adapterRevision"] = None
        self.reject()

    def test_exact_artifact_byte_digests_are_preserved(self):
        raw_path, graph_path = SAMPLES / "raw-facts.json", SAMPLES / "module-graph.json"
        with mock.patch("socket.socket", side_effect=AssertionError("network must not be used")):
            result = importer.import_artifacts(raw_path, graph_path, application="Fictional", source_label="Synthetic")
        self.assertEqual(result["source"]["artifact_sha256s"], {
            "raw_facts": hashlib.sha256(raw_path.read_bytes()).hexdigest(),
            "module_graph": hashlib.sha256(graph_path.read_bytes()).hexdigest(),
        })

    def test_source_is_omitted_by_default_and_bounded_on_opt_in(self):
        marker = "UNIQUE_CAPTURED_SOURCE_MARKER"
        self.raw["files"][0]["sourceText"] += marker + "x" * 9000
        default = self.normalize()
        self.assertNotIn(marker, importer.encode_snapshot(default).decode("utf-8"))
        self.assertTrue(all("excerpt" not in node for node in default["nodes"]))
        result = self.normalize(include_excerpts=True)
        self.assertEqual(len(result["nodes"][0]["excerpt"]), 4000)
        self.assertTrue(result["nodes"][0]["excerpt"].startswith("Captured entry file: demo/api/handler.py\n"))

    def test_untrusted_data_remains_json_text_and_is_never_executed(self):
        label = '</script><img src=x onerror="alert(1)"> & <b>fictional</b>'
        self.graph["modules"][0]["label"] = label
        with tempfile.TemporaryDirectory() as temp:
            marker = Path(temp) / "must-not-exist"
            code = "\nfrom pathlib import Path\nPath(" + repr(str(marker)) + ").write_text('executed')\n"
            self.raw["files"][0]["sourceText"] += code
            result = self.normalize(include_excerpts=True)
            encoded = importer.encode_snapshot(result)
            self.assertEqual(json.loads(encoded)["nodes"][0]["label"], label)
            self.assertFalse(marker.exists())

    def test_parse_coverage_absence_is_not_zero_errors(self):
        del self.raw["parse_errors"]
        result = self.normalize()
        self.assertIsNone(result["coverage"]["files_analyzed"])
        self.assertEqual(result["coverage"]["files_total"], 2)

    def test_excluded_roles_and_parse_failures_change_coverage(self):
        self.raw["files"].append({"path": "demo/tests/example.py", "sourceText": "# fixture\n", "loc": 1, "role": "test"})
        self.graph["excluded"]["files"] = 1
        self.raw["parse_errors"] = [{"path": "demo/service/greeting.py", "message": "synthetic parse failure"}]
        result = self.normalize()
        self.assertEqual(result["coverage"]["files_total"], 3)
        self.assertEqual(result["coverage"]["files_analyzed"], 1)
        self.assertEqual(result["coverage"]["excluded"], ["demo/service/greeting.py", "demo/tests/example.py"])

    def test_unknown_parse_error_file_is_rejected(self):
        self.raw["parse_errors"] = [{"path": "missing.py", "message": "synthetic"}]
        self.reject()

    def test_parse_failed_file_cannot_supply_imports(self):
        self.raw["parse_errors"] = [{"path": "demo/api/handler.py", "message": "synthetic"}]
        self.reject()

    def test_duplicate_modules_and_dangling_edges_rejected(self):
        self.graph["modules"].append(copy.deepcopy(self.graph["modules"][0]))
        self.reject()
        self.graph["modules"].pop()
        self.graph["edges"][0]["to"] = "missing-module"
        self.reject()

    def test_ownership_and_aggregate_checks_reject_mismatch(self):
        original = copy.deepcopy(self.graph)
        self.graph["fileModules"]["demo/api/handler.py"] = "demo-service"
        self.reject()
        self.graph = copy.deepcopy(original)
        self.graph["edges"][0]["weight"] = 2
        self.reject()
        self.graph = copy.deepcopy(original)
        self.graph["edges"][0]["kinds"]["static"] = 2
        self.reject()
        self.graph = copy.deepcopy(original)
        self.graph["modules"][0]["loc"] = 99
        self.reject()

    def test_missing_ownership_is_not_guessed(self):
        del self.graph["fileModules"]
        self.reject()

    def test_missing_or_duplicate_aggregate_is_rejected(self):
        edge = self.graph["edges"].pop()
        self.reject()
        self.graph["edges"] = [edge, copy.deepcopy(edge)]
        self.reject()

    def test_fabricated_evidence_and_source_lines_rejected(self):
        self.graph["edges"][0]["evidence"][0]["line"] = 3
        self.reject()
        self.graph["edges"][0]["evidence"][0]["line"] = 1000
        self.raw["imports"][0]["line"] = 1000
        self.reject()

    def test_flagged_edge_must_match_captured_import(self):
        self.graph["edges"][0]["evidence"][0]["lazy"] = True
        self.reject()

    def test_unresolved_import_cannot_invent_destination(self):
        self.raw["imports"][0]["resolved"] = False
        self.reject()

    def test_path_traversal_and_absolute_paths_rejected(self):
        for path in ("../secret", "/etc/passwd", "C:/secret", "a\\b", "a/../b", "a//b", "a/./b", "~/secret"):
            with self.subTest(path=path):
                self.graph["modules"][0]["path"] = path
                self.reject()

    def test_empty_module_path_uses_captured_entry_without_invented_line(self):
        self.graph["modules"][0]["path"] = ""
        result = self.normalize()
        self.assertEqual(result["nodes"][0]["path"], "demo/api/handler.py")
        self.assertIsNone(result["nodes"][0]["line"])

    def test_duplicate_properties_and_nonfinite_numbers_rejected(self):
        for text in ('{"x":1,"x":2}', '{"x":{"y":1,"y":2}}', '{"x":NaN}', '{"x":Infinity}', '{"x":1e999}', '{"x":-1e999}'):
            with self.subTest(text=text):
                with self.assertRaises(importer.ImportValidationError):
                    importer.strict_json_bytes(text.encode("utf-8"))

    def test_depth_and_input_byte_limits(self):
        with self.assertRaises(importer.ImportValidationError):
            importer.strict_json_bytes(("[" * 70 + "0" + "]" * 70).encode("utf-8"))
        with mock.patch.object(importer, "MAX_INPUT_BYTES", 20):
            with self.assertRaises(importer.ImportValidationError):
                importer.strict_json_bytes(b'{"label":"longer than twenty bytes"}')

    def test_boolean_instead_of_count_and_bad_enum_are_validation_errors(self):
        self.graph["modules"][0]["files"] = True
        self.reject()
        self.graph["modules"][0]["files"] = 1
        self.raw["repository"]["language"] = []
        self.reject()

    def test_output_limit_and_original_artifacts_are_protected(self):
        result = self.normalize()
        with mock.patch.object(importer, "MAX_OUTPUT_BYTES", 10):
            with self.assertRaises(importer.ImportValidationError):
                importer.encode_snapshot(result)
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / "raw-facts.json"
            source.write_text("original", encoding="utf-8")
            with self.assertRaises(importer.ImportValidationError):
                importer.write_snapshot(source, b"replacement", (source,))
            self.assertEqual(source.read_text(encoding="utf-8"), "original")

    @unittest.skipUnless(hasattr(os, "O_NOFOLLOW"), "symlink protection needs O_NOFOLLOW")
    def test_symlink_and_fifo_inputs_do_not_get_followed_or_block(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "linked.json"
            path.symlink_to(SAMPLES / "raw-facts.json")
            with self.assertRaises(importer.ImportValidationError):
                importer._read_json(path)
            if hasattr(os, "mkfifo"):
                fifo = Path(temp) / "input.fifo"
                os.mkfifo(fifo)
                with self.assertRaises(importer.ImportValidationError):
                    importer._read_json(fifo)

    def test_cli_creates_normalized_snapshot_from_only_given_files(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "normalized.json"
            code = importer.main([
                "--raw-facts", str(SAMPLES / "raw-facts.json"),
                "--module-graph", str(SAMPLES / "module-graph.json"),
                "--application", "Fictional demo", "--source-label", "Synthetic fixture",
                "--output", str(output),
            ])
            self.assertEqual(code, 0)
            result = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(result["schema_version"], "kalisec.architecture.v1")
            self.assertEqual(len(result["nodes"]), 2)
            self.assertEqual(len(result["edges"]), 1)
            self.assertTrue(all("excerpt" not in node for node in result["nodes"]))


if __name__ == "__main__":
    unittest.main()
