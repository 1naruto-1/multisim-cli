# Multisim-CLI

用文字控制 NI Multisim 14 的 Agent Skill 兼命令行工具：按网表和坐标生成可编辑的 `.ms14` 电路，自检连线，用 Multisim 自己的仿真引擎取数，打开 Multisim 截取真实的示波器、波特图仪面板。

## 功能

- **生成电路**：SPICE 风格网表 + 元件坐标/角度 → `.ms14`。原生可调电位器、自动布线（避开元件和标签）、多个接地符号、仪器面板预设、交互式仿真结束时间，可用 `.model`/`.subckt` 覆盖元件模型。
- **任意元件**：库里没有的型号用 `parts fetch` 从 Multisim 数据库取（如 LM555CN、74LS00N），仿真用元件自带的真实模型；也可从自己的 `.ms14` 里 `parts harvest` 采集。
- **自检**：不依赖 Multisim，按导线图形连接还原网络并与电气网络对比，报告重叠、穿线、交叉。
- **仿真取数**：电压探针 + COM 做直流工作点 / 交流扫描 / 瞬态分析，输出谐振峰、-3 dB 频率、相位、峰峰值等；任意 SPICE 文本可交给 `spice` 命令。
- **实验与回归**：原生单频读数、指标验收、批量仿真、R/C/L 参数扫描与容差角点；离线读取 RAW、导出 CSV/SVG、比较波形。示例见[实验手册](skills/multisim-cli/references/experiments.md)。
- **真实截图**：打开 Multisim 运行仿真，等波形稳定后截取电路图、仪器面板和整屏。
- **其它**：`inspect` 读已有电路，`doctor`/`setup` 环境自检与修复。
- `.ms14` 编解码为纯 Python 实现，对 133 个官方示例逐字节还原。

## 安装

`skills/multisim-cli/` 是完整、自包含的 skill（不需要 pip 安装），任选一种：

```powershell
# 1. skills CLI：自动放进各 agent 的 skills 目录
npx skills add 1naruto-1/multisim-cli

# 2. 手动：从 Releases 下载 multisim-cli-<版本>.zip，解压到 skills 目录
Expand-Archive multisim-cli-0.3.0.zip "$env:USERPROFILE\.agents\skills"
```

只读 RAW、对比波形或检查电路可直接使用，无需运行 `setup`。需要原生功能和截图时跑一次 `python <skill 目录>\scripts\msim.py setup --capture`（装 32 位 Python、截图依赖并建元件库），`doctor` 可随时复查。配置和元件库默认保存在 `%LOCALAPPDATA%\multisim-cli\`，升级 skill 不会丢。详见 [`references/setup.md`](skills/multisim-cli/references/setup.md)。

## 环境

- 原生仿真和预览需要 Windows + NI Multisim 14.x（已授权）；`raw`、`compare`、`check`、`inspect` 不依赖 COM
- Python 3.10+；截图需 `pywin32`、`Pillow`、`numpy`、`scipy`；COM 调用需 32 位 Python + `pywin32`（`setup` 自动装）
- 可选：Node.js + `electronics-workbench-decoder`（`parts fetch` 读数据库索引）

## 快速开始

`rc.json`：

```json
{
  "netlist": "V1 vin 0 DC 0 AC 1 SIN(0 1 1k)\nR1 vin vout 1k\nC1 vout 0 0.1u\nXSC1 vin vout 0 nc1 0 nc2 OSCILLOSCOPE\n",
  "output": "D:/work/rc.ms14",
  "layout": {"V1": [100, 260], "R1": [250, 180], "C1": [400, 260, 90], "XSC1": [560, 140],
             "GND": [[100, 350], [400, 350], [610, 230]]},
  "instruments": {"XSC1": {"timebase": "500us", "a_scale": "1V", "b_scale": "1V", "trigger": "none"}}
}
```

```powershell
$msim = "$env:USERPROFILE\.agents\skills\multisim-cli\scripts\msim.py"
python $msim build rc.json --preview rc.png                        # 生成 + 自检 + 预览图
python $msim sim D:/work/rc.ms14 --ac 10,100k --out vout --in vin  # 截止频率、相位
python $msim sim D:/work/rc.ms14 --freq 1k --out vout --in vin    # 原生单频，不插值
python $msim sim D:/work/rc.ms14 --tran 10m --nets vin,vout --csv data --plot data/rc.svg
python $msim sweep D:/work/rc.ms14 --param R1,C1 --tolerance-pct 5,10 --output corners --ac 10,100k --in vin --out vout
python $msim capture D:/work/rc.ms14 shots                         # 真实截图（期间勿动鼠标键盘）
```

交流分析指定 `--in` 时返回传递函数，省略时返回输出电压幅值。缺少指定探针或查询频率超出实际扫频范围会报错，不会代入假定值。截图自动重试只调整工作副本，原文件不变。

除帮助和版本外，命令向 stdout 输出 JSON。执行错误看 `code` 和 `error`，COM 失败可查看 `diagnostic`；自检发现问题时看 `problems`。验收或比较不通过返回退出码 2，仍会输出测量报告。需要异常栈时使用 `python $msim --debug <命令> ...`。

网表、布局和仪器预设的完整写法见 [`references/spec.md`](skills/multisim-cli/references/spec.md)，元件库机制见 [`references/parts.md`](skills/multisim-cli/references/parts.md)。

## 开发

任何装了 Python 3.10+ 和 [uv](https://docs.astral.sh/uv/) 的机器（Windows / Linux / macOS）上 clone 即可开发核心代码（编解码、布线、自检、打包）；Multisim 相关功能只在 Windows 上运行：

```powershell
uv sync --locked                   # 按 uv.lock 建 .venv
uv run pytest -q                   # 依赖本机 Multisim 的用例自动跳过
uv run python tools/package.py     # 校验 SKILL.md 并打包 dist/multisim-cli-<版本>.zip（字节级可复现）
```

仓库结构和更多约定见 [`AGENTS.md`](AGENTS.md)。

## 许可

MIT，见 `LICENSE`；部分代码移植自 multisim-mcp（MIT），见 [`NOTICE.md`](skills/multisim-cli/NOTICE.md)。
