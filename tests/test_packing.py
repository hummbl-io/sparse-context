"""Synthetic inputs only. No source from the current checkout is packed."""

from __future__ import annotations

import ast
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sparse_context.packer import ContextPacker
from sparse_context.skeletonizer import skeletonize_source

SOURCE = '''"""MODULE_NOTE"""
class Demo:
    """CLASS_NOTE"""
    class Nested:
        """NESTED_NOTE"""
    async def run(self):
        """METHOD_NOTE"""
        return "BODY_ONLY"
'''


class TestPacking(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "src"
        self.root.mkdir()
        self.packer = ContextPacker()

    def write(self, name: str, text: str = SOURCE) -> Path:
        path = self.root / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_text(text, encoding="utf-8")
        return path

    def test_strip_docstrings_at_every_level(self):
        out = skeletonize_source(SOURCE, keep_docstrings=False)
        self.assertNotIn("_NOTE", out)
        self.assertNotIn("BODY_ONLY", out)
        self.assertIn("class Nested:", out)
        self.assertIn("async def run(self):", out)
        ast.parse(out)
        self.assertEqual(skeletonize_source('"only a docstring"', False), "")
        default = skeletonize_source(SOURCE)
        for note in ("MODULE_NOTE", "CLASS_NOTE", "NESTED_NOTE", "METHOD_NOTE"):
            self.assertIn(note, default)

    def test_pack_without_docstrings(self):
        self.write("module.py")
        packed = self.packer.pack_directory(self.root, keep_docstrings=False)
        self.assertEqual(len(packed.files), 1)
        self.assertNotIn("_NOTE", packed.render_markdown())
        with self.assertRaises(ValueError):
            self.packer.pack_directory(self.root, ["module.py"], keep_docstrings=False)

    def test_unsupported_files_are_counted_without_raw_fallback(self):
        self.write("invalid.py", "def BROKEN_EXAMPLE(\n")
        self.write("binary.py").write_bytes(b"\xff")
        self.write("ok.py")
        packed = self.packer.pack_directory(self.root)
        self.assertEqual([f.path for f in packed.files], ["ok.py"])
        self.assertEqual(packed.skipped_paths, 2)
        self.assertNotIn("BROKEN_EXAMPLE", packed.render_markdown())
        self.assertNotIn("BODY_ONLY", packed.render_markdown())

    def test_focus_that_does_not_fit_never_falls_back_to_full_source(self):
        self.write("large.py", "def demo():\n    return 'BODY_ONLY'\n" * 100)
        packed = ContextPacker(20).pack_directory(self.root, ["large.py"])
        self.assertNotIn("BODY_ONLY", packed.render_markdown())
        self.assertLessEqual(packed.total_tokens, 20)

    def test_failed_transform_does_not_publish_source(self):
        self.write("module.py")
        with patch(
            "sparse_context.packer.skeletonize_source", side_effect=RecursionError
        ):
            packed = self.packer.pack_directory(self.root)
        self.assertEqual(packed.files, [])
        self.assertEqual(packed.skipped_paths, 1)
        self.assertNotIn("BODY_ONLY", packed.render_markdown())

    def test_hidden_and_excluded_paths_are_pruned_even_with_focus(self):
        names = [
            ".local.py",
            ".git/hooks/x.py",
            ".settings/a.py",
            "venv/b.py",
            "custom/c.py",
        ]
        for name in names:
            self.write(name)
        self.write("lib/api.py")
        packed = self.packer.pack_directory(self.root, names, exclude_dirs=["custom"])
        self.assertEqual([f.path for f in packed.files], ["lib/api.py"])

    def test_excludes_apply_below_the_requested_root_only(self):
        self.root = self.root / "build" / "src"
        self.write("lib/api.py")
        packed = self.packer.pack_directory(self.root)
        self.assertEqual([f.path for f in packed.files], ["lib/api.py"])

    def test_links_are_excluded_even_with_focus(self):
        outside = self.root.parent / "other"
        outside.mkdir()
        file = outside / "sample.py"
        file.write_text(SOURCE, encoding="utf-8")
        try:
            (self.root / "alias.py").symlink_to(file)
            (self.root / "linked").symlink_to(outside, target_is_directory=True)
        except OSError:
            self.skipTest("symlinks unavailable")
        packed = self.packer.pack_directory(self.root, ["alias.py", "linked/sample.py"])
        self.assertEqual(packed.files, [])

    def test_recheck_discovered_paths_before_reading(self):
        other = self.root.parent / "other"
        other.mkdir()
        example = other / "demo.py"
        example.write_text(SOURCE, encoding="utf-8")
        try:
            (self.root / "alias.py").symlink_to(example)
            (self.root / "linked").symlink_to(other, target_is_directory=True)
        except OSError:
            self.skipTest("symlinks unavailable")
        # Simulate a listing made before a file or its parent changed.
        names = ["alias.py", "linked/demo.py"]
        listing = ([Path(name) for name in names], 0)
        with patch("sparse_context.packer._source_paths", return_value=listing):
            packed = self.packer.pack_directory(self.root, names)
        self.assertEqual(packed.files, [])
        self.assertEqual(packed.skipped_paths, 2)

    @unittest.skipUnless(
        os.open in os.supports_dir_fd and hasattr(os, "O_NOFOLLOW"),
        "requires descriptor-relative opens",
    )
    def test_deep_paths_keep_only_two_descriptors(self):
        name = "lib/" * 36 + "api.py"
        self.write(name)
        original_open, original_close = os.open, os.close
        active = set()

        def track_open(*args, **kwargs):
            self.assertLess(len(active), 2)
            fd = original_open(*args, **kwargs)
            active.add(fd)
            return fd

        def track_close(fd):
            active.remove(fd)
            original_close(fd)

        with (
            patch("os.open", track_open),
            patch("os.close", track_close),
            patch("os.supports_dir_fd", {track_open}),
        ):
            packed = self.packer.pack_directory(self.root)
        self.assertEqual([f.path for f in packed.files], [name])
        self.assertFalse(active)

    def test_portable_read_path(self):
        self.write("lib/api.py")
        with patch("os.supports_dir_fd", set()):
            packed = self.packer.pack_directory(self.root)
        self.assertEqual([f.path for f in packed.files], ["lib/api.py"])

    @unittest.skipUnless(hasattr(os, "mkfifo"), "requires named pipes")
    def test_special_file_is_never_read(self):
        os.mkfifo(self.root / "special.py")
        with patch("sparse_context.packer._read_source") as read:
            self.packer.pack_directory(self.root, ["special.py"])
        read.assert_not_called()

    @unittest.skipUnless(os.name == "posix", "POSIX filenames")
    def test_focus_matches_only_exact_root_relative_paths(self):
        self.write("lib/api.py")
        self.write(r"lib\api.py")
        packed = self.packer.pack_directory(self.root, ["lib/api.py"])
        self.assertEqual(
            [f.path for f in packed.files if f.mode == "full"], ["lib/api.py"]
        )
        self.assertEqual(packed.render_markdown().count("BODY_ONLY"), 1)

    def test_markdown_fences_contain_embedded_backticks(self):
        self.write("demo.py", '"""sample\n```\n## File: other\n```\n"""')
        md = self.packer.pack_directory(self.root, ["demo.py"]).render_markdown()
        self.assertIn("\n````python\n", md)
        self.assertTrue(md.endswith("\n````\n"))

    @unittest.skipUnless(os.name == "posix", "POSIX filenames")
    def test_control_characters_in_paths_stay_in_the_heading(self):
        self.write("example`\n## new heading.py")
        md = self.packer.pack_directory(self.root).render_markdown()
        self.assertNotIn("\n## new heading", md)
        self.assertIn("example%60%0A", md)
