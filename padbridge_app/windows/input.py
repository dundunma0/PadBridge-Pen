# SPDX-License-Identifier: GPL-3.0-or-later
"""OpenDisplay pointer events -> Windows input, in physical desktop pixels.

Two paths share this coordinator:

* finger `touch` / `scroll` keep the deferred-gesture behaviour of the Linux
  sender (a still lift is a click, a long press is a right click, a drag
  starts on the spot the finger landed);
* `pencil` / `proximity` become a real Windows Ink pen (see `pen.py`), which a
  painting application reads with pressure and tilt. A pencil that is down,
  hovering, or just lifted also keeps fingers out, so resting a palm on the
  iPad does not move the brush.

If the pen device cannot be created or Windows refuses the injection, the
stylus falls back to immediate mouse presses through the same SendInput path
as touch, so the stylus never goes dead.
"""
import ctypes as ct
from ctypes import wintypes as wt
import logging
import math
import time

from odx11.input import BUTTON_LEFT, BUTTON_RIGHT, ScrollAccumulator, TouchGesture, to_root
from . import pen as pen_input

log = logging.getLogger(__name__)

MOUSEEVENT_INPUT = 0
POINTER_ACTION_PRESS = {BUTTON_LEFT: 0x0002, BUTTON_RIGHT: 0x0008}
POINTER_ACTION_RELEASE = {BUTTON_LEFT: 0x0004, BUTTON_RIGHT: 0x0010}
MOVE_ABSOLUTE = 0xC001
X_BUTTON, Y_BUTTON = 76, 77
X_VIRTUAL, Y_VIRTUAL = 78, 79


class MouseInput(ct.Structure):
    _fields_ = [('dx', wt.LONG), ('dy', wt.LONG), ('data', wt.DWORD),
                ('flags', wt.DWORD), ('time', wt.DWORD), ('extra', ct.c_size_t)]


class InputUnion(ct.Union):
    _fields_ = [('mouse', MouseInput)]


class Input(ct.Structure):
    _fields_ = [('type', wt.DWORD), ('value', InputUnion)]


class Injector:
    # A pencil that hovers or was just lifted keeps fingers out for this long:
    # palms land before the Pencil does and stay after it lifts.
    PEN_GRACE_S = 0.4

    def __init__(self, geometry, pen=True, clock=time.monotonic, pressure=None):
        self.geometry = geometry
        self.clock = clock
        self.gesture = TouchGesture(8, 0.6)
        self.scroll = ScrollAccumulator(40)
        self.user = ct.WinDLL('user32', use_last_error=True)
        self.user.SendInput.argtypes = [wt.UINT, ct.POINTER(Input), ct.c_int]
        self.user.SendInput.restype = wt.UINT
        self.pen = (pen_input.PenInjector(geometry, clock, pressure)
                    if pen and pen_input.pointer_capable() else None)
        self.pen_until = 0.0
        self.pen_button = False
        self.pen_problem = ''

    # -- Win32 primitives -----------------------------------------------------
    def _send(self, flags, dx=0, dy=0, data=0):
        event = Input(type=0, value=InputUnion(mouse=MouseInput(dx, dy, data & 0xffffffff, flags, 0, 0)))
        if self.user.SendInput(1, ct.byref(event), ct.sizeof(Input)) != 1:
            # UIPI prevents input to elevated apps and secure desktops.
            raise OSError('Windows 拒绝输入事件；请在普通权限桌面应用中使用触控。')

    def _move(self, point):
        x, y = self.user.GetSystemMetrics(X_BUTTON), self.user.GetSystemMetrics(Y_BUTTON)
        w, h = self.user.GetSystemMetrics(X_VIRTUAL), self.user.GetSystemMetrics(Y_VIRTUAL)
        self._send(MOVE_ABSOLUTE, round((point[0]-x)*65535/max(1, w-1)),
                   round((point[1]-y)*65535/max(1, h-1)))

    def _press(self, button):
        self._send(POINTER_ACTION_PRESS[button])

    def _release(self, button):
        self._send(POINTER_ACTION_RELEASE[button])

    def _actions(self, actions):
        for kind, arg in actions:
            if kind == 'move':
                self._move(arg)
            elif arg in POINTER_ACTION_PRESS:
                if kind == 'press':
                    self._press(arg)
                else:
                    self._release(arg)

    # -- pen ------------------------------------------------------------------
    def _pen_active(self):
        return self.clock() < self.pen_until

    def _drop_gesture(self):
        """A pencil takes over: finish any finger drag so no button stays held."""
        self._actions(self.gesture.reset())

    def _disable_pen(self, error):
        if self.pen_problem:
            return
        self.pen_problem = f'{error}；手写笔改用鼠标模式。'
        log.warning('Windows Ink 笔输入不可用：%s', error)
        if self.pen:
            self.pen.close()
        self.pen = None

    def _pen_to_mouse(self, message):
        """Fallback path: a Pencil without Windows Ink still draws as a mouse."""
        if not all(type(message.get(k)) in (int, float) and math.isfinite(message.get(k))
                   for k in ('x', 'y')):
            return
        point = to_root(message['x'], message['y'], self.geometry)
        phase = message.get('phase') or 'move'
        if message.get('type') == 'proximity':
            self._move(point)
            return
        if phase in ('down', 'hover'):
            if phase == 'down':
                self._drop_gesture()
                self._move(point)
                self._press(BUTTON_LEFT)
                self.pen_button = True
            else:
                self._move(point)
        elif phase == 'move':
            self._move(point)
        elif phase == 'up' and self.pen_button:
            self._move(point)
            self._release(BUTTON_LEFT)
            self.pen_button = False

    def _pen(self, message):
        now = self.clock()
        if self.pen is not None:
            try:
                self.pen.handle(message)
                self.pen_until = now + self.PEN_GRACE_S
                return
            except OSError as exc:
                self._disable_pen(exc)
        self._pen_to_mouse(message)
        self.pen_until = now + self.PEN_GRACE_S

    def pressure_range(self):
        return self.pen.pressure_range() if self.pen is not None else None

    # -- protocol -------------------------------------------------------------
    def handle(self, message):
        def finite(v):
            return type(v) in (int, float) and math.isfinite(v)
        kind = message.get('type')
        if kind in ('pencil', 'proximity'):
            self._pen(message)
            return
        if self._pen_active():
            # Palm rejection: a finger near a Pencil in use is a palm.
            self._drop_gesture()
            return
        if kind == 'touch':
            if not all(finite(message.get(k)) for k in ('x', 'y')):
                return
            phase = message.get('phase')
            if phase in ('began', 'moved', 'ended', 'cancelled'):
                point = to_root(message['x'], message['y'], self.geometry)
                self._actions(self.gesture.feed(phase, point, self.clock()))
        elif kind == 'scroll':
            dx, dy = message.get('dx', 0), message.get('dy', 0)
            if not all(finite(v) and abs(v) <= 10000 for v in (dx, dy)):
                return
            for button in self.scroll.feed(dx, dy):
                self._send(0x0800 if button in (4, 5) else 0x1000,
                           data=120 if button in (4, 7) else -120)

    def release_all(self):
        self._actions(self.gesture.reset())
        if self.pen is not None:
            try:
                self.pen.release()
            except OSError as exc:
                self._disable_pen(exc)
        if self.pen_button:
            self._release(BUTTON_LEFT)
            self.pen_button = False

    def close(self):
        self.release_all()
        if self.pen is not None:
            self.pen.close()
