"""Pack Python sources within an estimated source token budget."""

from __future__ import annotations

import os
import re
import stat
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote_from_bytes

from sparse_context.skeletonizer import skeletonize_source


@dataclass
class PackedFile:
    path: str
    mode: str  # "full" or "skeleton"
    char_count: int
    estimated_tokens: int
    content: str


@dataclass
class PackedContext:
    total_tokens: int
    budget: int
    files: list[PackedFile]
    compression_ratio: float  # (original - packed) / original
    skipped_paths: int = 0

    def render_markdown(self) -> str:
        """Render packed files into clean markdown blocks for LLM context."""
        parts = [
            f"# Compressed Repository Context (Estimated Tokens: ~{self.total_tokens}/{self.budget})",
            f"Compression ratio: {self.compression_ratio:.1%}\n",
        ]
        if self.skipped_paths:
            parts.append(
                f"Paths skipped due to read or parse errors: {self.skipped_paths}\n"
            )
        for f in self.files:
            label = quote_from_bytes(os.fsencode(f.path), safe="/ ")
            longest = max((len(run) for run in re.findall(r"`+", f.content)), default=0)
            fence = "`" * max(3, longest + 1)
            parts.append(f"## File: `{label}` ({f.mode.upper()})")
            parts.append(f"{fence}python\n{f.content}\n{fence}\n")
        return "\n".join(parts)


def estimate_tokens(text: str) -> int:
    """Standard robust heuristic: 1 token ≈ 4 characters."""
    return max(1, len(text) // 4)


_EXCLUDED = {"__pycache__", "venv", "env", "build", "dist"}


def _source_paths(root: Path, exclude: set[str]) -> tuple[list[Path], int]:
    """Enumerate a stable tree without following links or Windows reparse points."""
    pending = [root]
    files = []
    skipped = 0
    while pending:
        directory = pending.pop()
        try:
            with os.scandir(directory) as entries:
                for entry in entries:
                    if entry.name.startswith(".") or entry.name in exclude:
                        continue
                    try:
                        info = entry.stat(follow_symlinks=False)
                    except OSError:
                        skipped += 1
                        continue
                    if (
                        getattr(info, "st_file_attributes", 0)
                        & stat.FILE_ATTRIBUTE_REPARSE_POINT
                    ):
                        continue
                    if stat.S_ISDIR(info.st_mode):
                        pending.append(Path(entry.path))
                    elif stat.S_ISREG(info.st_mode) and entry.name.endswith(".py"):
                        files.append(Path(entry.path).relative_to(root))
        except OSError:
            skipped += 1
    return files, skipped


def _read_source(root: Path, relative: Path) -> str:
    """Read a discovered file. Recheck at open time in case the tree changed."""
    if os.open not in os.supports_dir_fd or not hasattr(os, "O_NOFOLLOW"):
        # On platforms without descriptor-relative opens use a stable checkout.
        path = root / relative
        if path.resolve(strict=True) != path or not stat.S_ISREG(path.lstat().st_mode):
            raise OSError("source path changed")
        return path.read_text(encoding="utf-8")

    # Anchor every component to the directory we opened, including nested parents.
    flags = os.O_RDONLY | os.O_NOFOLLOW
    with ExitStack() as stack:
        parent = os.open(root, flags | os.O_DIRECTORY)
        stack.callback(os.close, parent)
        for part in relative.parts[:-1]:
            parent = os.open(part, flags | os.O_DIRECTORY, dir_fd=parent)
            stack.callback(os.close, parent)
        fd = os.open(relative.name, flags | os.O_NONBLOCK, dir_fd=parent)
        stack.callback(os.close, fd)
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError("expected regular source file")
        with os.fdopen(fd, encoding="utf-8", closefd=False) as source:
            return source.read()


class ContextPacker:
    """Assembles sparse and full code representations into a budget."""

    def __init__(self, token_budget: int = 8000) -> None:
        if token_budget <= 0:
            raise ValueError("the token budget must be positive")
        self.token_budget = token_budget

    def pack_directory(
        self,
        root_dir: Path | str,
        focus_files: list[str] | None = None,
        exclude_dirs: list[str] | None = None,
        *,
        keep_docstrings: bool = True,
    ) -> PackedContext:
        root = Path(root_dir).resolve(strict=True)
        if not root.is_dir():
            raise NotADirectoryError(root)
        focus = set(focus_files or [])
        if focus and not keep_docstrings:
            raise ValueError(
                "full focus files cannot be combined with docstring removal"
            )
        candidates, skipped = _source_paths(root, _EXCLUDED.union(exclude_dirs or []))

        # Keep focus files first, then package initializers, then stable path order.
        def priority(path: Path) -> tuple[bool, bool, str]:
            rel = path.as_posix()
            return rel not in focus, path.name != "__init__.py", rel

        packed_files = []
        accumulated_tokens = 0
        total_original_chars = 0
        for path in sorted(candidates, key=priority):
            rel = path.as_posix()
            try:
                source = _read_source(root, path)
                total_original_chars += len(source)
                remaining = self.token_budget - accumulated_tokens
                if rel in focus and estimate_tokens(source) <= remaining:
                    mode, content = "full", source
                else:
                    mode = "skeleton"
                    content = skeletonize_source(
                        source, keep_docstrings=keep_docstrings
                    )
            except (OSError, SyntaxError, ValueError, RecursionError):
                # Never substitute raw source for an unavailable skeleton.
                skipped += 1
                continue

            tokens = estimate_tokens(content)
            if tokens <= remaining:
                packed_files.append(
                    PackedFile(rel, mode, len(content), tokens, content)
                )
                accumulated_tokens += tokens

        original_tokens = max(1, total_original_chars // 4)
        ratio = max(0.0, (original_tokens - accumulated_tokens) / original_tokens)

        return PackedContext(
            total_tokens=accumulated_tokens,
            budget=self.token_budget,
            files=packed_files,
            compression_ratio=ratio,
            skipped_paths=skipped,
        )
