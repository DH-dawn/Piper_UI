#!/usr/bin/env python3
# -*- coding:utf8 -*-
import math
import random
import time
from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtWidgets import QWidget, QSlider, QLabel, QPushButton, QGridLayout, QComboBox, QSizePolicy


class JointControlWindow(QWidget):
    command_sent = pyqtSignal(object)
    command_failed = pyqtSignal(str)

    def __init__(self, piper, parent=None, embedded=False):
        super().__init__(parent)
        self.piper = piper
        self.setWindowTitle('Piper 关节控制')
        if not embedded:
            self.resize(720, 620)
            self.setMinimumSize(600, 500)

        # Physical joint limits and random-position bounds remain in radians.
        self.joint_ranges = [(-2.618, 2.618), (0, 3.14), (-2.697, 0),
                             (-1.832, 1.832), (-1.22, 1.22), (-2.0944, 2.0944)]
        self.joint_ranges_random = [(-.3, .3), (0, .5), (-.5, 0),
                                    (-.5, .5), (-.5, .5), (-.5, .5)]
        self.target_limits = [(math.ceil(math.degrees(low) * 1000),
                               math.floor(math.degrees(high) * 1000))
                              for low, high in self.joint_ranges]
        # Canonical targets use the SDK's 0.001 degree units. A display-unit
        # change must never round or replace any of the six motor targets.
        self._targets_mdeg = [0] * 6
        self.angle_unit = 'deg'
        self.sliders = []
        self.value_labels = []
        self.min_labels = []
        self.max_labels = []
        self.layout = QGridLayout(self)
        self.grid_layout = QGridLayout()
        for i in range(6):
            value = QLabel(self)
            low = QLabel(self)
            high = QLabel(self)
            slider = QSlider(Qt.Horizontal, self)
            slider.valueChanged.connect(lambda position, joint=i: self.update_joint_value(joint, position))
            self.sliders.append(slider)
            self.value_labels.append(value)
            self.min_labels.append(low)
            self.max_labels.append(high)
            row = i * (2 if embedded else 3)
            self.grid_layout.addWidget(value, row, 0, 1, 3)
            self.grid_layout.addWidget(low, row + 1, 0)
            self.grid_layout.addWidget(slider, row + 1, 1)
            self.grid_layout.addWidget(high, row + 1, 2)

        self.unit_combo = QComboBox(self)
        self.unit_combo.addItem('单位：度（°）', 'deg')
        self.unit_combo.addItem('单位：弧度（rad）', 'rad')
        self.unit_combo.setCurrentIndex(0)
        self.unit_combo.setToolTip('切换显示单位，不发送运动指令。')
        self.unit_combo.currentIndexChanged.connect(self.change_unit)
        self.random_button = QPushButton('随机位置', self)
        self.random_button.clicked.connect(self.randomize_arm)
        button_layout = QGridLayout()
        height = max(self.unit_combo.sizeHint().height(), self.random_button.sizeHint().height())
        width = max(self.unit_combo.sizeHint().width(), self.random_button.sizeHint().width())
        for column, widget in enumerate((self.unit_combo, self.random_button)):
            widget.setFixedHeight(height)
            widget.setMinimumWidth(width)
            widget.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            button_layout.addWidget(widget, 0, column)
            button_layout.setColumnStretch(column, 1)
            button_layout.setColumnMinimumWidth(column, width)
        self.layout.addLayout(self.grid_layout, 0, 0)
        self.layout.addLayout(button_layout, 1, 0)
        self.grid_layout.setColumnStretch(1, 1)
        if embedded:
            self.layout.setContentsMargins(0, 0, 0, 0)
            self.grid_layout.setVerticalSpacing(4)
        self.refresh_targets()

    def slider_position(self, target):
        if self.angle_unit == 'deg':
            return target  # 1000 slider ticks = 1 degree
        return round(math.radians(target / 1000.0) * 1_000_000)  # microradians

    def format_angle(self, target, with_unit=False):
        angle = target / 1000.0
        suffix = '°'
        if self.angle_unit == 'rad':
            angle = math.radians(angle)
            suffix = ' rad'
        return f'{angle:.3f}' + (suffix if with_unit else '')

    def refresh_targets(self):
        """Repaint all targets while blocking every slider's motor-write signal."""
        for i, slider in enumerate(self.sliders):
            low, high = self.target_limits[i]
            previous = slider.blockSignals(True)
            try:
                slider.setRange(self.slider_position(low), self.slider_position(high))
                slider.setSingleStep(1000 if self.angle_unit == 'deg' else 10000)
                slider.setPageStep(5000 if self.angle_unit == 'deg' else 50000)
                slider.setValue(self.slider_position(self._targets_mdeg[i]))
            finally:
                slider.blockSignals(previous)
            self.value_labels[i].setText(f'关节 {i+1}：{self.format_angle(self._targets_mdeg[i], True)}')
            self.min_labels[i].setText(self.format_angle(low))
            self.max_labels[i].setText(self.format_angle(high))
        unit = '度（°）' if self.angle_unit == 'deg' else '弧度（rad）'
        self.setToolTip(f'滑块单位为{unit}，拖动后立即发送目标。')

    def change_unit(self, index):
        self.angle_unit = self.unit_combo.itemData(index)
        self.refresh_targets()

    def bind_piper(self, piper):
        self.setEnabled(False)
        self.piper = piper
        if piper is not None:
            self.reset_targets()

    def reset_targets(self):
        """Synchronize all six targets to zero without sending slider commands."""
        self._targets_mdeg = [0] * 6
        self.refresh_targets()

    def set_zero(self, joint_num):
        self.piper.JointConfig(joint_num, 0, 0xAE, 500, 0)
        self.piper.DisableArm(joint_num, 0x01)
        time.sleep(.5)
        self.piper.JointConfig(joint_num, 0xAE, 0xAE, 500, 0)

    def update_joint_value(self, joint, position):
        target = position if self.angle_unit == 'deg' else round(math.degrees(position / 1_000_000) * 1000)
        low, high = self.target_limits[joint]
        self._targets_mdeg[joint] = min(high, max(low, target))
        self.value_labels[joint].setText(f'关节 {joint+1}：{self.format_angle(self._targets_mdeg[joint], True)}')
        self.control_arm()

    def control_arm(self):
        if self.piper is None or not self.isEnabled():
            return
        try:
            self.piper.MotionCtrl_2(0x01, 0x01, 50, 0x00)
            self.piper.JointCtrl(*self._targets_mdeg)
        except Exception as exc:
            self.command_failed.emit(f'[指令发送失败] 关节目标：{exc}；请检查实际状态。')
            return
        self.command_sent.emit(tuple(self._targets_mdeg))

    def randomize_arm(self):
        for i, (low, high) in enumerate(self.joint_ranges_random):
            minimum = max(self.target_limits[i][0], math.ceil(math.degrees(low) * 1000))
            maximum = min(self.target_limits[i][1], math.floor(math.degrees(high) * 1000))
            self._targets_mdeg[i] = random.randint(minimum, maximum)
        self.refresh_targets()
        self.control_arm()
