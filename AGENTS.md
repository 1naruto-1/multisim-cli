# multisim-cli Development Rules

## Boundaries

- `skills/multisim-cli/` is the only distribution unit and must stay self-contained: code in `scripts/multisim_cli/`, entry point `scripts/msim.py`, no pip install required.
- Machine-generated data (parts library, 32-bit venv, `config.json`) goes only into the data dir `config.HOME` (`MULTISIM_CLI_HOME` / `%LOCALAPPDATA%\multisim-cli`), never into the skill dir.
- The executor side of `com.py` runs by file path in a 32-bit interpreter under `-I` isolation: stdlib and pywin32 only, no relative imports from the package outside `call` (`tests/test_skill.py` enforces this).
- Core code uses the standard library only; `capture`'s pywin32/Pillow/numpy/scipy imports stay inside that module.
- The version number lives only in `skills/multisim-cli/scripts/multisim_cli/__init__.py`; keep the README zip example version in sync.

## Code

- Let names, types, and file boundaries carry intent. Comment only *why*: trade-offs, workarounds, external protocols, or hidden invariants. Never narrate *what* the code already shows. Split files instead of writing section-divider comments.
- Keep platform-specific code out of the core; Windows-only logic is confined to `capture.py`, the executor side of `com.py`, and the registry lookup in `config.py`.
- Change dependencies with `uv add`/`uv remove` and commit `uv.lock`; `[tool.uv] exclude-newer = "7 days"` is a deliberate release cooldown — do not remove it.

## Verification

- After code changes (not docs), run `uv run pytest -q` and fix every failure. Tests needing a local Multisim are marked `multisim` and auto-skip elsewhere.
- Run a single test with `uv run pytest tests/test_core.py::<name>`. Validate the skill with `uv run python tools/package.py --check` and package with `uv run python tools/package.py`.
- New features come with a test that shows the behavior; for bug fixes, write a failing reproduction first.
- When running `msim.py` or tests by hand, set `MULTISIM_CLI_HOME` to a temp directory; never touch the real data dir.

## Git

- Commit only when the user asks. Stage explicit paths; check `git status` and the staged diff before committing.
- Use Conventional Commits: `<type>[(scope)]: <summary>`.
- Never run `git reset --hard`, `git checkout .`, `git clean -fd`, `git stash`, or `--no-verify`.
