# 测量、验收与波形回归

以下示例中的 `msim` 指 `python <skill 目录>/scripts/msim.py`。示例里的文件名、网名、位号和目标值均为演示输入，不是实测结果。

除 `raw` 和 `compare` 外，本章命令都用 Multisim 真实仿真，输入 `.ms14` 文件名（不含扩展名）只能含英文、数字、下划线、短横线。

## 仿真取数 sim

```powershell
msim sim rc.ms14 --op --nets vcc,vout
msim sim rc.ms14 --freq 1k --in vin --out vout
msim sim rc.ms14 --ac 10,100k,100 --in vin --out vout --at 1k,2k --csv data --plot data/bode.svg
msim sim rc.ms14 --tran 10m,200k --nets vin,vout --csv data --plot data/wave.svg --max-points 1500
```

### 参数规则

- **分析类型**：`--op`（直流工作点）、`--ac 起始,终止[,每十倍频点数]`、`--freq 频率`（原生单频）、`--tran 时长[,采样率]` 至少选一种。`--op` 可与一种交流或瞬态分析组合在一次请求里完成；`--ac` 与 `--freq` 互斥。`--timeout` 是整个 COM 分析请求的超时秒数（默认 300）。
- **`--ac` 与 `--freq`**：
  - `--ac` 是对数扫频，每十倍频点数取 1..10000 的整数，默认 100；`起始 < 终止` 且都为正。`--at f1,f2` 只在 `--ac` 下可用，频率须落在请求的 `[起始, 终止]` 内，按对数频率插值、不外推（实际最后扫频点可能比请求的终止频率略低，超出实际范围会报错）。
  - `--freq` 直接调用 Multisim 单频 AC API，返回该频点实测值，不估算峰值或截止频率。验收某个频率的增益用 `--freq`，别用 `--at` 代替。
  - `--out` 只在 `--ac` 或 `--freq` 下使用；`--in` 和 `--at` 都必须搭配 `--out`。`--in` 与 `--out` 必须是不同的网络，且都不能是地（`0`/`gnd`）。
- **`--tran`**：时长为正数，采样率（Hz）可省，省略时按 `2000/时长` 请求（约 2000 个采样点）。采样率是采集请求，不是求解器固定步长。Multisim 14.2 可返回不含终点的等间隔采样（如 10 ms、200 kHz 得 2000 点，最后一点 9.995 ms）；工具按请求的采样网格逐点核对，统计和导出不补点。`--tran` 时长 × 采样率须小于约 100 万点；`--ac` 总间隔数也限约 100 万点以内。
- **`--nets` 与探针**：探针放在主图导线端点上，网络名统一转小写并去重；`0` 会跳过并写入 `warnings`。当 `--nets`、`--out`、`--in` 都没给时，自动探测主图上所有有导线的非地网络（不含子电路网络）。指定的网络没有导线、找不到放探针的位置、输入文件已带 `OutProbe` 探针、数据通道缺失或采样轴不符时都会报错，不会发布部分指标。不要拿已经带 CLI 专用 `OutProbe` 的工作副本当输入反复加探针。

### 返回 JSON 字段

`sim` 成功退出 0，返回对象含：

| 字段 | 何时存在 | 内容 |
|---|---|---|
| `outputs` | 总是 | `{网络: 探针输出名}`，如 `{"vout": "V(OutProbe)"}` |
| `op` | `--op` | `{网络: 直流电压(V)}` |
| `tran` | `--tran` | `{网络: {max, min, pp, mean, rms, period, freq}}`；统计在抽点前对全部采样计算，相邻点按线性插值、平均值和有效值按时间积分，周期由过均值上升沿估计（过零不足两对时 `period`/`freq` 为 `null`） |
| `ac` | `--ac` 或 `--freq` | 见下 |
| `csv` / `plot` | 指定 `--csv` / `--plot` | 写出的 CSV 路径字典 / SVG 路径 |
| `warnings` | 有警告时 | 如 `--nets 0` 跳过探针、未给 `--out`、交流输出全 0 等 |

`ac` 对象：

- 总有 `points`（频点数）。
- `--freq` 时有 `channels`：`{网络: {f, gain, dB, phase_deg}}`，`gain` 是该探针网络对地电压幅值（单位 V），`dB` 相对 1 V。
- 指定 `--out` 时：
  - `kind` 为 `"transfer"`（给了 `--in`，`gain` 为 `out/in` 幅值比，`dB = 20*log10(gain)`）或 `"voltage"`（省略 `--in`，`gain` 单位 V）。
  - `--freq` 时 `at` 是单元素列表，元素为 `{f, gain, dB, phase_deg}`（不输出 `peak`/`cutoff`）。
  - `--ac` 时有 `peak`（`{f, gain, dB}`，增益最大点）、`cutoff`（增益降到 **峰值 × 0.707（1/√2）** 的交点列表，每项 `{f, gain, dB, phase_deg}`，低通/高通通常各 1 个、带通 2 个）、`at`（`--at` 各频点插值结果，同结构）。`phase_deg` 单位为度（扫频摘要相位做了展开）。
  - 若输入网络在某分析点的幅值 ≤ 1e-12 V，无法算传递函数，直接报错（检查信号源是否写了 `AC 1`）。若省略 `--out`，只返回 `points`（`--freq` 时还返回 `kind: "voltage"` 和 `channels`）；`--ac` 省略 `--out` 时会附提示 `warnings`。

### CSV 与 SVG 导出

- **`sim --csv 目录`**：按分析类型写出 `op.csv`、`ac.csv`、`tran.csv`（同名覆盖；路径不能与输入 `.ms14` 或其它导出冲突）。列格式：
  - `op.csv`：首列 `index`（值为 0），后面每个探针网络一列电压。
  - `ac.csv`：首列 `freq`，每个探针网络两列 `<网络>_mag`（对地电压幅值 V）和 `<网络>_phase_deg`（相位度）。**即使画了传递函数 SVG，CSV 写的仍是各探针对地量，不是 `out/in` 比值**；要传递函数回归请用 `raw`/`spice` 的原始数据或自行换算。
  - `tran.csv`：首列 `time`，每个探针网络一列电压。
- **`sim --plot 文件.svg`**：只能配**单独**的 `--ac` 或 `--tran`（不能同时加 `--op` 或其它分析），且路径以 `.svg` 结尾。最多 8 条曲线（超了用 `--nets` 缩小范围）：`--ac` 画对数横轴、幅值 dB 和展开相位（指定 `--out` 时画传递函数或输出电压，并标注 `peak`、`-3 dB` 交点和 `--at` 频点；未指定 `--out` 时画各探针对地幅频/相频）；`--tran` 画时域电压。标注过密时减少 `--at` 频点或缩小扫频范围。SVG 是数据图，**不能代替仪器截图**。
- **`--max-points N`**（整数 N ≥ 2）：按采样序号等间隔抽点并保留首尾，只影响 CSV/SVG 导出，统计仍在全量数据上完成；默认不抽点写全量。窄脉冲可能在抽点后消失，验收和回归请用全量数据。

## 离线读取与 spice

```powershell
msim raw result.raw --csv full.csv --plot waveform.svg
msim spice rc.cir --cmd "tran 1u 10m" --timeout 120 --csv result.csv --plot result.svg
msim spice rc.cir --cmd "ac lin 101 1 100k" --csv ac.csv
```

- `raw` 完全不启动 Multisim，离线解析 **SPICE3 文本 RAW**：需为 UTF-8（可带 BOM）或 UTF-16（LE/BE BOM），含 `Plotname`、`No. Variables`、`No. Points`、`Flags: real` 或 `Flags: complex`（二选一）、`Variables:`、`Values:`。拒绝二进制、截断、重复变量/标签、`Flags` 缺失以及采样点序号不连续或跳点。
- `spice` 仍调用 Multisim 命令行引擎（`DoCommandLine`），只运行可信网表与命令。`--cmd` 可重复给多条命令，在引擎内按顺序执行后统一写出一份 `result.raw`；需要彼此独立的结果时建议分次运行。`--timeout` 是引擎等待秒数（默认 120，外层 COM 超时自动再加 60 秒）。网表标题行请以 `*` 开头，否则 Multisim 可能把第一行当器件。
- `spice` 成功时保留工作子目录，返回里的 `raw` 是绝对路径（`log` 字段为末尾日志摘要，最多 4000 字符）；用完可自行删除该 `work_dir\spice-*` 子目录。若引擎未生成 RAW 会报错并附日志。
- `raw` 和 `spice` 的 `--csv` 接 **CSV 文件路径**（须 `.csv` 后缀），`--plot` 接 **SVG 文件路径**（须 `.svg` 后缀），不能与输入文件或彼此冲突。
- 变量命名：Multisim 14.2 若以 `n1`、`n2` 等临时编号保存变量，且第 4 列是 `time`、`frequency` 或 `v(...)`/`i(...)` 标签，会优先采用该小写标签作向量名。
- 输出 JSON：除 `raw`/`log` 等字段外，返回 `vectors`（`{向量名: {points, first, last}}` 摘要，非全量数组）和 `exported_points`（实际导出点数）；指定导出时另有 `csv`、`plot` 路径。
- `raw`/`spice` 的 CSV：首个向量若是 `time`/`frequency`/`freq` 则保持为单列实轴，其余复数列拆成 `<名>_real` 和 `<名>_imag` 两列（实数列原名保留）。`--plot` 要求至少两个严格递增的实数横轴点和 1..8 个信号列；横轴名为 `frequency` 或 `freq` 时画对数频率轴的 dB 幅值（`20*log10|v|`）与展开相位，非频率轴画时域/实值曲线（复数信号在非频率轴上不能画 SVG，请导 CSV）。

## 波形比较 compare

```powershell
msim compare baseline.raw result.raw --atol 1e-6 --rtol 0.01
msim compare first/tran.csv second/tran.csv --resample --atol 1e-4
```

`compare` 不启动 Multisim。输入文件按扩展名识别：后缀为 `.raw`（不区分大小写）按 RAW 读，其余按 CSV 读（UTF-8 可带 BOM，首行表头，首列为横轴、其余为同名数值通道，数据须有限且横轴严格递增）。

- **对齐前提**：两份文件的横轴**列名**和所有通道**列名集合**必须一致。例如 `sim --csv` 的交流横轴叫 `freq`，而 RAW 的交流横轴通常叫 `frequency`，直接 `compare` 会因轴名不同报错，需先改名统一。比较 `sim` 与 `spice` 的交流结果也要注意 `sim` CSV 导出的是幅值/相位而 RAW 常是实部/虚部或复数。
- **相量与单位**：对比相同工况、相同量纲和相同导出方式的文件。CSV 只含实数列；比较交流复数相量请直接用两份 `.raw`（`compare` 对复数按相量之差 `|a - b|` 判定）。工具不推断 CSV 单位或相位周期。
- **判据**：逐点判定 `|actual - expected| ≤ atol + rtol × |expected|`。默认 `atol = 1e-9`、`rtol = 0`（容差须为非负有限数）。采样轴不同默认报错；显式加 `--resample` 才把实际值线性插值到基准轴上（不外推，基准范围超出实际覆盖范围时报错）。
- **返回与退出码**：返回 `{"ok": bool, "axis": 轴名, "points": 点数, "atol": ..., "rtol": ..., "resampled": bool, "channels": {通道: {"ok": bool, "max_error": 最大误差, "worst_at": 误差最大处横轴值}}}`。全部通过退出 0；有任一通道不通过 `ok: false` 并退出 2（仍输出完整报告）；输入格式不符等异常退出 1。

## 指标验收 verify

```powershell
msim verify amplifier.ms14 requirements.json --csv measurements --timeout 300
```

`requirements.json` 为 UTF-8 JSON，最大 1 MiB，不允许重复键。顶层必须是非空对象，且只能包含 `ac`、`op`、`tran` 三个键中的一个或多个，每个出现的对象也必须非空。`--csv` 接输出目录（可选），把各分析的 CSV 写到该目录。

```json
{
  "ac": {"input": "vin", "output": "vout", "frequency": "1k", "gain": 10, "tolerance_pct": 5},
  "op": {"bias": {"min": 2.4, "max": 2.6}},
  "tran": {"duration": "20m", "rate": "200k", "output": "vout", "metric": "pp", "min": 1.8, "max": 2.2}
}
```

- **`ac`**（一次验收只能选单频或截止频率两种形式之一，`input`、`output`、`tolerance_pct` 三种形式都要给，输入输出必须是不同的非地网络）：
  - 单频增益：`{"input":"vin","output":"vout","frequency":"1k","gain":10,"tolerance_pct":5}`。`gain` 为正的线性倍数（不是 dB），内部走 `--freq` 原生单频。`tolerance_pct` 必填，`0 ≤ tolerance_pct < 100`。
  - 截止频率：把上面 `ac` 换成：
    ```json
    {"input":"vin","output":"vout","start":10,"stop":"100k","points":100,"cutoff":"1.59k","index":0,"tolerance_pct":5}
    ```
    `start`/`stop` 为正频率且 `start < stop`；`points` 是**每十倍频点数**（默认 100）；`index` 为按频率递增排列的交点序号（默认 0；带通上限交点常取 1）。`cutoff` 目标频率为正，`tolerance_pct` 规则同上。缺少对应交点时算未通过，不算异常。
- **`op`**：`{"<网络>": {"min": 下界, "max": 上界}}`，可写多个网络；每个网络至少给一个边界，边界包含等号。只支持 `min`/`max` 两个键，不支持 `tolerance_pct`。不能验收地线 `0`。
- **`tran`**：`duration`（时长，必填）、`output`（网络，必填）、`metric`（**必填**，取 `min`/`max`/`pp`/`mean`/`rms`/`freq`/`period` 之一）、`min`/`max` 至少一个；`rate`（采样率）可省，规则同 `sim --tran`。统计范围是整个测量窗口（包含启动阶段），不做稳态窗口裁剪。

**输出与退出码**：返回 `{"ok": 全部通过, "checks": [...], "measurements": <完整 sim 返回>}`。`checks` 每项含 `metric`（指标路径，如 `ac.at.0.gain`、`ac.cutoff.0.f`、`op.bias`、`tran.vout.pp`）、`actual`（实测值，未取得为 `null`）、`min`、`max`、`ok`；`ac` 项另含 `target` 和 `error_pct`（相对误差百分比），未取得实测值时附 `reason: "未取得所需指标"`。

- 退出 0：全部指标达标（`ok: true`）。
- 退出 2 且 `ok: false`（无顶层 `code`）：指标未达标，报告照常输出。参数解析错误同样退出 2，但 JSON 是 `{"ok": false, "code": "USAGE", ...}`，注意区分。
- 退出 1：执行失败（探针缺失、仿真异常、配置非法等），无合格结论。

## 批量与扫描 batch / sweep

```powershell
msim batch projects.json --output run-a --timeout 300
msim sweep rc.ms14 --param R1 --values 1k,2k,5k,10k --output sweep-a --ac 10,100k --in vin --out vout
msim sweep rc.ms14 --param R1,C1 --tolerance-pct 5,10 --requirements limits.json --output corners-a
```

`projects.json` 与 `requirements` 文件同为 UTF-8 JSON、最大 1 MiB、不允许重复键。清单是 1..1024 项的数组，每项为路径字符串（相对清单所在目录解析，也可写绝对路径；同一工程不能重复列出，按设备+inode 或解析路径判重）或对象。字符串项默认做直流工作点；对象项必须含 `"path"`，其余可用键与 `sim` 参数同名、不带双横线：`op`、`ac`、`freq`、`tran`、`in`、`out`、`at`、`nets`（可选 `op: true/false`，未指定任何分析时默认 `op`）。**对象项不接受 `csv`、`plot`、`max_points`、`timeout` 等键**（超时只用命令行 `--timeout`）。

```json
[
  "bias.ms14",
  {"path": "rc.ms14", "nets": ["vin", "vout"], "tran": "10m,200k"},
  {"path": "filter.ms14", "ac": "10,100k,50", "in": "vin", "out": "vout", "at": "1k"}
]
```

- **`sweep` 对象范围**：只接受主图上唯一的原生虚拟 R/C/L 位号（`RESISTOR_VIRTUAL`/`CAPACITOR_VIRTUAL`/`INDUCTOR_VIRTUAL`），位号不能重复。
  - `--values v1,v2,...`：只扫一个元件，最多 256 个互不重复的正数。
  - `--tolerance-pct p` 或 `p1,p2,...`：最多 8 个元件；百分比在 0 到 100 之间（不含 0 和 100），可共用一个百分比或按 `--param` 位号顺序逐一给出。运行顺序为名义值一次 + 所有元件上下限的全组合，共 **`1 + 2^N` 次**运行（`N` 为元件数，如 2 个元件共 5 次、8 个元件共 257 次）。这是角点包络不是蒙特卡洛，不保证中间工况不会更差。
- **sweep 的分析/验收**：不给 `--requirements` 时用 `--op`/`--ac`/`--freq`/`--tran` 等仿真选项（未给分析选项默认工作点）；给 `--requirements` 时改为在每个工况上按 `verify` 规则验收（JSON 格式同上），**`--requirements` 不能与 `--ac`/`--freq`/`--tran`/`--op` 等仿真选项混用**。指标未达标仍会继续下一个工况；发生执行异常则整个任务中止（已完成的报告保留在磁盘）。
- **副本与目录约束**：只复制提交任务时的原文件字节快照（运行中若源文件 SHA-256 变化会中止），在副本上改值并回读校验一致后才仿真；`sim`/`verify` 内部另用临时探针副本。`--output` 目录**必须尚不存在**（`mkdir(exist_ok=False)`，已存在即报错），每次运行换一个新目录。批处理最多 1024 个工程、单文件 64 MiB，总输入字节数或扫描副本总字节数不超过 1 GiB。输入 `.ms14` 文件名须为 ASCII 安全字符。只复制 `.ms14` 本身，不复制外部相对路径依赖。
- **结果文件**：
  - 每个 `run-0001/` 等目录含工程副本、`result.json` 和各分析 CSV（`op.csv`/`ac.csv`/`tran.csv`）。
  - 总报告 `summary.json`：`{"ok": 全部 ok, "completed": 完成次数, "output": 目录, "runs": [...]}`；`runs` 每项含 `run`（序号）、`ok`、`parameters`（改值参数）、`source`（原工程路径）、`result`（`result.json` 路径），有验收时附 `checks`。
  - **仅 `sweep`** 额外生成 `summary.csv`（列 `run`、`ok`、`param.<位号>`、`result.<指标路径>`）和 `summary.json` 里的 `ranges`（各指标的 `{"min", "max", "count"}`；`count` 可能小于总工况数，因为未测得的 `null` 指标不计入）。交流指标路径如 `ac.<探针名>.gain`、`ac.<探针名>.phase_deg`、`peak.gain`、`peak.f`、`cutoff.0.Hz`、`gain@1000Hz` 等（`dB` 不在扫描汇总列里，见 `result.json`）。各工况的截止频率按序号记录，不代表同一物理模式；`ranges` 与 `summary.csv` 只在扫描（`--values` 和 `--tolerance-pct` 均可）时生成；`batch` 不改参数，没有 `summary.csv` 和 `ranges`。
- **journal.jsonl**：只增不改的执行流水。派发前写 `intent`（含 `run`、源路径、`sha256`、`parameters`、`request`），结果落盘后写 `measured`；异常中止前写 `unconfirmed` 并抛出异常；全部正常结束后写 `finished`。遇到 `unconfirmed` 或孤立的 `intent`，先去 Multisim 核查最后一次仿真是否已执行；工具不会自动重放，也不在原目录续跑。输出目录含原理图和测试数据，注意按项目要求保管。
