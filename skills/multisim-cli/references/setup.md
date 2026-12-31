# 安装与配置

`msim doctor` 逐项检查下面这些条件；绝大多数缺失跑 `msim setup` 就能修好（截图依赖加 `--capture`）。`setup` 如有必要会调用 winget 安装 uv，并用 uv 安装 32 位 Python。虚拟环境与元件库默认在数据目录，`--capture` 还会给当前 Python 安装依赖。每一步的结果在输出的 `steps` 里。本文说明每一项是什么、为什么需要。

## 需要什么

| 项 | 用途 | 没有时 |
|---|---|---|
| NI Multisim 14.x（已授权，含官方示例） | 原生操作与本地采集 | 可用 `raw` / `compare` / `check` / `inspect` / `decode` / `encode` |
| Python 3.10+（任意位数） | 运行本工具；核心功能只用标准库 | — |
| 32 位 Python + pywin32（`python32`） | Multisim 14 的自动化接口是 32 位进程内组件：`preview`、`build --preview`、`sim`、`verify`、`batch`、`sweep`、`spice`、`parts init/fetch` | 这些命令报错并提示运行 `doctor` |
| 当前 Python 里的 pywin32、Pillow、numpy、scipy | `capture` 截图 | 只有 `capture` 不可用 |
| 元件库（`parts init` 生成） | `build`、`sim`、`verify`、`batch`、`sweep`、`parts` | 必须先建库 |
| Node.js + `electronics-workbench-decoder` | `parts fetch` 读主元件库索引 | 只有 `parts fetch` 不可用（`doctor` 里此项不计入 `ok`） |

### 自动化故障排查

`doctor` 的 `com_registration` 只读检查 32 位 ProgID、CLSID、InprocServer32 和 MSInterface.dll，不激活 COM，不判断授权。若只有 64 位注册（`wrong_view`）、缺少 DLL 或注册不全，应使用 NI 安装器修复，不要手改注册表。通过这项检查不等于仿真已验证。

原生操作失败看 `diagnostic.stage`、`reason`、可选 `hresult` 和 `fix`。`access_denied` 不等于拒绝授权；只有明确的授权错误才是 `license_rejected`。`busy` 时先确认已有任务，`wrong_circuit` 时核对返回的工程，超时或 worker 异常退出时不能假定原操作未执行。仅读取遇到短暂忙碌时有限重试，不重复派发仿真。预览图写入同目录暂存区，通过完整性及 Windows 解码检查后才替换旧 PNG。

## 首次安装

```powershell
python <skill 目录>/scripts/msim.py setup             # 自动：装 uv（如缺）、32 位 Python、pywin32、建元件库
python <skill 目录>/scripts/msim.py setup --capture   # 再给当前 Python 装截图依赖
npm install -g electronics-workbench-decoder          # 可选：parts fetch 用
python <skill 目录>/scripts/msim.py doctor            # 确认全部 ok
```

`setup` 做的事等价于手动执行：

```powershell
uv python install cpython-3.12-windows-x86-none
uv venv --python cpython-3.12-windows-x86-none "<数据目录>\.venv32"
uv pip install --python "<数据目录>\.venv32\Scripts\python.exe" pywin32
python <skill 目录>/scripts/msim.py parts init        # 用本机 Multisim 建元件库（约半分钟）
```

不用 uv 时可以用 Python launcher 的 `py -3.12-32` 自己建 32 位 venv、装 pywin32，然后把解释器路径写进 `config.json` 的 `python32`。

## 数据目录与 config.json

skill 目录只放代码和文档，升级、重装时会被整体替换，所以**本机生成的东西都不放在 skill 目录里**，而是在数据目录：

- Windows 默认 `%LOCALAPPDATA%\multisim-cli\`（其他系统 `~/.local/share/multisim-cli`），设置环境变量 `MULTISIM_CLI_HOME` 可改到别处
- `parts\`：元件库；`.venv32\`：32 位 Python；`config.json`：路径覆盖（可选）

`config.json` 只写需要改的键，写了未知的键会报错：

```json
{"multisim_exe": "D:\\NI\\Circuit Design Suite 14.2\\multisim.exe", "work_dir": "D:\\msim_work"}
```

| 键 | 默认值 |
|---|---|
| multisim_exe | 从 Multisim 自动化接口的注册信息自动找到；找不到时为 `C:\Program Files (x86)\National Instruments\Circuit Design Suite 14.0\multisim.exe` |
| samples_dir | `C:\Users\Public\Documents\National Instruments\Circuit Design Suite <版本>\samples` |
| master_db | `C:\ProgramData\National Instruments\Circuit Design Suite\<版本>\database\MSCOMP_S.PRD` |
| node_decoder | `%APPDATA%\npm\node_modules\electronics-workbench-decoder` |
| python32 | `<数据目录>\.venv32\Scripts\python.exe` |
| library_dir | `<数据目录>\parts` |
| work_dir | `C:\msim_work`（Multisim 命令行引擎不接受带空格的路径） |

`<版本>` 取自注册表里的 Multisim 安装目录（14.x 都行），对应目录不存在时退回 14.0。

`work_dir` 下每个任务使用独立子目录。探针、数据库取件和截图重试的临时文件通常在任务结束时删除。`spice` 成功返回的 `raw` 路径和仍打开的截图副本（`working_copy`）会保留，使用完并关闭窗口后可删除对应的工作子目录。
