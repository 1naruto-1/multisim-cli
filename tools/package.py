"""校验 skill 目录并打包成可分发的 zip（解压即是 multisim-cli/ 目录，可直接放进任意 agent 的 skills 目录）。

    python tools/package.py            # 校验 + 生成 dist/multisim-cli-<版本>.zip
    python tools/package.py --check    # 只校验
"""
import argparse
import re
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILL = ROOT / "skills" / "multisim-cli"
EXCLUDE_DIRS = {"__pycache__", ".pytest_cache"}
EXCLUDE_SUFFIXES = {".pyc", ".pyo"}


def frontmatter(path: Path) -> dict:
    """SKILL.md 开头 --- 之间的单行 `键: 值`。"""
    lines = path.read_text(encoding="utf-8").splitlines()
    if not lines or lines[0] != "---" or "---" not in lines[1:]:
        raise ValueError(f"{path} 缺少 YAML frontmatter")
    meta = {}
    for line in lines[1:lines.index("---", 1)]:
        key, sep, value = line.partition(":")
        if sep and not line.startswith(" "):
            meta[key.strip()] = value.strip()
    return meta


def version() -> str:
    text = (SKILL / "scripts" / "multisim_cli" / "__init__.py").read_text(encoding="utf-8")
    return re.search(r'__version__ = "([^"]+)"', text).group(1)


def files() -> list[Path]:
    def keep(p: Path) -> bool:
        parts = p.relative_to(SKILL).parts
        return (p.is_file() and p.suffix not in EXCLUDE_SUFFIXES and p.name != "config.json"
                and not any(d in EXCLUDE_DIRS or d.endswith(".egg-info") for d in parts[:-1]))
    return sorted(p for p in SKILL.rglob("*") if keep(p))


def validate() -> list[str]:
    """按 Agent Skills 规范检查 SKILL.md，并检查 skill 能独立运行所需的文件。返回问题列表。"""
    problems = []
    meta = frontmatter(SKILL / "SKILL.md")
    name, desc = meta.get("name", ""), meta.get("description", "")
    if name != SKILL.name:
        problems.append(f"name {name!r} 与目录名 {SKILL.name!r} 不一致")
    if not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", name) or len(name) > 64:
        problems.append(f"name {name!r} 只能是小写字母、数字和单个短横线，最长 64")
    if not 0 < len(desc) <= 1024:
        problems.append(f"description 长度 {len(desc)}，应为 1..1024")
    if len(meta.get("compatibility", "")) > 500:
        problems.append("compatibility 超过 500 字符")
    for rel in ("LICENSE", "NOTICE.md", "scripts/msim.py", "scripts/multisim_cli/__init__.py",
                "scripts/multisim_cli/dbindex.js"):
        if not (SKILL / rel).is_file():
            problems.append(f"缺少 {rel}")
    if (SKILL / "LICENSE").read_bytes() != (ROOT / "LICENSE").read_bytes():
        problems.append("skills/multisim-cli/LICENSE 与仓库根的 LICENSE 不一致")
    body = (SKILL / "SKILL.md").read_text(encoding="utf-8")
    for ref in sorted(set(re.findall(r"`((?:references|scripts)/[\w./-]+)`", body))):
        if not (SKILL / ref).exists():
            problems.append(f"SKILL.md 引用的 {ref} 不存在")
    if len(body.splitlines()) > 500:
        problems.append("SKILL.md 超过 500 行，细节应移到 references/")
    return problems


def build(out_dir: Path) -> Path:
    """固定条目顺序、时间戳和权限：在任何机器上打包结果逐字节一致。"""
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"{SKILL.name}-{version()}.zip"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for p in files():
            info = zipfile.ZipInfo(str(Path(SKILL.name) / p.relative_to(SKILL)).replace("\\", "/"),
                                   date_time=(1980, 1, 1, 0, 0, 0))
            info.external_attr = 0o644 << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, p.read_bytes())
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--check", action="store_true", help="只校验，不打包")
    p.add_argument("--out", type=Path, default=ROOT / "dist", help="输出目录，默认 dist/")
    a = p.parse_args()
    problems = validate()
    if problems:
        sys.exit("skill 校验失败：\n  " + "\n  ".join(problems))
    if not a.check:
        print(build(a.out))


if __name__ == "__main__":
    main()
