"""WG_FOC Studio 定制高精度矢量仪表与可视化组件库（抗锯齿 QPainter）。

包含：
- SparkKpiCard: 带顶部霓虹色条与实时趋势 Sparkline 微图的工业 KPI 卡片；
- FocVectorCompass: PMSM 定子三相轴 + 实时电角度转子 N/S 磁钢 + dq 电流矢量罗盘与转速弧表；
- Drv8323BitMatrix: TI DRV8323RS 预驱 0x00/0x01 故障寄存器芯片引脚状态灯阵；
- JsonSyntaxHighlighter: 自动化测试宏编辑器 JSON 语法高亮器。
"""

from __future__ import annotations

import math
from collections import deque

from PySide6.QtCore import QPointF, QRectF, QRegularExpression, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QConicalGradient,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPolygonF,
    QSyntaxHighlighter,
    QTextCharFormat,
    QTextDocument,
)
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)


class _SparklineCanvas(QWidget):
    """卡片右下角嵌入的轻量实时迷你走势曲线（平滑折线 + 半透明渐变底晕 + 最新点光斑）。"""

    def __init__(self, accent: str = "#00E5FF", maxlen: int = 44, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._accent = QColor(accent)
        self._data: deque[float] = deque(maxlen=maxlen)
        self.setFixedHeight(26)
        self.setMinimumWidth(72)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def push(self, value: float) -> None:
        if math.isfinite(value):
            self._data.append(float(value))
            self.update()

    def clear(self) -> None:
        self._data.clear()
        self.update()

    def paintEvent(self, _event) -> None:  # type: ignore[override]
        if len(self._data) < 2:
            return
        w = float(self.width())
        h = float(self.height())
        if w < 10 or h < 8:
            return

        vals = list(self._data)
        lo = min(vals)
        hi = max(vals)
        span = hi - lo
        if span < 1e-6:
            lo -= 1.0
            span = 2.0

        pad_x = 3.0
        pad_y = 4.0
        usable_w = w - 2.0 * pad_x
        usable_h = h - 2.0 * pad_y
        n = len(vals)

        pts: list[QPointF] = []
        for idx, v in enumerate(vals):
            x = pad_x + (idx / max(1, n - 1)) * usable_w
            y = h - pad_y - ((v - lo) / span) * usable_h
            pts.append(QPointF(x, y))

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        line_path = QPainterPath(pts[0])
        for p in pts[1:]:
            line_path.lineTo(p)

        fill_path = QPainterPath(line_path)
        fill_path.lineTo(pts[-1].x(), h - 1.0)
        fill_path.lineTo(pts[0].x(), h - 1.0)
        fill_path.closeSubpath()

        grad = QLinearGradient(0.0, pad_y, 0.0, h)
        c_top = QColor(self._accent)
        c_top.setAlpha(72)
        c_bot = QColor(self._accent)
        c_bot.setAlpha(0)
        grad.setColorAt(0.0, c_top)
        grad.setColorAt(1.0, c_bot)
        painter.fillPath(fill_path, QBrush(grad))

        pen = QPen(self._accent, 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.drawPath(line_path)

        # 末端发光实时采样点
        glow = QColor(self._accent)
        glow.setAlpha(95)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(glow)
        painter.drawEllipse(pts[-1], 4.0, 4.0)
        painter.setBrush(QColor("#F8FAFC"))
        painter.drawEllipse(pts[-1], 1.8, 1.8)
        painter.end()


class SparkKpiCard(QFrame):
    """工业旗舰 KPI 大卡片：顶部彩色霓虹边线 + 粗体数值 + 实时 Sparkline 趋势微图。"""

    def __init__(
        self,
        title: str,
        init_val: str = "--",
        accent: str = "#00E5FF",
        *,
        show_sparkline: bool = True,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._accent = accent
        self.setObjectName("sparkKpiCard")
        self.setStyleSheet(
            f"QFrame#sparkKpiCard {{"
            f"  background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #142036, stop:1 #0D1526);"
            f"  border: 1px solid #20314E;"
            f"  border-top: 2.5px solid {accent};"
            f"  border-radius: 10px;"
            f"}}"
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 8, 12, 7)
        root.setSpacing(2)

        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        self.lbl_title = QLabel(title)
        self.lbl_title.setStyleSheet("color: #8EA4C4; font-size: 11px; font-weight: 700; letter-spacing: 0.3px;")
        head.addWidget(self.lbl_title)
        head.addStretch(1)

        dot = QLabel("●")
        dot.setStyleSheet(f"color: {accent}; font-size: 8px;")
        head.addWidget(dot)
        root.addLayout(head)

        self.lbl_value = QLabel(init_val)
        self.lbl_value.setStyleSheet(f"color: {accent}; font-size: 19px; font-weight: 800;")
        root.addWidget(self.lbl_value)

        foot = QHBoxLayout()
        foot.setContentsMargins(0, 0, 0, 0)
        foot.setSpacing(6)
        self.lbl_sub = QLabel("")
        self.lbl_sub.setStyleSheet("color: #7E95B5; font-size: 10.5px; font-weight: 600;")
        foot.addWidget(self.lbl_sub, 1)

        self.spark: _SparklineCanvas | None = None
        if show_sparkline:
            self.spark = _SparklineCanvas(accent=accent)
            foot.addWidget(self.spark)
        root.addLayout(foot)

    def push_sample(self, value: float) -> None:
        if self.spark is not None:
            self.spark.push(value)


class FocVectorCompass(QWidget):
    """PMSM 永磁同步电机实时转子电角度与 FOC d-q 电流空间矢量罗盘仪表（60 FPS 抗锯齿 QPainter）。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._elec_angle_deg = 0.0
        self._speed_rpm = 0.0
        self._max_rpm = 400.0
        self._id_a = 0.0
        self._iq_a = 0.0
        self._i_max_a = 10.0
        self._power_w = 0.0
        self._state_text = "未连接"
        self._connected = False
        self.setMinimumSize(250, 265)

    def update_state(
        self,
        *,
        elec_angle_deg: float,
        speed_rpm: float,
        id_a: float,
        iq_a: float,
        power_w: float,
        state_text: str,
        connected: bool = True,
    ) -> None:
        self._elec_angle_deg = float(elec_angle_deg) % 360.0
        self._speed_rpm = float(speed_rpm)
        self._id_a = float(id_a)
        self._iq_a = float(iq_a)
        self._power_w = float(power_w)
        self._state_text = state_text
        self._connected = connected
        # 动态扩展表盘满量程以免高速打满
        abs_rpm = abs(self._speed_rpm)
        if abs_rpm > self._max_rpm * 0.9:
            self._max_rpm = max(400.0, math.ceil(abs_rpm / 100.0) * 125.0)
        self.update()

    def paintEvent(self, _event) -> None:  # type: ignore[override]
        w = float(self.width())
        h = float(self.height())
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)

        # 卡片背景框
        card_rect = QRectF(1.0, 1.0, w - 2.0, h - 2.0)
        bg_grad = QLinearGradient(0.0, 0.0, 0.0, h)
        bg_grad.setColorAt(0.0, QColor("#121D33"))
        bg_grad.setColorAt(1.0, QColor("#0A101E"))
        painter.setBrush(QBrush(bg_grad))
        painter.setPen(QPen(QColor("#1E2E4A"), 1.2))
        painter.drawRoundedRect(card_rect, 11.0, 11.0)

        # 顶部小标题
        title_font = QFont("Sans Serif", 8)
        title_font.setBold(True)
        painter.setFont(title_font)
        painter.setPen(QColor("#7DD3FC"))
        painter.drawText(QRectF(12, 8, w - 24, 18), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "FOC 转子电角 & 空间电流矢量")

        badge_col = QColor("#10B981") if self._connected else QColor("#64748B")
        painter.setPen(badge_col)
        painter.drawText(
            QRectF(12, 8, w - 24, 18),
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
            f"● {self._state_text}",
        )

        # 计算表盘圆心与半径（底部留 52px 给清晰数字胶囊）
        dial_top = 28.0
        dial_bottom = h - 54.0
        dial_h = max(80.0, dial_bottom - dial_top)
        side = min(w - 28.0, dial_h)
        cx = w * 0.5
        cy = dial_top + dial_h * 0.52
        r_outer = side * 0.45
        r_inner = r_outer * 0.72

        # 1. 外圈 240° 转速弧轨道（210° -> -30° 顺时针）
        arc_rect = QRectF(cx - r_outer, cy - r_outer, r_outer * 2.0, r_outer * 2.0)
        track_pen = QPen(QColor("#1A2942"), 7.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        painter.setPen(track_pen)
        painter.drawArc(arc_rect, 210 * 16, -240 * 16)

        # 转速进度发光弧
        frac = min(1.0, abs(self._speed_rpm) / max(1.0, self._max_rpm))
        if frac > 0.005:
            arc_grad = QConicalGradient(cx, cy, -30.0)
            arc_grad.setColorAt(0.0, QColor("#FF4D8D"))
            arc_grad.setColorAt(0.35, QColor("#FFB020"))
            arc_grad.setColorAt(0.70, QColor("#10F5A0"))
            arc_grad.setColorAt(1.0, QColor("#00E5FF"))

            glow_pen = QPen(QColor(0, 229, 255, 55), 12.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
            painter.setPen(glow_pen)
            painter.drawArc(arc_rect, 210 * 16, int(-240 * 16 * frac))

            prog_pen = QPen(QBrush(arc_grad), 6.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
            painter.setPen(prog_pen)
            painter.drawArc(arc_rect, 210 * 16, int(-240 * 16 * frac))

        # 2. 外圈精细刻度线（24 格）
        for i in range(25):
            deg = 210.0 - i * 10.0
            rad = math.radians(deg)
            is_major = (i % 6 == 0)
            r0 = r_outer - (11.5 if is_major else 8.5)
            r1 = r_outer - 5.0
            p0 = QPointF(cx + r0 * math.cos(rad), cy - r0 * math.sin(rad))
            p1 = QPointF(cx + r1 * math.cos(rad), cy - r1 * math.sin(rad))
            painter.setPen(QPen(QColor("#476288" if is_major else "#253856"), 1.4 if is_major else 0.9))
            painter.drawLine(p0, p1)

        # 3. 定子内圈底盘 + 三相 A/B/C 轴虚线标记
        stator_bg = QColor("#070C17")
        painter.setBrush(stator_bg)
        painter.setPen(QPen(QColor("#223656"), 1.3))
        painter.drawEllipse(QPointF(cx, cy), r_inner, r_inner)

        # 内同心参考圆
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor("#162339"), 1.0, Qt.PenStyle.DashLine))
        painter.drawEllipse(QPointF(cx, cy), r_inner * 0.55, r_inner * 0.55)

        axis_font = QFont("Sans Serif", 7)
        axis_font.setBold(True)
        painter.setFont(axis_font)
        for lbl, deg, col in (("A", 0.0, "#38BDF8"), ("B", 120.0, "#34D399"), ("C", 240.0, "#A78BFA")):
            rad = math.radians(deg)
            p_edge = QPointF(cx + (r_inner - 2.0) * math.cos(rad), cy - (r_inner - 2.0) * math.sin(rad))
            painter.setPen(QPen(QColor(col).darker(180), 1.0, Qt.PenStyle.DotLine))
            painter.drawLine(QPointF(cx, cy), p_edge)
            tx = cx + (r_inner + 9.5) * math.cos(rad)
            ty = cy - (r_inner + 9.5) * math.sin(rad)
            painter.setPen(QColor(col))
            painter.drawText(QRectF(tx - 8, ty - 7, 16, 14), Qt.AlignmentFlag.AlignCenter, lbl)

        # 4. 旋转转子磁钢（N 极红 / S 极青，跟随电角度实时旋转）
        e_rad = math.radians(self._elec_angle_deg)
        r_rot = r_inner * 0.72
        dx = math.cos(e_rad)
        dy = -math.sin(e_rad)
        nx = -dy
        ny = dx
        half_w = max(4.2, r_inner * 0.11)

        # N 极（熔岩红）
        n_poly = QPolygonF(
            [
                QPointF(cx + dx * r_rot, cy + dy * r_rot),
                QPointF(cx + nx * half_w, cy + ny * half_w),
                QPointF(cx - nx * half_w, cy - ny * half_w),
            ]
        )
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#F43F5E"))
        painter.drawPolygon(n_poly)

        # S 极（深海蓝）
        s_poly = QPolygonF(
            [
                QPointF(cx - dx * r_rot * 0.78, cy - dy * r_rot * 0.78),
                QPointF(cx + nx * half_w, cy + ny * half_w),
                QPointF(cx - nx * half_w, cy - ny * half_w),
            ]
        )
        painter.setBrush(QColor("#0284C7"))
        painter.drawPolygon(s_poly)

        # 5. FOC 空间电流合成矢量 Is（相对 d 轴偏角 atan2(Iq, Id)，绿色发光箭头）
        i_mag = math.hypot(self._id_a, self._iq_a)
        # 即便空载微小电流也画出一个柔和指示矢量以便看清 q 轴 90° 正交方向
        vec_frac = min(0.92, max(0.24 if self._connected else 0.0, i_mag / max(0.5, self._i_max_a * 0.45)))
        if vec_frac > 0.01:
            q_offset = math.atan2(self._iq_a, self._id_a) if i_mag > 1e-3 else (math.pi * 0.5)
            v_rad = e_rad + q_offset
            vx = cx + r_inner * vec_frac * math.cos(v_rad)
            vy = cy - r_inner * vec_frac * math.sin(v_rad)
            painter.setPen(QPen(QColor(16, 245, 160, 75), 5.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawLine(QPointF(cx, cy), QPointF(vx, vy))
            painter.setPen(QPen(QColor("#10F5A0"), 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawLine(QPointF(cx, cy), QPointF(vx, vy))
            painter.setBrush(QColor("#10F5A0"))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(QPointF(vx, vy), 3.4, 3.4)

        # 转子中心金属轴心盖
        painter.setBrush(QColor("#0F1A2E"))
        painter.setPen(QPen(QColor("#38BDF8"), 1.8))
        painter.drawEllipse(QPointF(cx, cy), 6.2, 6.2)
        painter.setBrush(QColor("#E0F2FE"))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(QPointF(cx, cy), 2.2, 2.2)

        # 6. 底部紧凑数字读数舱（RPM / 电角 / 实时功率）
        rpm_font = QFont("Sans Serif", 13)
        rpm_font.setBold(True)
        painter.setFont(rpm_font)
        painter.setPen(QColor("#F8FAFC"))
        painter.drawText(
            QRectF(8, h - 49, w - 16, 22),
            Qt.AlignmentFlag.AlignCenter,
            f"{self._speed_rpm:+.1f} RPM",
        )

        sub_font = QFont("Sans Serif", 8)
        sub_font.setBold(True)
        painter.setFont(sub_font)
        painter.setPen(QColor("#94A3B8"))
        painter.drawText(
            QRectF(8, h - 25, w - 16, 18),
            Qt.AlignmentFlag.AlignCenter,
            f"θe {self._elec_angle_deg:5.1f}°  ·  |Is| {i_mag:.2f} A  ·  {self._power_w:.1f} W",
        )
        painter.end()


class Drv8323BitMatrix(QFrame):
    """TI DRV8323RS 预驱 0x00 (Fault1) & 0x01 (VGS2) 核心故障位芯片指示灯矩阵。"""

    # (标签, 寄存器索引 0=0x00 / 1=0x01, bit位, 严重等级)
    _BITS: tuple[tuple[str, int, int, str], ...] = (
        ("FAULT", 0, 10, "fatal"),
        ("VDS_OCP", 0, 9, "fatal"),
        ("GDF", 0, 8, "fatal"),
        ("UVLO", 0, 7, "fatal"),
        ("OTSD", 0, 6, "fatal"),
        ("CPUV", 1, 6, "fatal"),
        ("VDS_HA", 0, 5, "phase"),
        ("VDS_LA", 0, 4, "phase"),
        ("VDS_HB", 0, 3, "phase"),
        ("VDS_LB", 0, 2, "phase"),
        ("VDS_HC", 0, 1, "phase"),
        ("VDS_LC", 0, 0, "phase"),
    )

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setStyleSheet("background-color: #080E1B; border: 1px solid #1C2B45; border-radius: 8px;")
        grid = QGridLayout(self)
        grid.setContentsMargins(8, 6, 8, 6)
        grid.setSpacing(5)
        self._pills: list[tuple[QLabel, int, int]] = []
        for idx, (name, reg_idx, bit, _sev) in enumerate(self._BITS):
            lbl = QLabel(name)
            lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lbl.setFixedHeight(21)
            grid.addWidget(lbl, idx // 6, idx % 6)
            self._pills.append((lbl, reg_idx, bit))
        self.update_regs(0, 0)

    def update_regs(self, reg0: int, reg1: int) -> None:
        """按 0x00 / 0x01 原始值刷新 12 颗芯片位指示灯：故障位高亮熔岩红，正常位柔和暗翠。"""
        r0 = int(reg0) & 0x7FF
        r1 = int(reg1) & 0x7FF
        for lbl, reg_idx, bit in self._pills:
            active = bool(((r0 if reg_idx == 0 else r1) >> bit) & 1)
            if active:
                lbl.setStyleSheet(
                    "background-color: rgba(239, 68, 68, 0.28); color: #FCA5A5; "
                    "border: 1px solid #EF4444; border-radius: 5px; font-size: 10px; font-weight: 800;"
                )
            else:
                lbl.setStyleSheet(
                    "background-color: rgba(16, 185, 129, 0.08); color: #4B6A82; "
                    "border: 1px solid #1B2C44; border-radius: 5px; font-size: 10px; font-weight: 600;"
                )


class JsonSyntaxHighlighter(QSyntaxHighlighter):
    """面向自动化测试宏编辑器的轻量深色 JSON 语法高亮器。"""

    def __init__(self, doc: QTextDocument) -> None:
        super().__init__(doc)
        self._rules: list[tuple[QRegularExpression, QTextCharFormat]] = []

        def _fmt(color: str, *, bold: bool = False) -> QTextCharFormat:
            f = QTextCharFormat()
            f.setForeground(QColor(color))
            if bold:
                f.setFontWeight(QFont.Weight.Bold)
            return f

        # 字符串值（琥珀暖黄）
        self._rules.append((QRegularExpression(r'"(?:\\.|[^"\\])*"'), _fmt("#FBBF24")))
        # JSON 键名（电光青，覆盖上面的通用字符串）
        self._rules.append((QRegularExpression(r'"(?:\\.|[^"\\])*"(?=\s*:)'), _fmt("#38BDF8", bold=True)))
        # 数值（翡翠绿）
        self._rules.append((QRegularExpression(r"\b-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?\b"), _fmt("#34D399")))
        # 布尔与 null（紫罗兰）
        self._rules.append((QRegularExpression(r"\b(?:true|false|null)\b"), _fmt("#C084FC", bold=True)))
        # 结构括号（银灰）
        self._rules.append((QRegularExpression(r"[\{\}\[\]]"), _fmt("#94A3B8", bold=True)))

    def highlightBlock(self, text: str) -> None:  # type: ignore[override]
        for pattern, fmt in self._rules:
            it = pattern.globalMatch(text)
            while it.hasNext():
                m = it.next()
                self.setFormat(m.capturedStart(), m.capturedLength(), fmt)
