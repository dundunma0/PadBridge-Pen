# SPDX-License-Identifier: GPL-3.0-or-later
"""Windows streaming session: bounded I/O, reconnect, and graceful resource cleanup."""
import logging
from logging.handlers import RotatingFileHandler
import math
import os
import queue
import signal
import socket
import threading
import time
import uuid

from odx11 import protocol, usbmux
from .. import network
from ..video import VideoOptions, mirror_size
from . import desktop, encoding, gpu, pen as pen_input, storage, transport, virtual_display
from .input import Injector
from .receiver_layout import LayoutHistory
from .stream_sender import StreamSender

log = logging.getLogger(__name__)


def pen_welcome_pv(hello, video):
    """`welcome.pv`: 3 only when both ends can carry a stylus.

    A receiver told 3 stops degrading the Pencil to `touch` and sends
    `pencil`/`proximity` instead (upstream PROTOCOL.md §6.1), so pv 3 is only
    advertised when this build can inject pen input (Windows Ink, Win10 1809+)
    and the user kept the option on. Otherwise pv 2 keeps the stylus usable as
    a finger.
    """
    if not getattr(video, 'pen', True) or not pen_input.pointer_capable():
        return protocol.SENDER_PV
    receiver_pv = hello.get('pv', 1)
    if type(receiver_pv) is not int or receiver_pv < protocol.SENDER_PV_PEN:
        return protocol.SENDER_PV
    return protocol.SENDER_PV_PEN


def validate_hello(hello, expected_id=''):
    if not hello or hello.get('type') != 'hello' or not protocol.panel_pixels(hello):
        raise ValueError('目标设备没有返回有效的 OpenDisplay hello。')
    pv = hello.get('pv', 1)
    if type(pv) is not int or not 1 <= pv <= 3:
        raise ValueError('接收端协议版本暂不兼容。')
    if expected_id and hello.get('id') != expected_id:
        raise ValueError('接收端身份发生变化，请断开后重新搜索。')
    return hello


def receiver_fps_limit(hello):
    limits = protocol.decode_limits(hello)
    for limit in limits:
        if limit is not None and (not math.isfinite(limit) or limit < 1):
            raise ValueError('接收端解码上限无效。')
    rate = hello.get('displayMaxFrameRate', 60)
    if type(rate) is not int or rate < 1:
        rate = 60
    return max(1, min(rate, int(limits.max_fps or rate)))


def stream_options(hello, monitor, video):
    fps = min(video.fps, receiver_fps_limit(hello))
    limits = protocol.decode_limits(hello)
    return mirror_size(monitor.w, monitor.h, limits, video.size, fps), fps


class LatestCapture:
    """Capture on its own thread and keep only the newest frame for encoding."""

    def __init__(self, capture):
        self.capture = capture
        self.frame = None
        self.frame_lock = threading.Lock()
        self.stopped = threading.Event()
        self.error = None
        self.thread = threading.Thread(target=self._run, name='padbridge-capture', daemon=True)
        self.thread.start()

    def _run(self):
        try:
            while not self.stopped.is_set():
                started = time.perf_counter()
                if hasattr(self.capture, 'grab_copy'):
                    pixels = self.capture.grab_copy()
                else:
                    pixels = self.capture.grab()
                    if not isinstance(pixels, (bytes, bytearray, memoryview)):
                        pixels = pixels.copy()      # camera buffers are reused after grab()
                grab_ms = (time.perf_counter() - started) * 1000
                item = (pixels, round(time.time() * 1000), grab_ms)
                with self.frame_lock:
                    self.frame = item
        except BaseException as exc:
            self.error = exc
            self.stopped.set()

    def latest(self):
        if self.error is not None:
            raise self.error
        with self.frame_lock:
            item, self.frame = self.frame, None
        return item

    def close(self):
        self.stopped.set()
        self.thread.join(timeout=2)
        self.capture.close()


def stream(sock, stopped, target, video, publish, virtual=None, layout_history=None, token=''):
    sock.settimeout(2)
    size = int.from_bytes(network._exact(sock, 4), 'big')
    if not 0 < size < protocol.MAX_INBOUND:
        raise ValueError('OpenDisplay 握手长度无效。')
    hello = validate_hello(protocol.decode_control(network._exact(sock, size)), target.get('receiver_id', ''))
    expected_id = target.get('receiver_id') or hello.get('id', '')
    layout_history = layout_history or LayoutHistory()
    messages = queue.Queue(maxsize=128)
    reader_done = threading.Event()
    read_error = []
    last_received = [time.monotonic()]

    def receive():
        parser = protocol.Deframer()
        try:
            while not reader_done.is_set():
                try:
                    data = sock.recv(65536)
                except socket.timeout:
                    continue
                if not data:
                    raise EOFError('iPad 已断开连接。')
                last_received[0] = time.monotonic()
                for payload in parser.feed(data):
                    message = protocol.decode_control(payload)
                    if message:
                        messages.put_nowait(message)
        except (OSError, EOFError, protocol.ProtocolError, queue.Full) as exc:
            read_error.append(exc)

    reader = threading.Thread(target=receive, name='padbridge-receiver', daemon=True)
    reader.start()
    sender = StreamSender(sock, stopped)
    encoder = capture = capture_reader = injector = None
    gpu_stream = None
    gpu_failed = False
    source = signature = None
    next_frame = next_check = next_ping = 0.0
    first_frame = None
    refresh_at = None
    reset_at = None
    reset_layout = False
    remember_layout = False
    next_calibration_check = 0.0
    calibration_id = ''
    receiver_stats = {}
    pen_seen = [False]                 # log the first pencil sample of a session only
    try:
        sender.send_control(protocol.welcome(pen_welcome_pv(hello, video)))
        while not stopped.is_set():
            sender.check()
            if read_error:
                raise ConnectionError(str(read_error[0]))
            now = time.monotonic()
            if now-last_received[0] > 15:
                raise TimeoutError('接收端长时间没有响应。')
            for _ in range(128):
                try:
                    message = messages.get_nowait()
                except queue.Empty:
                    break
                kind = message['type']
                if kind == 'hello':
                    hello = validate_hello(message, expected_id)
                    sender.send_control(protocol.welcome(pen_welcome_pv(hello, video)))
                    next_check = 0
                elif kind == 'ping':
                    sender.send_control(protocol.pong(message.get('t'), round(time.time()*1000)))
                elif kind == 'kf':
                    if encoder:
                        encoder.force_keyframe = True
                    elif gpu_stream:
                        gpu_stream.request_keyframe()
                elif kind == 'stats':
                    receiver_stats = {str(k)[:64]: v for k, v in list(message.items())[:32]
                                      if type(v) in (int, float) and math.isfinite(v)}
                elif kind in ('closing', 'sleeping'):
                    raise ConnectionError('OpenDisplay 已关闭或进入休眠。')
                elif kind in ('touch', 'scroll', 'pencil', 'proximity') and injector:
                    if kind == 'pencil' and not pen_seen[0]:
                        pen_seen[0] = True
                        log.info('收到手写笔事件：phase=%s pressure=%s azimuth=%s altitude=%s',
                                 message.get('phase'), message.get('pressure'),
                                 message.get('azimuth'), message.get('altitude'))
                    try:
                        injector.handle(message)
                    except OSError as exc:
                        log.debug('输入未注入：%s', exc)
            if injector and now >= next_calibration_check:
                next_calibration_check = now + 0.2
                request = storage.read_json(storage.CALIBRATION)
                if (parts := request) and parts.get('token') == token and parts.get('id'):
                    if parts['id'] != calibration_id:
                        calibration_id = str(parts['id'])
                        if parts.get('action') == 'finish':
                            injector.finish_calibration()
                            log.info('收到压感检测完成请求：%s', injector.calibration_state())
                        else:
                            injector.start_calibration()
                            log.info('开始一次性压感检测：请用正常力度多画几笔有轻重变化的线，'
                                     '完成后点击“完成检测”。')
                        storage.CALIBRATION.unlink(missing_ok=True)
                        publish(pressure_calibration={
                            **injector.calibration_state(), 'id': calibration_id})
            if now >= next_check:
                if virtual:
                    panel = protocol.panel_pixels(hello)
                    receiver_fps_limit(hello)
                    current = virtual.attach(video.size or tuple(panel), video.fps)
                else:
                    current = desktop.choose_monitor(target['display_mode'], target.get('monitor', ''))
                size, fps = stream_options(hello, current, video)
                new_signature = (current, size, fps)
                if new_signature != signature:
                    if injector:
                        injector.close()
                    if gpu_stream:
                        gpu_stream.close()
                        gpu_stream = None
                    if capture_reader:
                        capture_reader.close()
                        capture_reader = None
                        capture = None
                    elif capture:
                        capture.close()
                        capture = None
                    if encoder:
                        encoder.close()
                    encoder = capture = capture_reader = None
                    source = current
                    bitrate = video.bitrate(target['transport'])
                    use_gpu = False
                    if (not gpu_failed and fps >= 90 and
                            tuple(size) == (source.w, source.h) and gpu.available()):
                        try:
                            device, output = desktop.graphics_output_index(source.name)
                        except (OSError, RuntimeError, ValueError, ImportError) as exc:
                            log.info('原生 GPU 采集无法定位显示器，回退 CPU：%s', exc)
                        else:
                            if device == 0:
                                try:
                                    gpu_stream = gpu.GpuStream(
                                        sender, output, size[0], size[1], fps, bitrate)
                                    use_gpu = True
                                except (OSError, RuntimeError) as exc:
                                    gpu_failed = True
                                    gpu_stream = None
                                    log.warning('原生 GPU 采集启动失败，回退 CPU：%s', exc)
                            else:
                                log.info('显示器不在默认 DXGI 适配器上，回退 CPU 采集。')
                    if not use_gpu:
                        encoder = encoding.create_encoder(size, fps, bitrate)
                        capture = desktop.create_capture(source)
                        if fps >= 90:
                            capture_reader = LatestCapture(capture)
                    injector = Injector(source, pen=getattr(video, 'pen', True), pressure={
                        'low': getattr(video, 'pressure_low', 0.0),
                        'high': getattr(video, 'pressure_high', 1.0),
                        'curve': getattr(video, 'pressure_curve', 1.0),
                        'tilt_pressure': getattr(video, 'tilt_pressure', 0.0),
                    }, gesture=getattr(video, 'touch_gesture', 'scroll'))
                    log.info('手写笔：%s（welcome.pv %d，接收端 pv %s）',
                             'Windows Ink 压感' if pen_welcome_pv(hello, video) == protocol.SENDER_PV_PEN
                             else ('已关闭' if not getattr(video, 'pen', True) else '鼠标兼容模式'),
                             pen_welcome_pv(hello, video), hello.get('pv', 1))
                    log.info('目标发送 %d FPS；接收端显示上限 %d FPS；采集刷新率 %s Hz',
                             fps, receiver_fps_limit(hello), desktop.refresh_rate(source.name))
                    signature = new_signature
                    sender.send_control(protocol.encode_control({'type': 'streamConfig', 'codec': 'h264',
                                 'width': size[0], 'height': size[1], 'framesPerSecond': fps}))
                    # The capture backend includes the real Windows cursor.
                    sender.send_control(protocol.encode_control({'type': 'cursor', 'v': 0}))
                    if gpu_stream:
                        gpu_stream.start()
                    sender.reset_statistics()
                    refresh_at = None
                    first_frame = None
                    reset_layout = layout_history.needs_reset(expected_id, size)
                    remember_layout, reset_at = True, None
                    next_frame = time.monotonic()
                actual_fps, timings = sender.statistics()
                encoder_name = encoder.name if encoder else 'h264_nvenc'
                encoder_format = encoder.input_format if encoder else 'd3d11'
                capture_backend = capture.backend if capture else 'ddagrab-d3d11'
                calibration = injector.calibration_state() if injector else None
                publish(state='dialing' if reset_layout else 'streaming',
                        problem='正在同步 iPad 画面比例…' if reset_layout else '',
                        encoder=encoder_name, capture_monitor=source.name,
                        capture_size=[source.w, source.h], stream_size=list(size), target_fps=fps,
                        display_refresh_hz=desktop.refresh_rate(source.name),
                        receiver_max_fps=receiver_fps_limit(hello),
                        receiver_panel=list(protocol.panel_pixels(hello)),
                        actual_fps=actual_fps, encoder_input_format=encoder_format,
                        capture_backend=capture_backend, receiver_stats=receiver_stats,
                        timings_ms=timings,
                        pressure_range=injector.pressure_range() if injector else None,
                        pressure_calibration=({**calibration, 'id': calibration_id}
                                              if isinstance(calibration, dict) else None))
                next_check = time.monotonic() + 1
            if now >= next_ping:
                sender.send_control(protocol.ping(capFps=round(sender.statistics()[0])))
                next_ping = now + 2
            if gpu_stream is not None:
                if (gpu_stream.error is None and gpu_stream.first_receipt is None and
                        now - gpu_stream.started_at > 3.0):
                    gpu_stream.error = RuntimeError('原生 GPU 采集在 3 秒内没有输出首帧。')
                if gpu_stream.error is not None:
                    log.warning('原生 GPU 管线失败，切回 CPU 路径：%s', gpu_stream.error)
                    gpu_stream.close()
                    gpu_stream = None
                    gpu_failed = True
                    signature = None
                    first_frame = None
                    next_check = 0
                elif first_frame is None:
                    first_frame = gpu_stream.first_receipt
            if first_frame is not None and first_frame.sent.is_set() and remember_layout:
                layout_history.remember(expected_id, size)
                remember_layout = False
                refresh_at = first_frame.sent_at+0.1
                if reset_layout:
                    reset_at = first_frame.sent_at+0.18
            if refresh_at is not None and now >= refresh_at:
                # Keep the cursor state synchronized after the first new-size
                # frame, matching the Linux sender without moving the pointer.
                sender.send_control(protocol.encode_control({'type': 'cursor', 'v': 0}))
                refresh_at = None
            if reset_at is not None and now >= reset_at:
                # The receiver has consumed the new SPS/IDR, but older iOS views
                # retain their previous fitted rect for the entire connection.
                # Reopen just the video socket once; keep the virtual desktop.
                return True
            if gpu_stream is not None:
                time.sleep(0.002)
                continue
            if now < next_frame:
                # Event.wait on Windows follows the coarse wait timeout and can
                # round a 3 ms remainder up to a full scheduler tick. Python's
                # sleep uses a high-resolution waitable timer; keep each wait
                # below 5 ms so stop and inbound controls remain responsive.
                time.sleep(min(next_frame-now, 0.005))
                continue
            with sender.frame_slot() as submit:
                capture_started = time.perf_counter()
                if capture_reader:
                    item = capture_reader.latest()
                    if item is None:
                        time.sleep(0.001)
                        continue
                    pixels, captured, grab_ms = item
                    capture_started -= grab_ms / 1000
                else:
                    captured = round(time.time()*1000)
                    pixels = capture.grab()
                    grab_ms = (time.perf_counter() - capture_started) * 1000
                encode_started = time.perf_counter()
                encoded = encoder.encode_bgra(pixels, source.w, source.h)
                encoded_at = time.perf_counter()
                receipt = submit(encoded, captured, (encode_started-capture_started)*1000,
                                 (encoded_at-encode_started)*1000)
                if first_frame is None and receipt is not None:
                    first_frame = receipt
            # Do not build a queue of old desktop frames after a slow network send.
            next_frame = max(next_frame + 1/fps, time.monotonic())
    finally:
        reader_done.set()
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        sender.close()
        if gpu_stream:
            gpu_stream.close()
        reader.join(3)
        if injector:
            try:
                injector.close()
            except OSError:
                pass
        if capture_reader:
            capture_reader.close()
        elif capture:
            capture.close()
        if encoder:
            encoder.close()


def run(transport_name='usb', address='', display_mode='mirror', video=None,
        monitor='', token=None, receiver_id='', display_position='right'):
    import psutil
    if transport_name not in ('usb', 'wifi'):
        raise ValueError('连接方式必须为 USB 或 Wi-Fi。')
    if display_position not in ('left', 'right'):
        raise ValueError('副屏位置必须为左侧或右侧。')
    video = video or VideoOptions()
    foreground = token is None
    token = token or uuid.uuid4().hex
    proc = psutil.Process()
    target = {'transport': transport_name, 'address': address, 'display_mode': display_mode,
              'monitor': monitor, 'display_position': display_position,
              'receiver_id': receiver_id, 'video_options': video.to_dict()}
    facts = {**target, 'pid': os.getpid(), 'created': proc.create_time(), 'token': token,
             'foreground': foreground, 'command': proc.cmdline(), 'state': 'starting'}
    stopped = threading.Event()
    storage.LOG.parent.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(storage.LOG, maxBytes=2*1024*1024, backupCount=2, encoding='utf-8')
    handler.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(message)s'))
    logging.getLogger().addHandler(handler)
    logging.getLogger().setLevel(logging.INFO)

    def publish(**changes):
        facts.update(changes, updated=time.time())
        storage.write_json(storage.STATE, facts)

    def watch_stop():
        while not stopped.wait(0.1):
            if storage.read_json(storage.STOP).get('token') == token:
                stopped.set()

    previous_signal = signal.signal(signal.SIGINT, lambda *_: stopped.set())
    virtual = None
    try:
        with storage.Lock('worker.lock'):
            try:
                virtual_display.recover()
                if display_mode == 'extend' and monitor in ('', virtual_display.AUTO):
                    if not virtual_display.available():
                        raise RuntimeError('请先安装扩展组件，再连接 iPad。')
                    virtual = virtual_display.VirtualDisplay(position=display_position)
                else:
                    desktop.choose_monitor(display_mode, monitor)
                endpoint = network.parse_endpoint(address) if transport_name == 'wifi' else None
                layout_history = LayoutHistory()
                publish(state='dialing', problem='正在等待 iPad；请打开 OpenDisplay。')
                watcher = threading.Thread(target=watch_stop, name='padbridge-stop', daemon=True)
                watcher.start()
                while not stopped.is_set():
                    try:
                        if endpoint:
                            sock = socket.create_connection(endpoint, timeout=3)
                        else:
                            devices = transport.list_devices()
                            if not devices:
                                publish(state='idle', problem='请连接 iPad、信任此电脑，并打开 OpenDisplay。')
                                stopped.wait(2)
                                continue
                            if len(devices) > 1:
                                raise RuntimeError('检测到多台 USB 设备，请只保留要连接的一台 iPad。')
                            sock = transport.connect_usb(devices[0]['DeviceID'])
                        network.configure_video_socket(sock)
                        keep_display = False
                        try:
                            with sock:
                                keep_display = stream(sock, stopped, target, video, publish, virtual,
                                                      layout_history, token)
                        finally:
                            # A dropped Wi-Fi/USB connection must also withdraw
                            # the monitor while we wait for the next handshake.
                            if virtual and not keep_display:
                                virtual.close()
                        if keep_display:
                            log.info('画面比例变化：保留副屏，重新建立接收端视频会话。')
                            publish(state='dialing', problem='正在同步 iPad 画面比例…')
                            # Let the receiver process disconnect and retire its
                            # old view before accepting the next connection.
                            stopped.wait(0.35)
                    except (OSError, EOFError, RuntimeError, ValueError, protocol.ProtocolError, usbmux.MuxError) as exc:
                        if stopped.is_set():
                            break
                        if virtual:
                            virtual.close()
                        log.info('连接等待重试：%s', exc)
                        publish(state='dialing', problem=str(exc))
                        stopped.wait(2)
                publish(state='off', problem='')
            except BaseException as exc:
                publish(state='problem', problem=str(exc))
                raise
            finally:
                stopped.set()
                if virtual:
                    virtual.close()
    finally:
        signal.signal(signal.SIGINT, previous_signal)
        logging.getLogger().removeHandler(handler)
        handler.close()
