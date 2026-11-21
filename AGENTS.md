# Development conventions

- `skills/multisim-cli/` is the only distribution unit and must stay self-contained: code lives in `scripts/multisim_cli/`, entry point is `scripts/msim.py`, no pip install required.
- Machine-generated data (parts library, 32-bit venv, config.json) goes only into the data directory `config.HOME` (`MULTISIM_CLI_HOME` / `%LOCALAPPDATA%\multisim-cli`), never into the skill directory.
- The executor side of `com.py` runs in a 32-bit interpreter by file path under `-I` isolation: stdlib and pywin32 only, no relative imports from the package (`tests/test_skill.py` enforces this).
- Core functionality uses the standard library only; `capture`'s pywin32/Pillow/numpy/scipy imports stay inside that module.
- The version number lives only in `scripts/multisim_cli/__init__.py`.

## Verification

```
uv sync --locked               # reproduce the dev env from uv.lock (any machine with Python 3.10+)
uv run pytest -q               # tests needing a local Multisim are marked `multisim` and auto-skip
uv run tools/package.py        # validates SKILL.md and builds dist/*.zip (pinned timestamps, byte-reproducible)
claude plugin validate .       # if Claude Code is installed: validates .claude-plugin/marketplace.json
```

- All text files use LF (`.gitattributes` enforces `eol=lf`); do not rely on `core.autocrlf`.
- Change dependencies with `uv add`/`uv remove` and commit `uv.lock`; `[tool.uv] exclude-newer = "7 days"` is a deliberate release cooldown — do not remove it.
- CI runs the same suite on windows/ubuntu/macos × Python 3.10/3.14; keep platform-specific code out of the core (Windows-only logic is confined to `capture.py`, the executor side of `com.py`, and the registry lookup in `config.py`).
- Names, types and file boundaries carry intent; comments only explain the "why" (trade-offs, workarounds, external protocols, hidden invariants), not what the code does. No section-banner comments: split the file instead.
