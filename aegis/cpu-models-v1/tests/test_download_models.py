import contextlib
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import stat
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest import mock
import urllib.request

import download_models as downloader


def artifact(data, **changes):
    fields = dict(model_id="embedding", repository="Qwen/Example",
                  revision="a" * 40, path="example.gguf",
                  destination="embedding/example.gguf", size=len(data),
                  sha256=hashlib.sha256(data).hexdigest())
    fields.update(changes)
    return downloader.Artifact(**fields)


@contextlib.contextmanager
def http_fixture(data, mode="normal"):
    requests = []
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass
        def do_GET(self):
            range_value = self.headers.get("Range")
            requests.append(range_value)
            start = int(range_value.split("=")[1].split("-")[0]) if range_value else 0
            if mode == "unavailable":
                self.send_error(503)
                return
            if mode == "ignore-range":
                start = 0
            body = data[start:]
            self.send_response(206 if range_value and mode != "ignore-range" else 200)
            if range_value and mode != "ignore-range":
                advertised = start + 1 if mode == "bad-range" else start
                self.send_header("Content-Range", "bytes %d-%d/%d" % (advertised, len(data)-1, len(data)))
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if mode == "disconnect-once" and len(requests) == 1:
                body = body[:downloader.CHUNK_BYTES + 17]
                self.close_connection = True
            try:
                self.wfile.write(body)
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                pass
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    def opener(request, timeout):
        # Test-only transport substitutes local HTTP. Production always builds
        # immutable huggingface.co HTTPS URLs and validates HTTPS redirects.
        local = urllib.request.Request("http://127.0.0.1:%d/example" % server.server_port,
                                       headers=dict(request.header_items()))
        return urllib.request.urlopen(local, timeout=timeout)
    try:
        yield opener, requests
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


class DownloadTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.parent = Path(self.temporary.name)
        self.root = self.parent / "bundle"
        self.root.mkdir()
        self.data = b"A fictional model artifact used only by local tests.\n" * 20
        self.item = artifact(self.data)

    def tearDown(self):
        self.temporary.cleanup()

    def seed_partial(self, data=None, item=None):
        selected = item or self.item
        target, part, state = downloader.artifact_paths(self.root, selected)
        target.parent.mkdir(parents=True, exist_ok=True)
        part.write_bytes(self.data[:17] if data is None else data)
        state.write_text(json.dumps(selected.binding()))
        return target, part, state

    def fetch(self, opener, item=None):
        return downloader.download_one(self.root, item or self.item, opener=opener,
                                       report=lambda message: None, sleeper=lambda seconds: None)

    def test_download_verify_skip_permissions_and_no_overwrite(self):
        with http_fixture(self.data) as (opener, requests):
            self.fetch(opener)
            target, part, state = downloader.artifact_paths(self.root, self.item)
            self.assertEqual(target.read_bytes(), self.data)
            self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o644)
            self.assertEqual(stat.S_IMODE(target.parent.stat().st_mode), 0o755)
            self.assertFalse(part.exists())
            self.assertFalse(state.exists())
            self.fetch(opener)
            self.assertEqual(requests, [None])
            target.write_bytes(b"corrupt existing file")
            with self.assertRaisesRegex(downloader.DownloadError, "left untouched"):
                self.fetch(opener)
            self.assertEqual(target.read_bytes(), b"corrupt existing file")
            self.assertEqual(len(requests), 1)

    def test_resumes_only_bound_prefix_with_valid_content_range(self):
        self.seed_partial()
        with http_fixture(self.data) as (opener, requests):
            self.fetch(opener)
            self.assertEqual(requests, ["bytes=17-"])
        self.assertEqual((self.root / self.item.destination).read_bytes(), self.data)

    def test_ignored_range_restarts_without_appending_duplicate_bytes(self):
        self.seed_partial()
        with http_fixture(self.data, "ignore-range") as (opener, requests):
            self.fetch(opener)
            self.assertEqual(requests, ["bytes=17-"])
        self.assertEqual((self.root / self.item.destination).read_bytes(), self.data)

    def test_mismatched_range_and_binding_leave_partial_untouched(self):
        target, part, state = self.seed_partial()
        with http_fixture(self.data, "bad-range") as (opener, requests):
            with self.assertRaisesRegex(downloader.DownloadError, "Content-Range"):
                self.fetch(opener)
            self.assertEqual(len(requests), 1)
        self.assertEqual(part.read_bytes(), self.data[:17])
        state.write_text(json.dumps({**self.item.binding(), "revision": "b" * 40}))
        with self.assertRaisesRegex(downloader.DownloadError, "different artifact"):
            self.fetch(lambda *args, **kwargs: self.fail("Network must not be used"))
        self.assertFalse(target.exists())

    def test_interrupted_stream_retries_from_written_prefix(self):
        data = b"0123456789abcdef" * (downloader.CHUNK_BYTES // 8 + 50)
        item = artifact(data)
        with http_fixture(data, "disconnect-once") as (opener, requests):
            self.fetch(opener, item)
            self.assertEqual(requests, [None, "bytes=%d-" % (downloader.CHUNK_BYTES + 17)])
        self.assertEqual((self.root / item.destination).read_bytes(), data)

    def test_retry_bound_and_digest_failure_never_publish(self):
        with http_fixture(self.data, "unavailable") as (opener, requests):
            with self.assertRaisesRegex(downloader.DownloadError, "three network attempts"):
                self.fetch(opener)
            self.assertEqual(len(requests), 3)
        target, part, state = downloader.artifact_paths(self.root, self.item)
        self.assertFalse(target.exists())
        # Same length, wrong bytes: fail final digest and do not retry.
        with http_fixture(b"x" * len(self.data)) as (opener, requests):
            with self.assertRaisesRegex(downloader.DownloadError, "SHA-256 verification failed"):
                self.fetch(opener)
            self.assertEqual(len(requests), 1)
        self.assertTrue(part.exists())
        self.assertFalse(target.exists())

    def test_complete_partial_publishes_without_network(self):
        target, part, state = self.seed_partial(self.data)
        self.fetch(lambda *args, **kwargs: self.fail("Complete partial must not use network"))
        self.assertEqual(target.read_bytes(), self.data)
        self.assertFalse(part.exists())
        self.assertFalse(state.exists())

    def test_symlinks_missing_parent_and_escape_paths_are_rejected(self):
        (self.parent / "linked").symlink_to(self.root, target_is_directory=True)
        with self.assertRaisesRegex(downloader.DownloadError, "Symlinks"):
            downloader.checked_absolute_root(str(self.parent / "linked" / "models"))
        with self.assertRaises(downloader.DownloadError):
            downloader.checked_absolute_root(str(self.parent / "missing" / "bundle"))
        with self.assertRaises(downloader.DownloadError):
            downloader.artifact_paths(self.root, artifact(self.data, destination="../outside"))
        outside = self.parent / "outside"
        outside.write_bytes(b"untouched")
        (self.root / "embedding").mkdir()
        (self.root / self.item.destination).symlink_to(outside)
        with self.assertRaisesRegex(downloader.DownloadError, "Symlinks"):
            self.fetch(lambda *args, **kwargs: self.fail("Network must not be used"))
        self.assertEqual(outside.read_bytes(), b"untouched")

    def test_reserve_and_remaining_space_are_added(self):
        remaining = 1234
        with self.assertRaisesRegex(downloader.DownloadError, "8.00 GiB reserve"):
            downloader.check_space(self.root, remaining, disk_usage=lambda path: SimpleNamespace(free=downloader.RESERVE_BYTES + remaining - 1))
        self.assertEqual(downloader.check_space(self.root, remaining, disk_usage=lambda path: SimpleNamespace(free=downloader.RESERVE_BYTES + remaining)), downloader.RESERVE_BYTES + remaining)

    def test_exclusive_lock_and_verify_only_performs_no_writes(self):
        with downloader.download_lock(self.root):
            with self.assertRaisesRegex(downloader.DownloadError, "already using"):
                with downloader.download_lock(self.root):
                    pass
        target = self.root / self.item.destination
        target.parent.mkdir()
        target.write_bytes(self.data)
        before = {str(path.relative_to(self.root)): (path.stat().st_size, path.stat().st_mtime_ns)
                  for path in self.root.rglob("*")}
        with mock.patch.object(downloader, "load_manifest", return_value=[self.item]), contextlib.redirect_stdout(io.StringIO()):
            result = downloader.main(["--destination", str(self.root), "--verify-only"])
        self.assertEqual(result, 0)
        after = {str(path.relative_to(self.root)): (path.stat().st_size, path.stat().st_mtime_ns)
                 for path in self.root.rglob("*")}
        self.assertEqual(before, after)

    def test_manifest_immutable_revision_and_url_construction(self):
        manifest = {"schema_version": downloader.SCHEMA, "models": [
            {"id": "embedding", "repository": self.item.repository, "revision": self.item.revision,
             "files": [{"path": self.item.path, "destination": self.item.destination,
                        "size": self.item.size, "sha256": self.item.sha256,
                        "url": "http://untrusted.invalid/ignored"}]}]}
        path = self.parent / "manifest.json"
        path.write_text(json.dumps(manifest))
        loaded = downloader.load_manifest(path)
        self.assertEqual(loaded[0].url, "https://huggingface.co/Qwen/Example/resolve/%s/example.gguf" % ("a" * 40))
        with self.assertRaisesRegex(downloader.DownloadError, "Unknown model"):
            downloader.load_manifest(path, ["unknown"])
        manifest["models"][0]["revision"] = "main"
        path.write_text(json.dumps(manifest))
        with self.assertRaisesRegex(downloader.DownloadError, "immutable"):
            downloader.load_manifest(path)


if __name__ == "__main__":
    unittest.main()
