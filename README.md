# multisim-cli

用文字控制 NI Multisim 14 的 Agent Skill：按网表和坐标生成可编辑的 `.ms14` 电路，导出预览并自检连线，用 Multisim 自己的仿真引擎取数，打开 Multisim 截取真实的示波器、波特图仪面板。遵循通用的 `SKILL.md` 格式，支持 skills 的编程 agent 都能用；它本身也是一个普通的命令行工具。

## 功能

- **生成电路**：SPICE 风格网表 + 元件坐标/角度 → `.ms14`。自动布线（树形连接、避开元件和标签）、多个接地符号、示波器/波特图仪/函数发生器面板预设、交互式仿真结束时间。
- **任意元件**：元件模板从 `.ms14` 中整组采集；库里没有的型号用 `parts fetch` 通过 Multisim 自动化接口从数据库取（如 LM555CN、74LS00N）。仿真用元件自带的真实模型。
- **自检**：不依赖 Multisim，按导线和结点的图形连接还原网络，与电气网络逐一对比；报告元件重叠、导线穿过元件、交叉数。
- **仿真取数**：在网络上放电压探针，通过 COM 做直流工作点、交流扫描、瞬态分析，输出谐振峰、-3 dB 频率、相位、峰峰值、周期等；不指定网络时自动测全部，也能把任意 SPICE 文本交给 Multisim 命令行引擎。
- **真实截图**：打开 Multisim、运行仿真、等波形稳定后截取电路图、仪器面板和整屏；示波器扫描未铺满时自动校准仿真时间重跑。
- **读已有电路**：`inspect` 读出元件（含位置）、接地点、网络和仪器面板设置。
- **环境自检**：`doctor` 逐项检查本机条件，缺什么给出可直接执行的修复命令，agent 可以自己把环境装好。
- `.ms14` 编解码纯 Python 实现：解出的 XML 与官方解码器一致，XML 读写对 133 个官方示例逐字节还原。

## 安装 skill

`skills/multisim-cli/` 是完整、自包含的 skill（代码随 skill 分发，不需要 pip 安装），以下任选一种：

```powershell
# 1. skills CLI：自动放进各 agent 的 skills 目录（Claude Code、Codex、Cursor、Devin……）
npx skills add 1naruto-1/multisim-cli

# 2. Claude Code 插件市场
/plugin marketplace add 1naruto-1/multisim-cli
/plugin install multisim-cli@multisim-cli

# 3. 手动：从 Releases 下载 multisim-cli-<版本>.zip，解压到 skills 目录
Expand-Archive multisim-cli-0.2.0.zip "$env:USERPROFILE\.agents\skills"
```

装好后跑一次 `python <skill 目录>\scripts\msim.py setup --capture`（或让 agent 自己跑）：自动装 32 位 Python、截图依赖并建元件库，`doctor` 可以随时复查。完整步骤见 [`references/setup.md`](skills/multisim-cli/references/setup.md)。

本机生成的东西（元件库、32 位 Python、`config.json`）都在 `%LOCALAPPDATA%\multisim-cli\`，不在 skill 目录里，升级 skill 不会丢。

## 环境

- Windows，NI Multisim 14.x（已授权，含官方示例）
- Python 3.10+（任意位数）；截图需要 `pywin32`、`Pillow`、`numpy`、`scipy`
- 32 位 Python + `pywin32`：Multisim 14 的自动化接口是 32 位进程内组件，COM 调用在这个解释器里执行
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
python $msim build rc.json --preview rc.png                       # 生成 + 自检 + 预览图
python $msim sim D:/work/rc.ms14 --ac 10,100k --out vout --in vin  # 截止频率、相位
python $msim capture D:/work/rc.ms14 shots                         # 真实截图（期间不要动鼠标键盘）
```

网表、布局和仪器预设的完整写法见 [`references/spec.md`](skills/multisim-cli/references/spec.md)，元件库机制见 [`references/parts.md`](skills/multisim-cli/references/parts.md)。

## 仓库结构

```
skills/multisim-cli/          ← 分发单元：整个目录就是 skill
├── SKILL.md                  agent 读的说明
├── references/               按需加载的文档（spec / parts / setup）
├── scripts/msim.py           免安装入口
├── scripts/multisim_cli/     Python 包（核心只用标准库）
├── LICENSE, NOTICE.md
.claude-plugin/marketplace.json   Claude Code 插件市场清单
tests/                        离线测试（没有 Multisim 时相关用例自动跳过）
tools/package.py              校验 skill + 打包 dist/multisim-cli-<版本>.zip
pyproject.toml + uv.lock      可复现的开发环境（uv sync --locked）；也可 pip 安装
```

## 开发

任何装了 Python 3.10+ 和 [uv](https://docs.astral.sh/uv/) 的机器（Windows / Linux / macOS）上，clone 之后一条命令就绪：

```powershell
git clone https://github.com/1naruto-1/multisim-cli
cd multisim-cli
uv sync --locked          # 按 uv.lock 建 .venv（pytest + multisim-cli 命令）
uv run pytest -q          # 依赖本机 Multisim 的用例标记了 multisim，没有时自动跳过
uv run python tools/package.py   # 校验 SKILL.md 并打包 dist/multisim-cli-<版本>.zip（字节级可复现）

# 让本机 agent 直接用工作区里的 skill（改代码即时生效）
New-Item -ItemType Junction -Path "$env:USERPROFILE\.agents\skills\multisim-cli" -Target "$PWD\skills\multisim-cli"
```

Multisim 本身只有 Windows 版：在那台机器上跑 `uv run multisim-cli setup --capture` 装好运行时即可；其他系统照常开发核心代码（编解码、布线、自检、打包验证都在测试里）。

版本号只在 `skills/multisim-cli/scripts/multisim_cli/__init__.py` 里改；推送 `v<版本>` 标签后 CI 会把 zip 发布到 Releases。源码统一 LF（`.gitattributes` 强制），`uv.lock` 限定只用发布满 7 天的依赖版本。

## 许可

MIT，见 `LICENSE`。部分代码移植自 multisim-mcp（MIT），见 [`NOTICE.md`](skills/multisim-cli/NOTICE.md)。元件模板库在本机生成，不随仓库分发。
