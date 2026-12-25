# WG_FOC Studio

[![CI](https://github.com/WGJDZT/WG_FOC_Studio/actions/workflows/ci.yml/badge.svg)](https://github.com/WGJDZT/WG_FOC_Studio/actions/workflows/ci.yml)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![PySide6 + pyqtgraph](https://img.shields.io/badge/GUI-PySide6%20%2B%20pyqtgraph-2563EB)](#核心功能全景9-大模块)
[![Protocol](https://img.shields.io/badge/Protocol-KPCD%20Rev4.4%20%7C%20VOFA%2B%20%7C%20CAN%20MIT-16A34A)](#与-wg_foc-固件协议对齐矩阵)

面向 **[WG_FOC](https://github.com/WGJDZT/WG_FOC)** 永磁同步电机（PMSM / BLDC）固件框架的高效率桌面调试上位机与无界面自动化测试 SDK。

从设计之初即同时兼顾 **现场使用者（开箱即用、零门槛调机与安全排障）** 与 **固件/算法开发者（协议底层透视、离线 DARE/极零点/ADRC 整定、闭环扫频实测 Bode、自动化产测宏与 Python SDK/CLI 扩展）** 双重视角，并内置 **单轴与 3 轴共享虚拟 RS-485 200 Hz PMSM 仿真后端**——无需上电接板，即可零风险体验全部 9 大模块。

---

## 界面实拍预览

> 以下全部截图均由 [`scripts/capture_screenshots.py`](scripts/capture_screenshots.py) 直接在真实 Qt 界面运行态离屏渲染生成。

### 总控仪表盘（左侧矢量导航轨 · 6 路 Sparkline KPI · FOC 转子矢量罗盘 · DRV8323RS 12 位芯片灯阵 · 昼夜主题切换）

![WG_FOC Studio 总控仪表盘](docs/images/01_dashboard.png)

### 核心调试与分析页签全景

| 高速示波器 & 闭环扫频实测 Bode（霓虹渐晕 · `-3 dB` 带宽 / 相干度） | 示波器 dq 电流空间矢量圆（50%/100% 限幅环）& 线性霍尔李萨如相平面 |
| :---: | :---: |
| ![闭环扫频实测 Bode](docs/images/02_scope_bode.png) | ![dq 矢量圆与霍尔相平面](docs/images/03_scope_dq_hall.png) |
| **多路径调参台（2 列参数网格 · HYBRID_LQR + 理论闭环阶跃预览）** | **六步上电自校准向导 & 256 点齿槽渐晕曲线 / 线性霍尔三色 ADC** |
| ![多路径调参台与 DARE 求解](docs/images/04_tuning_lqr.png) | ![六步自校准与齿槽补偿](docs/images/05_calib_anticog.png) |
| **64 帧故障黑匣子三联同步回放（故障红区阴影 + 青游标逐帧定位）** | **KPCD Rev4.4 实时协议抓包仪 & IDE 级 JSON 高亮自动化宏台** |
| ![64 帧故障黑匣子回放](docs/images/06_blackbox_64f.png) | ![协议抓包与自动化宏](docs/images/07_inspector_macro.png) |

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
| 1 | **总控仪表盘** | 6 路大字号实时 KPI 卡片（母线电压、相电流 $I_d/I_q$、机械转速、多圈位置、绕组温度、运行状态）；支持全部 7 种 KPCD 运行模式；**内置实时闭环信号与线性扫频（Sine / Square / Triangle / Chirp）激励发生器**；**TI DRV8323RS SPI `0x00`/`0x01` 位级故障诊断解码器**；**一键导出单文件 HTML 调试验收报告**；虚拟故障一键注入 |
| 2 | **高速示波器 & FFT** | 基于 `pyqtgraph` 的 8 通道暗色高帧率示波器；**PB10 VOFA+ / KPCD 双数据源**；**单次上升/下降沿边沿触发**（触发后自动多录后置窗口并冻结锁屏）；双游标 $\Delta t / \Delta y$ 测量；三合一底部专业分析台：**① 汉宁窗 FFT 共振峰检测 + 一键填入陷波器 + 一键速度阶跃自测**、**② dq 电流矢量圆（含 $I_{\max}$ 限幅圆）& 线性霍尔 Clarke $\alpha\text{-}\beta$ 圆度相平面**、**③ 一键闭环 Chirp 扫频实测 Bode 幅频/相频曲线与 -3 dB 带宽** |
| 3 | **多路径调参台** | 自适应切换 **`CASCADE_PID` 串级 PID**、**`HYBRID_LQR` 离散最优 LQI**、**`ADRC` 线性自抗扰** 三条固件编译路径的寄存器视图；内置极零点电流环 PI 计算器、与 `WG_FOC/control/lqr.c` 唯一解一致的**保结构加倍法 (SDA) 2×2/3×3 DARE 求解器**、ADRC `b0_ms` 换算、二阶陷波器幅频 Bode 实时预览；支持全套参数 JSON 保存/加载与**一键导出 `WG_FOC` 固件 C 配置头文件 (`.h`)** |
| 4 | **六步自校准 & 补偿** | 6 步上电建机引导向导（含逐步骤完成徽章与**一键顺序执行全流程**）；256 点齿槽转矩补偿查找表曲线可视化，支持**一键导出 C 语言 `static const int8_t[256]` 数组头文件（附 Modbus CRC-16）与 CSV**；3 通道线性霍尔实时 ADC 进度条与量程校准 |
| 5 | **故障黑匣子 (64 帧)** | 自动从 `PB10 DBG_TX` 混合流中无损分离 `BB,idx,id,iq,ud,uq,vbus,elec_ang,spd,fault` 文本行，**支持多轮事故快照历史下拉归档**（新故障绝不覆盖旧现场）；三联同步时间轴波形配合红色故障触发游标与**点击表格行同步青色定位游标**；全 64 帧中文故障译码表；支持离线 CSV 导入回放与导出归档 |
| 6 | **全量寄存器表** | 覆盖全部 70+ KPCD Rev4.4 寄存器（按系统/总线/电机/控制/规划/保护/实时遥测分组）；批量读写自动挂起主口遥测轮询；关键词模糊搜索；实时值与出厂默认值（`0x01 READ_DFT`）自动 Diff 高亮；双击表格内联修改并下发；支持全量参数 JSON 导出/回灌；先收旧地址 ACK 再切主站参数的原子 MAC/波特率切换 + 软复位 |
| 7 | **CAN MIT 关节** | 严格对齐 `WG_FOC/comm/can_mit.c` 8 字节大端位序（`pos[16]\|vel[12]\|kp[12]\|kd[12]\|torque_ff[12]`）；实时展示发送 8B 十六进制报文与反馈帧解码；一键使能（`0xFC`）/失能（`0xFD`）/设零（`0xFE`）；内置正弦阻抗轨迹发生器与实时跟踪曲线；支持 `python-can`（SocketCAN / PCAN / GS-USB）与离线虚拟 MIT 关节双后端 |
| 8 | **IAP 固件升级** | **独立后台非阻塞线程**实现 KPCD 端口 `0x08` 在线烧录流水线：自动挂起主口遥测独占总线 → 擦除（`0x2F`）→ 分片写（`0x20`/`0xA0`）→ 流式 Modbus CRC-16 校验（`0x10`）→ 软复位进 APP，支持中途取消、进度条与吞吐率（KB/s）实时统计及 4 KB 验证镜像 |
| 9 | **协议抓包 & 宏脚本** | 实时捕获主口全部 TX/RX KPCD 原始帧并支持 CSV 导出、自定义原始帧注入；内置 **KPCD 端口 `0x09` / `DBG_TX` 实时文本调试终端**；可编辑 JSON 声明式自动化测试宏（自动加载 `~/.config/wg_foc_studio/macros/*.json` 用户扩展宏，支持一键保存/导入），断言失败或 `Esc` 急停自动保护 |

### 工程级可靠性细节

- **全链路非阻塞双线程**：主口 KPCD 遥测轮询与副口 `DBG_TX` 解复用均在后台独立线程运行，实机 RS-485 拔线或超时永不卡死界面；状态栏实时显示 **`RTT (ms) | 轮询 Hz | VOFA+ Hz | 误码/超时计数`**。
- **多轴总线管理、3 轴虚拟仿真与联合急停**：内置 **虚拟单轴 CDFOC** 与 **虚拟 3 轴 RS-485 总线（`0x01 CASCADE_PID` / `0x02 HYBRID_LQR` / `0x03 ADRC`）** 双免硬件仿真模式；扫描总线自动填充顶部 **`节点(N) ▾`** 快切菜单；全局 `Esc` 急停同步发送 **单播 + 广播 `0xFF`** 无回复急停帧，一键关停总线上全部电机节点。
- **一键 HTML 验收报告与零摩擦工作区记忆**：支持导出单文件自包含 HTML 验收报告（含内联 SVG 齿槽/黑匣子曲线、寄存器 Diff 表与自动化宏结果）；退出时自动原子保存上次端口、波特率、MAC、视角与示波器窗长至 `~/.config/wg_foc_studio/settings.json`。

---

## 与 WG_FOC 固件协议对齐矩阵

| 通道 / 协议 | 对应固件源码 | 上位机实现与验证 |
| :--- | :--- | :--- |
| **KPCD Rev4.4 主协议**<br/>(端口 `0x01`/`0x05`/`0x06`/`0x08`/`0x09`) | `WG_FOC/comm/kpcd_protocol.c`<br/>`WG_FOC/comm/kpcd_regmap.h`<br/>`WG_FOC/tests/test_kpcd_protocol.c` | [`kpcd_protocol.py`](wg_foc_studio/protocol/kpcd_protocol.py) / [`kpcd_regmap.py`](wg_foc_studio/protocol/kpcd_regmap.py)<br/>全部官方十六进制测试向量（含 IAP CRC `0xCFB0` 与未命中静音语义）逐字节验证通过 |
| **VOFA+ JustFloat 高速波形**<br/>(尾帧 `0x00 0x00 0x80 0x7F`) | `WG_FOC/comm/scope.c`<br/>`WG_FOC/app/motor_app.c` (`id, iq, elec_angle, mech_speed`) | [`vofa_scope.py`](wg_foc_studio/protocol/vofa_scope.py)<br/>支持与 `BB,...` 文本穿插时的无损解复用与残包噪声自恢复 |
| **64 帧故障黑匣子 & DRV8323RS**<br/>(`BB,idx,id,iq,ud,uq,vbus,elec_ang,spd,fault`) | `WG_FOC/app/motor_app.c` (`foc_app_dump_blackbox`)<br/>`WG_FOC/protection/fault.h` (Bit0..14)<br/>`WG_FOC/bsp/cdfoc_v4_drv8323.c` | [`blackbox.py`](wg_foc_studio/protocol/blackbox.py) / [`fault_codes.py`](wg_foc_studio/protocol/fault_codes.py) / [`drv8323.py`](wg_foc_studio/protocol/drv8323.py)<br/>全 15 项故障中文排查 + DRV8323RS `0x00`/`0x01` 11-bit 桥臂位级解码 |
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
# 直接启动（默认选中虚拟单轴仿真，亦可切换【虚拟 3 轴 RS-485】或真实串口）
wg-foc-studio

# 或直接自动连接内置虚拟 CDFOC v4.3.1 仿真电机启动
python -m wg_foc_studio --sim
```

> **安全快捷键**：在任意页签下按下键盘 `Esc` 键，都会立即触发全局 **急停 E-STOP**（中止信号激励/扫频/自动化宏，并向驱动板发送广播 `0xFF` + 单播 `state=0` 联合封波）。

### 3. 无界面产测命令行工具 (`wg-foc-cli`)

适用于产线工装、SSH 远程工控机与 CI 自动化验证（**完全零 Qt 依赖**，加 `--port /dev/ttyUSB0 --baud 1000000` 即切至实机）：

```bash
wg-foc-cli --sim-multi scan                              # 广播扫描 3 轴总线全部节点
wg-foc-cli --sim telemetry --json                        # 读取实时遥测快照 (JSON)
wg-foc-cli --sim reg diff                                # 对比全量 70+ 寄存器与出厂默认值差异
wg-foc-cli --sim macro run --builtin                     # 运行全部内置闭环产测验收宏（失败返回非零退出码）
wg-foc-cli --sim iap flash app.bin --addr 0x08006000     # 命令行 IAP 擦写读 + 流式 CRC16 烧录
wg-foc-cli drv8323 0x0601 0x0040                         # 离线位级解码 DRV8323RS 0x00/0x01 故障字
wg-foc-cli --sim report -o qa_report.html --run-macros   # 一键生成自包含 HTML 调试验收报告
```

### 4. Python SDK 集成示例

```python
from wg_foc_studio.plugins import builtin_macros, run_macro_recipe
from wg_foc_studio.protocol import decode_drv8323_status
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

    print("链路统计:", client.get_link_stats())
    print(decode_drv8323_status(0x0601, 0x0040).format_report_zh())
finally:
    transport.close()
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
│   ├── protocol/          # 纯 Python 协议 SDK（CRC16 / KPCD / 70+ 寄存器 / VOFA+ / 黑匣子 / CAN MIT / 故障字典 / DRV8323RS）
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
