# multisim-cli Development Rules

## Boundaries

- `skills/multisim-cli/` is the only distribution unit and must stay self-contained: code in `scripts/multisim_cli/`, entry point `scripts/msim.py`, no pip install required.
- Machine-generated data (parts library, 32-bit venv, `config.json`) goes only into the data dir `config.HOME` (`MULTISIM_CLI_HOME` / `%LOCALAPPDATA%\multisim-cli`), never into the skill dir.
- The executor side of `com.py` runs in a 32-bit interpreter by file path under `-I` isolation: stdlib and pywin32 only, no relative imports from the package (`tests/test_skill.py` enforces this).
- Core code uses the standard library only; `capture`'s pywin32/Pillow/numpy/scipy imports stay inside that module.
- The version number lives only in `scripts/multisim_cli/__init__.py`.

## Code

- Let names, types, and file boundaries carry intent. Comment only *why*: trade-offs, workarounds, external protocols, or hidden invariants. Never narrate *what* the code already shows. Split files instead of writing section-divider comments.
- Keep platform-specific code out of the core; Windows-only logic is confined to `capture.py`, the executor side of `com.py`, and the registry lookup in `config.py`.
- All text files use LF (`.gitattributes` enforces `eol=lf`); do not rely on `core.autocrlf`.
- Change dependencies with `uv add`/`uv remove` and commit `uv.lock`; `[tool.uv] exclude-newer = "7 days"` is a deliberate release cooldown — do not remove it.

## Verification

- After code changes (not docs), run `uv run pytest -q` and fix every failure. Tests needing a local Multisim are marked `multisim` and auto-skip elsewhere.
- Run a single test with `uv run pytest tests/test_core.py::<name>`. Package with `uv run tools/package.py` (also validates `SKILL.md`).
- New features come with a test that shows the behavior; for bug fixes, write a failing reproduction first.
- When running `msim.py` or tests by hand, set `MULTISIM_CLI_HOME` to a temp directory; never touch the real data dir.

## Docs

- `skills/multisim-cli/SKILL.md`: user/agent-facing commands and workflow; update alongside code changes.
- `skills/multisim-cli/references/spec.md`: spec.json format — netlist syntax, layout, instruments; any spec change is documented here.
- `skills/multisim-cli/references/`: on-demand docs (`setup.md`, `parts.md`); keep in sync with the behavior they describe.
- `README.md`: install and quick start; version references must match `__init__.py`.

## Git

- Commit only when the user asks. Stage explicit paths; check `git status` and the staged diff before committing.
- Use short `<area>: <summary>` messages; the summary may be in Chinese, matching history.
- Never run `git reset --hard`, `git checkout .`, `git clean -fd`, `git stash`, or `--no-verify`; never push unless asked.
