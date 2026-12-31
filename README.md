# Multisim-CLI

Multisim CLI 可以控制 NI Multisim 14：按网表和坐标生成可编辑的 `.ms14` 电路，自检连线，使用仿真引擎取数，截取示波器、波特图仪面板。

## 功能

- **生成电路**：SPICE 风格网表 + 元件坐标/角度 → `.ms14`。原生可调电位器、自动布线（避开元件和标签）、多个接地符号、仪器面板预设、交互式仿真结束时间，可用 `.model`/`.subckt` 或 `models` 字段覆盖元件模型。
- **任意元件**：库里没有的型号用 `parts fetch` 从 Multisim 数据库取（如 LM555CN、74LS00N），仿真用元件自带的真实模型；也可从自己的 `.ms14` 里 `parts harvest` 采集。
- **自检**：不依赖 Multisim，按导线图形连接还原网络并与电气网络对比，报告断线/跨网、重叠、穿线、交叉。
- **仿真取数**：电压探针 + COM 做直流工作点 / 交流单频与扫描 / 瞬态分析，输出谐振峰、-3 dB 频率、相位、峰峰值等；任意 SPICE 文本可交给 `spice` 命令。
- **实验与回归**：单频原生读数、指标验收（`verify`）、批量仿真（`batch`）、R/C/L 参数扫描与容差角点（`sweep`）；离线读取 RAW（`raw`）、导出 CSV/SVG、比较波形（`compare`）。
- **真实截图**：打开 Multisim 运行仿真，等波形稳定后截取电路图、仪器面板和整屏。
- **其它**：`inspect` 读已有电路，`doctor`/`setup` 环境自检与安装。
- `.ms14` 编解码为纯 Python 实现（`decode`/`encode`），对 133 个官方示例逐字节还原。

## 安装

`skills/multisim-cli/` 是完整、自包含的 skill：

```bash
npx skills add 1naruto-1/multisim-cli
```

## 环境

- 原生仿真和预览需要 Windows 系统与 NI Multisim 14.x
- Python 3.10+
- Node.js + `electronics-workbench-decoder`

## 开发

```powershell
uv sync --locked                         # 根据 uv.lock 建立 .venv
uv run pytest -q                         # 依赖本机 Multisim 的用例自动跳过
uv run python tools/package.py --check   # 校验 skill 结构、SKILL.md 与必需文件
uv run python tools/package.py           # 打包 dist/multisim-cli-<version>.zip
```

## LICENSE

[MIT](LICENSE)
