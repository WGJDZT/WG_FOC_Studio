"""WG_FOC Studio 命令行与桌面启动入口（支持 --sim 直接进入虚拟 CDFOC 离线演示模式）。"""

from __future__ import annotations

import argparse
import sys

from wg_foc_studio import __version__


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="wg-foc-studio",
        description="WG_FOC Studio — 永磁同步电机全栈调试与协议分析上位机",
    )
    parser.add_argument(
        "--sim",
        "--demo",
        action="store_true",
        dest="auto_sim",
        help="启动后自动连接内置虚拟 CDFOC v4.3.1 + PMSM 仿真驱动板",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    args = parser.parse_args(argv)

    # 延迟导入 Qt，确保 --help / --version 命令行查询零开销响应
    from PySide6.QtWidgets import QApplication

    from wg_foc_studio.ui.main_window import MainWindow
    from wg_foc_studio.ui.theme import apply_studio_theme

    app = QApplication(sys.argv)
    apply_studio_theme(app)
    win = MainWindow(auto_sim=args.auto_sim)
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
