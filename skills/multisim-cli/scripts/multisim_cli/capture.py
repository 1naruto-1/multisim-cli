"""打开 .ms14 → 运行交互式仿真 → 截取仪器面板和电路窗口（真实的 Multisim 截图）。

用系统 Python 运行（需要 pywin32、Pillow、numpy、scipy）。仪器面板是否弹出、档位、
仿真结束时间都由 builder 写进 .ms14。截图期间 Multisim 窗口会被切到前台，不要动鼠标键盘。
输出：
    <stem>_circuit.png      完整电路图（Multisim ExportImage；COM 不可用时退回窗口截取）
    <stem>_<仪器名>.png     每个仪器面板，例如 rc_XSC1.png
    <stem>_screen.png       面板叠在电路窗口上的整屏截图
"""
import contextlib
import ctypes
import shutil
import subprocess
import time
from pathlib import Path

try:
    import numpy as np
    import win32api
    import win32con
    import win32gui
    import win32process
    import win32ui
    from PIL import Image, ImageGrab
    from scipy import ndimage
except ImportError as exc:
    raise RuntimeError(f"capture 需要 Windows 和截图依赖（缺 {exc.name}）：运行 `setup --capture` 安装"
                       " pywin32/pillow/numpy/scipy") from exc

from . import instruments, xmlio
from .config import CONFIG
from .schematic import interactive_timing, set_sim_time
from .workspace import Workspace

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)   # 截图坐标按物理像素
except (OSError, AttributeError):
    pass
user32 = ctypes.windll.user32


def top_windows(pid=None):
    found = []

    def cb(hwnd, _):
        if not win32gui.IsWindowVisible(hwnd):
            return
        _, owner = win32process.GetWindowThreadProcessId(hwnd)
        if pid is None or owner == pid:
            found.append((hwnd, win32gui.GetWindowText(hwnd), win32gui.GetClassName(hwnd), owner))
    win32gui.EnumWindows(cb, None)
    return found


def find_main(stem: str):
    for hwnd, title, cls, pid in top_windows():
        if cls.startswith("Multisim") and f"[{stem}]" in title:
            return hwnd, pid
    return None, None


def grab(hwnd: int) -> Image.Image:
    left, top, right, bottom = win32gui.GetWindowRect(hwnd)
    w, h = right - left, bottom - top
    hdc = win32gui.GetWindowDC(hwnd)
    src = win32ui.CreateDCFromHandle(hdc)
    mem = src.CreateCompatibleDC()
    bmp = win32ui.CreateBitmap()
    bmp.CreateCompatibleBitmap(src, w, h)
    try:
        mem.SelectObject(bmp)
        user32.PrintWindow(hwnd, mem.GetSafeHdc(), 2)     # PW_RENDERFULLCONTENT：被遮挡也能完整渲染
        info = bmp.GetInfo()
        return Image.frombuffer("RGB", (info["bmWidth"], info["bmHeight"]),
                                bmp.GetBitmapBits(True), "raw", "BGRX", 0, 1).copy()
    finally:
        win32gui.DeleteObject(bmp.GetHandle())
        mem.DeleteDC()
        src.DeleteDC()
        win32gui.ReleaseDC(hwnd, hdc)


def bring_to_front(hwnd: int) -> bool:
    """绕过前台锁：挂接到当前前台线程后再切换。"""
    fg = win32gui.GetForegroundWindow()
    me = win32api.GetCurrentThreadId()
    other = win32process.GetWindowThreadProcessId(fg)[0] if fg else me
    try:
        user32.AttachThreadInput(me, other, True)
        win32api.keybd_event(win32con.VK_MENU, 0, 0, 0)
        win32api.keybd_event(win32con.VK_MENU, 0, win32con.KEYEVENTF_KEYUP, 0)
        win32gui.ShowWindow(hwnd, win32con.SW_SHOW)
        win32gui.SetForegroundWindow(hwnd)
        win32gui.BringWindowToTop(hwnd)
    except Exception:
        pass
    finally:
        user32.AttachThreadInput(me, other, False)
    time.sleep(0.4)
    return win32gui.GetForegroundWindow() == hwnd


def send_key(hwnd: int, vk: int):
    """直接投递按键消息，不依赖键盘焦点。"""
    win32api.PostMessage(hwnd, win32con.WM_KEYDOWN, vk, 0)
    time.sleep(0.05)
    win32api.PostMessage(hwnd, win32con.WM_KEYUP, vk, 0xC0000000)


def zoom_fit(main: int):
    """缩放到整页。缩放快捷键要投递给图纸视图窗口（AfxFrameOrView*）：投给主窗口不触发。"""
    views = []

    def cb(h, _):
        if win32gui.IsWindowVisible(h) and win32gui.GetClassName(h).startswith("AfxFrameOrView"):
            views.append(h)
    win32gui.EnumChildWindows(main, cb, None)
    for h in views or [main]:
        send_key(h, win32con.VK_F8)


def panels(pid: int, main: int):
    hints = instruments.panel_hints()
    return [(h, t) for h, t, c, _ in top_windows(pid)
            if h != main and c == "#32770" and any(k in t for k in hints)]


def _longest_run(mask, gap=6):
    """最长连续 True 段 [起, 止)，允许不超过 gap 的短缺口（网格线、坐标轴）。"""
    mask = list(mask)
    for i in range(len(mask)):
        if not mask[i] and any(mask[max(0, i - gap):i]) and any(mask[i + 1:i + 1 + gap]):
            mask[i] = True
    best, start = (0, 0), None
    for i, v in enumerate(mask + [False]):
        if v and start is None:
            start = i
        elif not v and start is not None:
            if i - start > best[1] - best[0]:
                best = (start, i)
            start = None
    return best


def scope_coverage(img: Image.Image) -> float:
    """示波器黑色显示区里有彩色波形的列所占比例（0~1）。"""
    a = np.asarray(img).astype(int)
    dark = a.sum(axis=2) < 60
    r0, r1 = _longest_run(dark.mean(axis=1) > 0.6)
    if r1 - r0 < 10:
        return 0.0
    c0, c1 = _longest_run(dark[r0:r1].mean(axis=0) > 0.6)
    if c1 - c0 < 10:
        return 0.0
    region = a[r0:r1, c0:c1]
    colored = ((region.max(axis=2) - region.min(axis=2)) > 80) & (region.max(axis=2) > 120)
    hit = colored.any(axis=0)
    lo, hi = int(len(hit) * 0.03), int(len(hit) * 0.97)
    return float(hit[lo:hi].mean())


def _view_rect(main: int):
    found = []

    def cb(hwnd, _):
        if win32gui.IsWindowVisible(hwnd) and win32gui.GetWindowText(hwnd) == "***EWbCDSTabWnd***":
            found.append(win32gui.GetWindowRect(hwnd))
    win32gui.EnumChildWindows(main, cb, None)
    return found[0] if found else None


def drawing_area(main: int, img: Image.Image) -> Image.Image:
    """裁出图纸视图（不含菜单、工具栏、设计工具箱和底部表格视图）。"""
    left, top, *_ = win32gui.GetWindowRect(main)
    r = _view_rect(main)
    return img.crop((r[0] - left, r[1] - top, r[2] - left, r[3] - top)) if r else img


def ink_mask(img: Image.Image):
    """白色页面范围内的笔迹掩码（黑色线条文字或高饱和彩色），返回 (掩码, 页面左上角偏移)。"""
    a = np.asarray(img).astype(int)
    lo, hi = a.min(axis=2), a.max(axis=2)
    white = lo > 235
    c0, c1 = _longest_run(white.mean(axis=0) > 0.6, gap=3)
    r0, r1 = _longest_run(white[:, c0:c1].mean(axis=1) > 0.6, gap=3)
    if r1 - r0 < 10 or c1 - c0 < 10:
        return np.zeros(lo.shape, bool), (0, 0)
    ink = (hi[r0:r1, c0:c1] < 60) | ((hi - lo)[r0:r1, c0:c1] > 120)
    # 去掉网格点和图框刻线：只保留像素足够多的连通块
    labels, count = ndimage.label(ink, structure=np.ones((3, 3)))
    if count:
        sizes = ndimage.sum(ink, labels, index=np.arange(1, count + 1))
        keep = np.zeros(count + 1, bool)
        keep[1:] = sizes >= 30
        ink = keep[labels]
    return ink, (c0, r0)


def frame_inner(img: Image.Image):
    """图纸内框（分区编号条以内）：靠近页边、贯穿整页的灰色直线。"""
    a = np.asarray(img).astype(int)
    lo, hi = a.min(axis=2), a.max(axis=2)
    gray = (lo > 60) & (hi < 210) & ((hi - lo) < 25)
    h, w = gray.shape
    rows = np.where(gray.mean(axis=1) > 0.5)[0]
    cols = np.where(gray.mean(axis=0) > 0.5)[0]
    return (max([c for c in cols if c < w * 0.3], default=0), max([r for r in rows if r < h * 0.3], default=0),
            min([c for c in cols if c > w * 0.7], default=w), min([r for r in rows if r > h * 0.7], default=h))


def crop_ink(img: Image.Image, margin=40) -> Image.Image:
    ink, (ox, oy) = ink_mask(img)
    rows = np.where(ink.sum(axis=1) > 2)[0]
    cols = np.where(ink.sum(axis=0) > 2)[0]
    if len(rows) == 0 or len(cols) == 0:
        return img
    x0, y0, x1, y1 = ox + cols.min(), oy + rows.min(), ox + cols.max(), oy + rows.max()
    fl, ft, fr, fb = frame_inner(img)

    def crop_axis(ink_lo, ink_hi, fr_lo, fr_hi, bound_lo, bound_hi):
        lo = max(ink_lo - margin, fr_lo + 2) if ink_lo > fr_lo else max(ink_lo - margin, bound_lo)
        hi = min(ink_hi + margin, fr_hi - 1) if ink_hi < fr_hi else min(ink_hi + margin, bound_hi)
        return lo, hi

    left, right = crop_axis(x0, x1, fl, fr, 0, img.width)
    top, bottom = crop_axis(y0, y1, ft, fb, 0, img.height)
    return img.crop((left, top, right, bottom))


def arrange_panels(main: int, pid: int, view: Image.Image):
    """把面板挪到图纸视图里电路笔迹最少的角落，尽量不挡电路。"""
    rect = _view_rect(main)
    if rect is None:
        return
    vx0, vy0, vx1, vy1 = rect
    ink, (ox, oy) = ink_mask(view)
    occupied = np.zeros((vy1 - vy0, vx1 - vx0), bool)
    occupied[oy:oy + ink.shape[0], ox:ox + ink.shape[1]] = ink[:occupied.shape[0] - oy, :occupied.shape[1] - ox]
    for hwnd, _ in panels(pid, main):
        l, t, r, b = win32gui.GetWindowRect(hwnd)
        w, h, pad = r - l, b - t, 20
        corners = [(vx1 - w - pad, vy0 + pad), (vx1 - w - pad, vy1 - h - pad), (vx0 + pad, vy1 - h - pad), (vx0 + pad, vy0 + pad)]

        def cost(pos):
            x, y = pos[0] - vx0, pos[1] - vy0
            return occupied[max(y, 0):y + h, max(x, 0):x + w].sum()
        x, y = min(corners, key=cost)
        win32gui.SetWindowPos(hwnd, win32con.HWND_TOP, x, y, 0, 0, win32con.SWP_NOSIZE)
        occupied[max(y - vy0, 0):y - vy0 + h, max(x - vx0, 0):x - vx0 + w] = True


class DesignSession:
    """一轮截图里 Multisim 进程与窗口的所有权：launched=True 才拥有进程，close() 只杀自己启动的、
    绝不碰复用的用户进程。close() 幂等且自身不抛异常（它常在异常清理路径上跑）；
    detach() 明确放弃关闭责任（成功完成且 keep_open 时把进程留给用户）。"""

    def __init__(self, ms14: Path):
        self.ms14 = Path(ms14)
        self.main = None      # 主窗口 hwnd
        self.pid = None       # 窗口所属进程
        self.proc = None      # 自己启动时的 Popen 句柄
        self.launched = False
        self.closed = False
        self.detached = False

    def open(self):
        main, pid = find_main(self.ms14.stem)
        self.launched = main is None
        if self.launched:
            self.proc = subprocess.Popen([CONFIG["multisim_exe"], str(self.ms14)])
            deadline = time.time() + 120
            while main is None and time.time() < deadline:
                time.sleep(1)
                main, pid = find_main(self.ms14.stem)
            if main is None:
                raise RuntimeError("等待 Multisim 窗口超时")
            time.sleep(3)
        self.main, self.pid = main, pid
        win32gui.ShowWindow(main, win32con.SW_MAXIMIZE)
        time.sleep(1)
        zoom_fit(main)
        time.sleep(1)
        return self

    @property
    def owns_window_process(self) -> bool:
        """窗口进程就是这次 Popen 启动的进程；转交给已运行实例时不算自己的资源。"""
        return self.launched and self.proc is not None and self.pid == self.proc.pid

    @property
    def handed_off(self) -> bool:
        return self.launched and self.proc is not None and self.pid not in (None, self.proc.pid)

    def detach(self):
        self.detached = True

    def close(self):
        if self.closed:
            return
        self.closed = True
        if not self.launched or self.detached:
            return
        try:
            if self.proc is not None and self.proc.poll() is None:
                try:
                    self.proc.kill()
                    self.proc.wait(timeout=10)
                except Exception:
                    pass
            if self.proc is not None and self.proc.poll() is None:
                # 兜底只能杀 Popen 自己启动的 pid；窗口 pid 可能属于转交后的用户进程
                subprocess.run(["taskkill", "/PID", str(self.proc.pid), "/F"], capture_output=True)
        except Exception:
            pass          # 清理路径上杀进程失败不能再抛出，否则掩盖触发清理的原异常


@contextlib.contextmanager
def design_session(ms14: Path):
    """打开设计并保证收尾：自己启动且未 detach 的进程总会被关掉（包括打开超时、zoom_fit/运行/截图中途
    异常），复用的用户进程绝不动。"""
    session = DesignSession(ms14)
    try:
        session.open()
        yield session
    finally:
        session.close()


@contextlib.contextmanager
def hidden_panels(pid: int, main: int):
    """窗口截取电路图前藏起仪器面板（否则面板底下的电路抓不到）；无论中途是否异常都恢复显示。"""
    candidates = [h for h, _ in panels(pid, main)]
    hidden = []
    try:
        for hwnd in candidates:
            win32gui.ShowWindow(hwnd, win32con.SW_HIDE)
            hidden.append(hwnd)
        yield hidden
    finally:
        for hwnd in hidden:
            try:
                win32gui.ShowWindow(hwnd, win32con.SW_SHOW)
            except Exception:
                pass      # 面板可能已被用户关掉：恢复失败不能掩盖正文异常，剩下的面板也要继续恢复


def run_once(session: DesignSession, out: Path, wait: float, timeout: float):
    """在一个已打开的会话里跑一遍 运行→稳定→截图。只管业务结果，进程所有权归 session。"""
    ms14 = session.ms14
    stem = ms14.stem
    main, pid = session.main, session.pid
    result = {"ms14": str(ms14), "images": {}, "warnings": []}
    send_key(main, win32con.VK_F5)
    deadline = time.time() + 15
    while not panels(pid, main) and time.time() < deadline:
        time.sleep(0.5)
    if not panels(pid, main):
        result["warnings"].append("运行后没有仪器面板弹出：检查 instruments 的 show 设置")
    # 仿真到 sim_time 自动停止：等各面板画面不再变化再截图
    previous, stable_since = None, None
    deadline = time.time() + timeout
    while time.time() < deadline:
        time.sleep(0.7)
        shots = [np.asarray(grab(h)) for h, _ in panels(pid, main)]
        same = previous is not None and len(shots) == len(previous) and all(
            a.shape == b.shape and (a == b).all() for a, b in zip(shots, previous))
        previous = shots
        if not same:
            stable_since = None
        elif stable_since is None:
            stable_since = time.time()
        elif time.time() - stable_since >= wait:
            break
    else:
        send_key(main, win32con.VK_F6)
        time.sleep(1.0)
        result["warnings"].append("仿真在超时前没有停止，已手动暂停：检查 sim_time")
    worst = 1.0
    for hwnd, title in panels(pid, main):
        name = title.split("-")[-1].strip() or "panel"
        img = grab(hwnd)
        path = out / f"{stem}_{name}.png"
        img.save(path)
        result["images"][name] = str(path)
        spec = instruments.spec_for_title(title)
        if spec is not None and spec.timebase_setting is not None:
            coverage = scope_coverage(img)
            result.setdefault("scope_coverage", {})[name] = round(coverage, 2)
            worst = min(worst, coverage)
    # 电路图：优先 Multisim 自己的 ExportImage（完整导出，不受窗口缩放/遮挡影响）；COM 用不了才退回窗口截取
    view = None
    try:
        from . import com
        com.call({"op": "image", "ms14": str(ms14), "out": str(out / f"{stem}_circuit.png")})
        result["images"]["circuit"] = str(out / f"{stem}_circuit.png")
    except RuntimeError as e:
        result["warnings"].append(f"ExportImage 导出电路图失败：{e}；退回窗口截取")
        with hidden_panels(pid, main):
            zoom_fit(main)
            time.sleep(0.8)
            view = drawing_area(main, grab(main))
            crop_ink(view).save(out / f"{stem}_circuit.png")
        result["images"]["circuit"] = str(out / f"{stem}_circuit.png")
        time.sleep(0.5)
    # 整屏截图：Multisim 切到前台后抓屏，面板按真实位置叠在电路窗口上
    if bring_to_front(main):
        if view is None:
            view = drawing_area(main, grab(main))
        arrange_panels(main, pid, view)
        time.sleep(0.8)
        l, t, r, b = win32gui.GetWindowRect(main)
        ImageGrab.grab(bbox=(max(l, 0), max(t, 0), r, b), all_screens=True).save(out / f"{stem}_screen.png")
        result["images"]["screen"] = str(out / f"{stem}_screen.png")
    else:
        result["warnings"].append("无法把 Multisim 切到前台（截图时请勿操作鼠标键盘），没有生成整屏截图")
    return result, worst


def sweep_info(ms14: Path):
    """从文件里读交互式仿真结束时间和示波器一屏时长。"""
    timing = interactive_timing(xmlio.load(ms14))
    return timing.sim_time, timing.sweep


def _finish(session: DesignSession, result: dict, worst: float, keep_open: bool) -> dict:
    """最终一轮的收尾：覆盖率低就警告；keep_open 时把自己启动的进程 detach 留给用户，
    否则由 design_session 退出时关闭（复用的用户进程本来就不动）。"""
    if worst < 0.9:
        result["warnings"].append(f"示波器波形只占屏幕 {worst:.0%}；可增大 sim_time 后重新生成、重新截图")
    if session.handed_off and not keep_open:
        result["warnings"].append("Multisim 把文档交给了已在运行的实例；为避免关闭用户进程，本次没有自动关闭它")
    if keep_open and session.launched:
        session.detach()
    return result


def capture(ms14, outdir, wait=1.5, timeout=90, keep_open=False) -> dict:
    ms14, out = Path(ms14).resolve(), Path(outdir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    sim_time, sweep = sweep_info(ms14)
    with design_session(ms14) as session:
        result, worst = run_once(session, out, wait, timeout)
        if not (worst < 0.9 and session.owns_window_process and sim_time and sweep and sim_time < 1e20):
            return _finish(session, result, worst, keep_open)
        first = result
    # 同一电路的扫描起点固定：把结束时间推到这一屏快扫完的位置再跑一次，最多两轮。
    # 能进这里第一轮一定是自己启动的进程：即使 keep_open 也把它关掉重来，keep_open 只保留最终成功的会话
    time.sleep(2)
    new_time = sim_time + (0.99 - worst) * sweep
    with Workspace("capture") as work:
        retry = work.path / ms14.name
        shutil.copyfile(ms14, retry)
        set_sim_time(retry, new_time)
        with design_session(retry) as session:
            # 转交给已有实例时，即使截图失败也不能删掉用户仍在使用的副本。
            work.keep = session.handed_off
            if not session.launched:
                raise RuntimeError("重试时发现同名电路窗口，无法确认打开的是调整后的副本")
            result, worst = run_once(session, out, wait, timeout)
            result["ms14"] = str(ms14)
            result["warnings"] = first["warnings"] + result["warnings"]
            result["sim_time_adjusted"] = new_time
            result = _finish(session, result, worst, keep_open)
            if session.detached or work.keep:
                work.keep = True
                result["working_copy"] = str(retry)
            return result
