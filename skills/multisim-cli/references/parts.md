# 元件库与 `parts` 命令

## 元件库是什么

Multisim 的 `.ms14` 里，一个元件由一组互相关联的对象组成：电气元件（`CiComponent`，含 SPICE 模板和参数表）、各端口（`CiPort`）、引用的模型（`CiModel`）、原理图符号（`CIITSymbolComp`），虚拟仪器还有面板状态，多单元器件还有 `RefDes` 记录。`parts` 把这些对象从现成的 `.ms14` 里整组取出来存成模板；生成电路时整组复制、重映射 `CiID`、改位号和数值、接到网络上。

所以**任何在 `.ms14` 里出现过的元件都能采集复用**，仿真用的也是元件自带的真实模型（如 LM324AJ 会饱和、555 用真实宏模型），不是理想近似。

库默认在 `<数据目录>\parts\`（路径由 `config.json` 的 `library_dir` 决定；数据目录见 `setup.md`）：

- `index.json`：顶层对象 `{型号: 信息}`。每项含 `family`（族）、`kind`（`instrument` 或其它）、`model`（内部模型名）、`prefix`（位号前缀）、`pins`（位置写法引脚顺序）、`hidden_pins`（隐藏脚名 → 默认网络）、`sections`（单元数）、`template`（SPICE 模板摘要）、`source`（来源）、`file`（对应 XML 模板文件名）。
- `<名称>.xml`：单个元件模板。纯 ASCII 安全名称（≤120 字符、非 Windows 保留设备名）直接用 `<名称>.xml`；含特殊字符、保留名或文件名冲突时，用 `<净化名>_<哈希10位>.xml`（再冲突加 `_2` 等序号）。因此 `X/Y` 和 `X_Y` 这类净化后同名的元件不会互相覆盖文件；索引里旧的 `file` 路径照常读取。型号查找**不区分大小写**。
- `_struct\`：结构模板——空白电路壳 `shell.xml`、结点/网络名/导线/外部引脚/结点互连模板、电压探针模板（元件/符号/仪器）和 `simstate.txt` 共 12 个必需文件（`doctor` 的 `library` 检查会核对齐全且 `index.json` 非空）。
- `db_index.json`：Multisim 主元件库的 `{元件名: [组, 族]}` 索引，供 `parts fetch` 查分组和族。

## `parts` 子命令速查

入口均为 `python <skill 目录>/scripts/msim.py parts ...`：

| 子命令 | 作用与返回要点 |
|---|---|
| `parts init` | 用本机 Multisim 新建空白电路提取 `_struct\` 结构模板，并从官方示例采集元件（约 230 种，偏好的基础件实例优先）。需 COM。返回 `{"library": 路径, "added": 新增数量, "failed": [...]}` |
| `parts list [关键词]` | 按型号或族名子串匹配（不区分大小写）。返回 `{"count": n, "parts": ["型号  [族]  引脚...", ...]}`；索引文件不存在时附 `hint` |
| `parts show <型号>` | 返回 `name` 及 `index.json` 里的描述字段（`family`/`kind`/`model`/`prefix`/`pins`/`hidden_pins`/`sections`/`template`/`source`），外加 `pin_xy` 和 `body`（见下） |
| `parts fetch <型号> [--group 组 --family 族]` | 从 Multisim 主数据库取元件入库（见下）。库里已有同名型号时直接返回 `{"name": ..., "already": true}` 不重复替换 |
| `parts harvest <文件或目录> [--force]` | 从一个 `.ms14` 或递归扫描目录里的 `*.ms14` 采集。返回 `{"added": [新增型号...], "skipped": 跳过数, "failed": ["文件:原因", ...]}` |
| `parts dbindex` | 用 Node + decoder 重新读取主元件库生成 `db_index.json`，返回 `{"components": 条目数, "index": 路径}` |

## 补充元件的三种方式

1. **`parts fetch <型号>`（首选）**：先查 `db_index.json` 得到 `[组, 族]`（文件不存在或损坏时自动调 `parts dbindex` 逻辑重建，需要 Node.js 和 `electronics-workbench-decoder`，首次读取约 10 秒、超时上限 900 秒），然后在临时工作目录里用库元件搭载体电路，用 COM `ReplaceComponent` 换成目标元件、另存并采集。
   - **为什么换载体**：`ReplaceComponent` 要求载体与目标同类，否则可能让 Multisim 进程崩溃。所以固定依次试三极管载体 `2N3904`（模拟器件：运放、555、二极管、三极管等）和 `7404N` 载体（TTL/CMOS 数字器件）。单个载体 COM 超时上限 180 秒；两个都失败时报错会列出各载体失败原因。
   - **跳过 Node 索引**：同时给 `--group` 和 `--family`（如 `--group Mixed --family TIMER`，分组族名可在 Multisim 主元件库界面查到）时不读 `db_index.json`，也不需要 Node.js、`electronics-workbench-decoder` 和 `master_db`。注意仍需要已初始化的元件库（载体电路 `2N3904`/`7404N` 和结构模板来自 `parts init`）以及 32 位 COM 环境。
   - 查不到全名时，`db_lookup` 的报错会列出数据库里包含该输入子串的相近型号（最多 15 个），据此换完整型号重试。
2. **`parts harvest <文件或目录> [--force]`**：让用户在 Multisim 里放好该元件并保存为 `.ms14`，再采集。只采集带原理图符号的元件。同名元件默认跳过；`--force` 覆盖**只对单个 `.ms14` 文件生效**（目录模式忽略 `--force` 覆盖，仍跳过已有项）。
3. **`parts init`**：重建整个库（结构模板 + 官方示例元件），需要 Windows、Multisim、32 位 COM，并配置好 `samples_dir`。索引损坏时错误信息会提示删掉 `index.json` 后重跑 `parts init`。

型号名用 Multisim 数据库里的完整名称，如 `LM555CN`、`74LS00N`、`UA741CD`、`2N2222A`。

## 引脚、隐藏电源脚与 `parts show`

- **`pins`（位置写法的顺序）**：普通元件取自 SPICE 模板里 `%t<引脚名>` 出现的顺序，与 SPICE 习惯一致（如二极管 A K、三极管 C B E、LM324AJ 为 `1IN+ 1IN- VS+ VS- 1OUT`；模板里没写 `%t` 的可见引脚排在后面）。仪器按固定网表端口顺序排列（如示波器 `1,2,4,3,5,6`，对应 `A+ B+ A- T+ B- T-`）。
- **`pin_xy` 与 `body`**（供 `spec.json` 布局用）：`pin_xy` 是 `{引脚标签: "(dx, dy) 方向"}`，给出 0° 放置时各引脚相对引脚中心的坐标偏移和引出方向（`向左/向右/向上/向下`；仪器引脚标签带含义，如 `"1（A+）"`）。`body` 是符号本体范围字符串（如 `"x -30..30, y -40..40（不含名称标签）"`），也不含外围标签文字。
- **引脚名写法**：`U1 <型号> <引脚>=<网络> ...` 里的引脚名必须与 `pins` 或 `hidden_pins` 的键完全一致（区分大小写）。可只给部分引脚（其余保持默认/不接），但写了不存在的引脚名会报错并列出可用引脚。
- **`hidden_pins`（隐藏电源脚）**：格式为 `{引脚名: 默认网络}`，值来自采集时模板里该脚所接的网络名（如 `VCC`、`GND`、`0`）。生成时未在网表里显式连接的隐藏脚接到这个默认网络；要改接到别的电源（如 5 V）就用引脚名写法显式覆盖，如 `U1 74LS00N VCC=vcc5 GND=0 1A=a ...`（引脚名以 `parts show` 为准）。隐藏脚不在符号上画出，因此也不会出现在 `pin_xy` 里。
- **多单元器件**：`sections` 是器件单元总数（如 LM324 为 4、74LS00 为 4），但当前每个实例只放 **A 单元**（符号显示位号带 `A` 后缀，如 `U1A`），另外几个单元不会自动放进电路。要用多个运放/门就写多个实例（`U1`、`U2`…），它们各自独立成实例。
- **LED 位号**：网表位号以 `LED` 开头时按库元件而非普通 `D` 二极管处理，见 `spec.md` 网表表。

## 内部机制（排查问题时看）

- **`.ms14` 编解码**：`codec.py` 用纯 Python 实现 PKWare DCL implode/explode，不依赖 Node 或外部工具；XML 读写（`xmlio.py`）保留属性内换行和编码，对 133 个官方示例逐字节还原。
- **采集与模型卡归一化**：加载元件模板时会把粘在器件 SPICE 卡同一行后面的 `.model`/`.subckt` 自动换行分开（避免 Multisim 把模型名当函数解析而丢件），这只在内存副本做，不改写库里的原始 XML。`build` 给每个实例复制独立的 `CiModel`：原模型名形如 `名称__族__序号` 时按 `名称__族` 分组递增序号重命名，并把模型卡定义名同步改成新名字，防止多实例共用卡名或跨实例覆盖模型参数。
- **并发写库安全**：写单个模板文件和 `save_index()` 合并索引时用 `.index.lock`（`O_CREAT|O_EXCL`）跨进程互斥，锁等待超时 15 秒（超时抛 `TimeoutError` 并**保留锁文件**供排查，不会删别人持有的锁）；文件写入采用同目录临时文件后原子替换（`os.replace`）。对 Windows 偶发的短暂 `PermissionError`（文件占用/杀毒扫描）只对单次文件操作做最多 5 次有限退避重试，不重放整个写库事务。`Library.save_index` 在锁内重读磁盘索引、只合并本实例的本地增量：同名新条目默认先入库者保留（first-writer-wins），`--force` 加入 `_forced` 才覆盖索引，此时旧模板文件可能仍留在磁盘上不被引用。批量 `harvest` 和目录采集在结束时才统一 `save_index()`；若进程被强杀留下 `.index.lock`，先确认没有其它写库进程再手动删锁文件。
- **COM 隔离与归属**：每个任务起一个 32 位 Python 子进程，以 `-I -X utf8` 按文件路径运行 `com.py`（执行端只用标准库和 pywin32，不导入包内其它模块）。只断开本次建立的 COM 连接；子进程崩溃或超时时无法确定机器上其它 Multisim 进程的归属，**不按 PID 差集强制关闭进程**。错误分类和 `diagnostic` 字段见 `setup.md`。
- **仿真取数与探针**：`sim`/`verify`/`batch`/`sweep` 在 `work_dir` 下建 `probe-*` 独立目录，复制同名 `.ms14` 并在上面放电压探针（探针名形如 `OutProbe`、`OutProbe1`…，返回的 `outputs` 映射到 `V(OutProbe...)`），再用 COM 执行 `DoDCOperatingPoint` / `DoACSingleFrequency` / `DoACSweep` / 交互仿真。探针优先放在元件引脚处的导线端点上——放在结点、仪器端子上会被 Multisim 丢掉，接在电容/电感导线中段也可能丢；没有安全位置时报错而不是发布缺通道的数据。
- **离线自检 `check`**：不依赖 Multisim 或元件库。按导线、结点、引脚坐标把可见引脚做图形连通分组，并与 `.ms14` 里的电气网络比对：报告跨网/断线（`problems`），单连接点网络、元件重叠（外接框交集 > 4 单位）、超出图纸、导线穿过元件、非正交/端点偏移等写进 `warnings`，不同网络导线交叉数记入 `crossings` 和 `warnings`（交叉和非正交等几何告警不影响 `check.ok`，只有连通性问题影响 `ok`）。连通性按电路作用域合并、保留隐藏电源脚电气归属；同网同名连接器、全局电源与总线入口可桥接分段，子电路网络带 `电路ID:` 前缀。复杂电路标签名与实际网络名有出入时，还需在 Multisim 里核对。
- **截图 `capture`**：用 `PrintWindow` 抓面板和窗口位图；F5 运行、F7 缩放适应、F6 暂停通过窗口消息投递按键，不要求键盘焦点；只有整屏截图（`<stem>_screen.png`）需要把 Multisim 主窗口切到前台，并把面板移到电路笔迹最少的角落再截屏。电路图优先走 COM `ExportImage`，失败才退回窗口截图（会临时隐藏面板、缩放适应后裁剪墨迹范围再恢复面板）。
