"""每次任务独享目录，保留 Multisim 匹配探针和仪器所需的原文件名。"""
import shutil
import tempfile
from pathlib import Path

from .config import CONFIG


class Workspace:
    """默认清理中间文件；交给用户的 RAW 结果和仍在使用的电路副本需显式保留。"""

    def __init__(self, kind: str):
        self.kind = kind
        self.keep = False

    def __enter__(self):
        root = Path(CONFIG["work_dir"]).resolve()
        if self.kind == "spice" and " " in str(root):
            raise ValueError("work_dir 不能含空格（Multisim 命令行引擎的限制）")
        root.mkdir(parents=True, exist_ok=True)
        self.path = Path(tempfile.mkdtemp(prefix=self.kind + "-", dir=root))
        return self

    def __exit__(self, *_):
        if not self.keep:
            # COM 崩溃时残留的文件句柄可能阻止删除，不应掩盖原始错误。
            shutil.rmtree(self.path, ignore_errors=True)
