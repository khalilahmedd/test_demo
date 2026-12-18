"""One read-only GitLab commit lookup, with a pinned verified HTTPS socket.

Executed as a bounded child process by the authenticated settings service. No
archive, repository file, scan, model, shell command or target request is run.
"""
from http.client import HTTPSConnection, HTTPException
import socket
import ssl
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import HTTPRedirectHandler, HTTPSHandler, ProxyHandler, Request, build_opener

from .common import (IntegrationError, allowed_address, canonical, exact, fail,
                     load_policy, parse_json)


class PinnedHTTPSConnection(HTTPSConnection):
    def connect(self):
        if self._tunnel_host or not self._context.check_hostname or self._context.verify_mode != ssl.CERT_REQUIRED:
            fail("GITLAB_TLS", 503)
        addresses = socket.getaddrinfo(self.host, self.port, type=socket.SOCK_STREAM)
        if not addresses or len(addresses) > 16 or any(not allowed_address(item[4][0]) for item in addresses):
            fail("GITLAB_ADDRESS_BLOCKED", 503)
        last = None
        for family, socktype, protocol, _canonical, address in addresses:
            connection = socket.socket(family, socktype, protocol)
            connection.settimeout(self.timeout)
            try:
                # Connect to the validated numeric address. DNS is not resolved
                # again between validation and the TLS socket connection.
                connection.connect(address)
                self.sock = self._context.wrap_socket(connection, server_hostname=self.host)
                return
            except OSError as error:
                connection.close()
                last = error
        if last is not None:
            raise last
        fail("GITLAB_UNAVAILABLE", 503)


class PinnedHTTPSHandler(HTTPSHandler):
    def https_open(self, request):
        # Hostname verification is carried by the verified SSLContext. Current
        # Python no longer stores HTTPSHandler._check_hostname.
        return self.do_open(PinnedHTTPSConnection, request, context=self._context)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        fail("GITLAB_REDIRECT", 502)


def lookup(config, ref, *, opener=None):
    from source_intake.provider import SourceError, _credential, _validate_connector, safe_ref
    import re
    try:
        config = _validate_connector(config)
        ref = safe_ref(ref)
        identifier = config["id"]
        if config["token_file"] != "/etc/kalisec-source-secrets/" + identifier + ".token" or config["ca_file"] not in (None, "/etc/kalisec-source-secrets/" + identifier + ".ca.pem"):
            fail("GITLAB_UNAVAILABLE", 503)
        policy = load_policy()
        if not any(item["base_url"] == config["base_url"] for item in policy["origins"]):
            fail("GITLAB_ADDRESS_BLOCKED", 503)
        token = _credential(config["token_file"])
        if opener is None:
            tls = ssl.create_default_context(cafile=config["ca_file"])
            opener = build_opener(ProxyHandler({}), PinnedHTTPSHandler(context=tls), NoRedirect())
        url = (config["base_url"] + "/api/v4/projects/" + str(config["project_id"])
               + "/repository/commits/" + quote(ref, safe="") + "?stats=false")
        request = Request(url, method="GET", headers={"PRIVATE-TOKEN": token, "Accept": "application/json", "Accept-Encoding": "identity"})
        deadline = time.monotonic() + 30
        with opener.open(request, timeout=10) as response:
            if response.status != 200 or response.headers.get("Content-Encoding", "identity") not in ("", "identity"):
                fail("GITLAB_INVALID", 502)
            length = response.headers.get("Content-Length")
            if length is not None and (not length.isdecimal() or int(length) > 65536):
                fail("GITLAB_INVALID", 502)
            chunks, size = [], 0
            while True:
                part = getattr(response, "read1", response.read)(min(8192, 65537-size))
                if time.monotonic() >= deadline:
                    fail("GITLAB_TIMEOUT", 504)
                if not part:
                    break
                chunks.append(part); size += len(part)
                if size > 65536:
                    fail("GITLAB_INVALID", 502)
        result = parse_json(b"".join(chunks), "GITLAB_INVALID", 502)
        revision = result.get("id") if isinstance(result, dict) else None
        if not isinstance(revision, str) or re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", revision) is None:
            fail("GITLAB_INVALID", 502)
        return revision
    except SourceError:
        fail("GITLAB_UNAVAILABLE", 503)
    except HTTPError as error:
        code = {401: "GITLAB_AUTH", 403: "GITLAB_AUTH", 404: "GITLAB_NOT_FOUND", 429: "GITLAB_BUSY"}.get(error.code)
        if error.code in (301, 302, 303, 307, 308):
            code = "GITLAB_REDIRECT"
        fail(code or "GITLAB_UNAVAILABLE", 502)
    except URLError as error:
        if isinstance(error.reason, ssl.SSLError):
            fail("GITLAB_TLS", 503)
        if isinstance(error.reason, (TimeoutError, socket.timeout)):
            fail("GITLAB_TIMEOUT", 504)
        fail("GITLAB_UNAVAILABLE", 503)
    except ssl.SSLError:
        fail("GITLAB_TLS", 503)
    except (TimeoutError, socket.timeout):
        fail("GITLAB_TIMEOUT", 504)
    except (OSError, HTTPException):
        fail("GITLAB_UNAVAILABLE", 503)


def main():
    import resource
    resource.setrlimit(resource.RLIMIT_CPU, (15, 15))
    resource.setrlimit(resource.RLIMIT_AS, (256 * 1024 * 1024, 256 * 1024 * 1024))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_NOFILE, (64, 64))
    raw = sys.stdin.buffer.read(65537)
    if len(raw) > 65536:
        fail("GITLAB_INVALID", 502)
    value = parse_json(raw, "GITLAB_INVALID", 502)
    exact(value, ("configuration", "ref"))
    return {"revision": lookup(value["configuration"], value["ref"])}


if __name__ == "__main__":
    try:
        output = main()
    except IntegrationError as error:
        output = {"error": error.code}
    except BaseException:
        output = {"error": "INTEGRATIONS_GITLAB_UNAVAILABLE"}
    sys.stdout.buffer.write(canonical(output))
