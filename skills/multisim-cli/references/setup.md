# 安装与配置

`msim doctor` 只读检查本机环境；`msim setup` 负责安装和初始化（截图依赖加 `--capture`）。本文说明各项检查、故障诊断码、`setup` 的行为、数据目录和 `config.json`。

## 环境要求与 doctor 检查项

核心代码只用 Python 3.10+ 标准库；`capture.py` 里的 pywin32/Pillow/numpy/scipy 只在 `capture` 模块内导入。

`doctor` 输出 JSON：`{"ok": ..., "home": ..., "config": ..., "config_exists": ..., "checks": [...]}`。`checks` 每项含 `name`、`ok`、`detail`、`required`、`needed_by`，失败时附 `fix`。顶层的 `ok` **只汇总 `required: true` 的项**；`ok` 为 false 时 `doctor`（和 `setup`）退出码为 **2**，`ok` 为 true 时退出 0。

| `name` | 检查内容（`required`） | 影响的命令（`needed_by`） | 缺失时的影响 |
|---|---|---|---|
| `multisim_exe` | `multisim.exe` 路径存在（true） | preview / sim / capture | 对应原生操作报错 |
| `samples_dir` | 官方示例目录存在（true） | parts init | `parts init` 无法采集示例元件 |
| `master_db` | 主元件库 `MSCOMP_S.PRD` 文件存在（true） | parts fetch | 走主库索引的 `parts fetch` 不可用（同时给 `--group`/`--family` 可跳过） |
| `work_dir` | 路径不含空格（true；目录不存在会自动建） | sim / spice | 含空格会导致 `doctor` 该项不通过、`spice` 报错 |
| `com_registration` | 32 位 ProgID/CLSID/InprocServer32 指向 `MSInterface.dll` 且文件存在（true） | preview / sim / spice / parts init、fetch | COM 无法激活 32 位 Multisim 自动化接口 |
| `python32` | 配置的解释器存在，且能在 `-I` 下 import `win32com.client`、指针宽度为 32 位（true） | preview、`build --preview`、sim、verify、batch、sweep、spice、parts init/fetch | 上述 COM 命令报错并提示运行 `doctor` |
| `capture_deps` | 当前 Python 能 import `win32gui`（pywin32）、`PIL`、`numpy`、`scipy`（true） | capture | `capture` 不可用；同时导致 `doctor` 总 `ok` 为 false |
| `library` | `parts\index.json` 非空且全部结构模板文件齐全（true） | build、sim、verify、batch、sweep、parts | 未建库时 `build`/`sim` 等无法生成或放置探针 |
| `node_decoder` | PATH 有 `node`，且 `node_decoder` 下存在 `dist\index.cjs`（**false**） | `parts fetch`（可选） | **不计入 `doctor` 总 `ok`**；只有走主数据库索引的 `parts fetch` 受影响 |

要点：

- **纯离线命令**（`raw`、`compare`、`check`、`inspect`、`decode`/`encode`）不需要上表中除 `config.json` 合法以外的任何项，即使 `doctor` 总 `ok` 为 false 也能正常用。
- `capture` 本身用当前 Python 直接驱动窗口截图，不强制要求 `python32`；但 `<stem>_circuit.png` 优先用 32 位 COM `ExportImage` 导出，失败时退回窗口截取并在 `warnings` 说明。
- 只想用部分功能时，不必强求 `doctor` 全绿，看相关 `name` 项和 `needed_by` 即可。

## 自动化故障排查（COM 与诊断码）

`doctor` 的 `com_registration` 只读检查 32 位注册表视图，不激活 COM，也不判断授权。其 `detail.status` 可能为：`registered`（正常）、`unsupported`（非 Windows）、`wrong_view`（只有 64 位注册）、`missing`、`missing_server`、`missing_binary`（DLL 路径不是本地绝对路径、`MSInterface.dll` 不存在等）、`invalid_clsid`、`unreadable`。出现注册问题时用 NI 安装器修复 Multisim 自动化组件，不要手改注册表。通过这项检查不等于仿真已验证。

原生命令失败时退出 1，stdout JSON 里 `code` 为 `RUNTIME_ERROR`，并附 `diagnostic`：

- `diagnostic.stage`：出错阶段，如 `Connect`、`OpenFile`、`NewFile`、`Circuit`、`SetOutputRequest`、`DoDCOperatingPoint`、`DoACSweep`、`DoACSingleFrequency`、`RunSimulation`、`OutputReady`、`GetOutputData`、`DoCommandLine`、`ReplaceComponent`、`SaveAs`、`worker` 等。
- `diagnostic.reason` 与对应处理原则：

| `reason` | 含义与处理 |
|---|---|
| `busy` | Multisim 正忙或已有仿真运行；**本次操作未重放**。先确认已有任务状态，稍后由用户决定再试 |
| `timeout` | 等待超时，结果未发布；不能假定仿真没跑过，先核查目标状态 |
| `worker_lost` | 32 位 worker 进程异常退出（可能崩溃）；结果未确认、未重放，先核查 Multisim 进程和工程状态 |
| `worker_unavailable` / `worker_protocol` | 32 位 Python 不可用或 worker 返回格式无效；跑 `doctor` 检查 `python32` |
| `license_rejected` | 明确的 COM 授权拒绝（如 `CLASS_E_NOTLICENSED`），核对 NI 许可证 |
| `access_denied` | 权限/文件占用被拒绝（`PermissionError` 或 `0x80070005`）；**不等于拒绝授权**，检查文件占用与访问权限 |
| `com_disconnected` / `connection_failed` | COM 会话断开或未确认连接；未重放操作，核查 Multisim 是否还在运行 |
| `com_unregistered` / `com_server_missing` / `com_launch_failed` | COM 未注册完整、服务缺失或启动失败；用 NI 安装器修复并检查许可证状态 |
| `wrong_circuit` | Multisim 当前工程与目标文件不一致，操作已取消，未重放 |
| `not_found` | 未找到目标 `.ms14` 工程文件 |
| `missing_output` | 请求的探针不在电路输出列表中（探针被 Multisim 丢弃或放置失败） |
| `invalid_image` | 未生成完整可解码的新 PNG，原目标 PNG 保持不变 |
| `failed` | 其它未分类失败 |

`diagnostic.hresult`（可选，首个 HRESULT，形如 `"0x80070005"`）辅助定位；`diagnostic.fix` 是固定建议文案（诊断里刻意不放原始 COM 报错文本，避免带出用户路径或工程内容）。

重试与文件安全原则：

- 只有**纯读取**遇到短暂 `busy` HRESULT 才会有限次自动重试；仿真、替换元件等有副作用的派发绝不自动重跑。
- 预览图先写到同目录暂存区，通过 PNG 完整性及 Windows 图片解码检查后才原子替换旧 PNG，失败不会破坏已有预览图。

## 首次安装 setup

```powershell
python <skill 目录>/scripts/msim.py setup             # 装 uv（如缺）、32 位 Python + pywin32、初始化元件库
python <skill 目录>/scripts/msim.py setup --capture   # 再用【当前运行 setup 的 Python】装截图依赖
npm install -g electronics-workbench-decoder          # 可选：parts fetch 走数据库索引时用
python <skill 目录>/scripts/msim.py doctor            # 复查
```

注意：

- `setup` 只能在 Windows 上运行。`--capture` 用 `uv pip install --python <sys.executable>` 把包装进**执行这条命令的 Python 解释器**；请用你之后准备跑 `msim capture` 的那个 Python 来跑 `setup --capture`。
- `setup` 遇到已就绪的元件库会**跳过重建**（只检查 `readiness`）；想强制重建整个库用 `msim parts init`。
- 若 `config.json` 把 `python32` 改成了自定义路径（非 `<数据目录>\.venv32\Scripts\python.exe`），`setup` 不会改动它，只在 `hints` 里提醒你自己保证它是 32 位且装了 pywin32。
- `setup` 输出 `steps`（每一步的 `step`、`command`/`detail`、`ok`）和 `hints`；正常走到环境复查时还附完整 `doctor` 报告在 `doctor` 字段。早期失败（如缺 winget）返回 `{"ok": false, "steps": [...], "hints": [...]}` 并以退出码 2 结束。

`setup` 在数据目录里自动做的事，等价于手动执行：

```powershell
uv python install cpython-3.12-windows-x86-none
uv venv --python cpython-3.12-windows-x86-none "<数据目录>\.venv32"
uv pip install --python "<数据目录>\.venv32\Scripts\python.exe" pywin32
python <skill 目录>/scripts/msim.py parts init        # 用本机 Multisim 建元件库（约半分钟）
```

不用 uv 时，也可以用 Python launcher 的 `py -3.12-32` 自建 32 位 venv、装 `pywin32`，然后把 `python.exe` 路径写进 `config.json` 的 `python32`。

## 数据目录与 config.json

skill 目录只放代码和文档，升级、重装时会被整体替换，所以**本机生成的东西都不放在 skill 目录里**，而是放在数据目录（`config.HOME`）：

- Windows 默认 `%LOCALAPPDATA%\multisim-cli\`；其他系统 `$XDG_DATA_HOME/multisim-cli`（未设 `XDG_DATA_HOME` 时为 `~/.local/share/multisim-cli`）。设置环境变量 `MULTISIM_CLI_HOME` 可整体改到别处（开发调试和手动测试都建议设它，避免动真实库）。
- 目录内容：`parts\`（元件库，默认路径）、`.venv32\`（32 位 Python venv）、`config.json`（可选路径覆盖）。
- `config.json` 在**每条 `msim` 命令启动时都会读取校验**（包括 `check`、`raw` 等离线命令）：支持 UTF-8（含 BOM），必须是 JSON 对象，键只能取下面表格里的键（未知键直接报错并列出可用键），值必须都是非空字符串，不能写 `null` 或数字。JSON 损坏时报错并提示修文件或删掉它（删掉即恢复默认配置）。

`config.json` 示例（只写需要覆盖的键）：

```json
{"multisim_exe": "D:\\NI\\Circuit Design Suite 14.2\\multisim.exe", "work_dir": "D:\\msim_work"}
```

| 键 | 默认值与推导规则 |
|---|---|
| multisim_exe | 从 32 位 MultisimApp CLSID 注册项推导同目录 `multisim.exe`；找不到注册信息时为 `C:\Program Files (x86)\National Instruments\Circuit Design Suite 14.0\multisim.exe` |
| samples_dir | `C:\Users\Public\Documents\National Instruments\Circuit Design Suite <版本>\samples` |
| master_db | `C:\ProgramData\National Instruments\Circuit Design Suite\<版本>\database\MSCOMP_S.PRD` |
| node_decoder | `%APPDATA%\npm\node_modules\electronics-workbench-decoder`（其下需有 `dist\index.cjs`） |
| python32 | `<数据目录>\.venv32\Scripts\python.exe` |
| library_dir | `<数据目录>\parts` |
| work_dir | `C:\msim_work`（Multisim 命令行引擎 `DoCommandLine` 不接受含空格路径） |

`<版本>` 取自 `multisim_exe` 安装路径里的 `Circuit Design Suite X.Y` 段（14.x 都行），对应 `samples_dir` 目录或 `master_db` 文件不存在时退回 `14.0` 目录。`python32`、`library_dir` 的默认值基于数据目录动态生成：若改了 `MULTISIM_CLI_HOME`，它们默认跟着指向新数据目录下。

`work_dir` 下每个任务用 `tempfile` 建独立子目录（如 `probe-*`、`spice-*`、`fetch-*`、`capture-*`），保留原 `.ms14` 文件名以匹配探针。正常任务结束时中间文件自动删除（Windows 句柄占用导致删不掉时忽略清理错误，不掩盖主结果）。例外：

- `spice` 成功返回的 `raw` 路径所在的 `spice-*` 目录会保留供你取 RAW，使用完可删除。
- `capture` 重试后仍打开或交接给已有实例的工作副本（返回里的 `working_copy`，位于 `capture-*` 目录下）会保留；关闭对应 Multisim 窗口后即可删除该目录。
