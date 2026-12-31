---
name: multisim-cli
description: 控制本机 NI Multisim 14 的命令行工具：按网表和坐标生成可编辑的 .ms14 电路（自动布线、元件旋转、仪器面板预设），导出预览图并自检连线，用 Multisim 自己的仿真引擎取直流工作点/交流单频与扫描/瞬态数值，批量仿真、参数扫描、容差分析、指标验收、离线读取 SPICE RAW 和比较 CSV 波形，打开 Multisim 截取真实的示波器、波特图仪面板和电路截图，从 Multisim 数据库取任意元件（555、74 系列、各型号运放三极管），读出已有 .ms14 的元件和网络。只要任务涉及 Multisim、.ms14 文件、电路仿真截图、仿真数据、示波器/波特图仪画面、在 Multisim 里画电路或验证电路，都应使用本 skill
---

# Multisim-CLI

在本机控制 Multisim 14 的命令行工具。代码随本 skill 一起分发；在任何目录下用本 skill 目录里的入口脚本调用：

```
python <本 skill 目录>/scripts/msim.py <命令> ...
```

下文的 `msim` 都指这条命令。除 `--help` / `--version` 外，stdout 只输出 JSON：

- **成功**：退出 0，JSON 含结果字段（报告类命令含 `ok: true`）。
- **命令未达标**：`check`/`doctor`/`setup`/`compare`/`verify`/`batch`/`sweep` 的 `ok` 为 false（或 `build` 的 `problems` 非空）时退出 **2**，stdout 仍是正常结果，看 `problems`、`checks`、`runs`/`channels`。
- **参数解析失败**：退出 **2**，JSON 为 `{"ok": false, "code": "USAGE", "error": ...}`。
- **执行异常**：退出 **1**，JSON 含 `ok: false`、`code`（如 `INVALID_INPUT`、`INVALID_SPEC`、`IO_ERROR`、`INVALID_XML`、`RUNTIME_ERROR`）和 `error`；COM 失败时 `code` 为 `RUNTIME_ERROR` 并附 `diagnostic`（`stage`、`reason`、可选 `hresult`、`fix`），先按 `diagnostic` 排查。
- `msim --debug <命令> ...` 失败时额外把异常栈写到 stderr，不影响 stdout JSON。

**第一次使用原生功能或遇到环境错误时先跑 `msim doctor`**：逐项检查 Multisim 路径、32 位 COM 注册、32 位 Python、截图依赖、元件库等，失败的项看 `fix`。注意 `doctor` 顶层的 `ok` 汇总所有 `required: true` 的检查（默认除 `node_decoder` 外都算），只跑离线命令不必强求 `doctor` 全绿。绝大多数环境缺失征得用户同意后跑 `msim setup`（截图依赖加 `--capture`）可修好；`setup` 可能经 winget 安装 uv，再由 uv 安装 32 位 Python，`--capture` 会修改当前 Python 环境。装完再跑一次 `doctor` 确认。细节和路径配置见 `references/setup.md`。

## 硬性原则

- **截图只能来自真实的 Multisim 窗口**（`capture` 命令或用户自己截的）。截不到就说明原因、请用户手动截，绝不用画图代码伪造仪器面板或电路图。
- **离线工作**：`raw`、`compare`、`check`、`inspect`、`decode`/`encode` 不启动 Multisim、不要求 COM 或元件库（但仍会读取校验 `config.json`）。SVG 是数据曲线，不是仪器截图。
- **数值来自真实仿真**：`sim` 用的是 Multisim 自己的网表和元件模型，结果可以直接引用；不要用估算冒充仿真值，也不要补造缺失指标。
- `capture` 运行期间 Multisim 会弹到前台，**事先提醒用户约一分钟内不要动鼠标键盘**。它只关闭自己启动的 Multisim；用户已打开的同名电路会被复用且不会被关闭。示波器波形覆盖率低于 0.9 时只在工作副本调整仿真时间再试一次，不改输入文件；若返回 `working_copy` 或 `warnings` 提到交接给已有实例，说明窗口里打开的是副本或用户进程未被关闭。
- **文件名限制**：生成的 `.ms14` 文件名只能含英文、数字、下划线、短横线；`sim`、`verify`、`batch`、`sweep` 的输入 `.ms14` 也要求同样的文件名（`inspect`/`check` 无此要求）。所在目录可以有中文，但 `config.json` 的 `work_dir` 不能含空格。
- 只在已确认绑定的工程上发起仿真，不接管已有 COM 会话。超时、断连、运行中或派发结果不明时先核查，不要自动重跑，不要关闭用户进程。
- 网表和预设参数必须完整合法：多余参数、冲突的 `SIN`/`PULSE`、残缺的仪器 `名称=值`、不支持的仪器预设键会直接报错，不会靠猜继续生成。

## 命令速查

| 命令 | 作用 |
|---|---|
| `doctor` | 环境自检；退出 2 表示有 `required: true` 项未通过，看各项 `fix` |
| `setup [--capture]` | 装 uv（如缺）、32 位 Python + pywin32、初始化元件库；`--capture` 另装截图依赖到当前 Python |
| `parts list [关键词]` | 查元件库（按名称或族匹配，输出名称、族、引脚顺序） |
| `parts show <型号>` | 引脚顺序、`hidden_pins`、`model`、0° 时 `pin_xy` 和 `body`（规划布局用） |
| `parts init` | 重建整个元件库（结构模板 + 本机官方示例元件），需 Multisim 和 COM |
| `parts fetch <型号> [--group 组 --family 族]` | 库里没有时从 Multisim 数据库取（如 `LM555CN`、`74LS00N`）；同时给 `--group`/`--family` 可跳过 Node 索引 |
| `parts harvest <文件或目录> [--force]` | 从已有电路采集元件；`--force` 覆盖同名（仅对单个文件生效） |
| `build spec.json [--preview x.png]` | 生成 .ms14 + 自检；`--preview` 同时用 COM 导出预览图 |
| `preview x.ms14 x.png` | 用 Multisim 导出电路图 PNG（输出须为 `.png`） |
| `check x.ms14` | 离线自检：导线与电气网络是否一致、元件重叠、穿线、超图纸、交叉数 |
| `inspect x.ms14` | 离线读出元件（含 `pos`、数值）、接地位置 `grounds`、网络、仪器面板设置 |
| `sim x.ms14 [--nets a,b] [--op] [--ac 起,止[,点/十倍频]] [--freq 频率] [--tran 时长[,采样率]] [--out b --in a] [--at f1,f2] [--csv 目录] [--plot 图.svg] [--max-points N] [--timeout 秒]` | Multisim 仿真取数（`--op`/`--ac`/`--freq`/`--tran` 至少一种，`--ac` 与 `--freq` 互斥）；未给 `--nets`/`--out`/`--in` 时探测主图上有导线的非地网络 |
| `spice x.cir --cmd "tran 1u 10m" [--cmd ...] [--timeout 120] [--csv x.csv] [--plot x.svg] [--max-points N]` | 任意 SPICE 文本交给 Multisim 命令行引擎，可重复 `--cmd`；`--csv`/`--plot` 接文件路径 |
| `raw x.raw [--csv x.csv] [--plot x.svg] [--max-points N]` | 离线解析 SPICE3 文本 RAW 并导出 CSV/SVG |
| `verify x.ms14 requirements.json [--csv 目录] [--timeout 秒]` | 按单频增益、截止频率、工作点或瞬态指标验收 |
| `batch projects.json --output 新目录 [--timeout 秒]` | 独立副本串行仿真，记录派发和完成状态 |
| `sweep x.ms14 --param R1 --values 1k,2k --output 新目录` | 扫描 R/C/L 值或加 `--tolerance-pct` 枚举容差角点，或用 `--requirements` 逐工况验收 |
| `compare expected actual [--atol 1e-9] [--rtol 0] [--resample]` | 比较 CSV 或 `.raw`（默认容差 1e-9/0、不重采样） |
| `capture x.ms14 输出目录 [--keep-open] [--wait 秒] [--timeout 秒]` | 真实截图：`<stem>_circuit.png`、各面板 `<stem>_<仪器>.png`、`<stem>_screen.png` 整屏；`--wait` 画面静止判停秒数（默认 1.5），`--timeout` 最长等待秒数（默认 90） |
| `set-sim-time x.ms14 20ms` | **原地修改** `.ms14` 的交互式仿真结束时间 |
| `decode src.ms14 dst.xml` / `encode src.xml dst.ms14` | `.ms14` ↔ XML（纯 Python 离线，调试用） |

参考文档按主题查阅（不要一次全读，用到哪块读哪块）：

- `references/spec.md`：`spec.json` 字段、网表写法、布局与角度、仪器面板预设。
- `references/experiments.md`：`sim`/`spice`/`raw`/`compare`/`verify`/`batch`/`sweep` 的参数约束、返回 JSON 字段、CSV 列名和完整示例。涉及波形、验收、扫描、批处理时先读它。
- `references/parts.md`：元件库目录结构、`parts` 细节、隐藏电源脚与多单元器件、内部机制。
- `references/setup.md`：环境要求、`doctor` 检查项含义、`diagnostic` 原因码、数据目录与 `config.json` 配置。

## 工作流程

1. **确认元件**：网表里用到的型号先 `parts list`/`parts show` 查；没有就 `parts fetch`。查引脚顺序 `pins`、`hidden_pins` 和 `pin_xy`，决定用位置写法还是 `引脚=网络` 写法，以及摆放方向。
2. **写 spec.json**（写法见 `references/spec.md`）：网表 + 元件坐标/角度 + `GND` 位置 + 仪器预设 + `sim_time`。文件名和 `.ms14` 输出名用 ASCII 安全字符。
3. **生成并看图**：`build spec.json --preview x.png`，打开预览图看布局。`problems` 非空说明连线与网表不一致（退出 2），必须修；`warnings` 里的重叠、穿线、交叉、导线端点偏移或非正交线段也要复核。改坐标重新生成，一般一两轮就够。
4. **取数与验收**：常规仿真用 `sim`（`--freq` 取原生单频，`--ac --at` 是对数扫频插值），指标验收用 `verify`，多工况用 `batch`/`sweep`（细节和返回字段见 `references/experiments.md`）。交流指定 `--out` 后：`--in` 给出时 `ac.kind` 为 `transfer`、`gain` 为幅值比；省略 `--in` 时 `ac.kind` 为 `voltage`、`gain` 单位 V、`dB` 相对 1 V。引用前核对 `warnings`、单位和理论值。
5. **截图**：提醒用户别动鼠标键盘，再 `capture`。逐张看返回的图：波形是否铺满一屏（`scope_coverage` 接近 1、至少 0.9）、档位是否合适（波形占屏幕高度 1/3 以上、不削顶）。不满意就改 `instruments` 或 `sim_time` 重新 `build`、重新截；也可用 `set-sim-time` 只调已有文件的结束时间。
6. **交付**：说明哪些图是 Multisim 真实截图、哪些数值来自 `sim`/`spice`（SVG 是数据图不是仪器面板截图）；未处理的 `warnings` 和未测得的指标要如实告诉用户。

## 已知限制

- 波特图仪和示波器的读数光标不能预设，截图上光标停在起点；具体频率、电压读数用 `sim` 的结果写进正文或图题。
- 多单元器件（LM324、74LS00 等）每个实例只用 A 单元，位号显示为 `U1A`、`U2A`…；数字器件的 VCC/GND 是隐藏脚，默认接模板记录的网络（`parts show` 的 `hidden_pins` 可查），需要时用引脚名写法改接（如 `VCC=vcc5`）。
- 布线是自动的，复杂电路仍可能绕线，靠调整坐标解决；`check` 的 `crossings` 可作为调整目标。
- `parts fetch` 在未同时给 `--group` 和 `--family` 时需要 Node.js 和 `electronics-workbench-decoder` 读主数据库索引（首次约 10 秒）。COM 替换偶尔失败时，请用户在 Multisim 里放一个该元件、保存，再 `parts harvest`。
