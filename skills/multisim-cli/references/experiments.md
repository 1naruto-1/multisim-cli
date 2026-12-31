# 测量、验收与波形回归

以下示例中的 `msim` 指 `python <skill 目录>/scripts/msim.py`。文件名里的数字、网名、位号和目标值均为演示输入，不是实测结果。

## 原生单频、扫频与瞬态

```powershell
msim sim rc.ms14 --freq 1k --in vin --out vout
msim sim rc.ms14 --ac 10,100k,100 --in vin --out vout --at 1k,2k --csv data --plot data/bode.svg
msim sim rc.ms14 --tran 10m,200k --nets vin,vout --csv data --plot data/wave.svg --max-points 1500
```

- `--freq` 直接测量一个频点，不估算峰值或截止频率。需要验收某个频率的增益时用它，别用 `--at` 替代。
- `--ac` 是对数扫频，每十倍频 1..10000 点，默认 100；`--at` 按对数频率插值，不外推。两种交流模式互斥，`--in` 和 `--out` 必须是不同网络。有 `--in` 时 `gain` 为幅值比，否则单位为 V；相位单位度。
- `--tran` 单位为秒和 Hz，采样率是采集请求，不是求解器固定步长。Multisim 14.2 可返回不含终点的等间隔采样，例如 10 ms、200 kHz 得到 2000 点，最后一点在 9.995 ms。此时按请求的采样网格逐点核对，统计和导出不补点。扫频和瞬态各限约 100 万点。
- `sim --csv` 接目录，按分析类型写 `op.csv`、`ac.csv`、`tran.csv`；交流 CSV 是探针对地电压幅值和相位，即使 SVG 画的是传递函数也不改变。导出同名文件会替换旧结果。
- `--plot` 只配单独的扫频或瞬态分析。最多 8 条曲线，交流用对数横轴、幅值 dB 和展开相位，指定输出后标注峰值、-3 dB 交点和查询频率。标注过密时减少 `--at` 频点或缩小扫频范围。电压用 1 V 为参考。SVG 是数据图，**不能代替仪器截图**。
- `--max-points N`（N ≥ 2）按采样序号等间隔抽取并保留首尾，只影响 CSV/SVG，统计在抽点前完成。窄脉冲可能在抽点后消失，验收和回归请保留全量数据。
- 同一次请求所需的所有探针都必须存在。不能安全放置时，缩小 `--nets` 范围、检查几何告警或调整电路。不要复用已经带有 CLI 专用 OutProbe 前缀的工作副本。

## 离线读取与回归

```powershell
msim raw result.raw --csv full.csv --plot waveform.svg
msim spice rc.cir --cmd "tran 1u 10m" --csv result.csv --plot result.svg
msim compare baseline.raw result.raw --atol 1e-6 --rtol 0.01
msim compare first/tran.csv second/tran.csv --resample --atol 1e-4
```

- `raw` 和 `compare` 都不启动 Multisim。`spice` 仍使用真实引擎，只运行可信的网表与命令。`spice` 的网表标题行请以 `*` 开头，否则 Multisim 可能将标题当作器件。RAW 需是单份 SPICE3 文本（UTF-8 或 UTF-16），包含 Plotname、No. Variables、No. Points、Variables、Values。拒绝二进制、截断、重复变量和采样序号跳跃。
- `raw` 与 `spice` 的 `--csv` 接文件路径。Multisim 14.2 若以 `n1`、`n2` 等临时编号保存变量，优先使用第四列的时间、频率、电压和电流标签（小写）。时间和频率轴保持单列，其余复数列分为 `_real` 和 `_imag`；JSON 默认只列各向量点数及首尾值。绘图需要首列是递增实轴，且至少一个信号列。频率轴名为 frequency 或 freq。
- 对比相同工况下、相同量纲及相同导出方式的两份文件。CSV 首列是采样轴，后面是同名数值通道；比较 AC 的复数相量时优先用两份原始 RAW。比较不推断 CSV 中的单位或相位周期。
- 逐点判定 `|actual - expected| ≤ atol + rtol × |expected|`。默认绝对容差 1e-9、相对容差 0。采样轴不同默认拒绝；显式 `--resample` 才会把实际值线性插值到基准轴，不外推。回归不通过时看每个通道的 `max_error` 与 `worst_at`。

## 指标验收

```powershell
msim verify amplifier.ms14 requirements.json --csv measurements
```

验收要求与批处理清单均为 UTF-8 JSON，最大 1 MiB，不允许重复键。`requirements.json` 至少包含以下一个对象；同一文件里可同时检查三个分析类型。只写实际需要的指标。

```json
{
  "ac": {"input":"vin","output":"vout","frequency":"1k","gain":10,"tolerance_pct":5},
  "op": {"bias":{"min":2.4,"max":2.6}},
  "tran": {"duration":"20m","rate":"200k","output":"vout","metric":"pp","min":1.8,"max":2.2}
}
```

- 增益目标是正的线性倍数，不是 dB。输入、输出必须是不同的非地网络。若验收 -3 dB 截止频率，将上面的 `ac` 换为以下形式：
  ```json
  {"input":"vin","output":"vout","start":10,"stop":"100k","points":100,"cutoff":"1.59k","index":0,"tolerance_pct":5}
  ```
  `index` 是按频率递增排列的交点序号，默认 0，带通上限可选 1。目标误差百分比 `0 ≤ tolerance_pct < 100`。
- `op` 逐网络指定电压上下限。`tran` 选一个网络和 `min/max/pp/mean/rms/freq/period` 之一，默认整个测量窗口（包括启动阶段）；`rate` 可省略。两者都至少写一个边界，边界包含等号。
- 每项在 `checks` 中记录实测值和范围，缺少交点或周期不能算通过。返回码 0 表示通过；2 表示未达标，仍有报告；1 表示执行失败，无合格结论。参数解析错误也返回 2，此时是 `code: USAGE`，不是指标报告。

## 批量与扫描

```powershell
msim batch projects.json --output run-a
msim sweep rc.ms14 --param R1 --values 1k,2k,5k,10k --output sweep-a --ac 10,100k --in vin --out vout
msim sweep rc.ms14 --param R1,C1 --tolerance-pct 5,10 --requirements limits.json --output corners-a
```

`projects.json` 是独立已保存工程的列表，路径相对清单所在目录；同一文件只列一次。字符串项默认做工作点；对象项可用与 sim 同名、不带双横线的字段。

```json
[
  "bias.ms14",
  {"path":"rc.ms14","nets":["vin","vout"],"tran":"10m,200k"},
  {"path":"filter.ms14","ac":"10,100k,50","in":"vin","out":"vout","at":"1k"}
]
```

- `sweep` 仅接受主图上唯一的原生虚拟 R/C/L 位号。数值扫描限一个元件、最多 256 个不重复正值；容差分析限 8 个元件，按名义值运行一次，再运行所有上下限组合。可共用一个百分比，也可按位号逐一给出，均为 0 到 100 之间的数（不含两端）。不是蒙特卡洛，也不保证中间工况不会更差。
- 扫描使用 sim 选项，未指定分析时默认工作点。也可以用 `--requirements` 替代分析选项，在每个工况上验收；此时输入为与 verify 相同的 JSON。指标未达标仍会继续下一个工况，执行异常则停止。每项 `--timeout` 是单次 COM 的超时秒数。
- 仅用原文件快照，改值后保存并回读副本，再用临时副本放探针。每次必须使用**新的**输出目录。批处理最多 1024 个工程、单文件 64 MiB，总输入或扫描副本不超过 1 GiB。仅适用于独立电路，不会复制外部相对路径依赖。
- 每个 `run-0001/` 等目录包含工程副本、各分析 CSV 和 `result.json`。总报告见 `summary.json`；扫描另有 `summary.csv` 和各指标的 `ranges`，注意 `count` 可能小于总工况数。各工况的截止频率按序号记录，不代表同一物理模式。
- `journal.jsonl` 在派发前记录 `intent`、源文件 SHA-256 和请求，落盘后记 `measured`。遇到 `unconfirmed` 或孤立的 `intent`，先检查最后一次仿真是否已执行；不自动重放，不在原目录续跑。目录中含原理图和测试数据，应按项目保密要求保管。
