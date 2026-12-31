# spec.json 写法

`build spec.json` 读取一个 UTF-8 JSON 文件（可带 BOM），生成 `.ms14` 并立即做离线自检。

```json
{
  "netlist": "* RC 方波响应\nV1 vin 0 PULSE(0 2 0 1u 1u 1m 2m)\nR1 vin vout 1k\nC1 vout 0 0.1u\nXSC1 vin vout 0 nc1 0 nc2 OSCILLOSCOPE\n",
  "output": "D:/work/multisim/rc_step.ms14",
  "layout": {"V1": [100, 260], "R1": [250, 180], "C1": [400, 260, 90],
             "XSC1": [560, 140], "GND": [[100, 350], [400, 350], [610, 230]]},
  "instruments": {"XSC1": {"timebase": "500us", "a_scale": "1V", "b_scale": "1V", "trigger": "none"}},
  "sim_time": "100ms"
}
```

## 顶层字段

| 字段 | 说明 |
|---|---|
| netlist | 必填，非空字符串，写法见下 |
| output | 必填，非空 `.ms14` 输出路径；文件名（不含扩展名）只能含英文、数字、下划线、短横线 |
| layout | 可选对象，`{"位号": [x, y] 或 [x, y, 角度], "GND": [[x, y], ...]}` |
| instruments | 可选对象，仪器面板预设 `{仪器位号: {键: 值}}`，见下 |
| sim_time | 可选，交互式仿真结束时间（如 `"100ms"` 或秒数值字符串 `"0.1"`）；有示波器时默认 20 屏 |
| net_names | 可选，是否显示网络名标签，默认 false |
| colors | 可选对象，网络名 → 导线颜色 `{"vout": "blue"}`（支持 red/blue/green/magenta/orange/black，不区分大小写）；示波器 B 通道所接网络默认蓝色，波形颜色跟随导线 |
| sheet | 可选，`[宽, 高]`（英寸，内部乘 96 换算）；省略时按电路范围收紧，让 F7 缩放后电路占满窗口 |
| models | 可选对象，`{"型号或内部模型名": ".model/.subckt 文本"}`，覆盖库元件模型卡；网表里的 `.model`/`.subckt` 也可覆盖，`spec.models` 优先 |

顶层必须是 JSON 对象。`layout`、`instruments`、`colors`、`models` 省略即可，提供时必须是对象（不能填 `null`）；`instruments` 里每个仪器的值也必须是对象。

## 网表

一行一个实例，位号首字母决定类型；位号不能重复（不区分大小写）。网络名不区分大小写（统一转小写），`0` 和 `gnd` 都是地。

- 注释：`*` 开头的整行注释，`;` 之后为行内注释；`+` 开头的行续接到上一行；`.end` 等其它 `.` 开头的命令忽略。
- `.subckt 名称 ... .ends` 块只作为子电路模型定义收集，块内实例不会摆到原理图上；没写 `.ends` 收尾会报错。
- 严格校验：数值后的多余参数、`SIN` 与 `PULSE` 混写、电流源写非 DC 波形、仪器行残缺的 `名称=值`、命名引脚重复连接、未知引脚名、元件库不存在的型号都会直接报错。未在 `layout` 给坐标的元件会自动排布并写入 `warnings`（建议显式给全坐标以便复现）。

| 器件 | 写法 | 引脚顺序 / 备注 |
|---|---|---|
| 电阻/电容/电感 | `R1 a b 1k`、`C1 a b 0.1u`、`L1 a b 10m` | 数值支持 `k/m/u/n/p/meg` 等词头；末尾可再写一个库元件型号换非默认件（如电解电容 `CAP_ELECTROLIT_VIRTUAL`），最多一个 |
| 交互式电位器 | `POT RV1 top wiper 0 10k 60` | 位号后依次为端 1、滑片、端 3、总阻值、可选百分比（0..100，默认 50）。百分比从端 1 朝端 3 计；例如端 1 接 8 V、端 3 接地，25% 时空载滑片约 6 V。布局键为 `RV1`。需库里有 `POTENTIOMETER_VIRTUAL`（默认 `parts init` 会采集；没有时可从本机 `PowerSupply.ms14` 用 `parts harvest` 采集） |
| 直流电压源 | `V1 vcc 0 DC 12`（或简写 `V1 vcc 0 12`） | 第一个节点是正极；加 `AC 1` 可作交流分析源（如 `V1 vcc 0 DC 12 AC 1`） |
| 正弦源 | `V1 vin 0 DC 0 AC 1 SIN(0 1 1k)` | `SIN(偏置 峰值 频率 [延时 [阻尼 [相位]]])` 支持 3..6 个参数（空格或逗号分隔）；`DC`、`AC`、`SIN` 顺序不限。做交流分析/波特图必须带 `AC 1`（`AC` 后可加相位度数，如 `AC 1 90`） |
| 脉冲/方波源 | `V1 vin 0 PULSE(0 2 0 1u 1u 1m 2m)` | `PULSE(低 高 延时 上升 下降 脉宽 周期)` 固定 7 个参数；同样可加 `DC 0` / `AC 1` |
| 直流电流源 | `I1 a b DC 1m` | **仅支持 DC**；两个节点按库元件模板的 `pins` 顺序连接（极性方向可先用小电路 `sim --op` 核对） |
| 二极管 | `D1 a k 1N4148` | 位置写法按模板 `pins` 顺序（通常阳极、阴极） |
| 三极管 | `Q1 c b e 2N3904` | 集电极、基极、发射极（以 `parts show` 的 `pins` 为准） |
| 结型场效应管 | `J1 d g s <型号>` | 漏、栅、源（以 `parts show` 的 `pins` 为准） |
| MOS 管 | `M1 d g s b <型号>` | 漏、栅、源、衬底 4 个节点（以 `parts show` 的 `pins` 为准） |
| 库元件（位置写法） | `XU1 inp inn vp vn out LM324AJ` | 按 `parts show` 的 `pins` 顺序；`X` 后接字母的非仪器位号去掉前导 `X`（`XU1` 显示为 `U1`，多单元带单元后缀如 `U1A`）。节点数多于引脚数报错，少于引脚数时其余引脚用默认连接 |
| 库元件（引脚名写法） | `U1 LM555CN GND=0 TRI=thr OUT=out RST=vcc CON=con THR=thr DIS=dis VCC=vcc` | 位号以 `X` 或 `U` 开头（`LED` 开头见下）；`引脚=网络` 中的引脚名区分大小写，必须在 `pins` 或 `hidden_pins` 中。引脚多或要改隐藏电源脚（如 `VCC=vcc5`）时优先用这种 |
| LED（库元件写法） | `LED1 a k <库元件型号>` | 位号以 `LED` 开头时不走 `D` 二极管简写，而按库元件解析（位置写法或引脚名写法均可）；型号先用 `parts list LED` 查或 `parts fetch` 入库 |
| 示波器 | `XSC1 <A+> <B+> <A-> <T+> <B-> <T-> OSCILLOSCOPE` | 端口顺序即 `1,2,4,3,5,6`。A-、B- 通常接 0；外触发不用时写只出现一次的占位网络名（nc1、nc2）。关键字别名：`SCOPE`、`OSC` |
| 函数发生器 | `XFG1 <+> <COM> <-> FGEN WAVE=SQUARE FREQ=1k AMPLITUDE=2 OFFSET=0 DUTY=50` | 端口顺序 `1,2,3` = `+`、`COM`、`-`，COM 接地。支持网表参数：`WAVE`（`SINE`/`TRIANGLE`/`SQUARE`，默认 `SINE`）、`FREQ`（默认 `1k`）、`AMPLITUDE`（峰值，默认 `1`）、`OFFSET`（默认 `0`）、`DUTY`（占空比 %，默认 `50`）、`RISE`（上升时间，默认 `10n`）。关键字别名：`FUNCTION_GENERATOR`、`XFG` |
| 波特图仪 | `XBP1 <IN+> <IN-> <OUT+> <OUT-> BODE` | 端口顺序 `1..4` = `IN+`、`IN-`、`OUT+`、`OUT-`；IN-、OUT- 通常接 0。电路里要有带 `AC` 的信号源，且 `f_start`/`f_stop` 在 `instruments` 里设。关键字别名：`BODE_PLOTTER`、`XBP` |
| 万用表 | `XMM1 <+> <-> MULTIMETER` | 端口顺序 `1,2` = `+`、`-`。关键字别名：`MULMETER`、`DMM` |

仪器位号必须分别以 `XSC`、`XFG`、`XBP`、`XMM` 开头（工具按前缀识别虚拟仪器），且行尾带对应关键字。**只有函数发生器支持网表行尾的 `名称=值` 参数**；示波器、波特图仪、万用表若在网表行尾写 `名称=值` 会报“不支持的网表仪器参数”，它们的面板参数一律写在 `spec.instruments` 里。

自定义模型：网表里直接写 `.model 型号 类型(参数)` 或多行 `.subckt 型号 ... .ends`，或用顶层 `models` 对象。键不区分大小写，可写库元件型号名（如 `LM324AJ`）或元件内部模型名（`parts show` 返回的 `model` 字段，如 LM324AJ 的内部模型 `LM158_4`），查找时先按内部模型名再按元件型号名匹配。生成时会自动把模型卡里的 `.SUBCKT`/`.MODEL` 名称改成该实例的新模型名，所以 `models`/网表 `.subckt` 里的名字写型号名即可，但 `.subckt` 的引脚顺序必须与被替换模型卡的引脚顺序一致（`parts show` 的 `template` 可核对）。没用到的 `models` 键会以警告写入 `warnings`。

## 布局

坐标单位约 1/96 英寸，Multisim 网格是 9，生成时引脚会自动吸附到网格。坐标写的是**元件引脚外接矩形的中心**（`parts show` 的 `pin_xy` 也是相对这个中心的 0° 坐标）。

`layout` 的键：写位号即可（`XU1` 或 `U1` 都能匹配；接地符号固定用 `"GND"`，值为 `[[x, y], ...]` 列表）。电路接了地（任一网络为 `0`/`gnd`）就必须提供非空的 `layout.GND`，否则报错；每个接地位置会放一个接地符号并自动就近连接到地网络。

- **角度按屏幕顺时针**，取 `int(角度) % 360`，建议只用 `0/90/180/270`。两端元件（电阻、电容、电感、二极管）0° 横放、第一个节点在**左**；90° 竖放、第一个节点在**上**；180° 在右；270° 在下。并联到地的元件一般写 90（上端接信号、下端接地）。
- 电压源、电流源本身是竖的，0° 时第一个节点（正极/参考端）在上，一般不用转。
- 多引脚器件先 `parts show` 看 `pin_xy`（格式如 `"(81, 0) 向右"`，括号内是相对中心的偏移和引出方向）和 `body`（本体范围，不含名称标签）：例如 LM555CN 的 VCC 在上、GND 在下、OUT 在右，其余在左；运放的同相/反相输入在左、输出在右。
- 信号从左到右；相邻元件引脚中心间距建议 ≥ 120，留出布线通道；离图纸左、上边建议 ≥ 100。
- 示波器、波特图仪的引脚在符号底部，本体向上伸出约 60（再往上是名称标签）：中心 y ≥ 120，放在电路右上方，A/B 引线尽量短。各元件本体范围以 `parts show` 的 `body` 为准。
- 每个接地引脚正下方约 90 放一个接地符号，地线就不用绕来绕去；多个接地符号各自就近连接。
- 想让导线笔直，就让相连的引脚 x 或 y 对齐（串联元件同一 y，竖放并联元件与上方节点同一 x）。
- 生成后看 `--preview` 图和返回的 `warnings`：导线穿过元件、元件重叠、超出图纸、交叉多就挪坐标；`problems`（连线与预期网络不一致）必须为空。

## 仪器面板预设 instruments

键为电路中仪器的位号（与网表位号一致；写了电路里不存在的仪器会报错）。下面按仪器类型列出支持的键，**写其它键或非法枚举值会直接报错**。`show` 对四种仪器都有效：运行时是否自动弹出面板，默认示波器、波特图仪、万用表为 true，函数发生器为 false。

函数发生器（XFG）和万用表（XMM）在 `instruments` 里**只能设 `show`**（函数发生器的波形、频率、幅值等在网表 `名称=值` 里设）。

| 示波器（XSC）键 | 含义 | 例 |
|---|---|---|
| timebase | 时基 s/div（不填时默认按 1ms/div 写入） | `"500us"` |
| a_scale / b_scale | 刻度 V/div | `"1V"`、`"10mV"` |
| a_offset / b_offset / x_offset | Y/X 位移（格，数值） | `-2` |
| a_coupling / b_coupling | `dc` / `ac` / `gnd` | `"ac"` |
| trigger | `none` / `normal` / `single` / `auto` | 截图求稳可用 `none` |
| trigger_source | `a` / `b` / `ext` | `"a"` |
| trigger_edge | `rising` / `falling` | `"rising"` |
| trigger_level | 触发电平（V） | `0.5` |

| 波特图仪（XBP）键 | 含义 | 例 |
|---|---|---|
| mode | `magnitude`（幅频）/ `phase`（相频） | `"magnitude"` |
| horizontal / vertical | `log` / `lin`（相位相频时 vertical 通常配 `lin`） | `"log"` |
| f_start / f_stop | 频率范围 | `"10Hz"`、`"100kHz"` |
| db_min / db_max | 垂直范围（`vertical` 为 `log` 时，dB） | `-40`、`5` |
| lin_min / lin_max | 垂直范围（`vertical` 为 `lin` 时，倍数） | `0`、`1` |
| phase_min / phase_max | 相位范围（度，`mode` 为 `phase` 时） | `-90`、`90` |
| points | 频率分辨率点数（整数） | `100` |

幅频和相频要分别截图时，生成两个文件（如 `xx_mag.ms14`、`xx_phase.ms14`，`mode` 分别为 `magnitude` 和 `phase`），各截一次。

**sim_time**：交互式仿真在这个时刻自动停止，示波器停在最后一屏。建议取一屏时长（10 × 时基）的整数倍，且长于电路进入稳态的时间（≥ 5τ，或耦合电容充电完成）。不写 `sim_time` 且有示波器时默认为第一只示波器时基的 20 屏（未写 `timebase` 时按 1 ms/div 即 200 ms 算）。示波器覆盖率不足（< 0.9）时，`capture` 会在工作副本自动微调结束时间再跑一次（原文件不变）。

用 `sim`/`verify` 等命令对生成的 `.ms14` 取数时，参数约束、返回 JSON 字段和 CSV/SVG 格式见 [experiments.md](experiments.md)。
