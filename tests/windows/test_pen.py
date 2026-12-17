# SPDX-License-Identifier: GPL-3.0-or-later
"""Apple Pencil -> Windows Ink pen mapping, palm rejection and pv negotiation."""
import math
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from odx11 import protocol
from padbridge_app.video import VideoOptions
from padbridge_app.windows import input as pointer_input
from padbridge_app.windows import pen as pen_input
from padbridge_app.windows import worker

GEOM = SimpleNamespace(name='ipad', x=100, y=50, w=1000, h=500, primary=False)


class RecordingPen(pen_input.PenInjector):
    """A PenInjector that records wire-level calls instead of touching user32."""

    def __init__(self, geometry=GEOM, pressure=None):
        super().__init__(geometry, clock=lambda: 1.0, pressure=pressure)
        self.calls = []

    def _inject(self, flags, point, pressure=0, tilt=(0, 0)):
        self.calls.append(SimpleNamespace(flags=flags, point=point, pressure=pressure, tilt=tilt))

    def open(self):
        return 1

    def close(self):
        self.device = None


def test_pressure_is_scaled_to_the_windows_pen_range():
    assert pen_input.pressure_units(0) == pen_input.PEN_PRESSURE_MAX // 1024  # never zero
    assert pen_input.pressure_units(0.5) == 512
    assert pen_input.pressure_units(1) == 1024
    assert pen_input.pressure_units(4) == 1024
    assert pen_input.pressure_units('x') == 1


def test_pen_injection_uses_the_win32_pen_pointer_type():
    # WinUser.h: PT_POINTER=1, PT_TOUCH=2, PT_PEN=3, PT_MOUSE=4.
    assert pen_input.PT_PEN == 3


def test_pen_info_layout_matches_win32_after_pen_flags():
    # POINTER_PEN_INFO: pointerInfo, penFlags, penMask, pressure, rotation, tiltX, tiltY.
    assert pen_input.POINTER_PEN_INFO.penFlags.offset == 96
    assert pen_input.POINTER_PEN_INFO.penMask.offset == 100
    assert pen_input.POINTER_PEN_INFO.pressure.offset == 104
    assert pen_input.POINTER_PEN_INFO.tiltX.offset == 112
    assert pen_input.POINTER_PEN_INFO.tiltY.offset == 116
    assert pen_input.POINTER_PEN_INFO.penFlags.size == 4


def test_only_contact_frames_mark_pressure_and_tilt_as_valid():
    contact = pen_input.POINTER_FLAG_INCONTACT
    assert pen_input.pen_mask(pen_input.POINTER_FLAG_DOWN | contact) == (
        pen_input.PEN_MASK_PRESSURE | pen_input.PEN_MASK_TILTX | pen_input.PEN_MASK_TILTY)
    assert pen_input.pen_mask(pen_input.POINTER_FLAG_UPDATE | contact)
    assert pen_input.pen_mask(pen_input.POINTER_FLAG_INRANGE | pen_input.POINTER_FLAG_UPDATE) == 0
    assert pen_input.pen_mask(pen_input.POINTER_FLAG_UP | pen_input.POINTER_FLAG_INRANGE) == 0


def test_tilt_comes_from_altitude_and_azimuth_in_degrees():
    assert pen_input.pen_angles(0, math.pi / 2) == (0, 0)
    tilt = pen_input.pen_angles(0, math.pi / 4)
    assert tilt == (45, 0)
    tilt = pen_input.pen_angles(math.pi / 2, math.pi / 4)
    assert tilt[0] == 0 and tilt[1] == 45


def test_pressure_response_supports_range_curve_and_tilt_boost():
    assert pen_input.pressure_response(0.5) == 0.5
    assert pen_input.pressure_response(0.2, low=0.25, high=0.75) == 0.0
    assert pen_input.pressure_response(0.8, low=0.25, high=0.75) == 1.0
    assert pen_input.pressure_response(0.5, curve=2.0) == 0.25
    assert pen_input.pressure_response(0.5, curve=0.5) == pytest.approx(0.70710678)
    upright = pen_input.pressure_response(0.2, altitude=math.pi / 2, tilt_gain=1.0)
    tilted = pen_input.pressure_response(0.2, altitude=math.pi / 4, tilt_gain=1.0)
    flat = pen_input.pressure_response(0.2, altitude=0.0, tilt_gain=1.0)
    assert upright == pytest.approx(0.2)
    assert tilted == pytest.approx(0.6)
    assert flat == pytest.approx(1.0)


def test_pressure_calibration_is_user_triggered_and_stays_fixed():
    injector = RecordingPen(pressure={'low': 0.0, 'high': 1.0})
    def stroke(values):
        injector.handle({'type': 'pencil', 'phase': 'down', 'x': 0.2, 'y': 0.5,
                         'pressure': values[0]})
        for value in values[1:]:
            injector.handle({'type': 'pencil', 'phase': 'move', 'x': 0.3, 'y': 0.5,
                             'pressure': value})
        injector.handle({'type': 'pencil', 'phase': 'up', 'x': 0.3, 'y': 0.5, 'pressure': 0.0})

    uniform = [0.2 + 0.6 * index / 15 for index in range(16)]
    stroke(uniform)
    assert injector.pressure_range() == {'low': 0.0, 'high': 1.0}
    assert injector.calibration_state()['result'] is False

    injector.start_calibration()
    stroke(uniform)
    stroke(uniform)
    assert injector.calibration_state()['active'] is True
    assert injector.calibration_state()['result'] is False
    assert injector.calibration_state()['strokes'] == 2
    assert injector.finish_calibration() is True
    expected = pen_input.calibrate_pressure(uniform + uniform)
    assert injector.pressure_range() == {'low': expected['low'], 'high': expected['high']}
    state = injector.calibration_state()
    assert state['result'] is True and state['active'] is False
    assert state['curve'] == expected['curve']
    injector.calls.clear()
    injector.handle({'type': 'pencil', 'phase': 'down', 'x': 0.2, 'y': 0.5, 'pressure': 0.4})
    down_call = next(call for call in injector.calls if call.flags & pen_input.POINTER_FLAG_DOWN)
    output = pen_input.pressure_response(
        0.4, expected['low'], expected['high'], expected['curve'])
    assert down_call.pressure == round(output * 1024)
    injector.handle({'type': 'pencil', 'phase': 'move', 'x': 0.3, 'y': 0.5, 'pressure': 0.9})
    injector.handle({'type': 'pencil', 'phase': 'up', 'x': 0.3, 'y': 0.5, 'pressure': 0.0})
    assert injector.pressure_range() == {'low': expected['low'], 'high': expected['high']}


def test_pressure_calibration_requires_multiple_qualifying_strokes():
    injector = RecordingPen()
    injector.start_calibration()
    injector.handle({'type': 'pencil', 'phase': 'down', 'x': 0.2, 'y': 0.5, 'pressure': 0.5})
    injector.handle({'type': 'pencil', 'phase': 'up', 'x': 0.2, 'y': 0.5, 'pressure': 0.0})
    assert injector.finish_calibration() is False
    state = injector.calibration_state()
    assert state['active'] is True and state['result'] is False
    assert '至少画两笔' in state['problem']
    assert injector.pressure_range() == {'low': 0.0, 'high': 1.0}


def test_calibration_rejects_outlier_spikes_and_fits_the_middle_pressure():
    samples = [0.0, 1.0] + [0.2 + 0.6 * index / 100 for index in range(101)]
    result = pen_input.calibrate_pressure(samples)
    assert result['low'] == pytest.approx(0.2, abs=0.01)
    assert result['high'] == pytest.approx(0.8, abs=0.01)
    assert result['curve'] == pytest.approx(1.0, abs=0.03)


def test_injector_forwards_pressure_calibration_to_the_pen_device():
    injector = pointer_input.Injector(GEOM, pen=False)
    injector.pen = RecordingPen()
    injector.start_calibration()
    assert injector.calibration_state()['active'] is True
    injector.handle({'type': 'pencil', 'phase': 'down', 'x': 0.2, 'y': 0.5, 'pressure': 0.2})
    injector.handle({'type': 'pencil', 'phase': 'move', 'x': 0.3, 'y': 0.5, 'pressure': 0.6})
    injector.handle({'type': 'pencil', 'phase': 'up', 'x': 0.3, 'y': 0.5, 'pressure': 0.0})
    # A single short stroke is not enough for distribution-based calibration.
    assert injector.finish_calibration() is False
    assert injector.calibration_state()['active'] is True


def test_manual_pressure_profile_and_tilt_boost_change_injected_pressure():
    manual = RecordingPen(pressure={
        'auto': False, 'low': 0.2, 'high': 0.8, 'curve': 2.0, 'tilt_pressure': 0.0})
    manual.handle({'type': 'pencil', 'phase': 'down', 'x': 0.5, 'y': 0.5,
                   'pressure': 0.5, 'azimuth': 0.0, 'altitude': math.pi / 2})
    down = next(call for call in manual.calls if call.flags & pen_input.POINTER_FLAG_DOWN)
    assert down.pressure == 256            # 50% range, then squared to 25%

    tilted = RecordingPen(pressure={
        'auto': False, 'low': 0.0, 'high': 1.0, 'curve': 1.0, 'tilt_pressure': 1.0})
    tilted.handle({'type': 'pencil', 'phase': 'down', 'x': 0.5, 'y': 0.5,
                   'pressure': 0.2, 'azimuth': 0.0, 'altitude': 0.0})
    down = next(call for call in tilted.calls if call.flags & pen_input.POINTER_FLAG_DOWN)
    assert down.pressure == 1024           # flat tilt at 100% boost
    assert down.tilt == (90, 0)


def test_normalised_coordinates_map_inside_the_captured_monitor():
    injector = RecordingPen()
    assert injector.to_screen(0, 0) == (100, 50)
    assert injector.to_screen(1, 1) == (100 + 999, 50 + 499)
    assert injector.to_screen(2, -3) == (100 + 999, 50)     # clamped, never off-monitor


def test_pen_phases_produce_down_update_up_with_pressure():
    injector = RecordingPen()
    injector.handle({'type': 'pencil', 'phase': 'down', 'x': 0.5, 'y': 0.5,
                     'pressure': 0.5, 'azimuth': 0.0, 'altitude': math.pi / 2})
    injector.handle({'type': 'pencil', 'phase': 'move', 'x': 0.6, 'y': 0.5,
                     'pressure': 1.0, 'azimuth': 0.0, 'altitude': math.pi / 2})
    injector.handle({'type': 'pencil', 'phase': 'up', 'x': 0.6, 'y': 0.5, 'pressure': 0.0})
    flags = [call.flags for call in injector.calls]
    # OpenDisplay can begin with DOWN; the injector first enters range with a
    # hover frame, otherwise Windows rejects the following UPDATE/UP.
    assert flags[0] & pen_input.POINTER_FLAG_INRANGE
    assert not flags[0] & pen_input.POINTER_FLAG_INCONTACT
    assert flags[1] & pen_input.POINTER_FLAG_DOWN
    assert flags[1] & pen_input.POINTER_FLAG_INCONTACT
    assert flags[2] & pen_input.POINTER_FLAG_UPDATE
    assert flags[2] & pen_input.POINTER_FLAG_INCONTACT
    assert flags[3] & pen_input.POINTER_FLAG_UP
    assert not flags[3] & pen_input.POINTER_FLAG_INCONTACT
    assert [call.pressure for call in injector.calls] == [0, 512, 1024, 0]
    assert injector.calls[1].point == (100 + 500, 50 + 250)


def test_hover_and_proximity_keep_the_pen_in_range_without_pressing():
    injector = RecordingPen()
    injector.handle({'type': 'proximity', 'entering': True, 'x': 0.25, 'y': 0.25})
    assert injector.calls[-1].flags & pen_input.POINTER_FLAG_INRANGE
    assert not injector.calls[-1].flags & pen_input.POINTER_FLAG_INCONTACT
    injector.handle({'type': 'pencil', 'phase': 'move', 'x': 0.3, 'y': 0.25, 'pressure': 0.4})
    assert not injector.calls[-1].flags & pen_input.POINTER_FLAG_INCONTACT   # still hovering
    injector.handle({'type': 'proximity', 'entering': False, 'x': 0.3, 'y': 0.25})
    assert not injector.in_range


def test_pv_three_is_only_advertised_when_both_ends_support_the_stylus():
    capable = patch.object(worker.pen_input, 'pointer_capable', return_value=True)
    incapable = patch.object(worker.pen_input, 'pointer_capable', return_value=False)
    pen = VideoOptions()
    with capable:
        assert worker.pen_welcome_pv({'pv': 3}, pen) == protocol.SENDER_PV_PEN
        assert worker.pen_welcome_pv({'pv': 2}, pen) == protocol.SENDER_PV
        assert worker.pen_welcome_pv({}, pen) == protocol.SENDER_PV
        assert worker.pen_welcome_pv({'pv': 3}, VideoOptions(pen=False)) == protocol.SENDER_PV
    with incapable:
        assert worker.pen_welcome_pv({'pv': 3}, pen) == protocol.SENDER_PV


def test_welcome_announces_the_requested_protocol_version():
    import json
    message = json.loads(protocol.welcome(protocol.SENDER_PV_PEN)[4:])
    assert message == {'type': 'welcome', 'pv': 3, 'min': 1}
    assert json.loads(protocol.welcome()[4:])['pv'] == protocol.SENDER_PV


def test_pen_option_roundtrips_and_defaults_on_for_older_settings():
    assert VideoOptions.from_dict({'fps': 30}).pen is True
    assert VideoOptions.from_dict({'pen': False}).pen is False
    assert VideoOptions(pen=False).to_dict()['pen'] is False
    with pytest.raises(ValueError, match='手写笔压感开关'):
        VideoOptions(pen='false')


def test_pressure_profile_roundtrips_and_validates_bounds():
    options = VideoOptions(pressure_low=0.15, pressure_high=0.85,
                           pressure_curve=1.25, tilt_pressure=0.4)
    assert VideoOptions.from_dict(options.to_dict()) == options
    assert VideoOptions.from_dict({'fps': 30}).pressure_low == 0.0
    for changes in ({'pressure_low': 0.9, 'pressure_high': 0.9},
                    {'pressure_curve': 0.4},
                    {'tilt_pressure': 1.2}):
        with pytest.raises(ValueError):
            VideoOptions(**changes)


def test_zoom_mode_turns_two_finger_vertical_travel_into_wheel_events():
    injector = pointer_input.Injector(GEOM, pen=False, gesture='zoom')
    sent = []
    injector._send = lambda flags, **kwargs: sent.append((flags, kwargs.get('data')))
    injector._ctrl_held = lambda: True
    injector.scroll.step = 10
    injector.handle({'type': 'scroll', 'dx': 500, 'dy': 10})
    assert sent == [(0x0800, 120)]
    sent.clear()
    injector.handle({'type': 'scroll', 'dx': -500, 'dy': -10})
    assert sent == [(0x0800, -120)]
    with pytest.raises(ValueError, match='双指手势'):
        VideoOptions(touch_gesture='pinch')


def test_pencil_keeps_finger_touches_out_while_it_is_in_use():
    injector = pointer_input.Injector(GEOM, pen=False)
    injector._send = lambda *args, **kwargs: None
    injector.pen = RecordingPen()
    injector.handle({'type': 'pencil', 'phase': 'down', 'x': 0.5, 'y': 0.5, 'pressure': 0.6})
    assert injector.pen.calls, 'the pencil stroke must reach the pen device'
    injector.handle({'type': 'touch', 'phase': 'began', 'x': 0.1, 'y': 0.1})
    injector.handle({'type': 'touch', 'phase': 'ended', 'x': 0.1, 'y': 0.1})
    assert injector.gesture.state == injector.gesture.IDLE   # the palm never became a click


def test_stylus_falls_back_to_mouse_when_the_pen_device_is_unavailable():
    injector = pointer_input.Injector(GEOM, pen=True)
    sent = []
    injector._send = lambda *args, **kwargs: sent.append((args, kwargs))
    injector.pen = None
    injector.handle({'type': 'pencil', 'phase': 'down', 'x': 0.5, 'y': 0.5, 'pressure': 0.6})
    injector.handle({'type': 'pencil', 'phase': 'move', 'x': 0.7, 'y': 0.5, 'pressure': 0.7})
    injector.handle({'type': 'pencil', 'phase': 'up', 'x': 0.7, 'y': 0.5, 'pressure': 0.8})
    flags = [args[0] for args, _ in sent]
    assert flags[0] == pointer_input.MOVE_ABSOLUTE
    assert pointer_input.POINTER_ACTION_PRESS[1] in flags
    assert pointer_input.POINTER_ACTION_RELEASE[1] in flags
    assert not injector.pen_button


def test_failed_injection_disables_the_pen_and_keeps_the_stylus_usable():
    injector = pointer_input.Injector(GEOM, pen=True)
    injector._send = lambda *args, **kwargs: None

    class Broken(RecordingPen):
        def handle(self, message):
            raise OSError(5, 'access denied')

        def release(self):
            raise OSError(5, 'access denied')

    injector.pen = Broken()
    injector.handle({'type': 'pencil', 'phase': 'down', 'x': 0.5, 'y': 0.5, 'pressure': 0.6})
    assert injector.pen is None
    assert '鼠标模式' in injector.pen_problem
    injector.release_all()          # must not raise once the pen is gone
