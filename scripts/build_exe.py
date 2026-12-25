"""PyInstaller 一键打包 Windows (.exe) / Linux 独立可执行程序脚本。"""

from __future__ import annotations

import subprocess
import sys


def main() -> int:
    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--name",
        "WG_FOC_Studio",
        "--windowed",
        "--onefile",
        "--clean",
        "--collect-submodules",
        "pyqtgraph",
        "wg_foc_studio/__main__.py",
    ]
    print("Running:", " ".join(cmd))
    return subprocess.call(cmd)


if __name__ == "__main__":
    raise SystemExit(main())
