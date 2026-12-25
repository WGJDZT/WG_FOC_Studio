"""可扩展自动化测试宏与产测脚本引擎（面向开发者自定义阶跃验收、老化拷机与自动标定）。"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from wg_foc_studio.config import default_macros_dir
from wg_foc_studio.protocol import (
    COUNTS_PER_REV,
    KPCD_STATE_IDLE,
    KPCD_STATE_SPEED,
    KPCD_STATE_TP_PROFILE,
    RAD_TO_COUNTS,
)
from wg_foc_studio.transport import KpcdClient


@dataclass
class MacroStep:
    """单条声明式测试指令。"""

    action: str  # "write_reg" | "sleep_ms" | "assert_telemetry" | "set_zero" | "clear_fault" | "estop"
    params: dict[str, Any] = field(default_factory=dict)
    comment: str = ""


@dataclass
class MacroRecipe:
    """可序列化为 JSON 的自动化测试宏配方。"""

    name: str
    description: str
    steps: list[MacroStep]

    def to_json(self) -> str:
        return json.dumps(
            {
                "name": self.name,
                "description": self.description,
                "steps": [
                    {"action": s.action, "params": s.params, "comment": s.comment} for s in self.steps
                ],
            },
            ensure_ascii=False,
            indent=2,
        )

    @classmethod
    def from_json(cls, text: str) -> MacroRecipe:
        raw = json.loads(text)
        steps = [
            MacroStep(
                action=str(item["action"]),
                params=dict(item.get("params", {})),
                comment=str(item.get("comment", "")),
            )
            for item in raw.get("steps", [])
        ]
        return cls(
            name=str(raw.get("name", "未命名宏")),
            description=str(raw.get("description", "")),
            steps=steps,
        )


@dataclass
class MacroRunReport:
    """宏执行汇总报告。"""

    recipe_name: str
    passed: bool
    logs: list[str]
    elapsed_s: float


def builtin_macros() -> list[MacroRecipe]:
    """内置 3 套面向现场与开发者的经典自动化验收宏。"""
    return [
        MacroRecipe(
            name="速度双阶跃闭环验收",
            description="清故障 -> 速度模式 10 rad/s -> 校验转速 -> 反转 -10 rad/s -> 安全停机",
            steps=[
                MacroStep("clear_fault", {}, "清除历史锁存故障"),
                MacroStep("write_reg", {"reg": "state", "value": KPCD_STATE_SPEED}, "进入速度闭环"),
                MacroStep(
                    "write_reg",
                    {"reg": "tgt_speed", "value": int(round(10.0 * RAD_TO_COUNTS))},
                    "正向阶跃 +10 rad/s",
                ),
                MacroStep("sleep_ms", {"ms": 450}, "等待正向稳态建立"),
                MacroStep(
                    "assert_telemetry",
                    {"field": "speed_rad_s", "min": 8.0, "max": 12.0},
                    "验证正向稳态转速在 [8, 12] rad/s",
                ),
                MacroStep(
                    "write_reg",
                    {"reg": "tgt_speed", "value": int(round(-10.0 * RAD_TO_COUNTS))},
                    "反向阶跃 -10 rad/s",
                ),
                MacroStep("sleep_ms", {"ms": 550}, "等待反向稳态建立"),
                MacroStep(
                    "assert_telemetry",
                    {"field": "speed_rad_s", "min": -12.0, "max": -8.0},
                    "验证反向稳态转速在 [-12, -8] rad/s",
                ),
                MacroStep("write_reg", {"reg": "state", "value": KPCD_STATE_IDLE}, "测试完成安全悬空停机"),
            ],
        ),
        MacroRecipe(
            name="S/T 规划 ±90° 往复定位验收",
            description="设零点 -> 规划模式转至 +0.25 圈 -> 校验位置 -> 回零 -> 安全停机",
            steps=[
                MacroStep("clear_fault", {}, "清除历史故障"),
                MacroStep("set_zero", {}, "以当前机械角设为零位"),
                MacroStep("write_reg", {"reg": "state", "value": KPCD_STATE_TP_PROFILE}, "切入 S/T 轨迹规划模式"),
                MacroStep(
                    "write_reg",
                    {"reg": "tp_pos", "value": int(0.25 * COUNTS_PER_REV)},
                    "规划目标 +90° (+0.25 rev)",
                ),
                MacroStep("sleep_ms", {"ms": 550}, "等待轨迹运行到位"),
                MacroStep(
                    "assert_telemetry",
                    {"field": "pos_rev", "min": 0.21, "max": 0.29},
                    "验证到位位置在 0.25 ± 0.04 rev 内",
                ),
                MacroStep("write_reg", {"reg": "tp_pos", "value": 0}, "平滑回归 0° 原点"),
                MacroStep("sleep_ms", {"ms": 550}, "等待回零到位"),
                MacroStep("write_reg", {"reg": "state", "value": KPCD_STATE_IDLE}, "测试完成安全停机"),
            ],
        ),
        MacroRecipe(
            name="上电健康与母线温度巡检",
            description="无动力安全巡检母线电压 (10~55V)、绕组温度 (<75°C) 与零故障位",
            steps=[
                MacroStep("assert_telemetry", {"field": "vbus_v", "min": 10.0, "max": 55.0}, "检查母线电压范围"),
                MacroStep(
                    "assert_telemetry", {"field": "temp_motor_c", "min": -10.0, "max": 75.0}, "检查电机温度"
                ),
                MacroStep("assert_telemetry", {"field": "error_flag", "min": 0, "max": 0}, "检查无活动故障"),
            ],
        ),
    ]


def run_macro_recipe(
    client: KpcdClient,
    recipe: MacroRecipe,
    *,
    on_log: Callable[[str], None] | None = None,
    stop_flag: Callable[[], bool] | None = None,
) -> MacroRunReport:
    """同步顺序执行一条宏配方，每步输出中文日志并在失败/中止时自动急停保护。"""
    t0 = time.monotonic()
    logs: list[str] = []
    passed = True

    def emit(msg: str) -> None:
        logs.append(msg)
        if on_log is not None:
            on_log(msg)

    emit(f"▶ 开始执行自动化宏：{recipe.name}")
    try:
        for idx, step in enumerate(recipe.steps, start=1):
            if stop_flag is not None and stop_flag():
                emit("⏹ 用户手动中止，立即执行安全停机")
                client.emergency_stop()
                passed = False
                break

            desc = f" ({step.comment})" if step.comment else ""
            if step.action == "write_reg":
                reg_name = str(step.params["reg"])
                val = step.params["value"]
                client.write_register(reg_name, val)
                emit(f"  [{idx}] 写寄存器 {reg_name} = {val}{desc}")
            elif step.action == "sleep_ms":
                ms = max(0, int(step.params.get("ms", 100)))
                emit(f"  [{idx}] 等待 {ms} ms{desc}")
                end_t = time.monotonic() + ms / 1000.0
                while time.monotonic() < end_t:
                    if stop_flag is not None and stop_flag():
                        break
                    time.sleep(min(0.02, max(0.0, end_t - time.monotonic())))
            elif step.action == "clear_fault":
                client.clear_fault()
                emit(f"  [{idx}] 清除故障{desc}")
            elif step.action == "set_zero":
                client.set_zero_position()
                emit(f"  [{idx}] 设当前位置为零点{desc}")
            elif step.action == "estop":
                client.emergency_stop()
                emit(f"  [{idx}] 急停{desc}")
            elif step.action == "assert_telemetry":
                tel = client.read_telemetry()
                fld = str(step.params["field"])
                actual = float(getattr(tel, fld))
                lo = float(step.params.get("min", float("-inf")))
                hi = float(step.params.get("max", float("inf")))
                if lo <= actual <= hi:
                    emit(f"  [{idx}] ✅ 断言通过: {fld} = {actual:.3f} ∈ [{lo}, {hi}]{desc}")
                else:
                    emit(f"  [{idx}] ❌ 断言失败: {fld} = {actual:.3f} ∉ [{lo}, {hi}]{desc}")
                    passed = False
                    client.emergency_stop()
                    break
            else:
                emit(f"  [{idx}] ⚠ 未知动作: {step.action}")
                passed = False
                break
    except Exception as exc:
        emit(f"  ❌ 执行异常: {exc}")
        passed = False
        try:
            client.emergency_stop()
        except Exception:
            pass

    elapsed = time.monotonic() - t0
    emit(f"{'✅ 全部通过' if passed else '❌ 执行失败'} — 用时 {elapsed:.2f} s")
    return MacroRunReport(recipe_name=recipe.name, passed=passed, logs=logs, elapsed_s=elapsed)


def discover_user_macros(macros_dir: Path | None = None) -> list[tuple[Path, MacroRecipe]]:
    """自动扫描用户自定义宏目录中的 *.json 配方文件（跳过非法 JSON 避免阻塞启动）。"""
    folder = macros_dir if macros_dir is not None else default_macros_dir()
    if not folder.is_dir():
        return []
    discovered: list[tuple[Path, MacroRecipe]] = []
    for p in sorted(folder.glob("*.json")):
        try:
            recipe = MacroRecipe.from_json(p.read_text(encoding="utf-8"))
            discovered.append((p, recipe))
        except Exception:
            continue
    return discovered


def save_user_macro(recipe: MacroRecipe, macros_dir: Path | None = None, filename: str = "") -> Path:
    """将自定义测试宏配方持久化保存为用户宏目录下的 .json 文件。"""
    folder = macros_dir if macros_dir is not None else default_macros_dir()
    folder.mkdir(parents=True, exist_ok=True)
    if filename:
        stem = Path(filename).stem
    else:
        safe = "".join(ch if (ch.isalnum() or ch in ("_", "-", " ")) else "_" for ch in recipe.name).strip()
        stem = safe or "custom_macro"
    target = folder / f"{stem}.json"
    target.write_text(recipe.to_json(), encoding="utf-8")
    return target
