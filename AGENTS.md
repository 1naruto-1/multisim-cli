# 开发约定

- `skills/multisim-cli/` 是唯一的分发单元，必须自包含：代码在 `scripts/multisim_cli/`，入口 `scripts/msim.py`，不依赖 pip 安装。
- 本机生成的数据（元件库、32 位 venv、config.json）只能放在数据目录 `config.HOME`（`MULTISIM_CLI_HOME` / `%LOCALAPPDATA%\multisim-cli`），不要写进 skill 目录。
- `com.py` 的执行端在 32 位解释器里按文件路径、`-I` 隔离模式运行：只能用标准库和 pywin32，不能相对导入包内模块（`tests/test_skill.py` 会检查）。
- 核心功能只用标准库；`capture` 的 pywin32/Pillow/numpy/scipy 只在该模块里导入。
- 版本号只在 `scripts/multisim_cli/__init__.py`。

## 验证

```
uv sync --locked               # 按 uv.lock 复现开发环境（Python 3.10+ 任意机器）
uv run pytest -q               # 依赖本机 Multisim 的用例标了 multisim，没有时自动跳过
uv run tools/package.py        # 校验 SKILL.md 并打包 dist/*.zip（固定时间戳，字节级可复现）
claude plugin validate .       # 若装了 Claude Code：校验 .claude-plugin/marketplace.json
```

- 文本文件一律 LF（`.gitattributes` 强制 `eol=lf`），不要依赖 `core.autocrlf`。
- 改依赖用 `uv add`/`uv remove` 并提交 `uv.lock`；`[tool.uv] exclude-newer = "7 days"` 是刻意保留的发布冷却期，不要删。
- CI 在 windows/ubuntu/macos × Python 3.10/3.14 上跑同一套测试，代码里不要写平台专属的东西（Windows 专用逻辑限 `capture.py`、`com.py` 执行端、`config.py` 的注册表查找）。
- 命名、类型和文件边界表达意图；注释只写"为什么"（权衡、变通、外部协议、隐藏不变量），不复述代码本身。不写分节横幅注释：该拆文件就拆文件。
