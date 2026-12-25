"""PyInstaller 一键打包 Windows (.exe) / Linux 独立可执行程序脚本。"""

from __future__ import annotations

import os
import subprocess
import sys


def main() -> int:
    assets_arg = f"wg_foc_studio/ui/assets{os.pathsep}wg_foc_studio/ui/assets"
    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--name",
        "WG_FOC_Studio",
        "--windowed",
        "--onefile",
        "--clean",
        "--add-data",
        assets_arg,
        "--collect-submodules",
        "pyqtgraph",
        "wg_foc_studio/__main__.py",
    ]
    print("Running:", " ".join(cmd))
    return subprocess.call(cmd)


if __name__ == "__main__":
    raise SystemExit(main())
