import ast
import contextlib
import hashlib
import io
from pathlib import Path
import stat
import subprocess
import tempfile
import unittest
import warnings
import zipfile


SCRIPT = Path(__file__).with_name("download-from-github.sh")
SOURCE = SCRIPT.read_text().split("python3 - \"$@\" <<'PY'\n", 1)[1].rsplit("\nPY\n", 1)[0]
NS = {"__name__": "delivery_test_module"}
exec(compile(SOURCE, str(SCRIPT), "exec"), NS)
FILES, NAME = NS["FILES"], NS["PACKAGE_NAME"]


def fixture_contents():
    contents = {name: ("fixture: " + name + "\n").encode() for name in FILES if name != "SHA256SUMS"}
    contents["SHA256SUMS"] = "".join(hashlib.sha256(data).hexdigest() + "  " + name + "\n"
                                      for name, data in contents.items()).encode()
    return contents


def write_zip(path, contents, extra=None, symlink=None):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for name, data in contents.items():
                info = zipfile.ZipInfo(NAME + "/" + name)
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = ((stat.S_IFLNK if name == symlink else stat.S_IFREG) | 0o644) << 16
                archive.writestr(info, data)
            if extra:
                archive.writestr(extra, b"unwanted")
    return hashlib.sha256(path.read_bytes()).hexdigest()


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.parent = Path(self.temporary.name)
        self.destination = self.parent / NAME
        self.contents = fixture_contents()
        self.archive = self.parent / "package.zip"

    def tearDown(self):
        self.temporary.cleanup()

    def publish(self, contents=None):
        with tempfile.TemporaryDirectory(dir=str(self.parent)) as temporary:
            NS["publish_package"](contents or self.contents, self.destination, Path(temporary))

    def test_archive_hash_checked_before_zip_parser(self):
        self.archive.write_bytes(b"not a zip archive")
        with self.assertRaisesRegex(NS["DeliveryError"], "SHA-256"):
            NS["read_archive"](self.archive, "0" * 64)
        self.assertFalse(self.destination.exists())

    def test_valid_archive_and_idempotent_publish_preserve_plan_state(self):
        digest = write_zip(self.archive, self.contents)
        payloads = NS["read_archive"](self.archive, digest)
        self.publish(payloads)
        self.assertEqual(set(str(p.relative_to(self.destination)) for p in self.destination.rglob("*") if p.is_file()), set(FILES))
        plan = self.destination / "cpu-plan.json"
        plan.write_text('{"existing":true}')
        state = self.destination / "assessment-state"
        state.mkdir()
        (state / "saved.json").write_text('{"saved":true}')
        before = {name: (self.destination / name).stat().st_mtime_ns for name in FILES}
        self.publish(payloads)
        self.assertEqual(plan.read_text(), '{"existing":true}')
        self.assertEqual((state / "saved.json").read_text(), '{"saved":true}')
        self.assertEqual(before, {name: (self.destination / name).stat().st_mtime_ns for name in FILES})
        self.assertTrue(all(stat.S_IMODE((self.destination / name).stat().st_mode) == 0o644 for name in FILES))

    def test_changed_existing_file_refuses_all_missing_files(self):
        self.destination.mkdir()
        changed = self.destination / "verify_models.py"
        changed.write_text("local changes must survive")
        with self.assertRaisesRegex(NS["DeliveryError"], "differs"):
            self.publish()
        self.assertEqual(changed.read_text(), "local changes must survive")
        self.assertEqual(list(self.destination.iterdir()), [changed])

    def test_symlink_destination_and_packaged_files_refused(self):
        outside = self.parent / "outside"
        outside.mkdir()
        self.destination.symlink_to(outside, target_is_directory=True)
        with self.assertRaisesRegex(NS["DeliveryError"], "Symlink"):
            self.publish()
        self.destination.unlink()
        self.destination.mkdir()
        foreign = outside / "original"
        foreign.write_bytes(self.contents["README.md"])
        (self.destination / "README.md").symlink_to(foreign)
        with self.assertRaisesRegex(NS["DeliveryError"], "Symlink"):
            self.publish()
        self.assertEqual(foreign.read_bytes(), self.contents["README.md"])
        self.assertFalse((self.destination / "cluster.py").exists())

    def test_duplicate_extra_traversal_and_archive_symlink_refused(self):
        for extra in (NAME + "/README.md", NAME + "/../escape.txt", "/absolute.txt"):
            digest = write_zip(self.archive, self.contents, extra=extra)
            with self.assertRaises(NS["DeliveryError"]):
                NS["read_archive"](self.archive, digest)
        digest = write_zip(self.archive, self.contents, symlink="README.md")
        with self.assertRaisesRegex(NS["DeliveryError"], "symlink"):
            NS["read_archive"](self.archive, digest)

    def test_zip_expansion_and_internal_checksum_refused(self):
        bomb = {**self.contents, "README.md": b"x" * 200000}
        digest = write_zip(self.archive, bomb)
        with self.assertRaisesRegex(NS["DeliveryError"], "expansion"):
            NS["read_archive"](self.archive, digest)
        invalid = {**self.contents, "README.md": b"changed without matching checksum"}
        digest = write_zip(self.archive, invalid)
        with self.assertRaisesRegex(NS["DeliveryError"], "checksum mismatch"):
            NS["read_archive"](self.archive, digest)

    def test_absolute_destination_fixed_name_and_parent_required(self):
        for value in ("relative/" + NAME, str(self.parent / "other-name"),
                      str(self.parent / "absent" / NAME), str(self.parent / ".." / NAME)):
            with self.assertRaises(NS["DeliveryError"]):
                NS["checked_destination"](value)

    def test_published_pins_and_shell_python39_syntax(self):
        self.assertEqual(NS["SOURCE_COMMIT"], "d232c9277dd47e4f3f6924f68ae8ce52cef68f52")
        self.assertEqual(NS["ARCHIVE_SHA256"], "cd9cadfd5402a9dee0c9842dcd2a2b0a165575b0ac063fa00a2e5ce1845c55e3")
        self.assertEqual(NS["ARCHIVE_SIZE"], 53320)
        ast.parse(SOURCE, filename=str(SCRIPT), feature_version=(3, 9))
        subprocess.run(["bash", "-n", str(SCRIPT)], check=True)


if __name__ == "__main__":
    unittest.main()
