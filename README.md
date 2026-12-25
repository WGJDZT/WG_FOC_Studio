# WG_FOC Studio

[![CI](https://github.com/WGJDZT/WG_FOC_Studio/actions/workflows/ci.yml/badge.svg)](https://github.com/WGJDZT/WG_FOC_Studio/actions/workflows/ci.yml)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![PySide6 + pyqtgraph](https://img.shields.io/badge/GUI-PySide6%20%2B%20pyqtgraph-2563EB)](#核心功能全景9-大模块)
[![Protocol](https://img.shields.io/badge/Protocol-KPCD%20Rev4.4%20%7C%20VOFA%2B%20%7C%20CAN%20MIT-16A34A)](#与-wg_foc-固件协议对齐矩阵)

面向 **[WG_FOC](https://github.com/WGJDZT/WG_FOC)** 永磁同步电机（PMSM / BLDC）固件框架的高效率桌面调试上位机与无界面自动化测试 SDK。

从设计之初即同时兼顾 **现场使用者（开箱即用、零门槛调机与安全排障）** 与 **固件/算法开发者（协议底层透视、离线 DARE/极零点/ADRC 整定、自动化产测宏与 Python SDK 扩展）** 双重视角，并内置 **200 Hz 高保真虚拟 CDFOC v4.3.1 + PMSM 仿真后端**——无需上电接板，即可零风险体验全部 9 大模块。

---

## 架构总览

`WG_FOC Studio` 采用严格分层解耦架构：**底层协议层（`protocol/`）、传输与仿真层（`transport/`）、DSP/自整定引擎（`analysis/`）与测试宏引擎（`plugins/`）完全零 Qt 依赖**，既驱动上层 PySide6 + pyqtgraph 桌面端，也可直接被产测脚本、CI 自动化验证或第三方 Python 系统作为 SDK 导入调用。

```mermaid
flowchart LR
    subgraph PC["WG_FOC Studio 上位机 (Python / PySide6)"]
        UI["主窗口 MainWindow<br/>开发者 9 页 / 使用者 5 页<br/>全局 Esc 急停"]
        SESS["StudioSession 双通道会话中枢"]
        DSP["DSP & 自整定引擎<br/>FFT / 阶跃 / 极零点 / LQR DARE / ADRC / 陷波"]
        MACRO["自动化宏引擎 & 协议抓包器"]
        SDK["纯 Python 协议 SDK<br/>KPCD Rev4.4 / VOFA+ / Blackbox / CAN MIT"]
        SIM["虚拟 CDFOC v4.3.1 + PMSM 200Hz 仿真器"]
    end

    subgraph HW["WG_FOC 驱动板 (STM32G431 + DRV8323RS + TLE5014 + CDCTL01A)"]
        KPCD["主口 RS-485 / CDBUS / UART<br/>KPCD Rev4.4 端口 0x01/0x05/0x06/0x08"]
        DBG["副口 PB10 DBG_TX<br/>VOFA+ JustFloat + 64 帧 BB CSV"]
        CAN["CAN-FD / CAN 2.0B<br/>8 字节 MIT 关节协议"]
    end

    UI <--> SESS
    UI <--> DSP
    UI <--> MACRO
    SESS <--> SDK
    MACRO <--> SDK
    SDK <-->|"主口控制/参数/IAP"| KPCD
    SDK <-->|"副口独立线程高速波形 + 黑匣子"| DBG
    SDK <-->|"SocketCAN / PCAN / GS-USB"| CAN
    SDK <-->|"免硬件一键切换"| SIM
```

---

## 双视角工作流设计

在顶部工具栏可随时一键切换 **【现场使用者精简 (5 页)】** 与 **【开发者全功能 (9 页)】**：

| 视角模式 | 可见页签 | 典型工作流 |
| :--- | :--- | :--- |
| **现场使用者精简 (5 页)** | 总控仪表盘、高速示波器 & FFT、多路径调参台、六步自校准 & 补偿、故障黑匣子 (64 帧) | 1. 选端口连板（或先用虚拟仿真熟悉操作）<br/>2. 在「六步自校准」顺序完成极对数/相电阻电感/零位/抗齿槽标定并一键存 Flash<br/>3. 在「总控仪表盘」切模式运行，遇保护跳闸自动弹出 64 帧黑匣子定位原因 |
| **开发者全功能 (9 页)** | 含以上 5 页 + **全量寄存器表**、**CAN MIT 关节**、**IAP 固件升级**、**协议抓包 & 宏脚本** | 1. 在「多路径调参台」根据编译路径（`CASCADE_PID` / `HYBRID_LQR` / `ADRC`）离线算 DARE/极零点/陷波 Bode 并一键下发<br/>2. 在「全量寄存器表」按分组过滤、Diff 对比出厂默认值、导入导出 JSON 配方、安全先 ACK 后切 MAC/波特率<br/>3. 在「协议抓包 & 宏脚本」实时抓包分析十六进制帧并运行 JSON 自动化验收宏<br/>4. 通过端口 `0x08` IAP 擦写读 + 流式 CRC16 在线升级固件 |

---

## 核心功能全景（9 大模块）

| # | 模块页签 | 核心能力 |
| :-: | :--- | :--- |
| 1 | **总控仪表盘** | 6 路大字号实时 KPI 卡片（母线电压、相电流 $I_d/I_q$、机械转速、多圈位置、绕组温度、运行状态）；支持全部 7 种 KPCD 运行模式（IDLE / 开环电压 / 电流 / 速度 / 位置 / S-T 轨迹规划 / 阻抗）；快捷步进与滑条给定；32 位故障中文排查建议；虚拟故障一键注入 |
| 2 | **高速示波器 & FFT** | 基于 `pyqtgraph` 的 8 通道暗色高帧率示波器；支持 **独立副口 VOFA+ JustFloat 高速流** 与 **主口 KPCD 遥测** 双数据源无缝切换；双游标 $\Delta t / \Delta y$ 测量；汉宁窗实时 FFT 频谱与前 3 主谐振峰标定（一键辅助机械谐振陷波整定）；阶跃响应自动评估（上升时间 $t_r$、超调量 %、$\pm 2\%$ 调节时间 $t_s$、稳态误差）；原始数据 CSV 导出 |
| 3 | **多路径调参台** | 自适应切换 **`CASCADE_PID` 串级 PID**、**`HYBRID_LQR` 离散最优 LQI**、**`ADRC` 线性自抗扰** 三条固件编译路径的寄存器视图；内置极零点电流环 PI 计算器、与 `WG_FOC/control/lqr.c` 逐公式一致的精确 ZOH + 2×2/3×3 DARE 求解器、ADRC `b0_ms` 换算、二阶陷波器幅频 Bode 实时预览；全套参数 JSON 保存/加载 |
| 4 | **六步自校准 & 补偿** | 6 步上电建机引导向导（母线检检 → 极对数/RL 辨识 → 编码器零位与偏置 → 256 点抗齿槽采集 → 静摩擦/死区/磁链补偿 → 保存 Flash）；256 点齿槽转矩补偿查找表曲线可视化；3 通道线性霍尔实时 ADC 进度条与量程校准 |
| 5 | **故障黑匣子 (64 帧)** | 自动从 `PB10 DBG_TX` 混合流中无损分离 `BB,idx,id,iq,ud,uq,vbus,elec_ang,spd,fault` 文本行，收到 64 帧自动高亮页签；三联同步时间轴波形（$I_d/I_q$、$U_d/U_q/V_{\text{bus}}$、电角度/转速）配合红色垂直触发游标直指故障发生瞬间；全 64 帧中文故障译码表；支持离线 CSV 导入回放与导出归档 |
| 6 | **全量寄存器表** | 覆盖全部 70+ KPCD Rev4.4 寄存器（按系统/总线/电机/控制/规划/保护/实时遥测分组）；关键词模糊搜索；实时值与出厂默认值（`0x01 READ_DFT`）自动 Diff 高亮；双击表格内联修改并下发；支持全量参数 JSON 导出/回灌；严格遵循先收旧地址 ACK 再切主站参数的原子 MAC/波特率切换 + 软复位 |
| 7 | **CAN MIT 关节** | 严格对齐 `WG_FOC/comm/can_mit.c` 8 字节大端位序（`pos[16]\|vel[12]\|kp[12]\|kd[12]\|torque_ff[12]`）；实时展示发送 8B 十六进制报文与反馈帧解码；一键使能（`0xFC`）/失能（`0xFD`）/设零（`0xFE`）；内置正弦阻抗轨迹发生器与实时跟踪曲线；支持 `python-can`（SocketCAN / PCAN / GS-USB）与离线虚拟 MIT 关节双后端 |
| 8 | **IAP 固件升级** | 完整实现 KPCD 端口 `0x08` 在线烧录流水线：擦除（`0x2F`）→ 128 字节分片写（`0x20`）→ 流式 Modbus CRC-16 校验（`0x10`）→ 软复位进 APP；支持加载 `.bin` 固件或一键生成 4 KB 验证测试镜像；实时进度条与吞吐率（KB/s）统计 |
| 9 | **协议抓包 & 宏脚本** | 实时捕获主口全部 TX/RX KPCD 原始帧并自动解码端口/子命令/寄存器名；自定义原始帧拼装与下发；可编辑 JSON 声明式自动化测试宏（内置「速度双阶跃闭环验收」「S/T 规划 $\pm 90^\circ$ 往复定位验收」「上电健康巡检」3 套范例），断言失败或手动中止自动触发急停保护 |

---

## 与 WG_FOC 固件协议对齐矩阵

| 通道 / 协议 | 对应固件源码 | 上位机实现与验证 |
| :--- | :--- | :--- |
| **KPCD Rev4.4 主协议**<br/>(端口 `0x01`/`0x05`/`0x06`/`0x08`/`0x09`) | `WG_FOC/comm/kpcd_protocol.c`<br/>`WG_FOC/comm/kpcd_regmap.h`<br/>`WG_FOC/tests/test_kpcd_protocol.c` | [`kpcd_protocol.py`](wg_foc_studio/protocol/kpcd_protocol.py) / [`kpcd_regmap.py`](wg_foc_studio/protocol/kpcd_regmap.py)<br/>全部官方十六进制测试向量（含 IAP CRC `0xCFB0`）逐字节验证通过 |
| **VOFA+ JustFloat 高速波形**<br/>(尾帧 `0x00 0x00 0x80 0x7F`) | `WG_FOC/comm/scope.c`<br/>`WG_FOC/app/motor_app.c` (`id, iq, elec_angle, mech_speed`) | [`vofa_scope.py`](wg_foc_studio/protocol/vofa_scope.py)<br/>支持与 `BB,...` 文本穿插时的无损解复用与残包噪声自恢复 |
| **64 帧故障黑匣子 CSV**<br/>(`BB,idx,id,iq,ud,uq,vbus,elec_ang,spd,fault`) | `WG_FOC/app/motor_app.c` (`foc_app_dump_blackbox`)<br/>`WG_FOC/protection/fault.h` (Bit0..14) | [`blackbox.py`](wg_foc_studio/protocol/blackbox.py) / [`fault_codes.py`](wg_foc_studio/protocol/fault_codes.py)<br/>含 DRV8323RS 预驱故障（Bit11）等全 15 项中文排查建议 |
| **CAN 8 字节 MIT 关节协议** | `WG_FOC/comm/can_mit.h`<br/>`WG_FOC/comm/can_mit.c` | [`can_mit.py`](wg_foc_studio/protocol/can_mit.py) / [`can_transport.py`](wg_foc_studio/transport/can_transport.py)<br/>大端位拼接与 `0xFC`/`0xFD`/`0xFE` 特殊帧逐比特一致 |
| **多路径自整定算法** | `WG_FOC/control/lqr.c`<br/>`WG_FOC/control/adrc.c`<br/>`WG_FOC/control/current_loop.c` | [`autotune.py`](wg_foc_studio/analysis/autotune.py)<br/>精确 ZOH 积分核 + 2×2/3×3 DARE + 极零点对消 + 陷波器 Bode |

---

## 快速开始

### 1. 环境安装（Python 3.10+）

```bash
git clone https://github.com/WGJDZT/WG_FOC_Studio.git
cd WG_FOC_Studio
pip install -e ".[dev]"
```

### 2. 启动图形界面

```bash
# 直接启动（默认选中虚拟仿真，点击【连接设备】即可体验）
wg-foc-studio

# 或直接自动连接内置虚拟 CDFOC v4.3.1 仿真电机启动
python -m wg_foc_studio --sim
```

> **安全快捷键**：在任意页签下按下键盘 `Esc` 键，都会立即触发全局 **急停 E-STOP**（向驱动板连续下发 `state=0` 无回复 + 有回复双保险封波）。

### 3. 无界面 Python SDK 与自动化产测示例

得益于协议与传输层零 Qt 依赖，可在产测脚本、CI 或 Jupyter 中直接调用：

```python
from wg_foc_studio.plugins import builtin_macros, run_macro_recipe
from wg_foc_studio.transport import KpcdClient, SerialByteTransport, VirtualCdfocTransport

# 实机模式：transport = SerialByteTransport("/dev/ttyUSB0", baudrate=1_000_000)
transport = VirtualCdfocTransport(mac=0xFE)
transport.open()
try:
    client = KpcdClient(transport, target_mac=0xFE)
    print("设备信息:", client.query_info())
    client.refresh_cur_scale()

    # 运行内置闭环验收宏（自动执行速度阶跃 / 位置规划 / 健康巡检）
    for recipe in builtin_macros():
        report = run_macro_recipe(client, recipe, on_log=print)
        assert report.passed
finally:
    transport.close()
```

---

## 运行测试与静态检查

```bash
# 代码静态检查
ruff check wg_foc_studio tests scripts

# 运行全量测试（协议逐字节向量 + CAN MIT/黑匣子/DSP + 虚拟 PMSM + 无头 Qt GUI 9 页签冒烟）
QT_QPA_PLATFORM=offscreen pytest -v
```

---

## 打包独立可执行文件（Windows `.exe` / Linux / macOS）

仓库已内置 [PyInstaller 打包脚本](scripts/build_exe.py)，无需用户本地安装 Python 环境即可分发给现场工程师使用：

```bash
pip install pyinstaller
python scripts/build_exe.py
# 输出目录：dist/WG_FOC_Studio/（或加 --onefile 生成单文件可执行程序）
```

---

## 目录结构

```text
WG_FOC_Studio/
├── wg_foc_studio/
│   ├── protocol/          # 纯 Python 协议 SDK（CRC16 / KPCD / 70+ 寄存器表 / VOFA+ / 黑匣子 / CAN MIT / 故障字典）
│   ├── transport/         # 传输抽象层（SerialByteTransport / CanMitSession / KpcdClient / VirtualCdfocTransport）
│   ├── analysis/          # DSP（汉宁窗 FFT、阶跃响应指标）与多路径自整定（极零点 / DARE / ADRC / 陷波 Bode）
│   ├── plugins/           # JSON 可序列化自动化测试宏引擎与 3 套内置闭环验收配方
│   └── ui/                # PySide6 + pyqtgraph 暗色工业主题、双通道会话控制器、主窗口与 9 大功能页签
├── tests/                 # 协议固件向量、CAN MIT/黑匣子/DSP、虚拟 PMSM 闭环与无头 Qt GUI 冒烟测试
├── scripts/build_exe.py   # PyInstaller 一键跨平台打包脚本
├── .github/workflows/     # GitHub Actions CI（Python 3.10 & 3.12）
└── pyproject.toml         # PEP 621 项目与依赖配置
```

---

## License

MIT License — 详见 [LICENSE](LICENSE)。
