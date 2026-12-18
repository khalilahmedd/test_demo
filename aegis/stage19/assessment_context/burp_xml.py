"""Bounded, inert Burp saved-items XML parsing and credential-reduced previews.

Imported addresses are data. This module has no HTTP client and never follows
URLs, decodes compression, loads XML entities, or executes imported content.
Redaction covers common credential forms; it is deliberately not a DLP claim.
"""
import base64
import binascii
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
import xml.etree.ElementTree as ET
from xml.parsers import expat

PARSER_VERSION = "burp-saved-items-v1"
MAX_XML_BYTES = 4 * 1024 * 1024
MAX_ITEMS = 100
MAX_MESSAGE_BYTES = 512 * 1024
MAX_DECODED_BYTES = 4 * 1024 * 1024
MAX_PREVIEW_CHARS = 1200
MAX_CHILD_OUTPUT = 2 * 1024 * 1024
MAX_DTD_BYTES = 16384
CHILD_TIMEOUT = 20
PARSER_SLOT = threading.BoundedSemaphore(1)
REDACTED = "[REDACTED]"
_METHOD = re.compile(r"^[A-Z][A-Z0-9_-]{0,31}$")
_FIELD_NAME = re.compile(r"^[!#$%&'*+.^_`|~0-9A-Za-z-]+$")
_ITEM_FIELDS = {"time", "url", "host", "port", "protocol", "method", "path",
                "extension", "request", "status", "responselength", "mimetype",
                "response", "comment"}
_BURP_FIELD_ORDER = ("time", "url", "host", "port", "protocol", "method", "path",
                     "extension", "request", "status", "responselength", "mimetype",
                     "response", "comment")
_KEY_PARTS = ("password", "passwd", "secret", "token", "authorization", "credential",
              "session", "cookie", "apikey", "accesskey", "privatekey", "clientkey", "signature")
_JSON_DEPTH = 32


class BurpParseError(Exception):
    def __init__(self, code, status=422):
        self.code, self.status = code, status
        super().__init__(code)


def _fail(code="EVIDENCE_XML_INVALID", status=422):
    raise BurpParseError(code, status)


def _sensitive(name):
    compact = re.sub(r"[^a-z0-9]", "", str(name).lower())
    return (any(part in compact for part in _KEY_PARTS)
            or compact in {"auth", "pwd", "key", "code", "otp", "pin", "sig", "sas",
                           "samlresponse", "samlrequest", "assertion", "ticket", "codeverifier"}
            or compact.endswith("key"))


def redact_text(value):
    """Remove common token and credential assignments from inert display text."""
    value = str(value)
    value = re.sub(r"(?i)\b(?:Bearer|Basic)\s+[A-Za-z0-9._~+/=-]+", REDACTED, value)
    value = re.sub(r"\beyJ[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b", REDACTED, value)
    value = re.sub(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b", REDACTED, value)
    value = re.sub(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|sk-[A-Za-z0-9_-]{20,})\b", REDACTED, value)
    # Key/value text is common in logs and text/plain responses. Quoted JSON is
    # handled structurally below, while this covers simple textual assignments.
    value = re.sub(r"(?i)(\b(?:password|passwd|secret|access_token|refresh_token|id_token|api_key|apikey|client_secret|sessionid|session_id|authorization|cookie)\b[\"']?\s*[:=]\s*)(?:\"[^\"\r\n]*\"|'[^'\r\n]*'|[^\s&,;<>]+)",
                   lambda m: m.group(1) + REDACTED, value)
    # Do not expose terminal control sequences or binary controls in previews.
    return "".join(ch if ord(ch) >= 32 and ord(ch) != 127 or ch in "\n\r\t" else "\ufffd"
                   for ch in value)


def sanitize_target(value):
    """Redact query credentials and URI userinfo without fetching the URI."""
    value = str(value)
    try:
        parsed = urlsplit(value)
        if len(parsed.query) > 8192:
            query = "[query omitted]"
        else:
            pairs = parse_qsl(parsed.query, keep_blank_values=True, max_num_fields=200)
            query = urlencode([(name, REDACTED if _sensitive(name) else redact_text(item))
                               for name, item in pairs])
        netloc = parsed.netloc.rsplit("@", 1)[-1]
        return redact_text(urlunsplit((parsed.scheme, netloc, parsed.path, query, "")))
    except (ValueError, UnicodeError):
        # A malformed or oversized target is never copied verbatim to a prompt.
        return "[target omitted]"


def _strict_json(text):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError("duplicate")
            result[key] = value
        return result
    def constant(_value):
        raise ValueError("nonfinite")
    return json.loads(text, object_pairs_hook=pairs, parse_constant=constant)


def _redact_json(value, depth=0):
    if depth > _JSON_DEPTH:
        raise ValueError("depth")
    if isinstance(value, dict):
        if len(value) > 2000:
            raise ValueError("fields")
        # Some bodies encode headers as {name: Authorization, value: ...}.
        header_name = value.get("name")
        is_header = isinstance(header_name, str) and _sensitive(header_name)
        return {redact_text(key): REDACTED if _sensitive(key) or is_header and key.lower() == "value"
                else _redact_json(item, depth + 1) for key, item in value.items()}
    if isinstance(value, list):
        if len(value) > 2000:
            raise ValueError("items")
        return [_redact_json(item, depth + 1) for item in value]
    if isinstance(value, str):
        return redact_text(value)
    return value


def _body_preview(body, headers, prefix, limitations):
    if not body:
        return ""
    content_encoding = headers.get("content-encoding", "").strip().lower()
    transfer_encoding = headers.get("transfer-encoding", "").strip().lower()
    if content_encoding not in {"", "identity"}:
        limitations.append(prefix + "_body_omitted_content_encoding")
        return "[body omitted: encoded content]"
    if transfer_encoding not in {"", "identity"}:
        limitations.append(prefix + "_body_omitted_transfer_encoding")
        return "[body omitted: transfer encoding]"
    try:
        text = body.decode("utf-8-sig")
    except UnicodeError:
        limitations.append(prefix + "_body_omitted_non_utf8")
        return "[body omitted: non-UTF-8 content]"
    if any(ord(ch) < 32 and ch not in "\n\r\t" or ord(ch) == 127 for ch in text):
        limitations.append(prefix + "_body_omitted_binary")
        return "[body omitted: binary content]"
    media = headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if media == "application/json" or media.endswith("+json"):
        try:
            rendered = json.dumps(_redact_json(_strict_json(text)), ensure_ascii=False,
                                  sort_keys=True, separators=(",", ":"), allow_nan=False)
            rendered.encode("utf-8")
            return rendered
        except (ValueError, TypeError, RecursionError, UnicodeError):
            limitations.append(prefix + "_body_omitted_invalid_or_complex_json")
            return "[body omitted: invalid or complex JSON]"
    if media == "application/x-www-form-urlencoded":
        try:
            pairs = parse_qsl(text, keep_blank_values=True, max_num_fields=200)
            return urlencode([(name, REDACTED if _sensitive(name) else redact_text(item))
                              for name, item in pairs])
        except (ValueError, UnicodeError):
            limitations.append(prefix + "_body_omitted_invalid_form")
            return "[body omitted: invalid or complex form]"
    if media == "text/plain":
        if text.lstrip().startswith(("{", "[")):
            try:
                rendered = json.dumps(_redact_json(_strict_json(text)), ensure_ascii=False,
                                      sort_keys=True, separators=(",", ":"), allow_nan=False)
                rendered.encode("utf-8")
                return rendered
            except (ValueError, TypeError, RecursionError, UnicodeError):
                limitations.append(prefix + "_body_omitted_invalid_or_complex_json")
                return "[body omitted: invalid or complex JSON]"
        # XML/HTML-like text can contain credentials in attributes or tags. This
        # first parser deliberately does not claim structured redaction for it.
        if "<" in text or ">" in text:
            limitations.append(prefix + "_body_omitted_markup")
            return "[body omitted: markup requires a supported parser]"
        return redact_text(text)
    limitations.append(prefix + "_body_omitted_unsupported_media_type")
    return "[body omitted: unsupported media type]"


def _http_message(raw, prefix, limitations):
    if not raw and prefix == "response":
        limitations.append("response_unavailable")
        return {"status": None, "preview": "[response unavailable]"}
    if not raw:
        _fail("EVIDENCE_HTTP_INVALID")
    marker = b"\r\n\r\n" if b"\r\n\r\n" in raw else b"\n\n"
    if marker not in raw:
        _fail("EVIDENCE_HTTP_INVALID")
    head, body = raw.split(marker, 1)
    if len(head) > 65536:
        _fail("EVIDENCE_HTTP_LIMIT", 413)
    if any(byte < 32 and byte not in (9, 10, 13) or byte == 127 for byte in head):
        _fail("EVIDENCE_HTTP_INVALID")
    lines = head.decode("latin-1").replace("\r\n", "\n").split("\n")
    if len(lines) > 200 or any(len(line) > 8192 for line in lines):
        _fail("EVIDENCE_HTTP_LIMIT", 413)
    first = lines[0]
    result = {}
    if prefix == "request":
        parts = first.split(" ")
        if (len(parts) != 3 or not _METHOD.fullmatch(parts[0])
                or not parts[1] or re.fullmatch(r"HTTP/\d+(?:\.\d+)?", parts[2]) is None):
            _fail("EVIDENCE_HTTP_INVALID")
        target = sanitize_target(parts[1])
        try:
            path = redact_text(urlsplit(target).path) or "/"
        except ValueError:
            path = "[target omitted]"
        if len(path) > 1024:
            path = path[:1024]
            limitations.append("request_path_truncated")
        result.update(method=parts[0], path=path)
        first = parts[0] + " " + target + " " + parts[2]
    else:
        match = re.fullmatch(r"HTTP/\d+(?:\.\d+)?\s+([1-5]\d\d)(?:\s+.*)?", first)
        if match is None:
            _fail("EVIDENCE_HTTP_INVALID")
        result["status"] = int(match.group(1))
        first = redact_text(first)
    output_headers = []
    parsed_headers = {}
    for line in lines[1:]:
        if ":" not in line or line.startswith((" ", "\t")):
            _fail("EVIDENCE_HTTP_INVALID")
        name, value = line.split(":", 1)
        if not _FIELD_NAME.fullmatch(name):
            _fail("EVIDENCE_HTTP_INVALID")
        key, value = name.lower(), value.strip()
        if key in {"content-type", "content-encoding", "transfer-encoding"}:
            if key in parsed_headers:
                _fail("EVIDENCE_HTTP_INVALID")
            parsed_headers[key] = value
        if _sensitive(name):
            shown = REDACTED
        elif key in {"location", "referer", "referrer", "content-location"}:
            shown = sanitize_target(value)
        else:
            shown = redact_text(value)
        output_headers.append(name + ": " + shown)
    body_text = _body_preview(body, parsed_headers, prefix, limitations)
    preview = first + "\n" + "\n".join(output_headers) + "\n\n" + body_text
    if len(preview) > MAX_PREVIEW_CHARS:
        preview = preview[:MAX_PREVIEW_CHARS - 23] + "\n[preview truncated]"
        limitations.append(prefix + "_preview_truncated")
    result["preview"] = preview
    return result


def _decode_message(element):
    if set(element.attrib) - {"base64"} or element.get("base64", "false").lower() not in {"true", "false"}:
        _fail()
    text = element.text or ""
    if element.get("base64", "false").lower() == "true":
        # Whitespace is allowed for line-wrapped base64; no other ignored bytes.
        encoded = re.sub(r"[ \t\r\n]", "", text)
        if len(encoded) > ((MAX_MESSAGE_BYTES + 2) // 3) * 4:
            _fail("EVIDENCE_MESSAGE_LIMIT", 413)
        try:
            raw = base64.b64decode(encoded, validate=True)
        except (ValueError, UnicodeError, binascii.Error):
            _fail()
    else:
        raw = text.encode("utf-8")
    if len(raw) > MAX_MESSAGE_BYTES:
        _fail("EVIDENCE_MESSAGE_LIMIT", 413)
    return raw


def _structural_xml(text):
    """Validate and remove Burp's optional, strictly known structural DTD.

    The preflight never builds an entity table: all entity declarations and
    external identifiers are rejected by handlers. Only the native Burp element
    models and harmless native attribute defaults are recognized. The accepted
    declaration is removed before record parsing, so it cannot inject attribute
    defaults or alter the interpretation of the original evidence.
    """
    xml = text.encode("utf-8")
    parser = expat.ParserCreate("UTF-8")
    parser.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)
    model = expat.model
    name_model = lambda name, quant=model.XML_CQUANT_NONE: (model.XML_CTYPE_NAME, quant, name, ())
    expected_models = {
        "items": (model.XML_CTYPE_SEQ, model.XML_CQUANT_NONE, None,
                  (name_model("item", model.XML_CQUANT_REP),)),
        "item": (model.XML_CTYPE_SEQ, model.XML_CQUANT_NONE, None,
                 tuple(name_model(name) for name in _BURP_FIELD_ORDER)),
    }
    expected_models.update({name: (model.XML_CTYPE_MIXED, model.XML_CQUANT_NONE, None, ())
                            for name in _ITEM_FIELDS})
    expected_attributes = {
        ("items", "burpVersion"): ("CDATA", "", 0),
        ("items", "exportTime"): ("CDATA", "", 0),
        ("host", "ip"): ("CDATA", "", 0),
        ("request", "base64"): ("(true|false)", "false", 0),
        ("response", "base64"): ("(true|false)", "false", 0),
    }
    bounds = {"start": None, "end": None, "open": False, "depth": 0, "nodes": 0}
    elements, attributes = set(), set()

    def reject(*_args):
        _fail("EVIDENCE_XML_UNSAFE")

    def within_dtd():
        if not bounds["open"]:
            reject()
        if parser.CurrentByteIndex - bounds["start"] > MAX_DTD_BYTES:
            _fail("EVIDENCE_XML_STRUCTURE_LIMIT", 413)

    def start_doctype(name, system_id, public_id, internal_subset):
        if (name != "items" or system_id is not None or public_id is not None
                or not internal_subset or bounds["start"] is not None):
            reject()
        index = parser.CurrentByteIndex
        start = xml.rfind(b"<!DOCTYPE", 0, index)
        if (start < 0 or not re.fullmatch(br"<!DOCTYPE[ \t\r\n]+items[ \t\r\n]*", xml[start:index])
                or xml[index:index + 1] != b"["):
            reject()
        bounds.update(start=start, open=True)

    def end_doctype():
        within_dtd()
        index = parser.CurrentByteIndex
        if xml[index:index + 1] != b">":
            reject()
        bounds.update(end=index + 1, open=False)

    def element_decl(name, content_model):
        within_dtd()
        if name in elements or expected_models.get(name) != content_model:
            reject()
        elements.add(name)

    def attribute_decl(element, name, attribute_type, default, required):
        within_dtd()
        key = (element, name)
        if key in attributes or expected_attributes.get(key) != (attribute_type, default, required):
            reject()
        attributes.add(key)

    def default(data):
        if bounds["open"]:
            within_dtd()
            if data.strip():
                reject()

    def comment_or_instruction(*_args):
        if bounds["open"]:
            reject()

    def start_element(_name, _attributes):
        bounds["depth"] += 1
        bounds["nodes"] += 1
        if bounds["depth"] > 3 or bounds["nodes"] > 2001:
            _fail("EVIDENCE_XML_STRUCTURE_LIMIT", 413)

    def end_element(_name):
        bounds["depth"] -= 1

    parser.StartDoctypeDeclHandler = start_doctype
    parser.EndDoctypeDeclHandler = end_doctype
    parser.ElementDeclHandler = element_decl
    parser.AttlistDeclHandler = attribute_decl
    parser.EntityDeclHandler = reject
    parser.ExternalEntityRefHandler = reject
    parser.NotationDeclHandler = reject
    parser.UnparsedEntityDeclHandler = reject
    parser.SkippedEntityHandler = reject
    parser.CommentHandler = comment_or_instruction
    parser.ProcessingInstructionHandler = comment_or_instruction
    parser.DefaultHandler = default
    parser.StartElementHandler = start_element
    parser.EndElementHandler = end_element
    try:
        for offset in range(0, len(xml), 4096):
            parser.Parse(xml[offset:offset + 4096], False)
            if bounds["open"] and offset + 4096 - bounds["start"] > MAX_DTD_BYTES + 4096:
                _fail("EVIDENCE_XML_STRUCTURE_LIMIT", 413)
        parser.Parse(b"", True)
    except (expat.ExpatError, ValueError, RecursionError):
        _fail()
    if bounds["start"] is None:
        return text, False
    if bounds["end"] is None:
        reject()
    return (xml[:bounds["start"]] + xml[bounds["end"]:]).decode("utf-8"), True


def parse_burp_xml(raw):
    """Parse all records or fail, retaining duplicate exchanges as distinct rows."""
    if not isinstance(raw, bytes) or not raw:
        _fail()
    if len(raw) > MAX_XML_BYTES:
        _fail("EVIDENCE_XML_LIMIT", 413)
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeError:
        _fail("EVIDENCE_XML_ENCODING")
    if any(ord(ch) < 32 and ch not in "\n\r\t" or ord(ch) == 127 for ch in text):
        _fail("EVIDENCE_XML_ENCODING")
    if re.search(r"<!\s*ENTITY", text, re.I):
        _fail("EVIDENCE_XML_UNSAFE")
    declaration = re.match(r"\s*<\?xml\s+.*?\?>", text, re.S)
    if declaration:
        encoding = re.search(r"\bencoding\s*=\s*(['\"])(.*?)\1", declaration.group(0), re.I)
        if encoding and encoding.group(2).lower() not in {"utf-8", "utf8"}:
            _fail("EVIDENCE_XML_ENCODING")
    text, structural_dtd = _structural_xml(text)
    parser = ET.XMLPullParser(events=("start", "end"))
    depth, nodes, root = 0, 0, None
    try:
        for offset in range(0, len(text), 4096):
            parser.feed(text[offset:offset + 4096])
            for event, element in parser.read_events():
                if event == "start":
                    depth += 1
                    nodes += 1
                    if nodes > 2001 or depth > 3:
                        _fail("EVIDENCE_XML_STRUCTURE_LIMIT", 413)
                    if root is None:
                        root = element
                else:
                    depth -= 1
        parser.close()
    except (ET.ParseError, ValueError, RecursionError):
        _fail()
    if (root is None or root.tag != "items" or set(root.attrib) - {"burpVersion", "exportTime"}
            or root.text and root.text.strip()):
        _fail()
    items = list(root)
    if not 1 <= len(items) <= MAX_ITEMS or any(item.tag != "item" for item in items):
        _fail("EVIDENCE_ITEM_LIMIT" if len(items) > MAX_ITEMS else "EVIDENCE_XML_INVALID", 413 if len(items) > MAX_ITEMS else 422)
    records, decoded_total = [], 0
    for index, item in enumerate(items, 1):
        if item.attrib or item.text and item.text.strip() or item.tail and item.tail.strip():
            _fail()
        fields = {}
        for element in item:
            if (element.tag not in _ITEM_FIELDS or element.tag in fields or len(element)
                    or element.tail and element.tail.strip()):
                _fail()
            if element.tag not in {"request", "response"}:
                # Burp's host element can contain an IP attribute. It is retained
                # in the original artifact, but not used to direct any action.
                if set(element.attrib) - ({"ip"} if element.tag == "host" else set()):
                    _fail()
            fields[element.tag] = element
        if "request" not in fields or "response" not in fields:
            _fail()
        request = _decode_message(fields["request"])
        response = _decode_message(fields["response"])
        decoded_total += len(request) + len(response)
        if decoded_total > MAX_DECODED_BYTES:
            _fail("EVIDENCE_DECODED_LIMIT", 413)
        limitations = []
        req = _http_message(request, "request", limitations)
        res = _http_message(response, "response", limitations)
        if fields.get("method") is not None and (fields["method"].text or "").strip().upper() != req["method"]:
            limitations.append("request_metadata_method_mismatch")
        if fields.get("status") is not None and (fields["status"].text or "").strip() not in {"", str(res["status"])}:
            limitations.append("response_metadata_status_mismatch")
        captured = fields["time"].text if "time" in fields else None
        if captured is not None:
            captured = redact_text(captured.strip())
            if not captured or len(captured) > 160:
                captured = None
        if captured is None:
            limitations.append("capture_time_unavailable")
        else:
            limitations.append("capture_time_is_exporter_supplied")
        if fields["request"].get("base64", "false").lower() != "true" or fields["response"].get("base64", "false").lower() != "true":
            limitations.append("plain_xml_message_newlines_normalized_by_xml")
        records.append({"index": index, "method": req["method"], "path": req["path"],
                        "status": res["status"], "captured_at": captured,
                        "request_sha256": hashlib.sha256(request).hexdigest(),
                        "response_sha256": hashlib.sha256(response).hexdigest(),
                        "request_preview": req["preview"], "response_preview": res["preview"],
                        "limitations": limitations})
    import_limitations = ["Imported records are exporter-supplied observations; roles and ownership are not established.",
                          "Previews redact common credentials and may omit bodies; redaction is not complete DLP."]
    if structural_dtd:
        import_limitations.append("Known Burp structural DTD declarations were recognized and ignored; DTD document validation is not performed.")
    return {"records": records, "parser_version": PARSER_VERSION, "limitations": import_limitations}


def parse_isolated(raw):
    """Parse in a fresh bounded child with a minimal environment and fixed code."""
    if not isinstance(raw, bytes) or not 1 <= len(raw) <= MAX_XML_BYTES:
        _fail("EVIDENCE_XML_LIMIT", 413)
    package_root = str(Path(__file__).resolve().parent.parent)
    env = {"PYTHONPATH": package_root, "PYTHONDONTWRITEBYTECODE": "1",
           "PYTHONUNBUFFERED": "1", "LANG": "C.UTF-8"}
    if not PARSER_SLOT.acquire(blocking=False):
        _fail("EVIDENCE_IMPORT_BUSY", 429)
    try:
        with tempfile.TemporaryFile() as incoming, tempfile.TemporaryFile() as outgoing:
            incoming.write(raw)
            incoming.seek(0)
            try:
                completed = subprocess.run([sys.executable, "-m", "assessment_context.burp_xml", "--parse"],
                                           stdin=incoming, stdout=outgoing, stderr=subprocess.DEVNULL,
                                           env=env, cwd=package_root, timeout=CHILD_TIMEOUT,
                                           close_fds=True, check=False)
            except subprocess.TimeoutExpired:
                _fail("EVIDENCE_PARSE_TIMEOUT", 504)
            outgoing.seek(0)
            data = outgoing.read(MAX_CHILD_OUTPUT + 1)
        if len(data) > MAX_CHILD_OUTPUT:
            _fail("EVIDENCE_PARSE_LIMIT", 413)
        if completed.returncode != 0:
            _fail("EVIDENCE_PARSE_FAILED")
        try:
            result = _strict_json(data.decode("utf-8"))
        except (ValueError, UnicodeError, RecursionError):
            _fail("EVIDENCE_PARSE_FAILED")
        if isinstance(result, dict) and set(result) == {"error", "status"}:
            if re.fullmatch(r"EVIDENCE_[A-Z0-9_]+", str(result["error"])) and result["status"] in {413, 422}:
                _fail(result["error"], result["status"])
            _fail("EVIDENCE_PARSE_FAILED")
        if (not isinstance(result, dict) or set(result) != {"records", "limitations", "parser_version"}
                or result["parser_version"] != PARSER_VERSION or not isinstance(result["records"], list)
                or not 1 <= len(result["records"]) <= MAX_ITEMS):
            _fail("EVIDENCE_PARSE_FAILED")
        return result
    except BurpParseError:
        raise
    except OSError:
        _fail("EVIDENCE_PARSE_UNAVAILABLE", 503)
    finally:
        PARSER_SLOT.release()


def _child():
    import resource
    resource.setrlimit(resource.RLIMIT_AS, (256 * 1024 * 1024, 256 * 1024 * 1024))
    resource.setrlimit(resource.RLIMIT_CPU, (10, 10))
    resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_CHILD_OUTPUT, MAX_CHILD_OUTPUT))
    resource.setrlimit(resource.RLIMIT_NOFILE, (16, 16))
    raw = sys.stdin.buffer.read(MAX_XML_BYTES + 1)
    try:
        result = parse_burp_xml(raw)
        encoded = json.dumps(result, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
        if len(encoded) > MAX_CHILD_OUTPUT:
            _fail("EVIDENCE_PARSE_LIMIT", 413)
    except BurpParseError as exc:
        encoded = json.dumps({"error": exc.code, "status": exc.status}).encode()
    except Exception:
        encoded = b'{"error":"EVIDENCE_PARSE_FAILED","status":422}'
    sys.stdout.buffer.write(encoded)


if __name__ == "__main__":
    if sys.argv[1:] != ["--parse"]:
        raise SystemExit(2)
    _child()
