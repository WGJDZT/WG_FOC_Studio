# WG_FOC Studio

[![CI](https://github.com/WGJDZT/WG_FOC_Studio/actions/workflows/ci.yml/badge.svg)](https://github.com/WGJDZT/WG_FOC_Studio/actions/workflows/ci.yml)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![PySide6 + pyqtgraph](https://img.shields.io/badge/GUI-PySide6%20%2B%20pyqtgraph-2563EB)](#核心功能全景9-大模块)
[![Protocol](https://img.shields.io/badge/Protocol-KPCD%20Rev4.4%20%7C%20WG--CDNP%20v2%20%7C%20VOFA%2B%20%7C%20CAN%20MIT-16A34A)](#与-wg_foc-固件协议对齐矩阵)

面向 **[WG_FOC](https://github.com/WGJDZT/WG_FOC)** 永磁同步电机（PMSM / BLDC）固件框架的高效率桌面调试上位机与无界面自动化测试 SDK。

全面支持 **KPCD Rev4.4 向下兼容层** 与全新设计的 **WG-CDNP v2 协议扩展层**（单一 JSON Schema 驱动双端零漂移同步，SHA-256 哈希 `0xB63FCCFD`）：原生兼容 **CDFOC v4.3.1 (STM32G431 单轴)** 与 **WG Dual FOC R5 (AT32F435RGT7 双轴隔离板，单物理口双 MAC `0x01`/`0x02`)**，连接/切轴自动发现硬件板型、有感传感器（SPI 磁编 / 线性霍尔 / ABZ / 120° 开关霍尔）、控制路径与编译特性；支持 `0x11 FULL_MOTOR_ID` 一键有感全套参数辨识与电机铭牌回读、单总线直拉 64 帧二进制黑匣子、分片读写并校 CRC-16 原子提交 256 点齿槽表与 64 点 INL 表、按板型自适应解码 DRV8323RS SPI 故障字或 R5 板级安全联锁状态，以及多轴预装 + `0xFF` 广播同步齐发。内置 **单轴 CDFOC、WG Dual R5 双轴与 3 轴共享虚拟 RS-485 200 Hz PMSM 仿真后端**——无需上电接板，即可零风险体验全部 9 大模块。

---

## 界面实拍预览

> 以下全部截图均由 [`scripts/capture_screenshots.py`](scripts/capture_screenshots.py) 直接在真实 Qt 界面运行态离屏渲染生成。

### 总控仪表盘（左侧矢量导航轨 · WG-CDNP 能力徽章 · 6 路 Sparkline KPI · FOC 转子矢量罗盘 · DRV8323RS 12 位芯片灯阵）

![WG_FOC Studio 总控仪表盘](docs/images/01_dashboard.png)

### 核心调试与分析页签全景

| 高速示波器 & 闭环扫频实测 Bode（霓虹渐晕 · `-3 dB` 带宽 / 相干度） | 示波器 dq 电流空间矢量圆（50%/100% 限幅环）& 线性霍尔李萨如相平面 |
| :---: | :---: |
| ![闭环扫频实测 Bode](docs/images/02_scope_bode.png) | ![dq 矢量圆与霍尔相平面](docs/images/03_scope_dq_hall.png) |
| **多路径调参台（自动识别控制路径 · HYBRID_LQR + WG-CDNP 高级补偿）** | **六步上电自校准向导（0x11 RPC）& 256 点齿槽表（0x12 BLOB）** |
| ![多路径调参台与 DARE 求解](docs/images/04_tuning_lqr.png) | ![六步自校准与齿槽补偿](docs/images/05_calib_anticog.png) |
| **64 帧故障黑匣子三联同步回放（单总线 0x12 BLOB 拉取 + 重装待命）** | **KPCD / WG-CDNP v2 实时协议抓包仪 & IDE 级 JSON 高亮自动化宏台** |
| ![64 帧故障黑匣子回放](docs/images/06_blackbox_64f.png) | ![协议抓包与自动化宏](docs/images/07_inspector_macro.png) |

---

## 架构总览

`WG_FOC Studio` 采用严格分层解耦架构：**底层协议层（`protocol/`）、传输与仿真层（`transport/`）、DSP/自整定引擎（`analysis/`）与测试宏引擎（`plugins/`）完全零 Qt 依赖**，既驱动上层 PySide6 + pyqtgraph 桌面端，也可直接被产测脚本、CI 自动化验证或第三方 Python 系统作为 SDK 导入调用。

```mermaid
flowchart LR
    subgraph PC["WG_FOC Studio 上位机 (Python / PySide6)"]
        UI["主窗口 MainWindow<br/>开发者 9 页 / 使用者 5 页<br/>自动识别编译路径 · 全局 Esc 急停"]
        SESS["StudioSession 双通道会话中枢<br/>0x10 能力发现 + 0x13 2Hz 硬件诊断"]
        DSP["DSP & 自整定引擎<br/>FFT / 阶跃 / 极零点 / LQR DARE / ADRC / 陷波"]
        MACRO["自动化宏引擎 & 协议抓包器"]
        SDK["纯 Python 协议 SDK<br/>KPCD Rev4.4 + WG-CDNP v2 / VOFA+ / Blackbox / CAN MIT"]
        SIM["单轴 / 3 轴共享虚拟 RS-485 200Hz 仿真器"]
    end

    subgraph HW["WG_FOC 驱动板 (STM32G431 + DRV8323RS + TLE5014 + CDCTL01A)"]
        KPCD["主口 RS-485 / CDBUS / UART<br/>KPCD (0x01/0x05/0x06/0x08) + WG-CDNP v2 (0x10..0x14)"]
        DBG["副口 PB10 DBG_TX<br/>动态 4 通道 VOFA+ JustFloat + 64 帧 BB CSV"]
        CAN["CAN-FD / CAN 2.0B<br/>8 字节 MIT 关节协议"]
    end

    UI <--> SESS
    UI <--> DSP
    UI <--> MACRO
    SESS <--> SDK
    MACRO <--> SDK
    SDK <-->|"主口控制 / 135+寄存器 / RPC / BLOB / SYNC / IAP"| KPCD
    SDK <-->|"副口独立线程高速波形 + 黑匣子"| DBG
    SDK <-->|"SocketCAN / PCAN / GS-USB"| CAN
    SDK <-->|"免硬件一键切换"| SIM
```

---

## 双视角工作流设计

在顶部工具栏可随时一键切换 **【现场使用者精简 (5 页)】** 与 **【开发者全功能 (9 页)】**：

| 视角模式 | 可见页签 | 典型工作流 |
| :--- | :--- | :--- |
| **现场使用者精简 (5 页)** | 总控仪表盘、高速示波器 & FFT、多路径调参台、六步自校准 & 补偿、故障黑匣子 (64 帧) | 1. 选端口连板（自动探测 `0x10 CAPABILITY` 与 `0x13 DIAG`，零手动猜测固件配置）<br/>2. 在「六步自校准」经 `0x11 RPC` 顺序完成零偏/RsLs/对齐/磁链/齿槽标定并一键存 Flash<br/>3. 在「总控仪表盘」切模式运行，遇保护跳闸自动点亮 DRV8323RS 芯片灯阵并单总线拉取 64 帧黑匣子定位原因 |
| **开发者全功能 (9 页)** | 含以上 5 页 + **全量寄存器表**、**CAN MIT 关节**、**IAP 固件升级**、**协议抓包 & 宏脚本** | 1. 在「多路径调参台」根据自动识别的控制路径（`CASCADE_PID` / `HYBRID_LQR` / `ADRC`）求解 DARE/极零点/陷波并直写 `0x0500..0x0654` 高级 SI 寄存器<br/>2. 在「全量寄存器表」检索全部 **135 项寄存器**（71 项传统 KPCD + 64 项 WG-CDNP SI 寄存器）、对比出厂默认值 Diff、安全切 MAC/波特率<br/>3. 在「协议抓包 & 宏脚本」实时解码全部 0x01..0x14 端口帧并运行 JSON 自动化验收宏<br/>4. 通过端口 `0x08` IAP 擦写读 + 流式 CRC16 在线升级固件 |

---

## 核心功能全景（9 大模块）

| # | 模块页签 | 核心能力 |
| :-: | :--- | :--- |
| 1 | **总控仪表盘** | 6 路带 Sparkline 实时 KPI 卡片；FOC 实时转子矢量罗盘；支持全部 7 种 KPCD 运行模式；内置实时闭环信号与线性扫频激励发生器；**连接 R5 / 多轴总线时自动呈现【双轴 `0x14 SYNC` 同步齐发控制台】一键完成双轴预装、`0xFF` 单边沿 PC9 ARM 齐发与双轴急停**；通过 `0x13 DIAG` 按板型自适应显示 DRV8323RS 12 位芯片灯阵或 R5 板级联锁状态栏及 ISR 均/峰值耗时；一键导出单文件 HTML 调试验收报告 |
| 2 | **高速示波器 & FFT** | 基于 `pyqtgraph` 的 8 通道高帧率示波器；PB10 VOFA+ / KPCD 双数据源（支持固件 `wg_scope_ch_sel` 16 路信号动态切换）；单次边沿触发；双游标 $\Delta t / \Delta y$ 测量；三合一分析台：**FFT 共振峰一键填入陷波器 + 阶跃自测**、**dq 电流矢量圆 & 线性霍尔相平面**、**一键闭环 Chirp 扫频实测 Bode** |
| 3 | **多路径调参台** | **连接或切轴时按 `0x10 CAPABILITY` 自动切换 `CASCADE_PID` / `HYBRID_LQR` / `ADRC` 控制路径视图与特性使能**；极零点 / SDA DARE / ADRC 计算器 + 理论闭环阶跃预览；二阶陷波器 Bode 预览支持**一键下发至固件陷波器 0 (`0x0580`)**；新增 **WG-CDNP 高级补偿与模型页**（电压模型切换、SVPWM 5/7 段、S 型 Jerk、2 级陷波、HPR 谐波抑制、死区/摩擦补偿直写）；支持 JSON 快照与 C 头文件导出 |
| 4 | **六步自校准 & 补偿** | 支持 **WG Dual R5 板端一键有感全套参数辨识 (`0x11 FULL_MOTOR_ID=9`) 与铭牌自动回读** + 标准 6 步上电向导；**`0x12 BLOB` 拉取/原子写回 256 点齿槽补偿表**与 C/CSV 导出；右下三合一工作台：**线性霍尔标定**、**R5 6 通道 DC 电流/母线斜率 OLS 拟合器（自动生成 `bsp_wg_r5_slopes_t` C 代码）** 与 **L0→L4 回板安全验收清单** |
| 5 | **故障黑匣子 (64 帧)** | 支持 **PB10 DBG_TX 文本自动捕获** 与 **单根 RS-485 总线 `0x12 BLOB` 随时分片拉取（免接 PB10 串口）** 双通道，附 **`0x11 RPC (REARM_BB)` 一键重装待命**；多轮事故快照历史下拉归档；三联同步时间轴 + 故障红区阴影 + 点击行青游标定位 |
| 6 | **全量寄存器表** | 覆盖全部 **135 项寄存器**（传统 `0x0000..0x04B4` + WG-CDNP v2 扩展 SI 寄存器 `0x0500..0x073F`），老版固件自动跳过未实现扩展区；分组过滤、关键词搜索、出厂默认值 Diff 高亮、双击内联修改、JSON 批量导入导出、原子切换 MAC/波特率与软复位 |
| 7 | **CAN MIT 关节** | 严格对齐 `WG_FOC/comm/can_mit.c` 8 字节大端位序（`pos[16]\|vel[12]\|kp[12]\|kd[12]\|torque_ff[12]`）；实时十六进制帧与反馈解码；一键使能（`0xFC`）/失能（`0xFD`）/设零（`0xFE`）；正弦阻抗轨迹发生器；支持 `python-can` 与离线虚拟关节 |
| 8 | **IAP 固件升级** | 独立后台非阻塞线程实现 KPCD 端口 `0x08` 在线烧录流水线：擦除（`0x2F`）→ 分片写（`0x20`/`0xA0`）→ 流式 Modbus CRC-16 校验（`0x10`）→ 软复位进 APP，实时显示吞吐率（KB/s）与取消保护 |
| 9 | **协议抓包 & 宏脚本** | 实时捕获并可读解码全部 **KPCD (`0x01..0x0A`) + WG-CDNP v2 (`0x10..0x14`)** 原始帧；内置端口 `0x09` / `DBG_TX` 文本终端；IDE 级 JSON 语法高亮自动化测试宏台，支持用户自定义配方保存与一键验收 |

### 工程级可靠性细节

- **单一 Schema 零漂移约束**：[`WG_FOC/comm/wg_cdnp_schema.json`](https://github.com/WGJDZT/WG_FOC/blob/main/comm/wg_cdnp_schema.json) 由代码生成器同步产出固件 [`wg_cdnp_defs.h`](https://github.com/WGJDZT/WG_FOC/blob/main/comm/wg_cdnp_defs.h) 与上位机 [`wg_cdnp_defs.py`](wg_foc_studio/protocol/wg_cdnp_defs.py)，并嵌入 32 位 SHA-256 哈希 `0xB63FCCFD` 在握手时实时校验。
- **跨语言真 C 固件 PTY HIL 验证**：[`tests/test_r5_c_firmware_hil.py`](tests/test_r5_c_firmware_hil.py) 直接编译启动 `WG_FOC/tools/wg_dual_r5_hil_bridge.c` 真实 C 二进制，经 Linux 伪终端与真实 `SerialByteTransport` / `wg-foc-cli` 端到端验收扫描、能力自发现、全套 20 kHz 有感参数辨识（含自动发现 7 极对）、`0x08 IAP` 分区写保护及 `0x14 SYNC` 单边沿双轴齐发。
- **全链路非阻塞双线程**：主口 KPCD/WG-CDNP 遥测与 2 Hz 硬件诊断轮询、副口 `DBG_TX` 解复用均在后台独立线程运行，实机 RS-485 拔线永不卡死界面；状态栏实时显示 **`RTT (ms) · 轮询 Hz · VOFA+ Hz · 误码计数`**。
- **多板型自适应与多轴同步齐发**：内置 **虚拟单轴 CDFOC**、**虚拟 WG Dual R5 双轴板（`0x01 SPI 磁编` / `0x02 ABZ 正交`，`hw_rev=0x0500`）** 与 **虚拟 3 轴 RS-485 总线（`0x01 CASCADE_PID` / `0x02 HYBRID_LQR` / `0x03 ADRC`）**；支持端口 `0x14 SYNC` 多轴目标预装 + `0xFF` 广播微秒级静默齐发（R5 板端自动汇聚至唯一一次 `PC9 ARM` 上升沿）；全局 `Esc` 急停同步发送单播 + 广播 `0xFF` 联合封波。

---

## 与 WG_FOC 固件协议对齐矩阵

| 通道 / 协议 | 对应固件源码 | 上位机实现与验证 |
| :--- | :--- | :--- |
| **WG-CDNP v2 协议扩展层**<br/>(端口 `0x10..0x14` + `0x0500..0x073F` 零 RAM SI 寄存器) | `WG_FOC/comm/wg_cdnp_schema.json`<br/>`WG_FOC/comm/wg_cdnp.h` / `wg_cdnp.c`<br/>`WG_FOC/scripts/gen_wg_cdnp.py` | [`wg_cdnp_defs.py`](wg_foc_studio/protocol/wg_cdnp_defs.py) / [`wg_cdnp.py`](wg_foc_studio/protocol/wg_cdnp.py)<br/>Schema 哈希 `0xB63FCCFD` 双端强一致校验，统一 4 类有感传感器枚举（SPI/线性霍尔/ABZ/开关霍尔）、`FULL_MOTOR_ID(9)` RPC、分片 BLOB+CRC16、32B 诊断与多轴广播 SYNC |
| **WG Dual FOC R5 双轴板级适配**<br/>(`hw_rev=0x0500`, 双 MAC `0x01`/`0x02`, `PC9 ARM`, 6 通道斜率) | `WG_FOC/bsp/wg_dual_r5/wg_dual_r5_app.c`<br/>`WG_FOC/bsp/wg_dual_r5/bsp_wg_dual_r5_{foc,comm,can,flash}.c`<br/>`WG_FOC/tools/wg_dual_r5_hil_bridge.c` | [`drv8323.py`](wg_foc_studio/protocol/drv8323.py) / [`r5_calibration.py`](wg_foc_studio/analysis/r5_calibration.py) / [`dashboard_tab.py`](wg_foc_studio/ui/widgets/dashboard_tab.py) / [`calib_tab.py`](wg_foc_studio/ui/widgets/calib_tab.py) / [`test_r5_c_firmware_hil.py`](tests/test_r5_c_firmware_hil.py)<br/>自适应 R5 联锁面板、双轴 `0x14 SYNC` 控制台、一键有感参数辨识、6 通道 DC 斜率 OLS 拟合 + C 代码导出、L0→L4 清单与真 C 固件 PTY HIL 端到端验证 |
| **KPCD Rev4.4 主协议**<br/>(端口 `0x01`/`0x05`/`0x06`/`0x08`/`0x09`) | `WG_FOC/comm/kpcd_protocol.c`<br/>`WG_FOC/comm/kpcd_regmap.h`<br/>`WG_FOC/tests/test_kpcd_protocol.c` | [`kpcd_protocol.py`](wg_foc_studio/protocol/kpcd_protocol.py) / [`kpcd_regmap.py`](wg_foc_studio/protocol/kpcd_regmap.py)<br/>全部官方十六进制测试向量（含 IAP CRC `0xCFB0` 与未命中静音语义）逐字节 100% 向下兼容 |
| **VOFA+ JustFloat 高速波形**<br/>(尾帧 `0x00 0x00 0x80 0x7F` + 16 路动态信号) | `WG_FOC/comm/scope.c`<br/>`WG_FOC/comm/wg_cdnp.c` (`wg_cdnp_sample_signal`) | [`vofa_scope.py`](wg_foc_studio/protocol/vofa_scope.py)<br/>支持与 `BB,...` 文本穿插时的无损解复用与残包噪声自恢复 |
| **64 帧故障黑匣子 & DRV8323RS / R5 联锁**<br/>(PB10 CSV + `0x12 BLOB` 二进制双通道) | `WG_FOC/app/motor_app.c` (`foc_app_dump_blackbox`)<br/>`WG_FOC/protection/fault.h` (Bit0..14)<br/>`WG_FOC/bsp/cdfoc_v4_drv8323.c` | [`blackbox.py`](wg_foc_studio/protocol/blackbox.py) / [`fault_codes.py`](wg_foc_studio/protocol/fault_codes.py) / [`drv8323.py`](wg_foc_studio/protocol/drv8323.py)<br/>全 15 项故障中文排查 + 按板型自适应解码 DRV8323RS `0x00`/`0x01` 与 R5 12 项板级错误码/联锁状态位 |
| **CAN 8 字节 MIT 关节协议** | `WG_FOC/comm/can_mit.h`<br/>`WG_FOC/comm/can_mit.c` | [`can_mit.py`](wg_foc_studio/protocol/can_mit.py) / [`can_transport.py`](wg_foc_studio/transport/can_transport.py)<br/>大端位拼接与 `0xFC`/`0xFD`/`0xFE` 特殊帧逐比特一致 |
| **自整定、扫频与实测 Bode 引擎** | `WG_FOC/control/lqr.c`<br/>`WG_FOC/control/adrc.c`<br/>`WG_FOC/control/current_loop.c` | [`autotune.py`](wg_foc_studio/analysis/autotune.py) / [`siggen.py`](wg_foc_studio/analysis/siggen.py) / [`bode.py`](wg_foc_studio/analysis/bode.py)<br/>精确 ZOH + SDA DARE + 极零点 + 陷波 Bode + Chirp 扫频 + Welch 实测闭环 Bode |

---

## 快速开始

### 1. 环境安装（Python 3.10+）

```bash
git clone https://github.com/WGJDZT/WG_FOC_Studio.git
cd WG_FOC_Studio
pip install -e ".[dev]"
```

### 2. 启动桌面图形界面

```bash
# 直接启动（默认选中虚拟单轴仿真，亦可切换【虚拟 WG Dual R5 双轴】、【虚拟 3 轴 RS-485】或真实串口）
wg-foc-studio

# 或直接自动连接内置虚拟 CDFOC v4.3.1 仿真电机启动
python -m wg_foc_studio --sim
```

> **安全快捷键**：在任意页签下按下键盘 `Esc` 键，都会立即触发全局 **急停 E-STOP**（中止信号激励/扫频/自动化宏，并向驱动板发送广播 `0xFF` + 单播 `state=0` 联合封波）。

### 3. 无界面产测命令行工具 (`wg-foc-cli`)

适用于产线工装、SSH 远程工控机与 CI 自动化验证（**完全零 Qt 依赖**，加 `--port /dev/ttyUSB0 --baud 115200` 或 `1000000` 即切至实机）：

```bash
wg-foc-cli --sim-r5 scan                                         # 扫描 WG Dual FOC R5 双轴节点 (0x01/0x02)
wg-foc-cli --sim-r5 diag                                         # 端口 0x13 实时 R5 板级安全联锁与 ISR 诊断
wg-foc-cli --sim-r5 motor-id                                     # 端口 0x11 一键全套有感参数辨识并打印完整电机铭牌
wg-foc-cli --sim-multi scan                                      # 广播扫描 3 轴总线全部节点
wg-foc-cli --sim-multi --mac 0x02 cap                            # 端口 0x10 设备编译能力与 Schema 哈希自发现
wg-foc-cli --sim diag                                            # 端口 0x13 实时故障、DRV8323RS 与 ISR 耗时诊断
wg-foc-cli --sim telemetry --json                                # 读取实时遥测快照 (JSON)
wg-foc-cli --sim reg diff                                        # 对比全量 135 项寄存器与出厂默认值差异
wg-foc-cli --sim blob pull-bb -o fault_64f.csv                   # 单总线 0x12 BLOB 拉取 64 帧黑匣子（免 PB10）
wg-foc-cli --sim blob read-cog -o anticog_256.json               # 拉取 256 点齿槽补偿表并校验 CRC-16
wg-foc-cli --sim-multi sync --state 3 --targets 0x01:10,0x02:-10,0x03:5  # 3 轴预装 + 0xFF 广播同步齐发
wg-foc-cli --sim macro run --builtin                             # 运行全部内置闭环产测验收宏
wg-foc-cli --sim iap flash app.bin --addr 0x08006000             # 命令行 IAP 擦写读 + 流式 CRC16 烧录
wg-foc-cli drv8323 0x0601 0x0040                                 # 离线位级解码 DRV8323RS 0x00/0x01 故障字
wg-foc-cli drv8323 --r5 0 0x000D                                 # 离线解码 WG Dual FOC R5 错误码与联锁状态位
wg-foc-cli --sim report -o qa_report.html --run-macros           # 一键生成自包含 HTML 调试验收报告
```

### 4. Python SDK 集成示例

```python
from wg_foc_studio.protocol import KPCD_STATE_SPEED
from wg_foc_studio.transport import KpcdClient, VirtualMultiAxisBusTransport

# 实机模式：transport = SerialByteTransport("/dev/ttyUSB0", baudrate=1_000_000)
bus = VirtualMultiAxisBusTransport()
bus.open()
try:
    client = KpcdClient(bus, target_mac=0x01)
    # 1. 自动识别各轴编译控制路径与 Schema 一致性 (端口 0x10)
    for mac in (0x01, 0x02, 0x03):
        cap = client.query_capability(mac=mac)
        print(f"MAC 0x{mac:02X}: {cap.ctrl_path_name}/{cap.precision_label}, schema_ok={cap.schema_matches}")

    # 2. 直接写入扩展 SI 寄存器 (0x0500..0x0654) 与 64B 全 SI 遥测
    client.write_register("wg_notch0_f0_hz", 135.0)
    client.write_register("wg_notch0_en", 1)
    si = client.read_si_telemetry()
    print(f"Vbus={si.vbus_v:.2f}V, Iq={si.iq_a:+.2f}A, ISR峰值={si.isr_us_max}μs")

    # 3. 3 轴目标预装 + 单条 0xFF 广播同步齐发 (端口 0x14)
    client.sync_arm_target(KPCD_STATE_SPEED, 12.0, mac=0x01)
    client.sync_arm_target(KPCD_STATE_SPEED, -12.0, mac=0x02)
    client.sync_arm_target(KPCD_STATE_SPEED, 6.0, mac=0x03)
    client.sync_exec(seq=1, broadcast=True)

    # 4. 单总线 0x12 BLOB 拉取 256 点齿槽表与 64 帧黑匣子
    lut, crc = client.read_anticog_lut()
    print(f"256 点齿槽表 CRC16=0x{crc:04X}, min={min(lut)}, max={max(lut)}")
finally:
    bus.close()
```

---

## 运行测试与静态检查

```bash
# 代码静态检查
ruff check wg_foc_studio tests scripts

# 运行全量测试（协议逐字节向量 + CAN MIT/黑匣子/DSP + DRV8323/扫频/持久化 + 实测 Bode/多轴/CLI/报告 + 无头 Qt GUI 冒烟）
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
│   ├── cli.py             # 无界面产测与运维命令行工具 (wg-foc-cli，零 Qt 依赖)
│   ├── config.py          # 零 Qt 用户偏好持久化 (settings.json) 与自定义宏目录管理
│   ├── reports.py         # 自包含 HTML 调试验收报告（内联 SVG）与 WG_FOC 固件 C 配置头文件导出器
│   ├── protocol/          # 纯 Python 协议 SDK（CRC16 / KPCD / WG-CDNP v2 / 135+ 寄存器 / VOFA+ / 黑匣子 / CAN MIT / DRV8323RS）
│   ├── transport/         # 传输抽象层（SerialByteTransport / CanMitSession / KpcdClient+LinkStats / 单轴与 3 轴虚拟仿真）
│   ├── analysis/          # DSP（FFT/阶跃）、实时 Chirp 扫频发生器、Welch 实测 Bode、多路径自整定（极零点/SDA DARE/ADRC/陷波）
│   ├── plugins/           # JSON 自动化测试宏引擎、内置 3 套验收配方与用户宏自动发现/保存
│   └── ui/                # PySide6 + pyqtgraph 暗色工业主题、非阻塞双线程会话中枢、主窗口与 9 大专业页签
├── docs/images/           # 上位机 7 大核心功能高清实拍截图（README 展示资源）
├── tests/                 # 固件向量、CAN MIT/黑匣子/DSP、进阶特性、Bode/多轴/CLI/报告与无头 Qt GUI 冒烟测试
├── scripts/
│   ├── build_exe.py       # PyInstaller 一键跨平台打包脚本
│   └── capture_screenshots.py # 离屏自动复现全部 7 张高清界面截图脚本
├── .github/workflows/     # GitHub Actions CI（Python 3.10 & 3.12）
└── pyproject.toml         # PEP 621 项目与依赖配置
```

---

## License

MIT License — 详见 [LICENSE](LICENSE)。
