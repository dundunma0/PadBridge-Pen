# SPDX-License-Identifier: GPL-3.0-or-later
"""Validated, saved stream controls shared by the controller and worker."""
from dataclasses import asdict, dataclass
import math
import re


def mirror_size(width, height, limits=None, bound=None, fps=60):
    """Fit the encoded raster; leave desktop geometry and input coordinates intact."""
    max_w = limits.max_w if limits and limits.max_w else width
    max_h = limits.max_h if limits and limits.max_h else height
    scale = min(1.0, max_w / width, max_h / height)
    if bound:
        scale = min(scale, bound[0] / width, bound[1] / height)
    if limits and limits.max_pps:
        scale = min(scale, math.sqrt(limits.max_pps / (fps * width * height)))
    w, h = int(width * scale) // 2 * 2, int(height * scale) // 2 * 2
    if min(w, h) < 2:
        raise ValueError('接收端的解码尺寸限制过小。')
    return w, h


@dataclass(frozen=True)
class VideoOptions:
    resolution: str = 'native'
    fps: int = 60
    bitrate_mbps: int = 0  # 0 selects the tested transport default.
    pen: bool = True       # Windows: advertise pv 3 and inject Apple Pencil as Windows Ink
    pressure_auto: bool = True       # learn the active raw pressure span during this session
    pressure_low: float = 0.0        # manual raw-pressure range when auto detection is off
    pressure_high: float = 1.0
    pressure_curve: float = 1.0      # output = input ** curve; <1 softer, >1 harder
    tilt_pressure: float = 0.0       # 0..1 extra pressure contribution from pen tilt
    touch_gesture: str = 'scroll'    # two-finger scroll, or zoom via Ctrl+wheel

    def __post_init__(self):
        if self.resolution != 'native':
            match = re.fullmatch(r'(\d{3,4})x(\d{3,4})', str(self.resolution))
            if not match:
                raise ValueError('分辨率请填写 native 或宽x高，例如 1920x1440。')
            w, h = map(int, match.groups())
            if not (320 <= h <= w <= 3840 and w % 8 == 0 and h % 2 == 0):
                raise ValueError('分辨率按横屏填写：320 ≤ 高 ≤ 宽 ≤ 3840；宽须为 8 的倍数，高须为偶数。')
        if type(self.fps) is not int or not 15 <= self.fps <= 120:
            raise ValueError('目标帧率须为 15～120 的整数。')
        if type(self.bitrate_mbps) is not int or not 0 <= self.bitrate_mbps <= 200:
            raise ValueError('码率须为 1～200 Mbps 的整数，或 0（自动）。')
        if type(self.pen) is not bool:
            raise ValueError('手写笔压感开关无效。')
        if type(self.pressure_auto) is not bool:
            raise ValueError('压感自动修正开关无效。')
        for name, value, low, high, label in (
                ('pressure_low', self.pressure_low, 0.0, 0.95, '压感低端'),
                ('pressure_high', self.pressure_high, 0.05, 1.0, '压感高端'),
                ('pressure_curve', self.pressure_curve, 0.5, 2.0, '压感曲线'),
                ('tilt_pressure', self.tilt_pressure, 0.0, 1.0, '倾斜压感')):
            if type(value) not in (int, float) or not math.isfinite(value) or not low <= value <= high:
                raise ValueError(f'{label}须在 {low:g}～{high:g} 之间。')
        if self.pressure_high - self.pressure_low < 0.05:
            raise ValueError('压感高端必须至少比低端高 5%。')
        if self.touch_gesture not in ('scroll', 'zoom'):
            raise ValueError('双指手势必须为滚动或缩放。')

    @property
    def size(self):
        return None if self.resolution == 'native' else tuple(map(int, self.resolution.split('x')))

    def bitrate(self, transport):
        return (self.bitrate_mbps or (10 if transport == 'wifi' else 80)) * 1000

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, data=None):
        if data is None:
            return cls()
        if not isinstance(data, dict):
            raise ValueError('画面参数格式无效。')
        return cls(**{key: data[key] for key in (
            'resolution', 'fps', 'bitrate_mbps', 'pen', 'pressure_auto', 'pressure_low',
            'pressure_high', 'pressure_curve', 'tilt_pressure', 'touch_gesture') if key in data})
