#!/usr/bin/env python3
"""KALIL/SEC discovery and non-executing security test planner.

Input: approved OpenAPI JSON, Postman collection JSON, sanitized HAR, WSDL,
or exported HTML form document. No network activity, login, or active probes.
Output: endpoints.json, plan.json, plan.csv, coverage.md.
Standard library only. No secrets or raw HAR traffic retained.
"""
from __future__ import annotations
import argparse
import csv
import hashlib
import json
import re
import sys
from dataclasses import asdict, dataclass
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit, unquote
from xml.etree import ElementTree as ET

MAX_INPUT_BYTES = 4_000_000
MAX_OPERATIONS = 3000
ALLOWED_METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"}
SENSITIVE_KEYS = {"password", "secret", "token", "authorization", "api_key", "apikey", "cookie", "client_secret"}
ID_NAME_RE = re.compile(r"(?i)(?:id$|account|tenant|customer|user|payment|order|resource)")


def fingerprint(data: object) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=True).encode()).hexdigest()[:18]


def safe_path(url: str) -> str:
    """Remove scheme, host, query values and fragments from imported targets."""
    parts = urlsplit(url)
    path = parts.path or "/"
    path = re.sub(r"/+", "/", path)
    return path[:1024] if path.startswith("/") else "/" + path[:1023]


def clean_name(name: str) -> str:
    return re.sub(r"\s+", " ", str(name)).strip()[:180]


def sanitized_fields(fields: list[str]) -> list[str]:
    unique = []
    for value in fields:
        field = str(value).strip()[:100]
        if not field or any(key in field.lower() for key in SENSITIVE_KEYS):
            continue
        if field not in unique:
            unique.append(field)
    return unique[:30]


@dataclass
class Operation:
    surface: str
    method: str
    path: str
    name: str
    fields: list[str]
    source: str

    def operation_id(self) -> str:
        return fingerprint({"surface":self.surface, "method":self.method, "path":self.path, "name":self.name})


class FormExtractor(HTMLParser):
    def __init__(self):
        super().__init__()
        self.forms: list[dict] = []
        self.form: dict | None = None

    def handle_starttag(self, tag, attrs):
        data = dict(attrs)
        if tag == "form":
            self.form = {"action": data.get("action", "/"),
                         "method":data.get("method", "GET").upper(), "fields":[]}
        elif self.form is not None and tag in ("input", "textarea", "select"):
            name = data.get("name", "")
            if data.get("type", "").lower() not in ("password", "hidden", "file"):
                self.form["fields"].append(name)

    def handle_endtag(self, tag):
        if tag == "form" and self.form is not None:
            self.forms.append(self.form)
            self.form = None


def openapi_operations(blob: dict) -> list[Operation]:
    result = []
    paths = blob.get("paths") or {}
    for path, methods in paths.items():
        if not isinstance(methods, dict):
            continue
        common = methods.get("parameters", [])
        for method, spec in methods.items():
            if method.upper() not in ALLOWED_METHODS or not isinstance(spec, dict):
                continue
            params = common + spec.get("parameters", []) if isinstance(common, list) and isinstance(spec.get("parameters", []), list) else []
            names = [p.get("name", "") for p in params if isinstance(p, dict)]
            body = spec.get("requestBody", {}).get("content", {}) if isinstance(spec.get("requestBody"), dict) else {}
            for entry in body.values():
                if not isinstance(entry, dict):
                    continue
                schema = entry.get("schema") or {}
                names.extend((schema.get("properties") or {}).keys())
            result.append(Operation("rest",method.upper(),safe_path(str(path)),
                                    clean_name(spec.get("operationId") or spec.get("summary") or path),
                                    sanitized_fields(names),"openapi"))
    return result


def postman_operations(blob: dict) -> list[Operation]:
    result = []
    def walk(items: list[dict]):
        for entry in items:
            if "item" in entry and isinstance(entry["item"],list):
                walk(entry["item"])
            req = entry.get("request")
            if not isinstance(req, dict):
                continue
            method = str(req.get("method") or "GET").upper()
            if method not in ALLOWED_METHODS:
                continue
            url = req.get("url", "")
            raw = url.get("raw") or "/" + "/".join(url.get("path",[])) if isinstance(url,dict) else str(url)
            fields = []
            if isinstance(url,dict):
                fields += [q.get("key","") for q in url.get("query",[]) if isinstance(q,dict)]
            body = req.get("body") or {}
            if isinstance(body,dict):
                fields += [x.get("key","") for x in body.get("urlencoded",[]) if isinstance(x,dict)]
                fields += [x.get("key","") for x in body.get("formdata",[]) if isinstance(x,dict)]
                if body.get("mode") == "raw":
                    try:
                        decoded = json.loads(body.get("raw",""))
                        if isinstance(decoded,dict):
                            fields += list(decoded)
                    except (TypeError,ValueError):
                        pass
            result.append(Operation("rest",method,safe_path(raw),clean_name(entry.get("name") or raw),
                                    sanitized_fields(fields),"postman"))
    walk(blob.get("item",[]))
    return result


def har_operations(blob: dict) -> list[Operation]:
    result = []
    for item in (blob.get("log") or {}).get("entries",[]):
        request = item.get("request") or {}
        method = str(request.get("method") or "GET").upper()
        if method not in ALLOWED_METHODS:
            continue
        path = safe_path(str(request.get("url") or "/"))
        names = [q.get("name","") for q in request.get("queryString",[]) if isinstance(q,dict)]
        post = request.get("postData") or {}
        names += [p.get("name","") for p in post.get("params",[]) if isinstance(p,dict)]
        result.append(Operation("web",method,path,method+" "+path,
                                sanitized_fields(names),"har"))
    return result


def wsdl_operations(raw: str) -> list[Operation]:
    if re.search(r"<!\s*(DOCTYPE|ENTITY)",raw,re.I):
        raise ValueError("WSDL containing DTD or entities is rejected")
    root = ET.fromstring(raw)
    result = []
    for node in root.iter():
        tag = node.tag.split("}")[-1]
        if tag == "operation" and "name" in node.attrib:
            name = node.attrib["name"]
            result.append(Operation("soap","SOAP","/SOAP/"+clean_name(name),
                                    clean_name(name),[],"wsdl"))
    return result


def html_operations(raw: str) -> list[Operation]:
    extractor = FormExtractor()
    extractor.feed(raw)
    result = []
    for form in extractor.forms:
        method = form["method"]
        if method not in ALLOWED_METHODS:
            continue
        path = safe_path(form["action"])
        result.append(Operation("web",method,path,method+" "+path,
                                sanitized_fields(form["fields"]),"html"))
    return result


def discover(path: Path, kind: str) -> list[Operation]:
    if path.stat().st_size > MAX_INPUT_BYTES:
        raise ValueError("Input exceeds configured 4 MB limit")
    text = path.read_text(encoding="utf-8")
    if kind == "auto":
        suffix = path.suffix.lower()
        if suffix in (".wsdl", ".xml"):
            kind = "wsdl"
        elif suffix in (".html", ".htm"):
            kind = "html"
        else:
            obj = json.loads(text)
            kind = "har" if "log" in obj else "openapi" if "openapi" in obj or "swagger" in obj else "postman" if "item" in obj else ""
            if not kind:
                raise ValueError("Unknown JSON format; expected OpenAPI, Postman or HAR")
    if kind == "wsdl":
        ops = wsdl_operations(text)
    elif kind == "html":
        ops = html_operations(text)
    else:
        obj = json.loads(text)
        parsers = {"openapi":openapi_operations,"postman":postman_operations,"har":har_operations}
        ops = parsers[kind](obj)
    seen = set()
    dedup = []
    for op in ops:
        key = (op.surface,op.method,op.path,op.name)
        if key not in seen:
            seen.add(key)
            dedup.append(op)
    return dedup[:MAX_OPERATIONS]


def scenario(op: Operation, key: str, title: str, category: str, priority: str,
             mutation: dict, expected: str, verification: str, gates: list[str]) -> dict:
    return {
        "id":fingerprint([op.operation_id(),key]),
        "operation_id":op.operation_id(),
        "rule_id":key,
        "title":title,
        "category":category,
        "priority":priority,
        "baseline":{"method":op.method,"path":op.path,"identity":"{{AUTHORIZED_TEST_USER}}",
                    "capture":"status, stable response fields, response time and business-state reference"},
        "variation":mutation,
        "expected_secure_behavior":expected,
        "verification":verification,
        "prerequisites":gates,
        "execution_status":"NOT_EXECUTED",
        "confidence":"candidate_only",
        "approval_required":True,
    }


def propose(op: Operation) -> list[dict]:
    cases = []
    def add(key,title,category,priority,mutation,expected,verification,gates=None):
        cases.append(scenario(op,key,title,category,priority,mutation,expected,verification,
                              gates or ["Target explicitly authorized", "Use non-production test fixtures"]))
    add("AUTH-001","Missing authentication","Authentication","high",
        {"omit_header":"Authorization"},
        "Sensitive operations reject unauthenticated callers.",
        "Compare response data and business state; do not infer access from 200 alone.")
    add("AUTH-002","Invalid token and session binding","Authentication","high",
        {"set_header":{"Authorization":"Bearer {{INVALID_TEST_TOKEN}}"}},
        "Invalid credentials cannot access protected data.",
        "Compare status, response fields and tenant-specific resource access.")
    if re.search(r"(?i)(\{[^}]*id[^}]*\}|/\d+(?:/|$)|/(users|accounts|payments|orders|customers)/)",op.path):
        add("BOLA-001","Cross-identity object authorization","Authorization","critical",
            {"replace_path_identifier":"{{OTHER_TEST_USER_RESOURCE_ID}}",
             "identity":"{{TEST_USER_B}}"},
            "One test identity cannot read or change the other identity's resource.",
            "Compare business ownership and server state using both test identities.",
            ["Explicit written authorization","Two isolated test accounts","Two disposable records"])
    if op.method in ("POST","PUT","PATCH","DELETE","SOAP"):
        add("AUTHZ-001","Role-based action restriction","Authorization","high",
            {"identity":"{{LOW_PRIVILEGE_TEST_USER}}"},
            "Low-privilege identity cannot execute restricted state-changing operations.",
            "Verify denial and unchanged business state.",
            ["Approved role matrix","Disposable state","Low-privilege test identity"])
        add("INPUT-001","Unexpected optional or unknown field","Input validation","medium",
            {"add_json_field":{"__kalil_unexpected":"benign-test-value"}},
            "Unknown fields are ignored safely or rejected consistently.",
            "Compare response and database state; do not treat a generic error as a finding.")
        add("REPLAY-001","Duplicate request / idempotency handling","Business logic","high",
            {"repeat_identical_request":2},
            "Retrying the same disposable test request does not duplicate unintended effects.",
            "Use disposable objects and verify both responses and state.",
            ["Written approval for repeat requests","Disposable test fixture"])
    add("PARSER-001","Unexpected content type","Parser robustness","low",
        {"set_header":{"Content-Type":"text/plain"},"body_template":"benign-test"},
        "Unsupported content types are rejected without revealing secrets.",
        "Check error handling and absence of sensitive disclosure.")
    if op.surface == "web":
        add("WEB-CORS-001","Unexpected Origin handling","Browser security","medium",
            {"set_header":{"Origin":"https://untrusted.example"}},
            "Cross-origin policies do not expose credentialed sensitive responses.",
            "Inspect CORS headers; confirm impact in a real browser before reporting.")
        if op.method in ("POST","PUT","PATCH","DELETE"):
            add("WEB-CSRF-001","Cross-site state-change protection","Browser security","high",
                {"origin":"https://untrusted.example","fetch_site":"cross-site"},
                "Cross-site requests cannot perform unauthorized state changes.",
                "Use browser-equivalent cookie behavior and verify persisted business state.",
                ["Explicit authorization","Isolated disposable test object","Approved test browser"])
    if op.surface == "soap":
        add("SOAP-XML-001","Unexpected XML content handling","XML security","high",
            {"replace_xml_body":"<Envelope><Header/><Body><kalilProbe>benign</kalilProbe></Body></Envelope>"},
            "Unexpected XML shapes are processed or rejected safely.",
            "Compare schema validation and business-state changes without treating generic errors as findings.")
    if not op.fields:
        add("SCHEMA-001","Input schema and parameter discovery","Coverage","informational",
            {"field_mapping_required":"{{REAL_PARAMETER_FROM_SCHEMA}}",
             "candidate_value":"benign-boundary-marker"},
            "Unknown parameters must be identified before field-specific testing.",
            "Obtain parameter names from OpenAPI/Postman schema or recorded test traffic.",
            ["Parameter names not present in the imported operation metadata"])
    for field in op.fields[:6]:
        add("INPUT-SQL-"+field.lower(),"SQL query handling for "+field,"Injection hypothesis","medium",
            {"replace_field":field,"value":"single-quote-probe-'"},
            "Untrusted values cannot change query semantics or expose database data.",
            "Compare valid baseline and benign probe; an isolated 500 is not proof of SQL injection.")
        if op.surface == "web":
            add("WEB-REFLECT-"+field.lower(),"HTML reflection context for "+field,"Output encoding","medium",
                {"replace_field":field,"value":"kalil-reflection-<b>test</b>"},
                "Untrusted markup is safely encoded for its output context.",
                "Inspect exact reflection and DOM context. Markup reflection alone is not confirmed XSS.")
        if ID_NAME_RE.search(field):
            add("FIELD-AUTHZ-"+field.lower(),"Object ownership for "+field,"Authorization","high",
                {"replace_field":field,"value":"{{OTHER_TEST_USER_RESOURCE_ID}}"},
                "References are authorized against the active identity.",
                "Confirm access decision using tenant-separated fixtures.",
                ["Two test identities","Approved disposable object IDs"])
        else:
            add("FIELD-NULL-"+field.lower(),"Null / empty boundary for "+field,"Input validation","medium",
                {"replace_field":field,"value":None},
                "Invalid or missing inputs are handled predictably.",
                "Compare validation result and state with baseline.")
            add("FIELD-LEN-"+field.lower(),"Long benign string for "+field,"Input validation","low",
                {"replace_field":field,"value_template":"A * 1024"},
                "Oversized input fails safely or is handled within documented limits.",
                "Validate behavior under an agreed request rate; no stress-testing.")
    return cases


def write_outputs(ops: list[Operation], out: Path) -> None:
    out.mkdir(parents=True,exist_ok=True)
    records = [{"id":op.operation_id(),**asdict(op)} for op in ops]
    plan = [test for op in ops for test in propose(op)]
    (out/"endpoints.json").write_text(json.dumps(records,indent=2,ensure_ascii=False)+"\n",encoding="utf-8")
    (out/"plan.json").write_text(json.dumps({
        "format":"KALIL_PLAN_V1","execution":"none","approval_required":True,
        "operation_count":len(records),"scenario_count":len(plan),"scenarios":plan,
    },indent=2,ensure_ascii=False)+"\n",encoding="utf-8")
    with (out/"plan.csv").open("w",newline="",encoding="utf-8") as f:
        writer=csv.DictWriter(f,fieldnames=["id","operation_id","rule_id","title","category",
                                           "priority","execution_status","confidence"])
        writer.writeheader()
        writer.writerows({k:row[k] for k in writer.fieldnames} for row in plan)
    methods={}
    surfaces={}
    for op in ops:
        methods[op.method]=methods.get(op.method,0)+1
        surfaces[op.surface]=surfaces.get(op.surface,0)+1
    lines=["# KALIL/SEC Discovery and Candidate Coverage","","## Inventory",
           f"- Operations discovered: **{len(ops)}**",
           f"- Candidate scenarios proposed: **{len(plan)}**",
           f"- Surfaces: {surfaces}",
           f"- Methods: {methods}","","## Execution status",
           "- All scenarios: **NOT_EXECUTED**",
           "- No requests were sent to a target.",
           "- Payloads are templates requiring authorized target details and test fixtures.",
           "- Findings must be based on baseline + variation + business-state evidence.",
           "","## Deliberate limitations",
           "- Passive file extraction does not establish complete endpoint coverage.",
           "- No authentication, SSO, crawling or JS runtime instrumentation.",
           "- Parameter discovery may be incomplete for referenced schemas.",
           "- No automatic exploitation or confirmed vulnerabilities are claimed.",
           "- Identity-dependent cases require separate users and disposable assets.",
           "- Analyst approval is required before any future execution."]
    (out/"coverage.md").write_text("\n".join(lines)+"\n",encoding="utf-8")


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--input",required=True,type=Path,help="An approved, sanitized spec/traffic file")
    p.add_argument("--format",default="auto",choices=["auto","openapi","postman","har","wsdl","html"])
    p.add_argument("--output",default=Path("./kalil-plan"),type=Path)
    a=p.parse_args(argv)
    if not a.input.is_file():
        p.error("Input file not found")
    try:
        ops=discover(a.input,a.format)
        write_outputs(ops,a.output)
    except (OSError,ValueError,KeyError,ET.ParseError) as exc:
        p.error(str(exc))
    print(f"Discovered {len(ops)} operations and proposed {sum(len(propose(x)) for x in ops)} scenarios. "
          f"All marked NOT_EXECUTED. Results: {a.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
