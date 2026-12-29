"""WG-CDNP v2 协议常量、能力位掩码与扩展 SI 寄存器定义（由 WG_FOC/comm/wg_cdnp_schema.json 自动生成）。"""

from __future__ import annotations

WG_CDNP_PROTO_VER = 0x0200
WG_CDNP_SCHEMA_HASH = 0xB63FCCFD
WG_CDNP_EXT_REG_BASE = 0x0500
WG_CDNP_EXT_REG_END = 0x0740

# ==================== 扩展功能端口 (0x10..0x14) ====================
WG_CDNP_PORT_CAPABILITY = 0x10  # 32B 结构化设备能力自发现（控制路径/数值精度/传感器/编译特性位/环路频率/Schema哈希）
WG_CDNP_PORT_RPC = 0x11  # 统一异步校准、参数辨识与板端系统任务 RPC（启动/查进度/中止/取结果）
WG_CDNP_PORT_BLOB = 0x12  # 分片大块二进制对象传输（64 帧二进制黑匣子、256 点齿槽表、64 点编码器 INL 表、掉电参数镜像）
WG_CDNP_PORT_DIAG = 0x13  # 32B 实时故障、驱动板硬件诊断 (DRV8323RS SPI 或 R5 板级联锁状态)、温升降额与快环 ISR 耗时快照
WG_CDNP_PORT_SYNC = 0x14  # 多轴目标预装与 0xFF 广播微秒级同步触发（ARM_TARGET / EXEC_SYNC / REARM_BB）

WG_CDNP_PORT_NAMES: dict[int, str] = {
    0x10: "CAPABILITY(0x10)",
    0x11: "RPC(0x11)",
    0x12: "BLOB(0x12)",
    0x13: "DIAG(0x13)",
    0x14: "SYNC(0x14)",
}

# ==================== 硬件板型版本号 ====================
WG_HW_REV_CDFOC_V4 = 0x0431  # CDFOC v4.3.1 (STM32G431 + DRV8323RS 单轴)
WG_HW_REV_WG_DUAL_R5 = 0x0500  # WG Dual FOC R5 (AT32F435RGT7 双轴隔离驱动)
WG_HW_REV_NAMES: dict[int, str] = {
    0x0431: "CDFOC v4.3.1 (STM32G431 + DRV8323RS 单轴)",
    0x0500: "WG Dual FOC R5 (AT32F435RGT7 双轴隔离驱动)",
}

# ==================== 有感电角度传感器标准类型 ID ====================
WG_SENSOR_TYPE_SPI_ENCODER = 0  # SPI 绝对磁编码器 (AS5047P/MT6816/MT6825/MA730/TLE5014)
WG_SENSOR_TYPE_LINEAR_HALL = 1  # 三路/两路线性霍尔磁角度传感
WG_SENSOR_TYPE_ABZ_ENCODER = 2  # ABZ 正交增量编码器
WG_SENSOR_TYPE_DIGITAL_HALL = 3  # 120° 开关霍尔 + 自适应 PLL
WG_SENSOR_TYPE_DESCS: dict[int, str] = {
    0: "SPI 绝对磁编码器 (AS5047P/MT6816/MT6825/MA730/TLE5014)",
    1: "三路/两路线性霍尔磁角度传感",
    2: "ABZ 正交增量编码器",
    3: "120° 开关霍尔 + 自适应 PLL",
}

# ==================== 端口 0x10 能力自发现特征位图 ====================
WG_CAP_FLOAT = 1 << 0  # 单精度浮点内核（0 表示 IQ 定点内核）
WG_CAP_CURRENT_LOOP = 1 << 1  # 编译启用 d/q 轴电流 PI 闭环
WG_CAP_MOTOR_MODEL = 1 << 2  # 编译启用电机稳态电压模型与安全包络限幅
WG_CAP_DECOUPLING = 1 << 3  # 编译启用电流环交叉耦合与反电动势解耦
WG_CAP_FIELD_WEAKENING = 1 << 4  # 编译启用电压裕度弱磁拓速控制
WG_CAP_NOTCH = 1 << 5  # 编译启用 2 级级联机械谐振二阶陷波器
WG_CAP_HARMONIC_PR = 1 << 6  # 编译启用 d/q 自适应谐波准比例谐振抑制器
WG_CAP_MTPA = 1 << 7  # 编译启用 IPMSM 最大转矩电流比 (MTPA) 分配
WG_CAP_REGEN_LIMIT = 1 << 8  # 编译启用直流母线再生制动过压主动限流
WG_CAP_THERMAL_DERATING = 1 << 9  # 编译启用功率管与电机绕组温升软降额
WG_CAP_RS_TEMP_COMP = 1 << 10  # 编译启用定子绕组铜阻 Rs 在线温度补偿
WG_CAP_COMP = 1 << 11  # 编译启用死区、静/动摩擦与齿槽转矩前馈补偿
WG_CAP_ENC_INL = 1 << 12  # 编译启用 64 点磁编码器单圈非线性 INL 补偿
WG_CAP_NV_LUTS = 1 << 13  # 编译启用掉电参数表持久化 256 点齿槽与 64 点 INL 表
WG_CAP_BLACKBOX = 1 << 14  # 编译启用 64 帧快环故障黑匣子循环录波器
WG_CAP_SCOPE = 1 << 15  # 编译启用高速无锁 VOFA+ / 动态通道波形流
WG_CAP_SINGLE_SHUNT = 1 << 16  # 编译启用单电阻移相采样与三相电流重构
WG_CAP_CAN_MIT = 1 << 17  # 编译启用机器人关节 CAN 8 字节 MIT 运控协议
WG_CAP_FLYING_START = 1 << 18  # 编译启用高速飞车无冲击捕捉启动
WG_CAP_ENCODER = 1 << 19  # 编译支持磁编码器 / 正交编码器
WG_CAP_HALL = 1 << 20  # 编译支持 120° 开关霍尔 + PLL 锁相解算
WG_CAP_LINEAR_HALL = 1 << 21  # 编译支持三路/两路线形霍尔磁角度解算
WG_CAP_SMO = 1 << 22  # 编译支持无感滑模观测器 (SMO)
WG_CAP_FLUX_OBS = 1 << 23  # 编译支持无感非线性磁链观测器
WG_CAP_HFI = 1 << 24  # 编译支持零低速脉振高频注入 (HFI) 观测器

WG_CAP_LABELS: tuple[tuple[int, str, str], ...] = (
    (1 << 0, "FLOAT", "单精度浮点内核（0 表示 IQ 定点内核）"),
    (1 << 1, "CURRENT_LOOP", "编译启用 d/q 轴电流 PI 闭环"),
    (1 << 2, "MOTOR_MODEL", "编译启用电机稳态电压模型与安全包络限幅"),
    (1 << 3, "DECOUPLING", "编译启用电流环交叉耦合与反电动势解耦"),
    (1 << 4, "FIELD_WEAKENING", "编译启用电压裕度弱磁拓速控制"),
    (1 << 5, "NOTCH", "编译启用 2 级级联机械谐振二阶陷波器"),
    (1 << 6, "HARMONIC_PR", "编译启用 d/q 自适应谐波准比例谐振抑制器"),
    (1 << 7, "MTPA", "编译启用 IPMSM 最大转矩电流比 (MTPA) 分配"),
    (1 << 8, "REGEN_LIMIT", "编译启用直流母线再生制动过压主动限流"),
    (1 << 9, "THERMAL_DERATING", "编译启用功率管与电机绕组温升软降额"),
    (1 << 10, "RS_TEMP_COMP", "编译启用定子绕组铜阻 Rs 在线温度补偿"),
    (1 << 11, "COMP", "编译启用死区、静/动摩擦与齿槽转矩前馈补偿"),
    (1 << 12, "ENC_INL", "编译启用 64 点磁编码器单圈非线性 INL 补偿"),
    (1 << 13, "NV_LUTS", "编译启用掉电参数表持久化 256 点齿槽与 64 点 INL 表"),
    (1 << 14, "BLACKBOX", "编译启用 64 帧快环故障黑匣子循环录波器"),
    (1 << 15, "SCOPE", "编译启用高速无锁 VOFA+ / 动态通道波形流"),
    (1 << 16, "SINGLE_SHUNT", "编译启用单电阻移相采样与三相电流重构"),
    (1 << 17, "CAN_MIT", "编译启用机器人关节 CAN 8 字节 MIT 运控协议"),
    (1 << 18, "FLYING_START", "编译启用高速飞车无冲击捕捉启动"),
    (1 << 19, "ENCODER", "编译支持磁编码器 / 正交编码器"),
    (1 << 20, "HALL", "编译支持 120° 开关霍尔 + PLL 锁相解算"),
    (1 << 21, "LINEAR_HALL", "编译支持三路/两路线形霍尔磁角度解算"),
    (1 << 22, "SMO", "编译支持无感滑模观测器 (SMO)"),
    (1 << 23, "FLUX_OBS", "编译支持无感非线性磁链观测器"),
    (1 << 24, "HFI", "编译支持零低速脉振高频注入 (HFI) 观测器"),
)

# ==================== 端口 0x11 异步任务 RPC ====================
WG_RPC_CMD_START = 0x01
WG_RPC_CMD_STATUS = 0x02
WG_RPC_CMD_ABORT = 0x03
WG_RPC_TASK_NONE = 0
WG_RPC_TASK_CALIB_OFFSET = 1
WG_RPC_TASK_CALIB_MOTOR = 2
WG_RPC_TASK_CALIB_ENC = 3
WG_RPC_TASK_CALIB_FLUX = 4
WG_RPC_TASK_CALIB_COG = 5
WG_RPC_TASK_CALIB_INERTIA = 6
WG_RPC_TASK_RECALC_LQR = 7
WG_RPC_TASK_REARM_BB = 8
WG_RPC_TASK_FULL_MOTOR_ID = 9
WG_RPC_TASK_NAMES: dict[int, str] = {
    0: "空闲无任务",
    1: "ADC 三相零电流静态零偏校准",
    2: "定子相电阻 Rs 与电感 Ls 辨识",
    3: "编码器/线性霍尔方向与电角度零偏对齐",
    4: "恒速稳态永磁磁链 psi_f 与 Kt 辨识",
    5: "单圈 256 点齿槽转矩扫描辨识",
    6: "正弦力矩激励转动惯量 J / 粘滞阻尼 B 辨识",
    7: "基于当前 J/B/Kt 触发慢环离线双精度 DARE 增益重算",
    8: "解除故障黑匣子冻结并重装待命循环录波",
    9: "一键全套有感电机参数辨识流水线（零偏/Rs-Ls/极对数与对齐/磁链Kt/惯量J-B/写Flash）",
}

# ==================== 端口 0x12 分片 BLOB ====================
WG_BLOB_CMD_INFO = 0x00
WG_BLOB_CMD_READ = 0x01
WG_BLOB_CMD_WRITE = 0x02
WG_BLOB_CMD_COMMIT = 0x03
WG_BLOB_ID_BLACKBOX = 1
WG_BLOB_ID_ANTICOG_LUT = 2
WG_BLOB_ID_ENC_INL_LUT = 3
WG_BLOB_ID_NV_PARAMS = 4
WG_BLOB_NAMES: dict[int, str] = {
    1: "64 帧故障黑匣子二进制快照（每帧 32B: 7*f32 + u32 fault，共 2048B）",
    2: "256 点单圈齿槽转矩前馈表 int8_t[256]（读写并校 CRC16）",
    3: "64 点磁编码器单圈非线性 INL 补偿表 int8_t[64]（读写并校 CRC16）",
    4: "完整掉电参数表镜像 foc_nv_params_t（带 CRC32，支持产线克隆）",
}

# ==================== 端口 0x14 多轴同步触发 ====================
WG_SYNC_CMD_ARM_TARGET = 0x01
WG_SYNC_CMD_EXEC_SYNC = 0x02
WG_SYNC_CMD_DISARM = 0x03

# ==================== 动态波形通道信号 ID ====================
WG_SCOPE_SIG_ID_MEAS = 0
WG_SCOPE_SIG_IQ_MEAS = 1
WG_SCOPE_SIG_ELEC_ANGLE = 2
WG_SCOPE_SIG_MECH_SPEED = 3
WG_SCOPE_SIG_ID_REF = 4
WG_SCOPE_SIG_IQ_REF = 5
WG_SCOPE_SIG_UD_OUT = 6
WG_SCOPE_SIG_UQ_OUT = 7
WG_SCOPE_SIG_MECH_ANGLE = 8
WG_SCOPE_SIG_VBUS = 9
WG_SCOPE_SIG_IBUS_EST = 10
WG_SCOPE_SIG_TEMP_MOTOR = 11
WG_SCOPE_SIG_IA_MEAS = 12
WG_SCOPE_SIG_IB_MEAS = 13
WG_SCOPE_SIG_IC_MEAS = 14
WG_SCOPE_SIG_POS_ERR = 15
WG_SCOPE_SIGNALS: tuple[tuple[int, str, str], ...] = (
    (0, "ID_MEAS", "实测 d 轴电流 Id (A)"),
    (1, "IQ_MEAS", "实测 q 轴电流 Iq (A)"),
    (2, "ELEC_ANGLE", "实时电角度 (rad)"),
    (3, "MECH_SPEED", "实时机械角速度 (rad/s)"),
    (4, "ID_REF", "目标 d 轴电流 Id_ref (A)"),
    (5, "IQ_REF", "目标 q 轴电流 Iq_ref (A)"),
    (6, "UD_OUT", "d 轴输出电压 Ud (V)"),
    (7, "UQ_OUT", "q 轴输出电压 Uq (V)"),
    (8, "MECH_ANGLE", "单圈机械角 (rad)"),
    (9, "VBUS", "直流母线电压 Vbus (V)"),
    (10, "IBUS_EST", "估算直流母线电流 Ibus (A)"),
    (11, "TEMP_MOTOR", "电机绕组温度 (°C)"),
    (12, "IA_MEAS", "A 相实测电流 Ia (A)"),
    (13, "IB_MEAS", "B 相实测电流 Ib (A)"),
    (14, "IC_MEAS", "C 相实测电流 Ic (A)"),
    (15, "POS_ERR", "外环位置跟随误差 (rad)"),
)

# ==================== 扩展 SI 寄存器定义 (0x0500..0x073F) ====================
# (offset, name, dtype, group, default, readonly, unit, desc)
WG_CDNP_EXT_REG_SPECS: tuple[tuple[int, str, str, str, int | float, bool, str, str], ...] = (
    (0x0500, "wg_pole_pairs", "u8", "WG 电机模型", 7, False, "pp", "电机极对数 Np"),
    (0x0501, "wg_use_voltage_model", "u8", "WG 电机模型", 0, False, "bool", "运行期切换无电流环稳态电压模型前馈 (0=电流环, 1=电压模型)"),
    (0x0502, "wg_elec_sensor_type", "u8", "WG 电机模型", 0, True, "enum", "当前电角度源 (0=SPI磁编, 1=线性霍尔, 2=ABZ正交, 3=120°开关霍尔)"),
    (0x0503, "wg_svpwm_mode", "u8", "WG 电机模型", 0, False, "enum", "SVPWM 调制方式 (0=7段式低谐波, 1=5段式低开关损耗)"),
    (0x0504, "wg_rs_nominal", "f32", "WG 电机模型", 0.24, False, "Ohm", "参考温度下标称定子相电阻 Rs0 (Ω)"),
    (0x0508, "wg_rs_temp_ref", "f32", "WG 电机模型", 25.0, False, "C", "标称电阻 Rs0 对应参考温度 (°C)"),
    (0x050C, "wg_rs_effective", "f32", "WG 电机模型", 0.24, True, "Ohm", "经绕组铜温在线补偿后的当前等效相电阻 Rs(T) (Ω)"),
    (0x0510, "wg_ld_h", "f32", "WG 电机模型", 0.00022, False, "H", "d 轴定子相电感 Ld (H)"),
    (0x0514, "wg_lq_h", "f32", "WG 电机模型", 0.00022, False, "H", "q 轴定子相电感 Lq (H)"),
    (0x0518, "wg_flux_wb", "f32", "WG 电机模型", 0.012, False, "Wb", "永磁体磁链 ψf (Wb)"),
    (0x051C, "wg_i_max_a", "f32", "WG 电机模型", 10.0, False, "A", "最大相电流峰值限幅 I_max (A)"),
    (0x0520, "wg_v_max_v", "f32", "WG 电机模型", 0.0, False, "V", "最大相电压幅值限幅 V_max (V, 0=随 Vbus 自动计算)"),
    (0x0524, "wg_speed_max_rad_s", "f32", "WG 电机模型", 200.0, False, "rad/s", "最大机械角速度限幅 (rad/s)"),
    (0x0528, "wg_inertia_j", "f32", "WG 电机模型", 0.00016, False, "kg*m^2", "电机+负载等效转动惯量 J (kg·m²)"),
    (0x052C, "wg_damping_b", "f32", "WG 电机模型", 0.00025, False, "N*m*s/rad", "机械粘滞阻尼系数 B (N·m·s/rad)"),
    (0x0540, "wg_curr_bw_hz", "f32", "WG 多路径增益", 600.0, False, "Hz", "期望电流环极零点带宽 (Hz，写入后自动重算 d/q 电流 PI)"),
    (0x0544, "wg_lqr_pos_k_pos", "f32", "WG 多路径增益", 6.5, False, "A/rad", "HYBRID_LQR 三态位置 LQI 位置反馈增益 K_pos"),
    (0x0548, "wg_lqr_pos_k_vel", "f32", "WG 多路径增益", 0.68, False, "A/(rad/s)", "HYBRID_LQR 三态位置 LQI 速度阻尼增益 K_vel"),
    (0x054C, "wg_lqr_pos_k_int", "f32", "WG 多路径增益", 4.2, False, "A/(rad*s)", "HYBRID_LQR 三态位置 LQI 积分刚度增益 K_int"),
    (0x0550, "wg_lqr_pos_k_acc_ff", "f32", "WG 多路径增益", 0.0012, False, "A/(rad/s^2)", "HYBRID_LQR 轨迹加速度前馈增益 K_acc_ff (J/Kt)"),
    (0x0554, "wg_lqr_pos_int_zone", "f32", "WG 多路径增益", 0.3, False, "rad", "HYBRID_LQR 位置积分分离死区阈值 (rad)"),
    (0x0558, "wg_lqr_spd_k_vel", "f32", "WG 多路径增益", 1.1, False, "A/(rad/s)", "HYBRID_LQR 二态速度 LQI 比例增益 K_vel"),
    (0x055C, "wg_lqr_spd_k_int", "f32", "WG 多路径增益", 5.0, False, "A/rad", "HYBRID_LQR 二态速度 LQI 积分增益 K_int"),
    (0x0560, "wg_adrc_wc_hz", "f32", "WG 多路径增益", 20.0, False, "Hz", "ADRC 速度环控制器带宽 wc (Hz)"),
    (0x0564, "wg_adrc_wo_hz", "f32", "WG 多路径增益", 80.0, False, "Hz", "ADRC 线性扩张状态观测器带宽 wo (Hz)"),
    (0x0568, "wg_adrc_b0_ms", "f32", "WG 多路径增益", 0.7875, False, "rad/(s*ms*A)", "ADRC 物理控制增益缩放项 b0_ms = (Kt/J)*1e-3"),
    (0x0580, "wg_notch0_en", "u8", "WG 陷波/谐波PR", 0, False, "bool", "第 1 级机械谐振二阶陷波器使能"),
    (0x0584, "wg_notch0_f0_hz", "f32", "WG 陷波/谐波PR", 120.0, False, "Hz", "第 1 级机械谐振陷波中心频率 f0 (Hz)"),
    (0x0588, "wg_notch0_q", "f32", "WG 陷波/谐波PR", 4.8, False, "Q", "第 1 级机械谐振陷波品质因数 Q = f0 / BW"),
    (0x0590, "wg_notch1_en", "u8", "WG 陷波/谐波PR", 0, False, "bool", "第 2 级机械谐振二阶陷波器使能"),
    (0x0594, "wg_notch1_f0_hz", "f32", "WG 陷波/谐波PR", 240.0, False, "Hz", "第 2 级机械谐振陷波中心频率 f0 (Hz)"),
    (0x0598, "wg_notch1_q", "f32", "WG 陷波/谐波PR", 5.0, False, "Q", "第 2 级机械谐振陷波品质因数 Q = f0 / BW"),
    (0x05A0, "wg_hpr_en", "u8", "WG 陷波/谐波PR", 0, False, "bool", "d/q 轴自适应频率谐波准比例谐振 (Quasi-PR) 使能"),
    (0x05A1, "wg_hpr_order", "u8", "WG 陷波/谐波PR", 6, False, "order", "抑制谐波次数（6 对应 5/7 次空间谐波，12 对应 11/13 次）"),
    (0x05A4, "wg_hpr_kr", "f32", "WG 陷波/谐波PR", 0.4, False, "V/A", "谐波准谐振峰增益 Kr (V/A)"),
    (0x05A8, "wg_hpr_wc_rad_s", "f32", "WG 陷波/谐波PR", 30.0, False, "rad/s", "谐波准谐振阻尼带宽 wc (rad/s)"),
    (0x05AC, "wg_hpr_out_limit_v", "f32", "WG 陷波/谐波PR", 2.0, False, "V", "谐波准谐振补偿电压安全限幅 (V)"),
    (0x0600, "wg_dt_en", "u8", "WG 非线性补偿", 0, False, "bool", "逆变器死区时间非线性补偿使能"),
    (0x0601, "wg_dt_use_ref_cur", "u8", "WG 非线性补偿", 1, False, "bool", "死区极性源 (1=参考电流轻载更静音, 0=实测电流)"),
    (0x0604, "wg_dt_ns", "f32", "WG 非线性补偿", 500.0, False, "ns", "MOSFET 桥臂死区时间 (ns)"),
    (0x0608, "wg_dt_cur_th_a", "f32", "WG 非线性补偿", 0.15, False, "A", "死区过零平滑过渡电流阈值 (A)"),
    (0x0610, "wg_fric_en", "u8", "WG 非线性补偿", 0, False, "bool", "静/库仑/粘滞摩擦前馈补偿使能"),
    (0x0614, "wg_fric_i_static", "f32", "WG 非线性补偿", 0.0, False, "A", "静摩擦启动突破补偿电流 (A)"),
    (0x0618, "wg_fric_i_coulomb", "f32", "WG 非线性补偿", 0.0, False, "A", "库仑动摩擦补偿电流 (A)"),
    (0x061C, "wg_fric_k_viscous", "f32", "WG 非线性补偿", 0.0, False, "A/(rad/s)", "粘滞摩擦前馈系数 (A/(rad/s))"),
    (0x0620, "wg_fric_speed_th", "f32", "WG 非线性补偿", 0.5, False, "rad/s", "静/动摩擦平滑过渡转速阈值 (rad/s)"),
    (0x0624, "wg_anticog_en", "u8", "WG 非线性补偿", 0, False, "bool", "256 点单圈齿槽转矩查表前馈使能"),
    (0x0628, "wg_anticog_max_iq_a", "f32", "WG 非线性补偿", 0.22, False, "A", "256 点齿槽表满量程 (127) 对应最大补偿电流 (A)"),
    (0x062C, "wg_enc_inl_en", "u8", "WG 非线性补偿", 0, False, "bool", "64 点磁编码器单圈非线性 INL 补偿使能"),
    (0x0630, "wg_enc_inl_max_err", "f32", "WG 非线性补偿", 0.02, False, "rad", "64 点编码器 INL 表满量程最大误差角 (rad)"),
    (0x0640, "wg_traj_max_vel", "f32", "WG 轨迹与波形", 31.416, False, "rad/s", "S/T 轨迹规划器最大巡航速度 (rad/s)"),
    (0x0644, "wg_traj_max_accel", "f32", "WG 轨迹与波形", 125.66, False, "rad/s^2", "S/T 轨迹规划器最大加速度 (rad/s²)"),
    (0x0648, "wg_traj_max_decel", "f32", "WG 轨迹与波形", 125.66, False, "rad/s^2", "S/T 轨迹规划器最大减速度 (rad/s²)"),
    (0x064C, "wg_traj_max_jerk", "f32", "WG 轨迹与波形", 0.0, False, "rad/s^3", "S 型曲线加加速度上限 J_max (rad/s³, 0=传统T型, >0=S型平滑)"),
    (0x0650, "wg_scope_ch_sel", "u32", "WG 轨迹与波形", 50462976, False, "sig_id[4]", "高速波形 4 通道动态信号 ID（低到高 4 字节依次为 CH0..CH3，默认 0/1/2/3）"),
    (0x0654, "wg_scope_decimation", "u16", "WG 轨迹与波形", 20, False, "div", "高速波形降采样分频系数（如 20kHz / 20 = 1kHz）"),
    (0x0700, "wg_tel_id_a", "f32", "WG SI 遥测", 0.0, True, "A", "SI 实时 d 轴电流 Id (A)"),
    (0x0704, "wg_tel_iq_a", "f32", "WG SI 遥测", 0.0, True, "A", "SI 实时 q 轴电流 Iq (A)"),
    (0x0708, "wg_tel_id_ref_a", "f32", "WG SI 遥测", 0.0, True, "A", "SI 实时目标 d 轴电流 Id_ref (A)"),
    (0x070C, "wg_tel_iq_ref_a", "f32", "WG SI 遥测", 0.0, True, "A", "SI 实时目标 q 轴电流 Iq_ref (A)"),
    (0x0710, "wg_tel_ud_v", "f32", "WG SI 遥测", 0.0, True, "V", "SI 实时 d 轴输出电压 Ud (V)"),
    (0x0714, "wg_tel_uq_v", "f32", "WG SI 遥测", 0.0, True, "V", "SI 实时 q 轴输出电压 Uq (V)"),
    (0x0718, "wg_tel_elec_angle", "f32", "WG SI 遥测", 0.0, True, "rad", "SI 实时电角度 [0, 2π) (rad)"),
    (0x071C, "wg_tel_mech_angle", "f32", "WG SI 遥测", 0.0, True, "rad", "SI 实时单圈机械角 [0, 2π) (rad)"),
    (0x0720, "wg_tel_mech_turns", "i32", "WG SI 遥测", 0, True, "rev", "SI 实时多圈累计整圈数"),
    (0x0724, "wg_tel_mech_speed", "f32", "WG SI 遥测", 0.0, True, "rad/s", "SI 实时机械角速度 (rad/s)"),
    (0x0728, "wg_tel_vbus_v", "f32", "WG SI 遥测", 24.0, True, "V", "SI 实时直流母线电压 Vbus (V)"),
    (0x072C, "wg_tel_ibus_a", "f32", "WG SI 遥测", 0.0, True, "A", "SI 实时估算母线电流 Ibus (A)"),
    (0x0730, "wg_tel_temp_mos", "f32", "WG SI 遥测", 25.0, True, "C", "SI 实时功率管 MOSFET 温度 (°C)"),
    (0x0734, "wg_tel_temp_motor", "f32", "WG SI 遥测", 25.0, True, "C", "SI 实时电机绕组温度 (°C)"),
    (0x0738, "wg_tel_fault_flags", "u32", "WG SI 遥测", 0, True, "mask", "完整 32 位锁存故障位图 (foc_fault_flags_t)"),
    (0x073C, "wg_tel_isr_us_max", "u32", "WG SI 遥测", 0, True, "us", "快环 ISR 历史峰值执行耗时 (μs)"),
)
