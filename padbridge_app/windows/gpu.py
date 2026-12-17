# SPDX-License-Identifier: GPL-3.0-or-later
"""Native Direct3D11 capture -> NVENC helper bridge for high frame rates."""
import logging
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import threading
import time

from odx11.annexb import Normaliser

log = logging.getLogger(__name__)

_PACKET_HEADER = struct.Struct('>IQB')
_MAX_PACKET = 32 * 1024 * 1024


def helper_path():
    if getattr(sys, 'frozen', False):
        return Path(sys.executable).resolve().parent / 'gpu' / 'gpu_capture.exe'
    return Path(__file__).resolve().parents[2] / 'native' / 'gpu_capture' / 'gpu_capture.exe'


def available():
    return helper_path().is_file()


def _read_exact(stream, size):
    chunks = []
    while size:
        chunk = stream.read(size)
        if not chunk:
            raise EOFError('GPU 采集进程已退出。')
        chunks.append(chunk)
        size -= len(chunk)
    return b''.join(chunks)


class GpuStream:
    """Run the native capture/encoder and submit its access units to StreamSender."""

    def __init__(self, sender, output_index, width, height, fps, bitrate_kbps):
        helper = helper_path()
        if not helper.is_file():
            raise RuntimeError('找不到原生 GPU 采集模块。')
        self.sender = sender
        self.width, self.height, self.fps = width, height, fps
        self.first_receipt = None
        self.error = None
        self.started_at = time.monotonic()
        self.stopped = threading.Event()
        self.normalizer = Normaliser()
        self.thread = None

        env = os.environ.copy()
        search = []
        if getattr(sys, 'frozen', False):
            base = Path(getattr(sys, '_MEIPASS', Path(sys.executable).resolve().parent))
            avlibs = base / 'av.libs'
        else:
            try:
                import av
                avlibs = Path(av.__file__).resolve().parent.parent / 'av.libs'
            except Exception:
                avlibs = None
        if avlibs is not None and avlibs.is_dir():
            search.append(str(avlibs))
        search.append(str(helper.parent))
        if env.get('PATH'):
            search.append(env['PATH'])
        env['PATH'] = os.pathsep.join(search)

        self.log_file = None
        try:
            self.log_path = Path(tempfile.gettempdir()) / 'padbridge-gpu-capture.log'
            self.log_file = open(self.log_path, 'ab', buffering=0)
        except OSError:
            self.log_path = None

        args = [str(helper),
                '--output-idx', str(int(output_index)),
                '--fps', str(int(fps)),
                '--bitrate-kbps', str(int(bitrate_kbps)),
                '--width', str(int(width)),
                '--height', str(int(height)),
                '--mouse', '1']
        self.process = subprocess.Popen(
            args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=self.log_file or subprocess.DEVNULL, env=env,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        log.info('原生 GPU 管线已启动：output=%s %dx%d @ %d FPS, %d kbps, pid=%d',
                 output_index, width, height, fps, bitrate_kbps, self.process.pid)

    def start(self):
        self.thread = threading.Thread(target=self._run, name='padbridge-gpu-reader', daemon=True)
        self.thread.start()

    def _run(self):
        try:
            while not self.stopped.is_set():
                header = _read_exact(self.process.stdout, _PACKET_HEADER.size)
                size, captured, _key = _PACKET_HEADER.unpack(header)
                if not 0 < size <= _MAX_PACKET:
                    raise RuntimeError(f'原生 GPU 数据包长度无效：{size}')
                data = _read_exact(self.process.stdout, size)
                access_unit, is_idr = self.normalizer.access_unit(data)
                if not access_unit:
                    continue
                with self.sender.frame_slot() as submit:
                    receipt = submit([(access_unit, is_idr)], captured, 0.0, 0.0)
                    if receipt is not None and self.first_receipt is None:
                        self.first_receipt = receipt
        except BaseException as exc:
            if not self.stopped.is_set():
                self.error = exc
                log.warning('原生 GPU 采集线程结束：%s', exc)

    def request_keyframe(self):
        try:
            self.process.stdin.write(b'k\n')
            self.process.stdin.flush()
        except (OSError, AttributeError):
            pass

    def close(self):
        self.stopped.set()
        try:
            self.process.stdin.write(b'q\n')
            self.process.stdin.flush()
        except (OSError, AttributeError):
            pass
        try:
            self.process.wait(timeout=0.6)
        except subprocess.TimeoutExpired:
            try:
                self.process.terminate()
                self.process.wait(timeout=1)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    self.process.kill()
                except OSError:
                    pass
        if self.thread is not None:
            self.thread.join(timeout=2)
        for stream in (self.process.stdin, self.process.stdout):
            try:
                stream.close()
            except (OSError, AttributeError):
                pass
        if self.log_file is not None:
            try:
                self.log_file.close()
            except OSError:
                pass
