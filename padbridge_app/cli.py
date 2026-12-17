# SPDX-License-Identifier: GPL-3.0-or-later
"""Command line and desktop entry point."""
import argparse
import json
import logging
import os
import sys
from . import network
from .paths import WINDOWS
from .preferences import preferences
from .video import VideoOptions
log = logging.getLogger('padbridge')


def gui():
    if WINDOWS:
        from .windows.ui import run
    else:
        from .ui.application import run
    return run()


def main():
    if WINDOWS:
        from .windows import service
    else:
        from . import service
    parser = argparse.ArgumentParser(description='PadBridge · iPad USB / Wi-Fi 扩展与镜像')
    parser.add_argument('command', nargs='?', default='ui',
                        choices=('ui', 'start', 'stop', 'status', 'doctor', 'discover', 'authorize', 'run', 'release', 'encoder-test', 'monitors', 'install-display-driver', 'setup-components', 'repair-preferences'))
    parser.add_argument('--transport', choices=('usb', 'wifi'), help='USB 数据线或局域网 Wi-Fi')
    parser.add_argument('--address', help='iPad 局域网 IP[:端口]；Wi-Fi 模式可留空自动搜索')
    parser.add_argument('--display-mode', choices=('extend', 'mirror'), help='扩展屏幕或镜像主屏')
    parser.add_argument('--resolution', help='native 或横屏宽x高；镜像时作为等比缩放上限')
    parser.add_argument('--fps', type=int, help='目标帧率，Windows 15～120 / Ubuntu 界面 15～60')
    # Accept the short-lived 0.3.3 switches for existing scripts; Windows now
    # always uses the selected target, so these no longer change behavior.
    parser.add_argument('--force-fps', action=argparse.BooleanOptionalAction, default=None,
                        help=argparse.SUPPRESS)
    parser.add_argument('--bitrate', type=int, help='目标码率 Mbps，1～200；0 为 USB 80 / Wi-Fi 10')
    parser.add_argument('--pen', action=argparse.BooleanOptionalAction, default=None,
                        help='Windows 手写笔压感（Windows Ink）；--no-pen 退回鼠标兼容模式')
    parser.add_argument('--pressure-auto', action=argparse.BooleanOptionalAction, default=None,
                        help='手写笔压感自动检测实际范围并修正')
    parser.add_argument('--pressure-low', type=float, help='手动压感低端，0～0.95')
    parser.add_argument('--pressure-high', type=float, help='手动压感高端，0.05～1')
    parser.add_argument('--pressure-curve', type=float, help='压感曲线，0.5 更软～2 更硬，默认 1')
    parser.add_argument('--tilt-pressure', type=float, help='倾斜压感增量，0～1，默认 0')
    parser.add_argument('--touch-gesture', choices=('scroll', 'zoom'),
                        help='双指手势：scroll 滚动，zoom 用 Ctrl+滚轮缩放')
    parser.add_argument('--monitor', help='Windows 扩展模式的显示器名称（monitors 命令查询）')
    parser.add_argument('--display-position', choices=('left', 'right'),
                        help='新连接的副屏默认放在电脑桌面左侧或右侧')
    parser.add_argument('--worker-token', help=argparse.SUPPRESS)
    parser.add_argument('--receiver-id', default='', help=argparse.SUPPRESS)
    parser.add_argument('--interactive', action='store_true', help='安装显示驱动时显示 Windows 发布者确认窗口')
    parser.add_argument('--check', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--result', help=argparse.SUPPRESS)
    parser.add_argument('--apple-package', help=argparse.SUPPRESS)
    parser.add_argument('--setup-log-dir', help=argparse.SUPPRESS)
    parser.add_argument('--caller-sid', help=argparse.SUPPRESS)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(name)s: %(message)s')
    if WINDOWS and args.command in ('repair-preferences', 'install-display-driver'):
        from .windows.installation import prepare_system_helper
        from .windows import storage
        prepare_system_helper()
        storage.LOG.parent.mkdir(parents=True, exist_ok=True)
        logging.getLogger().addHandler(logging.FileHandler(storage.LOG.with_name('maintenance.log'), encoding='utf-8'))
    if args.command == 'ui':
        return gui()
    if args.command == 'repair-preferences':
        if not WINDOWS or not args.caller_sid:
            raise RuntimeError('repair-preferences 需要 Windows 和调用用户身份。')
        from .windows.user_config import repair
        repair(args.caller_sid)
        return 0
    if args.command == 'setup-components':
        if not WINDOWS or not args.result:
            raise RuntimeError('setup-components 需要 Windows 和 --result 文件路径。')
        from .windows.components import run
        return run(args.result, check=args.check, apple_package=args.apple_package,
                   interactive=args.interactive, log_dir=args.setup_log_dir)
    video = None
    if args.command in ('start', 'run'):
        if WINDOWS and args.command == 'start':
            from .windows.user_config import prepare
            prepare()
        data = preferences()['video_options'] if args.command == 'start' else VideoOptions().to_dict()
        for key, value in (('resolution', args.resolution), ('fps', args.fps),
                           ('bitrate_mbps', args.bitrate), ('pen', args.pen),
                           ('pressure_auto', args.pressure_auto),
                           ('pressure_low', args.pressure_low),
                           ('pressure_high', args.pressure_high),
                           ('pressure_curve', args.pressure_curve),
                           ('tilt_pressure', args.tilt_pressure),
                           ('touch_gesture', args.touch_gesture)):
            if value is not None:
                data[key] = value
        video = VideoOptions.from_dict(data)
    if args.command == 'start':
        extra = {'display_position': args.display_position}
        if WINDOWS:
            extra['monitor'] = args.monitor
        service.start(args.transport, args.address, args.display_mode, video, **extra)
    elif args.command == 'stop':
        service.stop()
    elif args.command == 'status':
        print(json.dumps(service.current_status(), ensure_ascii=False, indent=2))
    elif args.command == 'doctor':
        print(json.dumps(service.doctor(), ensure_ascii=False, indent=2))
    elif args.command == 'discover':
        print(json.dumps([r.to_dict() for r in network.discover()], ensure_ascii=False, indent=2))
    elif args.command == 'authorize':
        print(service.authorize().name)
    elif args.command == 'run':
        if WINDOWS:
            from .windows import worker
            worker.run(args.transport or 'usb', args.address or '', args.display_mode or 'mirror',
                       video, monitor=args.monitor or '', token=args.worker_token,
                       receiver_id=args.receiver_id, display_position=args.display_position or 'right')
        else:
            from . import worker
            worker.run(args.transport or 'usb', args.address or '', args.display_mode or 'extend', video,
                       display_position=args.display_position or 'right')
    elif args.command == 'release':
        if WINDOWS:
            service.stop()
        else:
            from . import displays
            displays.release()
    elif args.command == 'encoder-test':
        if WINDOWS:
            from .windows import encoding
        else:
            from . import encoding
        print(encoding.select_encoder())
    elif args.command == 'monitors':
        if not WINDOWS:
            raise RuntimeError('monitors 命令仅用于 Windows。')
        from .windows.desktop import monitors
        print(json.dumps([m.to_dict() for m in monitors()], ensure_ascii=False, indent=2))
    elif args.command == 'install-display-driver':
        if not WINDOWS:
            raise RuntimeError('此命令仅用于 Windows。')
        from .windows.driver_setup import install
        print(install(interactive=args.interactive))
    return 0


def entrypoint():
    try:
        if WINDOWS:
            from .windows.installation import running_application
            with running_application():
                return main()
        return main()
    except Exception as exc:
        if not WINDOWS and len(sys.argv) > 1 and sys.argv[1] == 'run':
            from odx11 import state
            state.StateFile().write({'state': state.PROBLEM, 'problem': str(exc), 'pid': os.getpid()})
        log.exception('%s', exc)
        return 1
