# sparse-context

[![CI](https://github.com/hummbl-io/sparse-context/actions/workflows/ci.yml/badge.svg)](https://github.com/hummbl-io/sparse-context/actions/workflows/ci.yml)
[![Python 3.11+](https://img.shields.io/badge/python-3.11+-blue.svg)](https://www.python.org/downloads/)
[![License: MIT OR Apache-2.0](https://img.shields.io/badge/License-MIT_OR_Apache--2.0-blue.svg)](LICENSE)

Build a Markdown overview of a Python project for an LLM. The tool uses
Python 3.11+ and the standard library. It parses files locally without
importing them or sending their content to a model.

A skeleton replaces function and method bodies with `...`. It retains
signatures, annotations, default arguments, decorators, class and module
statements, and by default docstrings.

## Installation

Install from the HUMMBL repository. Review the checkout before installing in a virtual environment.

```bash
git clone https://github.com/hummbl-io/sparse-context.git
cd sparse-context
python -m pip install .
```

## Quick start

Inspect a single file or measure its estimated size.

```bash
sparse-context skeletonize src/api.py --no-docstrings
sparse-context stats src/api.py
```

Pack a directory into Markdown. Use the first command to omit docstrings.
Use the second to request the full contents of `src/api.py`.

```bash
sparse-context pack ./src --budget 8000 --no-docstrings -o overview.md
sparse-context pack ./src --budget 8000 --focus api.py -o focused.md
```

- `--no-docstrings` removes module, class, function and method docstrings.
  It cannot be combined with `--focus`.
- `--focus` accepts comma-separated paths relative to the selected directory.
  Use `/` even on Windows. A focus file that fits is copied in full, including
  comments. Otherwise the packer tries a skeleton. Files that still exceed
  the remaining budget are omitted.
- The budget estimates source tokens at roughly four characters per token.
  Markdown headings and fences add overhead. Check the final size with the
  model's tokenizer when a hard limit matters.
- Directory packing considers regular UTF-8 `.py` files. It skips dot-prefixed
  entries, links, Windows reparse points, and directories named `__pycache__`,
  `build`, `dist`, `env` or `venv`. Additional `exclude_dirs` passed to
  `ContextPacker.pack_directory` extend these defaults.
- Read errors and failed skeletons are counted in the Markdown and on stderr.
  A failed skeleton never falls back to full source. A partial pack succeeds
  with a warning. If errors leave no files to export, the CLI exits with code 1
  and keeps any previous output.

## Security

Use a trusted, stable checkout. The packer can include untracked files and
does not interpret `.gitignore`. Review the selected directory and the
result before sharing. Skeletons can include sensitive constants, arguments,
annotations and other module or class statements even with docstrings removed.
Treat embedded text as untrusted input to any downstream model.

By default, `pack` prints the document to stdout. Avoid shared logs. Use
`-o` in a trusted directory for a complete file replacement. On POSIX the
new file has owner-only permissions, replacing any previous mode. The CLI
refuses output symlinks, special files, read-only destinations and existing
`.py`, `.pyw` and `.pyi` files (case-insensitive).

[Report security issues privately](SECURITY.md) using synthetic files.

## License

Dual-licensed under MIT OR Apache-2.0. See [LICENSE](LICENSE), [LICENSE-MIT](LICENSE-MIT) and [LICENSE-APACHE](LICENSE-APACHE).
