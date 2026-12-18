"""Bounded shared validation. Public failures contain fixed codes only."""
import hashlib
import ipaddress
import json
from pathlib import Path
import re
import ssl
from urllib.parse import urlsplit

POLICY_PATH = "/etc/kalisec-integrations-policy/policy.json"
KEY_PATH = "/etc/kalisec-integrations-manager/key"
MAX_BODY = 384 * 1024
MAX_CA = 262144
MAX_TOKEN = 4096
MAX_CONFIG = 65536
MAX_PROJECT = 9007199254740991
CONNECTOR_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
ORIGIN_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")


class IntegrationError(Exception):
    def __init__(self, code, status=422):
        self.code = code if re.fullmatch(r"INTEGRATIONS_[A-Z0-9_]+", str(code)) else "INTEGRATIONS_REQUEST_INVALID"
        self.status = status
        super().__init__(self.code)


def fail(code, status=422):
    raise IntegrationError("INTEGRATIONS_" + code, status)


def unique(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("duplicate_key")
        value[key] = item
    return value


def nonfinite(_value):
    raise ValueError("nonfinite")


def parse_json(raw, code="REQUEST_INVALID", status=422):
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=unique, parse_constant=nonfinite)
    except (ValueError, UnicodeError, RecursionError, AttributeError):
        fail(code, status)


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def exact(value, keys):
    if not isinstance(value, dict) or set(value) != set(keys):
        fail("REQUEST_INVALID")


def text(value, maximum, *, empty=False):
    if (not isinstance(value, str) or len(value) > maximum or value != value.strip()
            or (not empty and not value) or any(ord(ch) < 32 or ord(ch) == 127 for ch in value)):
        fail("REQUEST_INVALID")
    try:
        value.encode("utf-8")
    except UnicodeError:
        fail("REQUEST_INVALID")
    return value


def connector_id(value):
    if not isinstance(value, str) or CONNECTOR_ID.fullmatch(value) is None:
        fail("REQUEST_INVALID")
    return value


def origin(value):
    text(value, 512)
    try:
        parsed = urlsplit(value)
        if (parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password
                or parsed.path not in ("", "/") or parsed.query or parsed.fragment
                or "\\" in value or "%" in parsed.netloc
                or any(ch.isspace() for ch in parsed.netloc)
                or (parsed.port is not None and not 1 <= parsed.port <= 65535)):
            raise ValueError("origin")
        host = parsed.hostname
        host.encode("ascii")
        if host.rstrip(".").lower() in {"localhost", "metadata.google.internal", "kubernetes.default", "kubernetes.default.svc", "kubernetes.default.svc.cluster.local"} or host.rstrip(".").lower().endswith(".localhost"):
            raise ValueError("blocked_host")
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            if re.fullmatch(r"[0-9.]+", host) or host.lower().startswith("0x"):
                raise ValueError("nonstandard_address")
            if len(host) > 253 or any(not label or len(label) > 63 or re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?", label) is None for label in host.rstrip(".").split(".")):
                raise ValueError("host")
        else:
            if not allowed_address(address):
                raise ValueError("blocked_address")
    except (ValueError, UnicodeError):
        fail("REQUEST_INVALID")
    return value.rstrip("/")


def allowed_address(value):
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return False
    if getattr(address, "ipv4_mapped", None) is not None:
        address = address.ipv4_mapped
    return not (address.is_loopback or address.is_link_local or address.is_unspecified
                or address.is_multicast or address.is_reserved
                or str(address) in {"100.100.100.200", "168.63.129.16", "fd00:ec2::254"})


def limited_file(path, maximum, code="CONFIG_INVALID"):
    try:
        with Path(path).open("rb") as handle:
            raw = handle.read(maximum + 1)
        if len(raw) > maximum:
            fail(code, 503)
        return raw
    except OSError:
        fail(code, 503)


def validate_policy(value):
    try:
        exact(value, ("schema_version", "origins"))
        if value["schema_version"] != "kalisec.integrations-policy.v1" or not isinstance(value["origins"], list) or len(value["origins"]) > 20:
            fail("POLICY_INVALID", 503)
        ids, bases = set(), set()
        result = []
        for item in value["origins"]:
            exact(item, ("id", "label", "base_url"))
            if not isinstance(item["id"], str) or ORIGIN_ID.fullmatch(item["id"]) is None:
                fail("POLICY_INVALID", 503)
            label, base = text(item["label"], 160), origin(item["base_url"])
            if item["id"] in ids or base in bases:
                fail("POLICY_INVALID", 503)
            ids.add(item["id"]); bases.add(base)
            result.append({"id": item["id"], "label": label, "base_url": base})
        return {"schema_version": value["schema_version"], "origins": result}
    except IntegrationError:
        fail("POLICY_INVALID", 503)


def load_policy(path=POLICY_PATH):
    return validate_policy(parse_json(limited_file(path, MAX_CONFIG, "POLICY_INVALID"), "POLICY_INVALID", 503))


def shared_key(path=KEY_PATH):
    raw = limited_file(path, 256, "MANAGER_UNAVAILABLE")
    try:
        value = raw.decode("ascii").strip()
    except UnicodeError:
        fail("MANAGER_UNAVAILABLE", 503)
    if re.fullmatch(r"[A-Za-z0-9_-]{43,128}", value) is None:
        fail("MANAGER_UNAVAILABLE", 503)
    return value


def token_value(value, *, empty=False):
    if (not isinstance(value, str) or len(value) > MAX_TOKEN
            or (not empty and not value) or any(ord(ch) < 33 or ord(ch) > 126 for ch in value)):
        fail("TOKEN_INVALID")
    return value


def ca_value(value):
    try:
        if not isinstance(value, str) or not value or len(value.encode("ascii")) > MAX_CA:
            raise ValueError("ca")
        ssl.create_default_context(cadata=value)
    except (ValueError, UnicodeError, ssl.SSLError):
        fail("CA_INVALID")
    return value


def binding(config):
    return hashlib.sha256(canonical({"base_url": config["base_url"], "project_id": config["project_id"]})).hexdigest()


def save_payload(value):
    exact(value, ("version", "id", "label", "origin_id", "project_id", "token", "ca_action", "ca_pem"))
    if not isinstance(value["version"], str) or re.fullmatch(r"[0-9a-f]{64}", value["version"]) is None:
        fail("REQUEST_INVALID")
    connector_id(value["id"]); text(value["label"], 160)
    if not isinstance(value["origin_id"], str) or ORIGIN_ID.fullmatch(value["origin_id"]) is None:
        fail("REQUEST_INVALID")
    if type(value["project_id"]) is not int or not 1 <= value["project_id"] <= MAX_PROJECT:
        fail("REQUEST_INVALID")
    token_value(value["token"], empty=True)
    if value["ca_action"] not in ("keep", "system", "replace"):
        fail("REQUEST_INVALID")
    if value["ca_action"] == "replace":
        ca_value(value["ca_pem"])
    elif value["ca_pem"] != "":
        fail("REQUEST_INVALID")
    return value
