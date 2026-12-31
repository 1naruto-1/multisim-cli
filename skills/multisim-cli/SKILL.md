---
name: multisim-cli
description: 控制本机 NI Multisim 14 的命令行工具：按网表和坐标生成可编辑的 .ms14 电路（自动布线、元件旋转、仪器面板预设），导出预览图并自检连线，用 Multisim 自己的仿真引擎取直流工作点/交流单频与扫描/瞬态数值，批量仿真、参数扫描、容差分析、指标验收、离线读取 SPICE RAW 和比较 CSV 波形，打开 Multisim 截取真实的示波器、波特图仪面板和电路截图，从 Multisim 数据库取任意元件（555、74 系列、各型号运放三极管），读出已有 .ms14 的元件和网络。只要任务涉及 Multisim、.ms14 文件、电路仿真截图、仿真数据、示波器/波特图仪画面、在 Multisim 里画电路或验证电路，都应使用本 skill
---

# Multisim-CLI

在本机控制 Multisim 14 的命令行工具。代码随本 skill 一起分发；在任何目录下用本 skill 目录里的入口脚本调用：

```
python <本 skill 目录>/scripts/msim.py <命令> ...
```

下文的 `msim` 都指这条命令。除 `--help` / `--version` 外，从 stdout 读取 JSON。参数解析失败退出 2，执行异常退出 1，均含 `ok: false`、`code` 和 `error`；`msim --debug <命令>` 另将异常栈写到 stderr。自检、环境、指标验收或回归比较未通过也会退出 2，此时看报告中的 `problems`、`checks`、`runs` 或 `channels`。COM 失败时先读 `diagnostic` 的阶段、原因和修复建议。

**第一次使用原生功能或遇到环境错误时先跑 `msim doctor`**：逐项检查 Multisim、32 位 Python、截图依赖、元件库，缺什么看各项的 `fix`。绝大多数问题征得用户同意后跑 `msim setup`（截图依赖加 `--capture`）就能修好。`setup` 可能经 winget 安装 uv，再由 uv 安装 32 位 Python；`--capture` 还会修改当前 Python 环境。装完再跑一次 `doctor` 确认。细节和路径配置见 `references/setup.md`。

## 硬性原则

- **截图只能来自真实的 Multisim 窗口**（`capture` 命令或用户自己截的）。截不到就说明原因、请用户手动截，绝不用画图代码伪造仪器面板或电路图。
- **离线工作**：`raw`、`compare`、`check`、`inspect` 不要求安装 Multisim。SVG 是数据曲线，不是仪器截图。
- **数值来自真实仿真**：`sim` 用的是 Multisim 自己的网表和元件模型，结果可以直接引用；不要用估算冒充仿真值。
- `capture` 运行期间 Multisim 会弹到前台，**事先提醒用户约一分钟内不要动鼠标键盘**。它只会关闭自己启动的 Multisim，用户已经打开的同名电路会被复用、不会被关掉。覆盖率不足时只在工作副本调整仿真时间再试一次，不改输入文件；若返回 `working_copy`，窗口里打开的是该副本。
- 生成的 `.ms14` 文件名只能用英文、数字、下划线、短横线（仪器预设和探针靠文件名匹配）；所在目录可以有中文。
- 只在已确认绑定的工程上发起仿真，不接管已有 COM 会话。超时、断连、运行中或派发结果不明时先核查，不要自动重跑，不要关闭用户进程。
- 网表参数必须完整：多余参数、冲突的 `SIN`/`PULSE`、残缺的仪器 `名称=值` 会直接报错，不会靠猜继续生成。

## 命令速查

| 命令 | 作用 |
|---|---|
| `doctor` | 环境自检，`ok` 为 false 时看各项的 `fix` |
| `parts list [关键词]` | 查元件库（名称、族、引脚顺序） |
| `parts show <型号>` | 引脚顺序、隐藏电源脚、0° 时各引脚相对位置和引出方向（规划布局用） |
| `parts fetch <型号>` | 库里没有时从 Multisim 数据库取（几秒钟），如 `LM555CN`、`74LS00N`、`UA741CD` |
| `parts harvest <.ms14或目录>` | 从用户自己的电路里采集元件 |
| `build spec.json [--preview x.png]` | 生成 .ms14 + 自检；`--preview` 同时导出预览图 |
| `preview x.ms14 x.png` | 用 Multisim 导出电路图（几秒） |
| `check x.ms14` | 自检：导线是否与网络一致、元件重叠、导线穿过元件、交叉数 |
| `inspect x.ms14` | 读出元件（含位置 pos）、网络、仪器面板设置（可读用户自己画的电路） |
| `sim x.ms14 [--nets a,b] --op / --ac 10,100k[,点数] --out b --in a --at 1k / --freq 1k / --tran 10m[,采样率] [--csv 目录] [--plot 图.svg] [--timeout 秒]` | Multisim 仿真取数；未指定测量网络时探测主图上有导线的非地网络 |
| `spice x.cir --cmd "tran 1u 10m" [--timeout 秒]` | 任意 SPICE 文本交给 Multisim 命令行引擎 |
| `raw x.raw [--csv x.csv] [--plot x.svg] [--max-points 2000]` | 离线解析文本 RAW；`spice` 同样支持这三个导出选项 |
| `verify x.ms14 requirements.json` | 按单频增益、截止频率、工作点或瞬态指标验收 |
| `batch projects.json --output 新目录` | 独立副本串行仿真，记录派发和完成状态 |
| `sweep x.ms14 --param R1 --values 1k,2k --output 新目录` | 扫描 R/C/L，或用 `--tolerance-pct` 枚举容差角点 |
| `compare expected.csv actual.csv [--atol 1e-6] [--rtol 0.01]` | 比较 CSV 或 RAW，默认不重采样 |
| `capture x.ms14 输出目录 [--keep-open]` | 真实截图：`<stem>_circuit.png`、`<stem>_XSC1.png` 等面板、`<stem>_screen.png` 整屏 |
| `set-sim-time x.ms14 20ms` | **原地修改**交互式仿真结束时间 |
| `decode / encode` | .ms14 ↔ XML（调试用） |

涉及波形、单频验收、扫描和批处理时，先读 `references/experiments.md`。用 `--freq` 取原生单频，`--ac --at` 是扫频插值。批量结果在各自的运行目录中，不能把容差角点范围当成所有可能工况的保证。

## 工作流程

1. **确认元件**：网表里用到的型号先 `parts list`/`parts show` 查；没有就 `parts fetch`。查引脚顺序和 `pin_xy`，决定写法和摆放方向。
2. **写 spec.json**（写法见 `references/spec.md`）：网表 + 每个元件的坐标/角度 + 接地符号位置 + 仪器预设 + sim_time。
3. **生成并看图**：`build spec.json --preview x.png`，打开预览图看布局。`problems` 非空说明连线错了，必须修；`warnings` 里的导线端点偏移或非正交线段需先复核；重叠、穿过元件、交叉多，改坐标重新生成，一般一两轮就够。
4. **取数**：`sim --ac` 用 `--out` 指定输出，算传递函数须同时给 `--in`（`ac.kind=transfer`，`gain` 为比值）；省略 `--in` 测得的是电压（`voltage`，`gain` 单位 V，dB 相对 1 V）。缺指定探针、分母为零或 `--at` 超出扫频范围时修正参数或电路后重跑。引用前核对 `warnings`、单位和理论值，不补造缺失指标。
5. **截图**：提醒用户别动鼠标键盘，再 `capture`。逐张看图：波形是否铺满一屏（`scope_coverage` 接近 1）、档位是否合适（波形占屏幕高度 1/3 以上、不削顶）。不满意就改 instruments 或 sim_time 重新 build、重新截。
6. **交付**：说明哪些图是 Multisim 截图、哪些数值来自 `sim`；`warnings` 没处理的要告诉用户。

## 已知限制

- 波特图仪和示波器的读数光标不能预设，截图上光标停在起点；具体频率、电压读数用 `sim` 的结果写进正文或图题。
- 多单元器件（LM324、74LS00 等）每个实例只用 A 单元；数字器件的 VCC/GND 是隐藏脚，默认接到 VCC/GND 网络（Multisim 默认理想数字电源，不用另接）。
- 布线是自动的，复杂电路仍可能绕线，靠调整坐标解决；`check` 的交叉数可作为调整目标。
- `parts fetch` 需要 Node.js 和 `electronics-workbench-decoder`（读数据库索引，首次约 10 秒）；COM 替换偶尔失败时，请用户在 Multisim 里放一个该元件、保存，再 `parts harvest`。

元件库机制见 `references/parts.md`；安装、数据目录和 `config.json` 见 `references/setup.md`。
