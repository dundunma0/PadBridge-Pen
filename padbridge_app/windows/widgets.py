# SPDX-License-Identifier: GPL-3.0-or-later
"""Qt equivalents of the existing GTK panels, using the same design and wording."""
import math
from PySide6.QtCore import QByteArray, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (QAbstractButton, QButtonGroup, QComboBox, QDoubleSpinBox, QFrame,
                               QGridLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QSpinBox, QVBoxLayout, QWidget)
from ..video import VideoOptions


def styled(widget, role):
    widget.setProperty('role', role)
    return widget


def label(text='', role=None, wrap=False):
    item = QLabel(text)
    item.setTextFormat(Qt.TextFormat.PlainText)
    item.setWordWrap(wrap)
    if role:
        styled(item, role)
    return item


def icon(name, color='#656a7e', size=20):
    paths = {
        'display': '<rect x="3" y="4" width="18" height="13" rx="2"/><path d="M12 17v4m-4 0h8"/>',
        'settings': '<path d="M4 7h16M4 17h16"/><circle cx="9" cy="7" r="3" fill="white"/><circle cx="15" cy="17" r="3" fill="white"/>',
        'info': '<circle cx="12" cy="12" r="9"/><path d="M12 11v6m0-10v.5"/>',
        'search': '<circle cx="10.5" cy="10.5" r="6.5"/><path d="m16 16 5 5"/>',
        'refresh': '<path d="M20 7v5h-5M4 17v-5h5M5 8a8 8 0 0 1 13-3l2 3M4 16l2 3a8 8 0 0 0 13-3"/>',
        'menu': '<path d="M5 6h14M5 12h14M5 18h14"/>',
    }
    data = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><g fill="none" stroke="{color}" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">{paths[name]}</g></svg>'
    pixmap = QPixmap(size*3, size*3)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    QSvgRenderer(QByteArray(data.encode())).render(painter)
    painter.end()
    pixmap.setDevicePixelRatio(3)
    return QIcon(pixmap)


def button(text, callback, role=None):
    result = QPushButton(text)
    result.setCursor(Qt.CursorShape.PointingHandCursor)
    if role:
        styled(result, role)
    result.clicked.connect(callback)
    return result


def row(*items, spacing=12):
    widget = QWidget()
    layout = QHBoxLayout(widget)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(spacing)
    for item in items:
        if item is None:
            layout.addStretch()
        else:
            layout.addWidget(item)
    return widget


def card():
    widget = styled(QFrame(), 'card')
    layout = QVBoxLayout(widget)
    layout.setContentsMargins(20, 20, 20, 20)
    layout.setSpacing(16)
    return widget, layout


def page(title, subtitle):
    widget = styled(QWidget(), 'page')
    layout = QVBoxLayout(widget)
    layout.setContentsMargins(26, 26, 26, 26)
    layout.setSpacing(20)
    head = QWidget()
    heading = QVBoxLayout(head)
    heading.setContentsMargins(0, 0, 0, 0)
    heading.setSpacing(6)
    heading.addWidget(label(title, 'page-title'))
    heading.addWidget(label(subtitle, 'page-subtitle'))
    layout.addWidget(head)
    return widget, layout


class Choice(QWidget):
    changed = Signal()

    def __init__(self, choices, value):
        super().__init__()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        self.group = QButtonGroup(self)
        self.buttons = {}
        for key, text in choices:
            item = styled(QPushButton(text), 'choice')
            item.setCheckable(True)
            item.setCursor(Qt.CursorShape.PointingHandCursor)
            self.group.addButton(item)
            self.buttons[key] = item
            layout.addWidget(item, 1)
        self.set(value)
        self.group.buttonToggled.connect(lambda _, checked: self.changed.emit() if checked else None)

    def get(self):
        return next(key for key, item in self.buttons.items() if item.isChecked())

    def set(self, value):
        if value in self.buttons:
            self.buttons[value].setChecked(True)


class Switch(QAbstractButton):
    """Keyboard-accessible switch matching the GTK automatic-bitrate control."""
    def __init__(self):
        super().__init__()
        self.setCheckable(True)
        self.setFixedSize(44, 26)
        self.setAccessibleName('自动码率')
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor('#6962df' if self.isChecked() else '#d5d9e5'))
        if not self.isEnabled():
            painter.setOpacity(0.45)
        painter.drawRoundedRect(QRectF(1, 2, 42, 22), 11, 11)
        painter.setBrush(QColor('#ffffff'))
        painter.drawEllipse(QRectF(23 if self.isChecked() else 4, 5, 16, 16))
        if self.hasFocus():
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QColor('#9d96ed'))
            painter.drawRoundedRect(QRectF(0, 1, 43, 24), 12, 12)


class ConnectionPanel:
    def __init__(self, saved, changed, connect, disconnect, search, video_page, arrange, install):
        self.driver_ready = False
        self.widget, layout = page('屏幕连接', '把 iPad 变成随身显示器')
        self.controls, controls = card()
        controls.addWidget(label('显示模式', 'field-label'))
        self.mode = Choice((('extend', '扩展屏幕'), ('mirror', '镜像主屏')), saved['display_mode'])
        controls.addWidget(self.mode)
        self.mode_hint = label('', 'hint', True)
        controls.addWidget(self.mode_hint)
        self.position = Choice((('left', '左侧'), ('right', '右侧')), saved.get('display_position', 'right'))
        self.position.setToolTip('选择副屏默认放在电脑桌面左侧或右侧；下次连接时生效。')
        self.position_row = row(label('副屏位置', 'field-label'), self.position, spacing=25)
        self.position_row.layout().setStretch(1, 1)
        controls.addWidget(self.position_row)
        self.install_button = button('安装扩展组件', install, 'plain')
        controls.addWidget(self.install_button, 0, Qt.AlignmentFlag.AlignLeft)
        separator = styled(QFrame(), 'separator')
        separator.setFixedHeight(1)
        controls.addWidget(separator)
        self.transport = Choice((('usb', 'USB'), ('wifi', 'Wi-Fi')), saved['transport'])
        transport_row = row(label('连接方式', 'field-label'), self.transport, spacing=25)
        transport_row.layout().setStretch(1, 1)
        controls.addWidget(transport_row)
        self.address = QLineEdit(saved['address'])
        self.address.setPlaceholderText('iPad IP 地址，留空自动搜索')
        self.address.setAccessibleName('iPad IP 地址')
        self.search_button = button('', search)
        self.search_button.setIcon(icon('search'))
        self.search_button.setToolTip('搜索同一局域网中的 iPad')
        self.search_button.setAccessibleName('搜索 iPad')
        self.network = row(self.address, self.search_button, spacing=10)
        self.network.layout().setStretch(0, 1)
        controls.addWidget(self.network)
        layout.addWidget(self.controls)
        status, status_layout = card()
        badge = label('', 'status-icon')
        badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        badge.setFixedSize(62, 62)
        badge.setPixmap(icon('display', '#7770de', 34).pixmap(QSize(34, 34)))
        words = QWidget()
        word_layout = QVBoxLayout(words)
        word_layout.setContentsMargins(0, 0, 0, 0)
        word_layout.setSpacing(7)
        self.heading = label('未连接', 'status-title')
        self.detail = label('请在 iPad 上打开 OpenDisplay', 'status-detail', True)
        word_layout.addWidget(self.heading)
        word_layout.addWidget(self.detail)
        status_row = row(badge, words, spacing=16)
        status_row.layout().setStretch(1, 1)
        status_layout.addWidget(status_row)
        self.summary = label('原生 · 60 FPS · 自动码率', 'muted')
        self.video_link = button('调整画面', video_page, 'plain')
        status_layout.addWidget(row(self.summary, None, self.video_link))
        self.connect_button = button('连接 iPad', connect, 'primary')
        self.stop_button = button('断开连接', disconnect, 'disconnect')
        self.arrange_button = button('排列屏幕', arrange, 'plain')
        self.busy_label = label('', 'muted')
        status_layout.addWidget(row(self.connect_button, self.stop_button, self.busy_label, None,
                                   self.arrange_button, spacing=10))
        layout.addWidget(status)
        layout.addStretch()
        self.footer = label('关闭窗口后保留在托盘；托盘菜单可彻底退出。', 'muted', True)
        layout.addWidget(self.footer)
        self.mode.changed.connect(changed)
        self.position.changed.connect(changed)
        self.transport.changed.connect(changed)
        self.address.textChanged.connect(changed)
        self.update_visibility()

    def update_visibility(self):
        extend = self.mode.get() == 'extend'
        self.position_row.setVisible(extend)
        self.install_button.setVisible(extend and not self.driver_ready)
        self.arrange_button.setVisible(extend)
        self.network.setVisible(self.transport.get() == 'wifi')
        extension_hint = ('把窗口拖到 iPad，扩展你的桌面。' if self.driver_ready else
                          '首次使用扩展屏幕需要安装扩展组件。')
        self.mode_hint.setText(extension_hint if extend else
                               '镜像直接读取主屏，保留电脑的分辨率与屏幕布局。')


class PressureCurve(QWidget):
    """Editable pressure response graph: low/high handles and a mid-curve handle."""

    changed = Signal()

    def __init__(self):
        super().__init__()
        self.setMinimumSize(360, 180)
        self.setAccessibleName('压感曲线图')
        self.setToolTip('拖动底部左右手柄调整输入压力低端/高端；拖动曲线中部手柄上下调整硬度。')
        self.low, self.high, self.curve = 0.0, 1.0, 1.0
        self._drag = None

    def set_values(self, low, high, curve):
        self.low = min(max(float(low), 0.0), 0.95)
        self.high = min(max(float(high), 0.05), 1.0)
        if self.high - self.low < 0.05:
            self.low, self.high = 0.0, 1.0
        self.curve = min(max(float(curve), 0.5), 2.0)
        self.update()

    def values(self):
        return (round(self.low, 4), round(self.high, 4), round(self.curve, 2))

    def _plot(self):
        return QRectF(46, 12, max(1, self.width() - 64), max(1, self.height() - 44))

    def _point(self, raw, output):
        rect = self._plot()
        return QPointF(rect.left() + rect.width() * raw,
                       rect.bottom() - rect.height() * output)

    def _output(self, raw):
        normalized = min(max((raw - self.low) / max(1e-6, self.high - self.low), 0.0), 1.0)
        return normalized ** self.curve

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = self._plot()
        painter.fillRect(rect, QColor('#fbfbfe'))
        painter.setPen(QPen(QColor('#e4e7f2'), 1))
        for index in range(5):
            fraction = index / 4
            painter.drawLine(QPointF(rect.left() + rect.width() * fraction, rect.top()),
                             QPointF(rect.left() + rect.width() * fraction, rect.bottom()))
            painter.drawLine(QPointF(rect.left(), rect.top() + rect.height() * fraction),
                             QPointF(rect.right(), rect.top() + rect.height() * fraction))
        painter.setPen(QPen(QColor('#c7cbdf'), 1, Qt.PenStyle.DashLine))
        painter.drawLine(rect.bottomLeft(), rect.topRight())
        painter.setPen(QPen(QColor('#d5d9e5'), 1))
        painter.drawRect(rect)

        painter.save()
        painter.setClipRect(rect)
        painter.setPen(QPen(QColor('#6962df'), 2))
        previous = self._point(0.0, self._output(0.0))
        for index in range(1, 101):
            raw = index / 100
            point = self._point(raw, self._output(raw))
            painter.drawLine(previous, point)
            previous = point
        painter.restore()

        def handle(point, color):
            painter.setPen(QPen(QColor('#ffffff'), 2))
            painter.setBrush(QColor(color))
            painter.drawEllipse(point, 6, 6)

        handle(self._point(self.low, 0.0), '#6962df')
        handle(self._point(self.high, 1.0), '#6962df')
        middle = self.low + (self.high - self.low) * 0.5
        handle(self._point(middle, 0.5 ** self.curve), '#9d96ed')
        painter.setPen(QColor('#8a8fa8'))
        painter.drawText(QRectF(rect.left(), rect.bottom() + 6, rect.width(), 18),
                         Qt.AlignmentFlag.AlignHCenter, '输入压力')
        painter.drawText(QRectF(4, rect.top(), 40, 18), Qt.AlignmentFlag.AlignLeft, '输出')
        painter.end()

    def _hit(self, position):
        for name, point in (
                ('low', self._point(self.low, 0.0)),
                ('high', self._point(self.high, 1.0)),
                ('curve', self._point(self.low + (self.high - self.low) * 0.5,
                                      0.5 ** self.curve))):
            if math.hypot(position.x() - point.x(), position.y() - point.y()) <= 16:
                return name
        return None

    def _update_from_pointer(self, position):
        rect = self._plot()
        raw = min(max((position.x() - rect.left()) / max(1.0, rect.width()), 0.0), 1.0)
        if self._drag == 'low':
            self.low = min(raw, self.high - 0.05)
        elif self._drag == 'high':
            self.high = max(raw, self.low + 0.05)
        elif self._drag == 'curve':
            output = min(max((rect.bottom() - position.y()) / max(1.0, rect.height()), 0.05), 0.95)
            self.curve = min(max(math.log(output) / math.log(0.5), 0.5), 2.0)
        self.update()
        self.changed.emit()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag = self._hit(event.position())
            if self._drag:
                self._update_from_pointer(event.position())
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag:
            self._update_from_pointer(event.position())
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._drag:
            self._update_from_pointer(event.position())
            self._drag = None
            event.accept()
            return
        super().mouseReleaseEvent(event)


class VideoPanel:
    PRESETS = ('native', '2224x1668', '1920x1440', '1920x1200', '1600x1200', '1280x960')

    def __init__(self, data, changed, calibrate=None):
        self._changed = changed
        self._calibrate = calibrate
        self.widget, layout = page('画面设置', '未连接时可修改，连接时自动应用')
        self.controls, controls = card()
        grid = QGridLayout()
        grid.setHorizontalSpacing(22)
        grid.setVerticalSpacing(24)
        grid.setColumnStretch(1, 1)
        controls.addLayout(grid)
        self.resolution = QComboBox()
        self.resolution.setAccessibleName('分辨率')
        for value in self.PRESETS:
            self.resolution.addItem('自动原生' if value == 'native' else value.replace('x', ' × '), value)
        self.resolution.addItem('自定义…', 'custom')
        grid.addWidget(label('分辨率', 'field-label'), 0, 0)
        grid.addWidget(self.resolution, 0, 1)
        self.width = self.spin(320, 3840, 8, '自定义宽度')
        self.height = self.spin(320, 3840, 2, '自定义高度')
        self.custom = row(self.width, label('×'), self.height, label('像素', 'muted'), None, spacing=8)
        grid.addWidget(self.custom, 1, 1)
        self.fps = self.spin(15, 120, 1, '目标帧率')
        self.fps.setToolTip('按所选目标帧率发送；实际帧率受电脑性能和连接状况影响。')
        grid.addWidget(label('目标帧率', 'field-label'), 2, 0)
        grid.addWidget(row(self.fps, label('FPS', 'muted'), None), 2, 1)
        self.auto = Switch()
        grid.addWidget(label('自动码率', 'field-label'), 3, 0)
        grid.addWidget(row(self.auto, label('USB 80 · Wi-Fi 10 Mbps', 'muted'), None), 3, 1)
        self.bitrate = self.spin(1, 200, 1, '手动码率')
        self.manual = row(self.bitrate, label('Mbps · 1–200', 'muted'), None)
        grid.addWidget(self.manual, 4, 1)
        self.pen = Switch()
        self.pen.setAccessibleName('手写笔压感')
        self.pen.setToolTip('打开后把 Apple Pencil 作为 Windows Ink 笔输入：压感、倾角、悬停预览，'
                            '笔尖使用期间自动忽略手掌触控。关闭则手写笔按鼠标处理。')
        grid.addWidget(label('手写笔压感', 'field-label'), 5, 0)
        grid.addWidget(row(self.pen, label('Apple Pencil · Windows Ink', 'muted'), None), 5, 1)
        self.pressure_curve = PressureCurve()
        self.pressure_readout = label('', 'muted')
        curve_box = QWidget()
        curve_layout = QVBoxLayout(curve_box)
        curve_layout.setContentsMargins(0, 0, 0, 0)
        curve_layout.setSpacing(4)
        curve_layout.addWidget(self.pressure_curve)
        curve_layout.addWidget(self.pressure_readout)
        grid.addWidget(label('压感曲线', 'field-label'), 6, 0)
        grid.addWidget(curve_box, 6, 1)
        self.tilt_pressure = self.decimal(0, 100, 5, 0, '倾斜压感', '%')
        self.tilt_pressure.setToolTip('0% 只把倾角传给绘画软件；调高后笔越倾斜，额外增加的压感越多。')
        grid.addWidget(label('倾斜压感', 'field-label'), 7, 0)
        grid.addWidget(row(self.tilt_pressure,
                           label('0% 仅传递倾角 · 100% 最大倾斜增压', 'muted'), None), 7, 1)
        self.touch_gesture = Choice((('scroll', '滚动'), ('zoom', '双指缩放')), 'scroll')
        self.touch_gesture.setToolTip('滚动：双指上下/左右滚动；缩放：双指上下滑动转换为 Ctrl+滚轮。'
                                      'OpenDisplay 只提供双指位移，不能读取真实捏合距离。')
        grid.addWidget(label('双指手势', 'field-label'), 8, 0)
        grid.addWidget(row(self.touch_gesture,
                           label('滚动 · 或 Ctrl+滚轮缩放', 'muted'), None), 8, 1)
        layout.addWidget(self.controls)
        self.calibration_card, calibration = card()
        self.calibration_button = button('开始检测', calibrate or (lambda: None), 'plain')
        if calibrate is None:
            self.calibration_button.setEnabled(False)
        self.calibration_status = label(
            '连接后点击“开始检测”，在 iPad 上用 Apple Pencil 画一笔从轻到重变化明显的线；'
            'PadBridge 会锁定这次的压力范围，之后不再自动变化。', 'hint', True)
        calibration.addWidget(label('压感校准', 'field-label'))
        calibration.addWidget(row(self.calibration_button, None))
        calibration.addWidget(self.calibration_status)
        layout.addWidget(self.calibration_card)
        self.hint = label('画面等比缩放，保留电脑显示设置；扩展屏尺寸在 Windows 显示设置中调整。', 'hint', True)
        layout.addWidget(self.hint)
        self.notice = label('', 'error', True)
        layout.addWidget(self.notice)
        layout.addStretch()
        self.load(data)
        self.resolution.currentIndexChanged.connect(changed)
        for item in (self.width, self.height, self.fps, self.bitrate, self.tilt_pressure):
            item.valueChanged.connect(changed)
        self.auto.toggled.connect(changed)
        self.pen.toggled.connect(changed)
        self.touch_gesture.changed.connect(changed)
        self.pressure_curve.changed.connect(self.pressure_changed)

    @staticmethod
    def spin(minimum, maximum, step, name):
        widget = QSpinBox()
        widget.setRange(minimum, maximum)
        widget.setSingleStep(step)
        widget.setFixedWidth(104)
        widget.setAccessibleName(name)
        return widget

    @staticmethod
    def decimal(minimum, maximum, step, decimals, name, suffix=''):
        widget = QDoubleSpinBox()
        widget.setDecimals(decimals)
        widget.setRange(minimum, maximum)
        widget.setSingleStep(step)
        if suffix:
            widget.setSuffix(suffix)
        widget.setFixedWidth(104)
        widget.setAccessibleName(name)
        return widget

    def load(self, data):
        video = VideoOptions.from_dict(data)
        value = video.resolution if video.resolution in self.PRESETS else 'custom'
        self.resolution.setCurrentIndex(self.resolution.findData(value))
        width, height = video.size or (2224, 1668)
        self.width.setValue(width)
        self.height.setValue(height)
        self.fps.setValue(video.fps)
        self.auto.setChecked(video.bitrate_mbps == 0)
        self.bitrate.setValue(video.bitrate_mbps or 10)
        self.pen.setChecked(video.pen)
        self.pressure_curve.set_values(video.pressure_low, video.pressure_high, video.pressure_curve)
        self.tilt_pressure.setValue(video.tilt_pressure * 100)
        self.touch_gesture.set(video.touch_gesture)
        self.update_visibility()
        self.update_pressure_readout()

    def values(self):
        value = self.resolution.currentData()
        if value == 'custom':
            value = f'{self.width.value()}x{self.height.value()}'
        low, high, curve = self.pressure_curve.values()
        return VideoOptions(
            value, self.fps.value(), 0 if self.auto.isChecked() else self.bitrate.value(),
            self.pen.isChecked(),
            pressure_low=low,
            pressure_high=high,
            pressure_curve=curve,
            tilt_pressure=round(self.tilt_pressure.value() / 100, 4),
            touch_gesture=self.touch_gesture.get())

    def update_pressure_readout(self):
        low, high, curve = self.pressure_curve.values()
        self.pressure_readout.setText(
            f'低端 {low:.0%} · 高端 {high:.0%} · 曲线 {curve:.2f}（0.50 更软 / 2.00 更硬）')

    def pressure_changed(self):
        self.update_pressure_readout()
        self._changed()

    def set_calibration_status(self, text, active=False, result=False):
        self.calibration_status.setText(text)
        self.calibration_button.setText('等待笔画…' if active else ('重新检测' if result else '开始检测'))

    def update_visibility(self):
        self.custom.setVisible(self.resolution.currentData() == 'custom')
        self.manual.setVisible(not self.auto.isChecked())
