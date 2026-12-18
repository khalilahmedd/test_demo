"""Bounded, text-only PDF intake worker.

Run as ``python -I pdf_worker.py``. Stdin is one PDF; stdout is exactly one
UTF-8 JSON object. No filenames, URLs, commands or passwords are accepted.
The caller must enforce its own 60-second wall timeout and output-byte cap.

This is a parser process, not a visual review or OCR engine. It never resolves
links, executes PDF actions, extracts attachments or invokes image decoders.
The OS/resource and parser limits are defense in depth, not a claim that this
Python process is a complete operating-system sandbox.
"""

from __future__ import annotations

import io
import json
import logging
import os
import re
import signal
import sys
import warnings
from dataclasses import replace


MAX_INPUT_BYTES = 10 * 1024 * 1024
MAX_PAGES = 100
MAX_PAGE_CHARS = 100_000
MAX_TOTAL_CHARS = 2 * 1024 * 1024
MAX_TOTAL_UTF8_BYTES = 2 * 1024 * 1024
MAX_CONTENT_STREAM_BYTES = 4 * 1024 * 1024
MAX_TOTAL_CONTENT_BYTES = 32 * 1024 * 1024
MAX_MEMORY_BYTES = 512 * 1024 * 1024
MAX_CPU_SECONDS = 30
MAX_FORM_STREAMS = 512
MAX_FORM_DEPTH = 32

LIMITATIONS = [
    "TEXT_EXTRACTION_ONLY",
    "NO_OCR_OR_IMAGE_CONTENT_ANALYSIS",
    "READING_ORDER_NOT_VERIFIED",
    "FORM_FIELDS_AND_ANNOTATIONS_NOT_EXTRACTED",
]

ERROR_CODES = frozenset({
    "PDF_INPUT_TOO_LARGE", "PDF_INVALID_SIGNATURE", "PDF_MALFORMED",
    "PDF_ENCRYPTED", "PDF_PAGE_LIMIT", "PDF_PAGE_TEXT_LIMIT",
    "PDF_TOTAL_TEXT_LIMIT", "PDF_CONTENT_LIMIT", "PDF_RESOURCE_LIMIT",
    "PDF_CPU_LIMIT", "PDF_UNSUPPORTED_FEATURE", "PDF_EXTRACTION_WARNING",
    "PDF_UNSAFE_OPERATION", "PDF_DEPENDENCY_UNAVAILABLE",
    "PDF_LIMIT_SETUP_FAILED", "PDF_INTERNAL_ERROR",
})

_HEADER = re.compile(rb"\A%PDF-(?:1\.[0-7]|2\.0)(?:\r\n|\r|\n)")
_CONTENT_FILTERS = frozenset({
    "/FlateDecode", "/Fl", "/ASCII85Decode", "/A85", "/ASCIIHexDecode",
    "/AHx", "/RunLengthDecode", "/RL", "/LZWDecode", "/LZW",
})


class RejectPdf(BaseException):
    """Not swallowed by a library's best-effort ``except Exception`` blocks."""

    def __init__(self, code: str):
        self.code = code if code in ERROR_CODES else "PDF_INTERNAL_ERROR"


def _cpu_limit(_signum: int, _frame: object) -> None:
    # Fixed bytes avoid formatting an exception or allocating a large response.
    try:
        os.write(1, b'{"ok":false,"error":{"code":"PDF_CPU_LIMIT"}}\n')
    finally:
        os._exit(2)


def _install_limits() -> None:
    """Apply limits before importing pypdf or reading untrusted stdin."""
    try:
        import resource

        signal.signal(signal.SIGXCPU, _cpu_limit)
        resource.setrlimit(resource.RLIMIT_CPU, (MAX_CPU_SECONDS - 1, MAX_CPU_SECONDS))
        resource.setrlimit(resource.RLIMIT_AS, (MAX_MEMORY_BYTES, MAX_MEMORY_BYTES))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
    except (ImportError, OSError, ValueError, AttributeError):
        raise RejectPdf("PDF_LIMIT_SETUP_FAILED") from None

    sys.dont_write_bytecode = True

    def deny_side_effects(event: str, args: tuple) -> None:
        if event.startswith("socket.") or event in {
            "subprocess.Popen", "os.system", "os.fork", "os.forkpty",
            "os.posix_spawn", "os.exec", "os.spawn",
        }:
            raise RejectPdf("PDF_UNSAFE_OPERATION")
        if event == "open":
            mode = args[1] if len(args) > 1 else None
            flags = args[2] if len(args) > 2 else 0
            if (isinstance(mode, str) and any(c in mode for c in "wax+")) or (
                isinstance(flags, int)
                and flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND)
            ):
                raise RejectPdf("PDF_UNSAFE_OPERATION")

    sys.addaudithook(deny_side_effects)


class _RejectParserWarnings(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:
        if record.levelno >= logging.WARNING:
            # Do not format, retain or forward the document-derived message.
            raise RejectPdf("PDF_EXTRACTION_WARNING")


def _load_parser():
    parser_logger = logging.getLogger("pypdf")
    parser_logger.handlers[:] = [_RejectParserWarnings()]
    parser_logger.propagate = False
    parser_logger.setLevel(logging.WARNING)
    warnings.filterwarnings("error", module=r"pypdf(?:\..*)?$")
    try:
        import pypdf
        from pypdf.errors import LimitReachedError, PdfReadError
        from pypdf.generic import ArrayObject, DictionaryObject, NameObject, NullObject, StreamObject

        # Keep every required limit explicit. An older incompatible parser must
        # fail closed rather than run without these decompression/work bounds.
        configuration = pypdf.Configuration(
            maximum_declared_stream_length=MAX_INPUT_BYTES,
            array_based_stream_maximum_output_length=MAX_CONTENT_STREAM_BYTES,
            array_maximum_element_count=20_000,
            dictionary_maximum_element_count=20_000,
            jbig2_maximum_output_length=MAX_CONTENT_STREAM_BYTES,
            lzw_maximum_output_length=MAX_CONTENT_STREAM_BYTES,
            run_length_maximum_output_length=MAX_CONTENT_STREAM_BYTES,
            zlib_maximum_output_length=MAX_CONTENT_STREAM_BYTES,
            zlib_maximum_recovery_input_length=100_000,
            brotli_maximum_output_length=MAX_CONTENT_STREAM_BYTES,
            flate_maximum_columns=20_000,
            flate_maximum_row_length=MAX_CONTENT_STREAM_BYTES,
            image_maximum_buffer_size=MAX_CONTENT_STREAM_BYTES,
            stream_filters_maximum_length=4,
            stream_decoding_work_maximum_length=MAX_TOTAL_CONTENT_BYTES,
            stream_parsing_work_maximum_count=250_000,
            page_tree_maximum_entries=2_000,
            page_tree_maximum_depth=32,
            # This is the sum of copied dictionary keys, not a page count.
            # Enforce the actual page count separately after bounded flattening.
            page_tree_maximum_page_entries=20_000,
            xform_maximum_invocations_per_extraction=1_000,
            jbig2dec_binary=None,
        )
        # 7.4.1 adds a specific ASCII85 expansion guard. The remaining work and
        # memory limits also apply when this worker is checked against 6.21.4.
        if hasattr(configuration, "ascii85_maximum_output_length"):
            configuration = replace(
                configuration, ascii85_maximum_output_length=MAX_CONTENT_STREAM_BYTES
            )
        pypdf.overwrite_configuration(configuration)
    except (ImportError, AttributeError, TypeError):
        raise RejectPdf("PDF_DEPENDENCY_UNAVAILABLE") from None
    return pypdf, LimitReachedError, PdfReadError, ArrayObject, DictionaryObject, NameObject, NullObject, StreamObject


def _extract(data: bytes) -> dict:
    if not _HEADER.match(data):
        raise RejectPdf("PDF_INVALID_SIGNATURE")
    if not data.rstrip().endswith(b"%%EOF"):
        raise RejectPdf("PDF_MALFORMED")

    pypdf, LimitReachedError, PdfReadError, ArrayObject, DictionaryObject, NameObject, NullObject, StreamObject = _load_parser()
    total_content_bytes = 0
    seen_forms: set[int] = set()

    def checked_stream(stream) -> int:
        if isinstance(stream, NullObject):
            return 0
        if not isinstance(stream, StreamObject):
            raise RejectPdf("PDF_MALFORMED")
        if "/F" in stream:
            # External-file streams are outside this local bytes-only contract.
            raise RejectPdf("PDF_UNSUPPORTED_FEATURE")
        filters = stream.get("/Filter", [])
        if hasattr(filters, "get_object"):
            filters = filters.get_object()
        if isinstance(filters, str):
            filters = [filters]
        if not isinstance(filters, (list, ArrayObject)) or any(
            str(item) not in _CONTENT_FILTERS for item in filters
        ):
            raise RejectPdf("PDF_UNSUPPORTED_FEATURE")
        decoded = stream.get_data()
        length = len(decoded)
        if length > MAX_CONTENT_STREAM_BYTES:
            raise RejectPdf("PDF_CONTENT_LIMIT")
        return length

    def checked_page_content(page) -> None:
        nonlocal total_content_bytes
        raw = page.get("/Contents")
        if raw is not None:
            raw = raw.get_object()
            streams = raw if isinstance(raw, ArrayObject) else [raw]
            page_bytes = 0
            for stream in streams:
                page_bytes += checked_stream(stream.get_object())
                if page_bytes > MAX_CONTENT_STREAM_BYTES:
                    raise RejectPdf("PDF_CONTENT_LIMIT")
            total_content_bytes += page_bytes
            if total_content_bytes > MAX_TOTAL_CONTENT_BYTES:
                raise RejectPdf("PDF_CONTENT_LIMIT")

        # Text can be in Form XObjects. Inspect only form content and never
        # decode image streams, annotations, actions, links or embedded files.
        stack = [(page.get("/Resources"), 0)]
        while stack:
            resources, depth = stack.pop()
            if resources is None:
                continue
            if depth > MAX_FORM_DEPTH:
                raise RejectPdf("PDF_CONTENT_LIMIT")
            resources = resources.get_object()
            if not isinstance(resources, DictionaryObject):
                raise RejectPdf("PDF_MALFORMED")
            xobjects = resources.get("/XObject")
            if xobjects is None:
                continue
            xobjects = xobjects.get_object()
            if not isinstance(xobjects, DictionaryObject):
                raise RejectPdf("PDF_MALFORMED")
            for reference in xobjects.values():
                form = reference.get_object()
                if not isinstance(form, DictionaryObject):
                    raise RejectPdf("PDF_MALFORMED")
                if form.get("/Subtype") != "/Form":
                    continue
                identity = id(form)
                if identity in seen_forms:
                    continue
                seen_forms.add(identity)
                if len(seen_forms) > MAX_FORM_STREAMS:
                    raise RejectPdf("PDF_CONTENT_LIMIT")
                total_content_bytes += checked_stream(form)
                if total_content_bytes > MAX_TOTAL_CONTENT_BYTES:
                    raise RejectPdf("PDF_CONTENT_LIMIT")
                stack.append((form.get("/Resources"), depth + 1))

    try:
        reader = pypdf.PdfReader(io.BytesIO(data), strict=True)
        if reader.is_encrypted:
            # Includes files with an empty user password; never decrypt here.
            raise RejectPdf("PDF_ENCRYPTED")
        declared_count = reader.root_object["/Pages"].get("/Count")
        if not isinstance(declared_count, int) or declared_count < 1:
            raise RejectPdf("PDF_MALFORMED")
        if declared_count > MAX_PAGES:
            raise RejectPdf("PDF_PAGE_LIMIT")
        try:
            page_count = len(reader.pages)
        except LimitReachedError:
            raise RejectPdf("PDF_PAGE_LIMIT") from None
        if not 1 <= page_count <= MAX_PAGES:
            raise RejectPdf("PDF_PAGE_LIMIT" if page_count else "PDF_MALFORMED")

        pages = []
        gaps = []
        total_chars = 0
        total_utf8_bytes = 0
        for page_number, page in enumerate(reader.pages, start=1):
            checked_page_content(page)
            observed_chars = 0

            def count_text(text, _cm, _tm, _font, _size):
                nonlocal observed_chars
                observed_chars += len(text)
                if observed_chars > MAX_PAGE_CHARS:
                    raise RejectPdf("PDF_PAGE_TEXT_LIMIT")
                if total_chars + observed_chars > MAX_TOTAL_CHARS:
                    raise RejectPdf("PDF_TOTAL_TEXT_LIMIT")

            text = page.extract_text(visitor_text=count_text, extraction_mode="plain")
            if not isinstance(text, str):
                raise RejectPdf("PDF_MALFORMED")
            if "\x00" in text or any(0xD800 <= ord(char) <= 0xDFFF for char in text):
                raise RejectPdf("PDF_UNSUPPORTED_FEATURE")
            if len(text) > MAX_PAGE_CHARS:
                raise RejectPdf("PDF_PAGE_TEXT_LIMIT")
            total_chars += len(text)
            total_utf8_bytes += len(text.encode("utf-8"))
            if total_chars > MAX_TOTAL_CHARS or total_utf8_bytes > MAX_TOTAL_UTF8_BYTES:
                raise RejectPdf("PDF_TOTAL_TEXT_LIMIT")
            has_text = bool(text.strip())
            pages.append({
                "page_number": page_number,
                "text": text,
                "extracted_chars": len(text),
                "status": "text_extracted" if has_text else "no_extractable_text",
            })
            if not has_text:
                gaps.append({"page_number": page_number, "code": "NO_EXTRACTABLE_TEXT"})
        return {
            "ok": True,
            "version": 1,
            "page_count": page_count,
            "pages": pages,
            "gaps": gaps,
            "limitations": list(LIMITATIONS),
        }
    except LimitReachedError:
        raise RejectPdf("PDF_CONTENT_LIMIT") from None
    except PdfReadError:
        raise RejectPdf("PDF_MALFORMED") from None
    except NotImplementedError:
        raise RejectPdf("PDF_UNSUPPORTED_FEATURE") from None
    except Warning:
        raise RejectPdf("PDF_EXTRACTION_WARNING") from None
    except (ValueError, TypeError, KeyError, AttributeError, IndexError, RecursionError, EOFError, UnicodeError):
        raise RejectPdf("PDF_MALFORMED") from None


def main() -> int:
    try:
        _install_limits()
        data = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
        if len(data) > MAX_INPUT_BYTES:
            raise RejectPdf("PDF_INPUT_TOO_LARGE")
        result = _extract(data)
    except RejectPdf as error:
        result = {"ok": False, "error": {"code": error.code}}
    except MemoryError:
        result = {"ok": False, "error": {"code": "PDF_RESOURCE_LIMIT"}}
    except BaseException:
        # No traceback, exception string or document-derived log may escape.
        result = {"ok": False, "error": {"code": "PDF_INTERNAL_ERROR"}}
    try:
        sys.stdout.write(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
        sys.stdout.write("\n")
        sys.stdout.flush()
    except (MemoryError, UnicodeError):
        os.write(1, b'{"ok":false,"error":{"code":"PDF_RESOURCE_LIMIT"}}\n')
        return 2
    return 0 if result.get("ok") is True else 2


if __name__ == "__main__":
    raise SystemExit(main())
