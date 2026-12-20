"""Check prompt exports and diagnostics without using real repository inputs."""

import io
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from sparse_context.cli import main


class TestCliOutput(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "src"
        self.root.mkdir()
        self.file = self.root / "api.py"
        self.file.write_text(
            '"""MODULE_NOTE"""\ndef run():\n    return "BODY_ONLY"\n', encoding="utf-8"
        )
        self.output = self.root.parent / "prompt.md"
        self.output.write_text("previous", encoding="utf-8")
        self.pack = ("pack", self.root, "-o", self.output)

    def invoke(self, status, *args):
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = main([str(arg) for arg in args])
        self.assertEqual(code, status)
        for token in ("EXAMPLE_PRIVATE", "Traceback"):
            self.assertNotIn(token, stdout.getvalue() + stderr.getvalue())
        if status:
            self.assertTrue(stderr.getvalue())
            self.assertEqual(stdout.getvalue(), "")
        return stdout.getvalue(), stderr.getvalue()

    def test_no_docstrings_and_focus(self):
        for args in (("pack", self.root), ("skeletonize", self.file)):
            out, err = self.invoke(0, *args, "--no-docstrings")
            self.assertIn("def run", out)
            self.assertNotIn("MODULE_NOTE", out)
            self.assertNotIn("BODY_ONLY", out)
            self.assertEqual(err, "")
        out, _ = self.invoke(0, "pack", self.root, "--focus", "api.py")
        self.assertIn("BODY_ONLY", out)
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as exc:
            main(["pack", str(self.root), "--focus", "api.py", "--no-docstrings"])
        self.assertEqual(exc.exception.code, 2)

    def test_partial_pack_counts_errors_without_printing_source(self):
        (self.root / "EXAMPLE_PRIVATE.py").write_text(
            "def EXAMPLE_PRIVATE(", encoding="utf-8"
        )
        out, err = self.invoke(0, "pack", self.root)
        self.assertIn("def run", out)
        self.assertIn("parse errors: 1", err)
        self.assertIn("parse errors: 1", out)

    def test_invalid_sources_leave_existing_output_intact(self):
        for data in (b"def EXAMPLE_PRIVATE(", b"\xff", b"x=\x00"):
            self.file.write_bytes(data)
            self.invoke(1, "stats", self.file)
            self.invoke(1, "skeletonize", self.file)
            self.invoke(1, *self.pack)
        self.assertEqual(self.output.read_text(encoding="utf-8"), "previous")

    def test_invalid_directory_and_budget(self):
        self.invoke(1, "pack", self.file)
        self.invoke(1, "pack", self.root / "missing")
        self.invoke(1, *self.pack, "--budget", "0")
        self.assertEqual(self.output.read_text(encoding="utf-8"), "previous")

    def test_private_replacement(self):
        out, err = self.invoke(0, *self.pack, "--focus", "api.py")
        self.assertEqual(err, "")
        self.assertNotIn("BODY_ONLY", out)
        self.assertIn("BODY_ONLY", self.output.read_text(encoding="utf-8"))
        if os.name == "posix":
            self.assertEqual(self.output.stat().st_mode & 0o077, 0)

    def test_failed_export_cleans_up_and_preserves_previous_output(self):
        with patch.object(Path, "replace", side_effect=OSError("EXAMPLE_PRIVATE")):
            self.invoke(1, *self.pack)
        self.assertEqual(self.output.read_text(encoding="utf-8"), "previous")
        self.assertEqual(list(self.output.parent.glob(".sparse-context-*")), [])

    def test_refuses_source_and_directory_destinations(self):
        for suffix in (".py", ".pyw", ".pyi", ".PYI", ".PyW"):
            with self.subTest(suffix=suffix):
                dest = self.file.with_suffix(suffix)
                dest.write_bytes(b"pass")
                self.invoke(1, "pack", self.root, "-o", dest)
                self.assertEqual(dest.read_bytes(), b"pass")
        self.invoke(1, "pack", self.root, "-o", self.root)

    def test_refuses_read_only_export(self):
        self.output.chmod(0o444)
        try:
            self.invoke(1, *self.pack)
            self.assertEqual(self.output.read_bytes(), b"previous")
        finally:
            self.output.chmod(0o600)

    def test_refuses_symlink_destination(self):
        link = self.output.parent / "link.md"
        try:
            link.symlink_to(self.output)
        except OSError:
            self.skipTest("symlinks unavailable")
        self.invoke(1, "pack", self.root, "-o", link)
        self.assertTrue(link.is_symlink())
        self.assertEqual(self.output.read_text(encoding="utf-8"), "previous")
