# SPDX-License-Identifier: GPL-3.0-or-later
"""Apple Pencil (OpenDisplay `pencil` / `proximity`) -> Windows Ink pen input.

Windows has no API to drive a Wintab digitizer from user mode, but since
Windows 10 1809 it can *synthesize* a real pen device:
`CreateSyntheticPointerDevice` + `InjectSyntheticPointerInput` (user32). The
injected events reach applications through WM_POINTER, the same path a
Surface Pen uses, so pressure- and tilt-aware apps (Photoshop, Krita, CLIP
STUDIO PAINT, Affinity, OneNote, Blender, …) receive pressure without any
driver installation.

Coordinates: the OpenDisplay protocol normalises `pencil.x/y` against the
transmitted video, while the pointer API wants physical desktop pixels — the
same space `Injector` already maps touch/scroll into.
"""
import ctypes as ct
from ctypes import wintypes as wt
import logging
import math
import statistics
import time

log = logging.getLogger(__name__)

# POINTER_INPUT_TYPE: PT_POINTER=1, PT_TOUCH=2, PT_PEN=3, PT_MOUSE=4.
# 4 would ask for a synthetic *mouse* and CreateSyntheticPointerDevice rejects it.
PT_PEN = 3
POINTER_FEEDBACK_DEFAULT = 1
PEN_MASK_PRESSURE, PEN_MASK_ROTATION, PEN_MASK_TILTX, PEN_MASK_TILTY = 0x1, 0x2, 0x4, 0x8

POINTER_FLAG_NEW = 0x00000001
POINTER_FLAG_INRANGE = 0x00000002
POINTER_FLAG_INCONTACT = 0x00000004
POINTER_FLAG_FIRSTBUTTON = 0x00000010
POINTER_FLAG_PRIMARY = 0x00002000
POINTER_FLAG_CONFIDENCE = 0x00004000
POINTER_FLAG_DOWN = 0x00010000
POINTER_FLAG_UPDATE = 0x00020000
POINTER_FLAG_UP = 0x00040000

PEN_PRESSURE_MAX = 1024
PEN_TILT_MAX = 90          # degrees, the range POINTER_PEN_INFO documents


class POINTER_INFO(ct.Structure):
    _fields_ = [('pointerType', wt.UINT), ('pointerId', wt.UINT), ('frameId', wt.UINT),
                ('pointerFlags', wt.UINT), ('sourceDevice', wt.HANDLE), ('hwndTarget', wt.HWND),
                ('ptPixelLocation', wt.POINT), ('ptHimetricLocation', wt.POINT),
                ('ptPixelLocationRaw', wt.POINT), ('ptHimetricLocationRaw', wt.POINT),
                ('dwTime', wt.DWORD), ('historyCount', wt.UINT), ('inputState', ct.c_int32),
                ('dwKeyStates', wt.UINT), ('performanceCount', ct.c_uint64),
                ('buttonChangeType', wt.UINT)]


class POINTER_PEN_INFO(ct.Structure):
    _fields_ = [('pointerInfo', POINTER_INFO), ('penFlags', wt.UINT), ('penMask', wt.UINT),
                ('pressure', wt.UINT),
                ('rotation', wt.UINT), ('tiltX', ct.c_int32), ('tiltY', ct.c_int32)]


class _PointerUnion(ct.Union):
    _fields_ = [('pen', POINTER_PEN_INFO)]


class POINTER_TYPE_INFO(ct.Structure):
    _fields_ = [('type', wt.UINT), ('u', _PointerUnion)]


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def pointer_capable():
    """True when this Windows build exposes the synthetic-pointer API."""
    user = ct.WinDLL('user32', use_last_error=True)
    return hasattr(user, 'CreateSyntheticPointerDevice') and hasattr(user, 'InjectSyntheticPointerInput')


def pen_angles(azimuth, altitude):
    """Protocol radians (altitude pi/2 = perpendicular) -> (tiltX, tiltY) degrees.

    Windows reports tilt as the deviation from the normal, split over the two
    axes, which is what painting apps expect for brush tilt."""
    tilt = PEN_TILT_MAX - min(max(math.degrees(altitude), 0.0), PEN_TILT_MAX)
    return (round(tilt * math.cos(azimuth)), round(tilt * math.sin(azimuth)))


def pressure_units(value):
    """0..1 protocol pressure -> 1..1024 (zero would mean "not pressed")."""
    level = value if _number(value) else 0.0
    return max(1, min(PEN_PRESSURE_MAX, round(min(max(level, 0.0), 1.0) * PEN_PRESSURE_MAX)))


def pressure_response(value, low=0.0, high=1.0, curve=1.0, altitude=None, tilt_gain=0.0):
    """Map raw protocol pressure through range, curve and optional tilt boost."""
    level = value if _number(value) else 0.0
    low = low if _number(low) else 0.0
    high = high if _number(high) else 1.0
    span = max(1e-6, high - low)
    output = min(max((min(max(level, 0.0), 1.0) - low) / span, 0.0), 1.0)
    if _number(curve) and curve > 0:
        output = output ** curve
    if _number(tilt_gain) and tilt_gain > 0 and _number(altitude):
        # Altitude pi/2 is upright (no contribution), 0 is flat (full contribution).
        tilt = 1.0 - min(max(altitude / (math.pi / 2), 0.0), 1.0)
        output = output + tilt_gain * tilt * (1.0 - output)
    return min(max(output, 0.0), 1.0)


def calibrate_pressure(samples, minimum_samples=24):
    """Robust one-shot calibration from a sample of raw pressure readings.

    The 2%..98% quantiles discard accidental spikes; the median of that span
    is mapped to 50% output and determines the automatic curve.
    """
    values = sorted(min(max(float(v), 0.0), 1.0) for v in samples if _number(v))
    if len(values) < minimum_samples:
        raise ValueError('有效采样不足，请再画几笔轻重变化明显的线。')

    def quantile(fraction):
        index = round((len(values) - 1) * fraction)
        return values[min(len(values) - 1, max(0, index))]

    low, high = quantile(0.02), quantile(0.98)
    if high - low < 0.08:
        raise ValueError('压力变化范围不足 8%，请分几笔画得更轻、更重一些。')
    middle = (statistics.median(values) - low) / (high - low)
    if 0.03 < middle < 0.97:
        curve = math.log(0.5) / math.log(middle)
    else:
        curve = 1.0
    return {'low': round(low, 4), 'high': round(high, 4),
            'curve': round(min(max(curve, 0.5), 2.0), 2)}


def pen_mask(flags):
    """Only in-contact frames carry pressure/tilt.

    Windows rejects some out-of-contact combinations and delays the lift by
    roughly half a second when pressure/tilt are still marked valid on an UP
    frame. Hover and leave frames must therefore clear the mask.
    """
    if flags & POINTER_FLAG_INCONTACT:
        return PEN_MASK_PRESSURE | PEN_MASK_TILTX | PEN_MASK_TILTY
    return 0


class PenInjector:
    """Maps OpenDisplay pen messages onto one synthetic Windows pen device."""

    # The synthetic pointer pipeline is asynchronous: a second frame submitted
    # immediately after the first one can be rejected with error 87. Keep
    # contact updates at least one frame apart, and allow a little more time
    # for the first in-range -> contact transition.
    MIN_FRAME_INTERVAL_S = 0.02
    ENTER_DELAY_S = 0.025

    def __init__(self, geometry, clock=time.monotonic, pressure=None):
        self.geometry = geometry
        self.clock = clock
        self.user = ct.WinDLL('user32', use_last_error=True)
        self.user.CreateSyntheticPointerDevice.argtypes = [wt.UINT, wt.UINT, wt.UINT]
        self.user.CreateSyntheticPointerDevice.restype = ct.c_void_p
        self.user.InjectSyntheticPointerInput.argtypes = [ct.c_void_p, ct.POINTER(POINTER_TYPE_INFO),
                                                          wt.UINT]
        self.user.InjectSyntheticPointerInput.restype = wt.BOOL
        self.user.DestroySyntheticPointerDevice.argtypes = [ct.c_void_p]
        self.user.DestroySyntheticPointerDevice.restype = None
        self.device = None
        self.in_contact = False
        self.in_range = False
        self.frame = 0
        self.last_point = None
        self.failures = 0
        self._last_inject = None
        settings = pressure if isinstance(pressure, dict) else {}
        self.pressure_low = self._setting(settings.get('low', 0.0), 0.0, 0.95, 0.0)
        self.pressure_high = self._setting(settings.get('high', 1.0), 0.05, 1.0, 1.0)
        if self.pressure_high - self.pressure_low < 0.05:
            self.pressure_low, self.pressure_high = 0.0, 1.0
        self.pressure_curve = self._setting(settings.get('curve', 1.0), 0.5, 2.0, 1.0)
        self.tilt_gain = self._setting(settings.get('tilt_pressure', 0.0), 0.0, 1.0, 0.0)
        self._calibrating = False
        self._calibration_result = None
        self._calibration_problem = ''
        self._stroke_low = None
        self._stroke_high = None
        self._calibration_samples = []
        self._calibration_strokes = 0

    @staticmethod
    def _setting(value, low, high, default):
        if type(value) not in (int, float) or not math.isfinite(value):
            return default
        return min(max(float(value), low), high)

    # -- device ---------------------------------------------------------------
    def open(self):
        if self.device is not None:
            return self.device
        device = self.user.CreateSyntheticPointerDevice(PT_PEN, 1, POINTER_FEEDBACK_DEFAULT)
        if not device:
            raise OSError(ct.get_last_error(), '无法创建 Windows Ink 合成笔设备')
        self.device = device
        return device

    def close(self):
        if self.device is None:
            return
        try:
            self.user.DestroySyntheticPointerDevice(self.device)
        except (AttributeError, OSError):
            pass
        self.device = None
        self.in_contact = self.in_range = False
        self.last_point = None
        self._last_inject = None
        self._calibrating = False
        self._calibration_result = None
        self._calibration_problem = ''
        self._stroke_low = self._stroke_high = None
        self._calibration_samples = []
        self._calibration_strokes = 0

    # -- pacing ---------------------------------------------------------------
    def _wait(self, seconds):
        deadline = time.monotonic() + seconds
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            time.sleep(remaining)

    def _ready(self):
        return (self._last_inject is None or
                time.monotonic() - self._last_inject >= self.MIN_FRAME_INTERVAL_S)

    def _wait_until_ready(self):
        if self._last_inject is not None:
            remaining = self.MIN_FRAME_INTERVAL_S - (time.monotonic() - self._last_inject)
            if remaining > 0:
                self._wait(remaining)

    # -- geometry -------------------------------------------------------------
    def to_screen(self, x, y):
        geom = self.geometry
        x = min(max(float(x), 0.0), 1.0)
        y = min(max(float(y), 0.0), 1.0)
        return (geom.x + round(x * max(0, geom.w - 1)), geom.y + round(y * max(0, geom.h - 1)))

    # -- injection ------------------------------------------------------------
    def _inject(self, flags, point, pressure=0, tilt=(0, 0)):
        self.open()
        in_contact = bool(flags & POINTER_FLAG_INCONTACT)
        info = POINTER_TYPE_INFO()
        info.type = PT_PEN
        pen = info.u.pen
        pointer = pen.pointerInfo
        pointer.pointerType = PT_PEN
        pointer.pointerId = 1
        self.frame = (self.frame + 1) & 0xFFFFFFFF
        pointer.frameId = self.frame
        pointer.pointerFlags = flags
        pointer.ptPixelLocation = wt.POINT(int(point[0]), int(point[1]))
        pointer.ptPixelLocationRaw = wt.POINT(int(point[0]), int(point[1]))
        pointer.dwTime = int(self.clock() * 1000) & 0xFFFFFFFF
        pen.penFlags = 0
        pen.penMask = pen_mask(flags)
        pen.pressure = int(pressure) if in_contact else 0
        pen.tiltX = int(tilt[0]) if in_contact else 0
        pen.tiltY = int(tilt[1]) if in_contact else 0
        if not self.user.InjectSyntheticPointerInput(ct.c_void_p(self.device), ct.byref(info), 1):
            raise OSError(ct.get_last_error(), 'Windows 拒绝了笔输入注入')
        self._last_inject = time.monotonic()

    def down(self, point, pressure, tilt):
        # OpenDisplay may start with `pencil down` without a `proximity`
        # enter event. Windows accepts that first DOWN but rejects the
        # following UPDATE/UP with error 87, so establish the in-range
        # state ourselves before the first contact.
        if not self.in_range:
            self.hover(point, tilt)
            self._wait(self.ENTER_DELAY_S)
        else:
            self._wait_until_ready()
        self._inject(POINTER_FLAG_DOWN | POINTER_FLAG_INRANGE | POINTER_FLAG_INCONTACT,
                     point, pressure, tilt)
        self.in_contact = self.in_range = True
        self.last_point = point

    def move(self, point, pressure, tilt):
        if not self.in_contact:                      # a hover move: in range, not pressed
            if self._ready():
                self.hover(point, tilt)
            else:
                self.last_point = point
            return
        if not self._ready():
            # Coalesce high-rate samples: the next ready sample carries the
            # latest position and pressure, instead of queueing stale moves.
            self.last_point = point
            return
        self._inject(POINTER_FLAG_UPDATE | POINTER_FLAG_INRANGE | POINTER_FLAG_INCONTACT,
                     point, pressure, tilt)
        self.last_point = point

    def hover(self, point, tilt):
        self._wait_until_ready()
        self._inject(POINTER_FLAG_INRANGE | POINTER_FLAG_UPDATE, point, 0, (0, 0))
        self.in_range = True
        self.last_point = point

    def up(self, point, tilt):
        if not self.in_contact:
            self.leave(point, tilt)
            return
        self._wait_until_ready()
        self._inject(POINTER_FLAG_UP | POINTER_FLAG_INRANGE, point, 0, (0, 0))
        self.in_contact = False
        self.last_point = point

    def leave(self, point=None, tilt=(0, 0)):
        point = point or self.last_point
        if self.in_contact:
            self.up(point or (0, 0), tilt)
        if point is not None and self.in_range:
            self._wait_until_ready()
            self._inject(POINTER_FLAG_UPDATE, point, 0, (0, 0))
        self.in_contact = self.in_range = False

    # -- pressure response ----------------------------------------------------
    def pressure_range(self):
        return {'low': round(self.pressure_low, 4), 'high': round(self.pressure_high, 4)}

    def effective_pressure(self, raw, altitude=None):
        return pressure_response(raw, self.pressure_low, self.pressure_high,
                                 self.pressure_curve, altitude, self.tilt_gain)

    def start_calibration(self):
        """Start collecting representative strokes; nothing changes until Finish."""
        self._calibrating = True
        self._calibration_result = None
        self._calibration_problem = ''
        self._stroke_low = self._stroke_high = None
        self._calibration_samples = []
        self._calibration_strokes = 0

    def calibration_state(self):
        result = self._calibration_result
        return {
            'active': self._calibrating,
            'result': result is not None,
            'problem': self._calibration_problem,
            'strokes': self._calibration_strokes,
            'samples': len(self._calibration_samples),
            'low': result['low'] if result else None,
            'high': result['high'] if result else None,
            'curve': result['curve'] if result else None,
        }

    def _begin_stroke(self, raw):
        self._calibration_problem = ''
        self._stroke_low = self._stroke_high = raw
        if raw > 0.005:
            self._calibration_samples.append(raw)

    def _observe_pressure(self, raw):
        if not self._calibrating or self._stroke_low is None:
            return
        self._stroke_low = min(self._stroke_low, raw)
        self._stroke_high = max(self._stroke_high, raw)
        if raw > 0.005:
            self._calibration_samples.append(raw)

    def _finish_stroke(self):
        if self._calibrating and self._stroke_low is not None:
            if self._stroke_high - self._stroke_low >= 0.04:
                self._calibration_strokes += 1
        self._stroke_low = self._stroke_high = None

    def finish_calibration(self):
        """Fit a fixed range and curve from all collected calibration strokes."""
        if not self._calibrating:
            return False
        if self._calibration_strokes < 2:
            self._calibration_problem = '请至少画两笔有明显轻重变化的线，再点击“完成检测”。'
            return False
        try:
            result = calibrate_pressure(self._calibration_samples)
        except ValueError as exc:
            self._calibration_problem = str(exc)
            return False
        self.pressure_low, self.pressure_high = result['low'], result['high']
        self.pressure_curve = result['curve']
        self._calibration_result = result
        self._calibrating = False
        self._calibration_problem = ''
        self._calibration_samples = []
        log.info('压感检测完成：固定范围 %.0f%%–%.0f%%，自动曲线 %.2f',
                 self.pressure_low * 100, self.pressure_high * 100, self.pressure_curve)
        return True

    # -- protocol -------------------------------------------------------------
    def handle(self, message):
        """Apply one `pencil` / `proximity` message. Raises OSError when injection fails."""
        kind = message.get('type')
        if kind == 'proximity':
            if not (_number(message.get('x')) and _number(message.get('y'))):
                return
            point = self.to_screen(message['x'], message['y'])
            if message.get('entering'):
                self.hover(point, (0, 0))
            else:
                self.leave(point)
            return
        if kind != 'pencil':
            return
        if not (_number(message.get('x')) and _number(message.get('y'))):
            return
        point = self.to_screen(message['x'], message['y'])
        raw = message.get('pressure')
        raw = min(max(raw if _number(raw) else 0.0, 0.0), 1.0)
        azimuth = message.get('azimuth')
        altitude = message.get('altitude')
        tilt = pen_angles(azimuth, altitude) if _number(azimuth) and _number(altitude) else (0, 0)
        pressure = pressure_units(self.effective_pressure(raw, altitude))
        phase = message.get('phase')
        if phase == 'down':
            self.down(point, pressure, tilt)
            if self._calibrating:
                self._begin_stroke(raw)
        elif phase == 'move':
            if self.in_contact:
                self._observe_pressure(raw)
            self.move(point, pressure, tilt)
        elif phase == 'up':
            self.up(point, tilt)
            self._finish_stroke()
        elif phase == 'hover':
            self.hover(point, tilt)

    def release(self):
        """Session end: never leave a pen button held down."""
        if self.in_contact:
            self.up(self.last_point or (0, 0), (0, 0))
        self.leave(self.last_point, (0, 0))
