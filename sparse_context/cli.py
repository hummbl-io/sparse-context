"""CLI interface for sparse-context."""

from __future__ import annotations

import argparse
import os
import stat
import sys
import tempfile
from pathlib import Path

from sparse_context import __version__
from sparse_context.packer import ContextPacker, estimate_tokens
from sparse_context.parser import analyze_source
from sparse_context.skeletonizer import skeletonize_source


def _write_context(output: Path, text: str) -> None:
    """Publish a complete prompt in a trusted directory."""
    try:
        mode = output.lstat().st_mode
    except FileNotFoundError:
        pass
    else:
        if not stat.S_ISREG(mode):
            raise ValueError("expected a regular output path")
        if output.suffix.lower() in {".py", ".pyw", ".pyi"}:
            raise ValueError("refusing to replace Python source")
        if not mode & 0o222:
            raise PermissionError("read-only destination")
        # Replacing a directory entry alone would bypass the file's write permissions.
        # Open without truncating to honor the current user's effective access.
        flags = (
            os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        )
        os.close(os.open(output, flags))

    pending = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            prefix=".sparse-context-",
            dir=output.parent,
            delete=False,
        ) as temp:
            pending = Path(temp.name)
            temp.write(text)
        pending.replace(output)
    except BaseException:
        if pending is not None:
            pending.unlink(missing_ok=True)
        raise


def _pack(args: argparse.Namespace) -> int:
    focus = [name.strip() for name in args.focus.split(",")] if args.focus else []
    packed = ContextPacker(args.budget).pack_directory(
        args.directory, focus_files=focus, keep_docstrings=not args.no_docstrings
    )
    if packed.skipped_paths:
        print(
            f"Paths skipped due to read or parse errors: {packed.skipped_paths}",
            file=sys.stderr,
        )
        if not packed.files:
            return 1
    rendered = packed.render_markdown()
    if args.output:
        _write_context(Path(args.output), rendered)
        print(
            f"[+] Context packed: {packed.total_tokens}/{packed.budget} estimated source tokens "
            f"({packed.compression_ratio:.1%} reduction) written to {args.output}"
        )
    else:
        print(rendered)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="sparse-context",
        description="AST-level semantic context compressor for LLMs.",
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {__version__}"
    )

    subparsers = parser.add_subparsers(dest="command", required=True)

    # Subcommand: skeletonize
    skel_p = subparsers.add_parser(
        "skeletonize", help="Generate AST contract skeleton for a file"
    )
    skel_p.add_argument("file", help="Python source file to skeletonize")
    skel_p.add_argument(
        "--no-docstrings", action="store_true", help="Strip docstrings as well"
    )

    # Subcommand: pack
    pack_p = subparsers.add_parser(
        "pack", help="Pack directory into token-budgeted prompt context"
    )
    pack_p.add_argument("directory", help="Target codebase directory")
    pack_p.add_argument(
        "-b",
        "--budget",
        type=int,
        default=8000,
        help="Estimated source token budget (default: 8000)",
    )
    selection = pack_p.add_mutually_exclusive_group()
    selection.add_argument(
        "-f",
        "--focus",
        help="Comma-separated paths relative to the selected directory, using /",
    )
    selection.add_argument(
        "--no-docstrings",
        action="store_true",
        help="Omit docstrings in packed skeletons",
    )
    pack_p.add_argument("-o", "--output", help="Output file path (default: stdout)")

    # Subcommand: stats
    stats_p = subparsers.add_parser(
        "stats", help="Compute compression stats for a file"
    )
    stats_p.add_argument("file", help="Python source file to inspect")

    args = parser.parse_args(argv)

    try:
        if args.command == "pack":
            return _pack(args)

        p = Path(args.file)
        if not p.is_file():
            print("Expected a readable Python file.", file=sys.stderr)
            return 1
        raw_code = p.read_text(encoding="utf-8")
        if args.command == "skeletonize":
            print(skeletonize_source(raw_code, keep_docstrings=not args.no_docstrings))
            return 0

        profile = analyze_source(raw_code)
        skel = skeletonize_source(raw_code)
        orig_tok = estimate_tokens(raw_code)
        skel_tok = estimate_tokens(skel)
        reduction = max(0.0, (orig_tok - skel_tok) / orig_tok) if orig_tok > 0 else 0.0

        print(f"File: {p}")
        print(f"  * Classes/Functions: {len(profile.symbols)}")
        print(f"  * Original Tokens:   ~{orig_tok}")
        print(f"  * Skeleton Tokens:   ~{skel_tok}")
        print(f"  * Token Reduction:   {reduction:.1%}")
        return 0

    except (SyntaxError, RecursionError):
        print("Unable to parse or transform Python source.", file=sys.stderr)
    except UnicodeError:
        print("Unable to decode or encode text.", file=sys.stderr)
    except OSError:
        print("Unable to read input or write output.", file=sys.stderr)
    except ValueError:
        print("Invalid source, token budget or output destination.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
