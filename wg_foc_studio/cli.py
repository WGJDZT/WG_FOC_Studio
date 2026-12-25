"""WG_FOC Studio 无界面命令行产测与运维工具 (wg-foc-cli，完全零 Qt 依赖)。

适用场景：
- 产线工装自动化测试与批量烧录 (CI / SSH / 树莓派 / 工控机)；
- 终端快速扫总线、读写/对比全量 KPCD 寄存器、解码 DRV8323RS 故障、生成 HTML 验收报告。

示例：
    wg-foc-cli --sim-multi scan
    wg-foc-cli --sim telemetry --json
    wg-foc-cli --sim reg diff
    wg-foc-cli --sim macro run --builtin
    wg-foc-cli --sim iap flash fw.bin --addr 0x08006000
    wg-foc-cli drv8323 0x0601 0x0040
    wg-foc-cli --sim report -o commissioning.html --run-macros
"""

from __future__ import annotations

import argparse
import contextlib
import json
import sys
from collections.abc import Iterator
from dataclasses import asdict
from pathlib import Path

from wg_foc_studio import __version__
from wg_foc_studio.plugins import MacroRecipe, builtin_macros, run_macro_recipe
from wg_foc_studio.protocol import (
    KPCD_REGISTERS,
    REG_BY_NAME,
    crc16_modbus,
    decode_drv8323_status,
    format_reg_physical,
)
from wg_foc_studio.reports import save_commissioning_report
from wg_foc_studio.transport import (
    AbstractByteTransport,
    KpcdClient,
    SerialByteTransport,
    VirtualCdfocTransport,
    VirtualMultiAxisBusTransport,
)


def _parse_int(text: str) -> int:
    return int(text, 0)


@contextlib.contextmanager
def _open_client(args: argparse.Namespace) -> Iterator[tuple[KpcdClient, AbstractByteTransport]]:
    if args.sim_multi:
        tr: AbstractByteTransport = VirtualMultiAxisBusTransport()
        default_mac = 0x01 if args.mac is None else args.mac
    elif args.sim or not args.port:
        default_mac = 0xFE if args.mac is None else args.mac
        tr = VirtualCdfocTransport(mac=default_mac)
    else:
        default_mac = 0xFE if args.mac is None else args.mac
        tr = SerialByteTransport(port=args.port, baudrate=args.baud)

    tr.open()
    try:
        client = KpcdClient(tr, target_mac=default_mac, timeout_s=args.timeout)
        yield client, tr
    finally:
        tr.close()


def _cmd_scan(args: argparse.Namespace) -> int:
    with _open_client(args) as (client, _tr):
        devices = client.scan_devices(filter_str=args.filter)
        if args.json:
            print(json.dumps([{"mac": f"0x{d.mac:02X}", "info": d.info} for d in devices], ensure_ascii=False, indent=2))
        else:
            if not devices:
                print("未在总线上发现应答节点。")
                return 1
            for d in devices:
                print(f"MAC 0x{d.mac:02X} | {d.info}")
        return 0 if devices else 1


def _cmd_info(args: argparse.Namespace) -> int:
    with _open_client(args) as (client, _tr):
        info = client.query_info()
        print(f"MAC 0x{client.target_mac:02X}: {info}")
        return 0


def _cmd_telemetry(args: argparse.Namespace) -> int:
    with _open_client(args) as (client, _tr):
        client.query_info()
        client.refresh_cur_scale()
        tel = client.read_telemetry()
        if args.json:
            print(json.dumps(asdict(tel), ensure_ascii=False, indent=2))
        else:
            print(
                f"MAC=0x{client.target_mac:02X} | state={tel.state} | Vbus={tel.vbus_v:.2f}V | "
                f"Id={tel.id_a:+.2f}A Iq={tel.iq_a:+.2f}A | ω={tel.speed_rad_s:+.2f} rad/s ({tel.speed_rpm:+.1f} RPM) | "
                f"pos={tel.pos_rev:+.4f} rev | T={tel.temp_motor_c:.1f}°C | err=0x{tel.error_flag:02X}"
            )
        return 0


def _cmd_reg(args: argparse.Namespace) -> int:
    with _open_client(args) as (client, _tr):
        client.query_info()
        scale = client.refresh_cur_scale()
        action = args.reg_action
        if action == "read":
            r = REG_BY_NAME[args.name]
            val = client.read_register(r, read_default=args.default)
            print(f"{r.name} (0x{r.offset:04X}) = {val} [{format_reg_physical(r, val, scale)}]")
            return 0
        if action == "write":
            r = REG_BY_NAME[args.name]
            val: int | float = float(args.value) if r.dtype == "f32" else int(args.value, 0)
            client.write_register(r, val)
            rb = client.read_register(r)
            print(f"已写入 {r.name} (0x{r.offset:04X}) -> 回读 {rb} [{format_reg_physical(r, rb, scale)}]")
            return 0
        if action == "dump":
            data = {r.name: client.read_register(r) for r in KPCD_REGISTERS}
            out_txt = json.dumps(data, ensure_ascii=False, indent=2)
            if args.output:
                Path(args.output).write_text(out_txt, encoding="utf-8")
                print(f"已导出 {len(data)} 个寄存器至 {args.output}")
            else:
                print(out_txt)
            return 0
        if action == "diff":
            diffs = []
            for r in KPCD_REGISTERS:
                lv = client.read_register(r, read_default=False)
                dv = client.read_register(r, read_default=True)
                if abs(float(lv) - float(dv)) > 1e-6:
                    diffs.append((r, lv, dv))
            if not diffs:
                print("全部寄存器与出厂默认值一致（0 项差异）。")
            else:
                print(f"共检测到 {len(diffs)} 项与出厂默认值不同：")
                for r, lv, dv in diffs:
                    print(
                        f"  0x{r.offset:04X} {r.name:<18s} | 当前={format_reg_physical(r, lv, scale)} "
                        f"| 默认={format_reg_physical(r, dv, scale)}"
                    )
            return 0
    return 1


def _cmd_macro(args: argparse.Namespace) -> int:
    if args.macro_action == "list":
        for i, m in enumerate(builtin_macros(), start=1):
            print(f"{i}. {m.name} — {m.description} ({len(m.steps)} 步)")
        return 0

    recipes: list[MacroRecipe] = []
    if args.builtin:
        recipes = builtin_macros()
    elif args.file:
        recipes = [MacroRecipe.from_json(Path(args.file).read_text(encoding="utf-8"))]
    else:
        print("请指定 --builtin 或提供自定义配方文件路径。", file=sys.stderr)
        return 2

    all_ok = True
    with _open_client(args) as (client, _tr):
        client.query_info()
        client.refresh_cur_scale()
        for rec in recipes:
            rep = run_macro_recipe(client, rec, on_log=print)
            if not rep.passed:
                all_ok = False
    return 0 if all_ok else 1


def _cmd_iap(args: argparse.Namespace) -> int:
    fw_path = Path(args.firmware)
    if not fw_path.is_file():
        print(f"固件文件不存在: {fw_path}", file=sys.stderr)
        return 2
    fw = fw_path.read_bytes()
    local_crc = crc16_modbus(fw)

    with _open_client(args) as (client, _tr):
        client.query_info()
        print(f"[IAP] 擦除 Flash 0x{args.addr:08X} ({len(fw)} B)...")
        client.iap_erase(args.addr, len(fw))
        chunk_sz = max(16, min(240, int(args.chunk)))
        for off in range(0, len(fw), chunk_sz):
            client.iap_write(args.addr + off, fw[off : off + chunk_sz], no_reply=args.no_reply)
        dev_crc = client.iap_calc_crc(args.addr, len(fw))
        if dev_crc != local_crc:
            print(f"❌ CRC16 校验失败: local=0x{local_crc:04X} != dev=0x{dev_crc:04X}", file=sys.stderr)
            return 1
        print(f"✅ IAP 烧录并校验成功: {len(fw)} B, CRC16=0x{dev_crc:04X}")
        if args.reboot:
            client.reboot(2)
            print("🔄 已发送软复位指令 (do_reboot=2)。")
        return 0


def _cmd_drv8323(args: argparse.Namespace) -> int:
    r0 = _parse_int(args.reg0)
    r1 = _parse_int(args.reg1) if args.reg1 else 0
    diag = decode_drv8323_status(r0, r1)
    print(diag.format_report_zh())
    return 0


def _cmd_report(args: argparse.Namespace) -> int:
    with _open_client(args) as (client, tr):
        info = client.query_info()
        scale = client.refresh_cur_scale()
        live = {r.name: client.read_register(r, read_default=False) for r in KPCD_REGISTERS}
        dfts = {r.name: client.read_register(r, read_default=True) for r in KPCD_REGISTERS}
        tel = client.read_telemetry()

        macro_reps = []
        if args.run_macros:
            for rec in builtin_macros():
                macro_reps.append(run_macro_recipe(client, rec))

        lut = None
        if isinstance(tr, VirtualCdfocTransport):
            lut = tr.anticog_lut
        elif isinstance(tr, VirtualMultiAxisBusTransport):
            node = tr.get_node(client.target_mac)
            if node is not None:
                lut = node.anticog_lut

        out = save_commissioning_report(
            args.output,
            device_info=info,
            target_mac=client.target_mac,
            telemetry=tel,
            link_stats=client.get_link_stats(),
            live_regs=live,
            default_regs=dfts,
            cur_scale=scale,
            anticog_lut=lut,
            macro_reports=macro_reps or None,
        )
        print(f"✅ 调试验收 HTML 报告已生成：{out}")
        return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="wg-foc-cli",
        description="WG_FOC Studio 无界面产测与运维命令行工具（零 Qt 依赖）",
    )
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    p.add_argument("--port", default="", help="串口/RS-485 设备路径（未指定时默认使用 --sim 虚拟仿真）")
    p.add_argument("--baud", type=int, default=1_000_000, help="波特率 (默认 1000000)")
    p.add_argument("--mac", type=_parse_int, default=None, help="目标节点 MAC（十六进制如 0xFE）")
    p.add_argument("--timeout", type=float, default=0.35, help="单帧应答超时秒数 (默认 0.35)")
    p.add_argument("--sim", action="store_true", help="使用单轴虚拟 CDFOC 仿真后端")
    p.add_argument("--sim-multi", action="store_true", help="使用 3 轴共享虚拟 RS-485 总线 (0x01/0x02/0x03)")

    sub = p.add_subparsers(dest="command", required=True)

    sp_scan = sub.add_parser("scan", help="广播扫描 RS-485/CDBUS 总线全部节点")
    sp_scan.add_argument("--filter", default="", help="设备信息过滤关键字")
    sp_scan.add_argument("--json", action="store_true", help="输出 JSON 格式")
    sp_scan.set_defaults(func=_cmd_scan)

    sp_info = sub.add_parser("info", help="查询目标节点端口 0x01 基础设备信息")
    sp_info.set_defaults(func=_cmd_info)

    sp_tel = sub.add_parser("telemetry", help="读取目标节点实时遥测快照")
    sp_tel.add_argument("--json", action="store_true", help="输出 JSON 格式")
    sp_tel.set_defaults(func=_cmd_telemetry)

    sp_reg = sub.add_parser("reg", help="读写/导出/对比 KPCD 全量寄存器")
    rsub = sp_reg.add_subparsers(dest="reg_action", required=True)
    r_rd = rsub.add_parser("read", help="读取单个寄存器")
    r_rd.add_argument("name", choices=sorted(REG_BY_NAME))
    r_rd.add_argument("--default", action="store_true", help="读取出厂默认值 (0x01)")
    r_wr = rsub.add_parser("write", help="写入单个寄存器")
    r_wr.add_argument("name", choices=sorted(REG_BY_NAME))
    r_wr.add_argument("value")
    r_dp = rsub.add_parser("dump", help="导出全部 70+ 寄存器为 JSON")
    r_dp.add_argument("-o", "--output", default="", help="输出 JSON 文件路径（省略则打印到标准输出）")
    rsub.add_parser("diff", help="对比当前值与出厂默认值差异")
    sp_reg.set_defaults(func=_cmd_reg)

    sp_mac = sub.add_parser("macro", help="列出或执行自动化闭环产测宏")
    msub = sp_mac.add_subparsers(dest="macro_action", required=True)
    msub.add_parser("list", help="列出内置测试宏")
    m_run = msub.add_parser("run", help="执行内置或自定义 JSON 测试宏")
    m_run.add_argument("file", nargs="?", default="", help="自定义宏 JSON 路径")
    m_run.add_argument("--builtin", action="store_true", help="顺序运行全部内置 3 套验收宏")
    sp_mac.set_defaults(func=_cmd_macro)

    sp_iap = sub.add_parser("iap", help="KPCD 端口 0x08 命令行固件烧录与 CRC16 校验")
    isub = sp_iap.add_subparsers(dest="iap_action", required=True)
    i_fl = isub.add_parser("flash", help="擦除 -> 写入 -> CRC16 校验 .bin 固件")
    i_fl.add_argument("firmware", help=".bin 固件镜像路径")
    i_fl.add_argument("--addr", type=_parse_int, default=0x08006000, help="目标 Flash 起始地址")
    i_fl.add_argument("--chunk", type=int, default=128, help="分片字节数 (16..240)")
    i_fl.add_argument("--no-reply", action="store_true", help="高速无回复写入模式 (0xA0)")
    i_fl.add_argument("--reboot", action="store_true", help="校验通过后自动软复位进 APP")
    sp_iap.set_defaults(func=_cmd_iap)

    sp_drv = sub.add_parser("drv8323", help="离线解码 TI DRV8323RS 0x00/0x01 故障状态字")
    sp_drv.add_argument("reg0", help="Fault Status 1 (0x00) 十六进制或十进制值，如 0x0601")
    sp_drv.add_argument("reg1", nargs="?", default="0", help="VGS Status 2 (0x01) 值，如 0x0040")
    sp_drv.set_defaults(func=_cmd_drv8323)

    sp_rep = sub.add_parser("report", help="采集设备状态并生成单文件自包含 HTML 调试验收报告")
    sp_rep.add_argument("-o", "--output", default="wg_foc_report.html", help="输出 HTML 报告路径")
    sp_rep.add_argument("--run-macros", action="store_true", help="一并运行内置闭环验收宏并附入报告")
    sp_rep.set_defaults(func=_cmd_report)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
