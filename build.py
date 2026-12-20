# -*- coding: utf-8 -*-
"""一键打包：生成 exe → 组装 release 文件夹 → 打 zip。

用法（在项目根目录）：
    .venv\\Scripts\\python build.py                  # 用默认版本号
    .venv\\Scripts\\python build.py --version v1.0.2  # 指定版本（GitHub Actions 会这样调）

需要先装好依赖：
    python -m venv .venv
    .venv\\Scripts\\pip install -r requirements.txt pyinstaller
"""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
NAME = "克鲁赛德万神殿脚本"
ZIP_PREFIX = "CQ-Pantheon-Bot"
DEFAULT_VERSION = "v1.0.0"
DIST = HERE / "dist"
RELEASE = HERE / "release"

VERSION_INFO_TEMPLATE = """VSVersionInfo(
  ffi=FixedFileInfo(
    filevers=({a}, {b}, {c}, 0),
    prodvers=({a}, {b}, {c}, 0),
    mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)
  ),
  kids=[
    StringFileInfo([
      StringTable(
        '080404B0',
        [StringStruct('CompanyName', 'ShuuGanko'),
         StringStruct('FileDescription', '克鲁赛德战记 疯狂万神殿 自动代刷脚本'),
         StringStruct('FileVersion', '{ver}.0'),
         StringStruct('InternalName', 'CQPantheonBot'),
         StringStruct('LegalCopyright', 'Copyright (C) 2026 ShuuGanko'),
         StringStruct('OriginalFilename', '{name}.exe'),
         StringStruct('ProductName', '克鲁赛德万神殿脚本'),
         StringStruct('ProductVersion', '{ver}.0'),
         StringStruct('Comments', 'https://github.com/ShuuGanko/cq-rogue-bot')])
    ]),
    VarFileInfo([VarStruct('Translation', [2052, 1200])])
  ]
)
"""


def run(*args: str) -> None:
    print("$", " ".join(args))
    r = subprocess.run(args, cwd=HERE)
    if r.returncode:
        sys.exit(f"失败：{args[0]} 返回 {r.returncode}")


def parse_version(raw: str) -> tuple[str, tuple[int, int, int]]:
    """'v1.2.3' -> ('v1.2.3', (1, 2, 3))；没写的位补 0。"""
    m = re.search(r"(\d+)(?:\.(\d+))?(?:\.(\d+))?", raw or "")
    if not m:
        nums = (1, 0, 0)
    else:
        nums = tuple(int(x) if x else 0 for x in m.groups())  # type: ignore[assignment]
    ver = f"v{nums[0]}.{nums[1]}.{nums[2]}"
    return ver, nums


def write_version_info(nums: tuple[int, int, int]) -> Path:
    """按版本号重写 version_info.txt，exe 属性里就能看到正确版本。"""
    path = HERE / "version_info.txt"
    text = VERSION_INFO_TEMPLATE.format(a=nums[0], b=nums[1], c=nums[2],
                                        ver=f"{nums[0]}.{nums[1]}.{nums[2]}",
                                        name=NAME)
    path.write_text(text, encoding="utf-8")
    return path


def write_version_file(version: str) -> Path:
    """写一份 version.txt，界面把它显示在窗口标题上。"""
    path = HERE / "version.txt"
    path.write_text(version.strip() + "\n", encoding="utf-8")
    return path


def build_exe(version_file: Path) -> None:
    run(sys.executable, "-m", "PyInstaller", "--noconfirm", "--onefile", "--windowed",
        "--name", NAME,
        "--icon", str(HERE / "app.ico"),
        "--version-file", str(version_file),
        "--add-data", "templates;templates",
        "--add-data", "ocr_win.ps1;.",
        "--add-data", "notify_win.ps1;.",
        "--add-data", "version.txt;.",
        "--add-data", "app.ico;.",
        "--add-data", "icon_src.png;.",
        "--exclude-module", "cv2",
        "--exclude-module", "PIL._avif",
        "--exclude-module", "matplotlib",
        "--exclude-module", "pandas",
        "--exclude-module", "PySide6",
        "--exclude-module", "PyQt5",
        "--exclude-module", "scipy",
        "launcher.py")


def assemble(version: str) -> Path:
    ship = RELEASE / NAME
    if RELEASE.exists():
        shutil.rmtree(RELEASE)
    ship.mkdir(parents=True)
    shutil.copy2(DIST / f"{NAME}.exe", ship / f"{NAME}.exe")
    txt = HERE / "使用说明.txt"
    if txt.is_file():
        shutil.copy2(txt, ship / txt.name)

    zip_path = RELEASE / f"{ZIP_PREFIX}-{version}.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(ship.rglob("*")):
            arc = Path(NAME) / path.relative_to(ship)
            if path.is_file():
                zf.write(path, str(arc))
    _check_zip_clean(zip_path)
    return zip_path


def _check_zip_clean(zip_path: Path) -> None:
    """发出去的 zip 里只允许多出这两个文件，防止缓存/日志/测试图混进去。"""
    allowed = {f"{NAME}.exe", "使用说明.txt"}
    with zipfile.ZipFile(zip_path) as zf:
        names = zf.namelist()
    bad = []
    for n in names:
        if n.endswith("/"):
            continue
        base = n.rsplit("/", 1)[-1]
        if base not in allowed:
            bad.append(n)
    if bad:
        raise SystemExit("zip 里混进了不该有的文件：\n  " + "\n  ".join(bad))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="打包克鲁赛德万神殿脚本")
    ap.add_argument("--version", default=DEFAULT_VERSION,
                    help="版本号，如 v1.0.1（默认 v1.0.0）")
    args = ap.parse_args(argv)

    version, nums = parse_version(args.version)
    print(f"版本：{version}  →  exe 属性 {nums[0]}.{nums[1]}.{nums[2]}.0")

    try:
        import PyInstaller  # noqa: F401
        import PIL           # noqa: F401
    except ImportError:
        print("缺依赖，先装：\n"
              "  python -m venv .venv\n"
              "  .venv\\Scripts\\pip install -r requirements.txt pyinstaller")
        return 1

    vf = write_version_info(nums)
    write_version_file(version)
    build_exe(vf)
    zip_path = assemble(version)
    size = zip_path.stat().st_size / 1048576
    print(f"\n完成：{zip_path}  ({size:.1f} MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
