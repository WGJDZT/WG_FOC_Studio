"""持久化用户偏好设置与自定义宏脚本目录管理（零 Qt 依赖 JSON 存储）。"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path


@dataclass
class StudioSettings:
    """记住上次调试环境偏好，避免每次重启重新选择端口、波特率与视角。"""

    conn_mode: str = "sim"  # "sim" | "serial"
    main_port: str = ""
    baudrate: int = 1_000_000
    scope_port: str = ""
    target_mac: int = 0xFE
    view_mode: str = "dev"  # "dev" | "user"
    poll_interval_ms: int = 40
    ctrl_path_idx: int = 0
    scope_window_s: float = 5.0


def default_config_dir() -> Path:
    """返回默认跨平台用户配置目录 ~/.config/wg_foc_studio。"""
    return Path.home() / ".config" / "wg_foc_studio"


def default_macros_dir(config_dir: Path | None = None) -> Path:
    """返回用户自定义 JSON 自动化测试宏存放目录。"""
    base = config_dir if config_dir is not None else default_config_dir()
    return base / "macros"


def load_studio_settings(path: Path | None = None) -> StudioSettings:
    """加载持久化配置；若不存在或损坏则平滑回退到出厂默认值。"""
    cfg_path = path if path is not None else (default_config_dir() / "settings.json")
    if not cfg_path.is_file():
        return StudioSettings()
    try:
        raw = json.loads(cfg_path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return StudioSettings()
        defaults = asdict(StudioSettings())
        merged = {k: raw.get(k, v) for k, v in defaults.items()}
        return StudioSettings(
            conn_mode=str(merged["conn_mode"]),
            main_port=str(merged["main_port"]),
            baudrate=int(merged["baudrate"]),
            scope_port=str(merged["scope_port"]),
            target_mac=int(merged["target_mac"]) & 0xFF,
            view_mode=str(merged["view_mode"]),
            poll_interval_ms=max(15, min(1000, int(merged["poll_interval_ms"]))),
            ctrl_path_idx=int(merged["ctrl_path_idx"]),
            scope_window_s=float(merged["scope_window_s"]),
        )
    except Exception:
        return StudioSettings()


def save_studio_settings(settings: StudioSettings, path: Path | None = None) -> Path:
    """原子保存当前调试偏好至 JSON 文件。"""
    cfg_path = path if path is not None else (default_config_dir() / "settings.json")
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = cfg_path.with_suffix(".json.tmp")
    tmp_path.write_text(
        json.dumps(asdict(settings), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    tmp_path.replace(cfg_path)
    return cfg_path
