"""Synthetic, offline subprocess integration tests for pdf_worker.py.

Run with the deployed parser dependency, for example:
    .venv/bin/python -m unittest discover -s pdf_library -p test_pdf_worker.py -v

reportlab and Pillow are test-only fixture generators. No user report is read.
"""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

from pypdf import PdfReader, PdfWriter
from pypdf.generic import (
    ArrayObject, DecodedStreamObject, DictionaryObject, NameObject, NumberObject,
    TextStringObject,
)
from reportlab.pdfgen import canvas


WORKER = Path(__file__).with_name("pdf_worker.py")
PYTHON = sys.executable
LIMITATIONS = {
    "TEXT_EXTRACTION_ONLY", "NO_OCR_OR_IMAGE_CONTENT_ANALYSIS",
    "READING_ORDER_NOT_VERIFIED", "FORM_FIELDS_AND_ANNOTATIONS_NOT_EXTRACTED",
}


def make_pdf(page_texts: list[str | None]) -> bytes:
    output = io.BytesIO()
    document = canvas.Canvas(output, pageCompression=1, invariant=1)
    for text in page_texts:
        if text is not None:
            document.drawString(72, 720, text)
        document.showPage()
    document.save()
    return output.getvalue()


def serialize(writer: PdfWriter) -> bytes:
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


class WorkerIntegrationTests(unittest.TestCase):
    maxDiff = 2000

    def invoke(self, data: bytes) -> tuple[int, dict]:
        result = subprocess.run(
            [PYTHON, "-I", str(WORKER)],
            input=data, capture_output=True, timeout=60,
            env={"PATH": os.defpath, "LANG": "C.UTF-8"},
            check=False,
        )
        self.assertEqual(result.stderr, b"", "worker must not log document-derived details")
        self.assertLessEqual(len(result.stdout), 16 * 1024 * 1024)
        decoded = result.stdout.decode("utf-8")
        self.assertEqual(len(decoded.splitlines()), 1, "one JSON object only")
        return result.returncode, json.loads(decoded)

    def assert_rejected(self, data: bytes, code: str) -> dict:
        exit_code, result = self.invoke(data)
        self.assertEqual(exit_code, 2)
        self.assertEqual(result, {"ok": False, "error": {"code": code}})
        return result

    def test_two_pages_keep_order_and_text(self):
        exit_code, result = self.invoke(make_pdf(["First page: evidence A", "Second page: evidence B"]))
        self.assertEqual(exit_code, 0)
        self.assertTrue(result["ok"])
        self.assertEqual(result["version"], 1)
        self.assertEqual(result["page_count"], 2)
        self.assertEqual([page["page_number"] for page in result["pages"]], [1, 2])
        self.assertIn("evidence A", result["pages"][0]["text"])
        self.assertIn("evidence B", result["pages"][1]["text"])
        for page in result["pages"]:
            self.assertEqual(page["status"], "text_extracted")
            self.assertEqual(page["extracted_chars"], len(page["text"]))
        self.assertEqual(result["gaps"], [])
        self.assertEqual(set(result["limitations"]), LIMITATIONS)

    def test_unicode_text_is_preserved(self):
        exit_code, result = self.invoke(make_pdf(["caf\u00e9, r\u00e9sum\u00e9, pi\u00f1ata"]))
        self.assertEqual(exit_code, 0)
        self.assertIn("caf\u00e9", result["pages"][0]["text"])
        self.assertIn("pi\u00f1ata", result["pages"][0]["text"])

    def test_empty_text_page_is_an_explicit_gap_not_a_blank_classification(self):
        exit_code, result = self.invoke(make_pdf([None, "Visible text"]))
        self.assertEqual(exit_code, 0)
        self.assertEqual(result["page_count"], 2)
        self.assertEqual(result["pages"][0]["text"], "")
        self.assertEqual(result["pages"][0]["status"], "no_extractable_text")
        self.assertEqual(result["gaps"], [{"page_number": 1, "code": "NO_EXTRACTABLE_TEXT"}])
        self.assertNotIn("blank", json.dumps(result).lower())

    def test_image_only_page_is_a_gap_and_ocr_is_not_claimed(self):
        from PIL import Image
        from reportlab.lib.utils import ImageReader

        png = io.BytesIO()
        Image.new("RGB", (8, 8), color="white").save(png, format="PNG")
        output = io.BytesIO()
        document = canvas.Canvas(output, invariant=1)
        document.drawImage(ImageReader(io.BytesIO(png.getvalue())), 72, 600, width=100, height=100)
        document.showPage()
        document.save()
        exit_code, result = self.invoke(output.getvalue())
        self.assertEqual(exit_code, 0)
        self.assertEqual(result["pages"][0]["status"], "no_extractable_text")
        self.assertEqual(result["gaps"], [{"page_number": 1, "code": "NO_EXTRACTABLE_TEXT"}])
        self.assertIn("NO_OCR_OR_IMAGE_CONTENT_ANALYSIS", result["limitations"])

    def test_encrypted_pdf_is_rejected(self):
        writer = PdfWriter()
        writer.add_blank_page(width=100, height=100)
        writer.encrypt("test-password")
        self.assert_rejected(serialize(writer), "PDF_ENCRYPTED")

    def test_empty_password_encryption_is_still_rejected(self):
        writer = PdfWriter()
        writer.add_blank_page(width=100, height=100)
        writer.encrypt("", owner_password="owner-password")
        self.assert_rejected(serialize(writer), "PDF_ENCRYPTED")

    def test_non_pdf_empty_and_unsupported_signatures_are_rejected(self):
        for content in (b"", b"not a pdf", b"%PDF-3.0\n%%EOF\n", b"junk\n%PDF-1.7\n%%EOF\n"):
            with self.subTest(content=content):
                self.assert_rejected(content, "PDF_INVALID_SIGNATURE")

    def test_truncated_pdf_and_malformed_xref_are_rejected_without_echo(self):
        self.assert_rejected(make_pdf(["PRIVATE_TEST_MARKER"])[:-20], "PDF_MALFORMED")
        result = self.assert_rejected(b"%PDF-1.7\nPRIVATE_TEST_MARKER\n%%EOF\n", "PDF_MALFORMED")
        self.assertNotIn("PRIVATE_TEST_MARKER", json.dumps(result))

    def test_input_byte_limit(self):
        self.assert_rejected(b"%PDF-1.7\n" + b" " * (10 * 1024 * 1024), "PDF_INPUT_TOO_LARGE")

    def test_page_count_limit(self):
        self.assert_rejected(make_pdf([None] * 101), "PDF_PAGE_LIMIT")

    def test_false_page_count_cannot_bypass_page_limit(self):
        writer = PdfWriter()
        for _ in range(101):
            writer.add_blank_page(width=100, height=100)
        writer._pages.get_object()[NameObject("/Count")] = NumberObject(1)
        self.assert_rejected(serialize(writer), "PDF_PAGE_LIMIT")

    def test_exact_page_limit_is_accepted(self):
        exit_code, result = self.invoke(make_pdf([None] * 100))
        self.assertEqual(exit_code, 0)
        self.assertEqual(result["page_count"], 100)
        self.assertEqual(len(result["gaps"]), 100)

    def test_page_text_limit_has_no_partial_success(self):
        result = self.assert_rejected(make_pdf(["First page", "A" * 100_001]), "PDF_PAGE_TEXT_LIMIT")
        self.assertNotIn("pages", result)

    def test_total_text_limit_has_no_partial_success(self):
        result = self.assert_rejected(make_pdf(["A" * 99_000] * 22), "PDF_TOTAL_TEXT_LIMIT")
        self.assertNotIn("pages", result)

    def test_total_utf8_limit_accounts_for_multibyte_text(self):
        # 12 * 95,000 characters is below the character cap, but their UTF-8
        # representation is above 2 MiB. Storage must reject the whole import.
        self.assert_rejected(make_pdf(["\u00e9" * 95_000] * 12), "PDF_TOTAL_TEXT_LIMIT")

    def test_compressed_content_expansion_is_rejected_before_extraction(self):
        writer = PdfWriter()
        page = writer.add_blank_page(width=100, height=100)
        stream = DecodedStreamObject()
        stream.set_data(b" " * (4 * 1024 * 1024 + 1))
        page[NameObject("/Contents")] = writer._add_object(stream.flate_encode())
        payload = serialize(writer)
        self.assertLess(len(payload), 10 * 1024 * 1024)
        self.assert_rejected(payload, "PDF_CONTENT_LIMIT")

    def test_array_content_expansion_is_bounded(self):
        writer = PdfWriter()
        page = writer.add_blank_page(width=100, height=100)
        contents = ArrayObject()
        for _ in range(3):
            stream = DecodedStreamObject()
            stream.set_data(b" " * (2 * 1024 * 1024))
            contents.append(writer._add_object(stream.flate_encode()))
        page[NameObject("/Contents")] = contents
        self.assert_rejected(serialize(writer), "PDF_CONTENT_LIMIT")

    def test_links_scripts_and_attachments_are_not_imported_or_executed(self):
        output = io.BytesIO()
        document = canvas.Canvas(output, invariant=1)
        document.drawString(72, 720, "Local captured evidence")
        document.linkURL("https://example.invalid/NEVER_FETCH_LINK", (72, 710, 250, 730))
        document.showPage()
        document.save()
        writer = PdfWriter()
        writer.clone_document_from_reader(PdfReader(io.BytesIO(output.getvalue())))
        writer._root_object[NameObject("/OpenAction")] = writer._add_object(
            DictionaryObject({
                NameObject("/S"): NameObject("/JavaScript"),
                NameObject("/JS"): TextStringObject('app.alert("NEVER_EXECUTE_SCRIPT")'),
            })
        )
        writer.add_attachment("hidden.txt", b"NEVER_EXTRACT_ATTACHMENT")
        exit_code, result = self.invoke(serialize(writer))
        self.assertEqual(exit_code, 0)
        self.assertIn("Local captured evidence", result["pages"][0]["text"])
        output_text = json.dumps(result)
        for marker in ("NEVER_FETCH_LINK", "NEVER_EXECUTE_SCRIPT", "NEVER_EXTRACT_ATTACHMENT"):
            self.assertNotIn(marker, output_text)

    def test_process_limits_precede_parser_import_and_side_effects_are_denied(self):
        # Inspect actual installed limits in a disposable child. Synthetic audit
        # events test the policy without creating sockets or launching programs.
        helper = r'''
import importlib.util, json, resource, sys
spec = importlib.util.spec_from_file_location("pdf_worker", sys.argv[1])
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
assert "pypdf" not in sys.modules
module._install_limits()
blocked = []
for event, args in (("socket.connect", (None, ("example.invalid", 80))),
                    ("subprocess.Popen", ("unused", [], None, None)),
                    ("open", ("unused", "w", 0))):
    try:
        sys.audit(event, *args)
    except module.RejectPdf as error:
        blocked.append(error.code)
print(json.dumps({"cpu": resource.getrlimit(resource.RLIMIT_CPU),
                  "memory": resource.getrlimit(resource.RLIMIT_AS),
                  "core": resource.getrlimit(resource.RLIMIT_CORE),
                  "files": resource.getrlimit(resource.RLIMIT_FSIZE),
                  "blocked": blocked}))
'''
        result = subprocess.run(
            [PYTHON, "-I", "-c", helper, str(WORKER)],
            capture_output=True, timeout=10, check=False,
            env={"PATH": os.defpath, "LANG": "C.UTF-8"},
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, b"")
        limits = json.loads(result.stdout)
        self.assertEqual(limits["cpu"], [29, 30])
        self.assertEqual(limits["memory"], [512 * 1024 * 1024] * 2)
        self.assertEqual(limits["core"], [0, 0])
        self.assertEqual(limits["files"], [0, 0])
        self.assertEqual(limits["blocked"], ["PDF_UNSAFE_OPERATION"] * 3)


if __name__ == "__main__":
    unittest.main()
