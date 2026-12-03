"""Explicit start/stop UI for a pair of independent USB-CAN interfaces."""
from PyQt5.QtWidgets import (QCheckBox, QComboBox, QDialog, QGridLayout, QLabel,
                             QLineEdit, QPushButton, QVBoxLayout)

from scripts.forwarding import ForwardConfig, ForwardWorker
from scripts.log_view import LogView


class ForwardDialog(QDialog):
    def __init__(self, joint_limits: tuple, parent=None):
        super().__init__(parent)
        self.joint_limits = joint_limits
        self.worker = None
        self.setWindowTitle('PiPER 主从数据转发')
        self.resize(780, 580)
        layout = QVBoxLayout(self)
        hint = QLabel('用于两条臂分别连接两个独立 USB-CAN 的情况。\n'
                      '先在控制台将主臂设为主臂，将从臂设为从臂并手动使能；关闭其他占用这两个接口的控制台。\n'
                      '启动前：两臂各关节姿态相差 ≤ 3°。不要将两臂 CAN 总线再直接连通。\n'
                      '点击开始即允许从臂跟随运动：位置速度模式 20%，目标检查上限 50 组/秒，关节目标变化 ≤ 30°/s。\n'
                      '断流 200 ms、故障或点击停止会发送从臂电子急停；停止后不会自动恢复。')
        hint.setWordWrap(True)
        layout.addWidget(hint)
        fields = QGridLayout()
        self.leader = QLineEdit('can0')
        self.follower = QLineEdit('can1')
        self.gripper = QCheckBox('同步夹爪（仅宽度模式，力矩最多 1 N·m）')
        self.gripper_max = QComboBox()
        self.gripper_max.addItems(['70', '100'])
        self.gripper_max.setCurrentText('100')
        self.gripper_max.setEnabled(False)
        self.gripper.toggled.connect(self.gripper_max.setEnabled)
        fields.addWidget(QLabel('主臂接口（读取）'), 0, 0)
        fields.addWidget(self.leader, 0, 1)
        fields.addWidget(QLabel('从臂接口（输出）'), 1, 0)
        fields.addWidget(self.follower, 1, 1)
        fields.addWidget(self.gripper, 2, 0, 1, 2)
        fields.addWidget(QLabel('夹爪最大总开口（mm）'), 3, 0)
        fields.addWidget(self.gripper_max, 3, 1)
        layout.addLayout(fields)
        grip_hint = QLabel('同步夹爪前须手动使能从臂夹爪、确认两侧宽度模式一致，起始开口相差 ≤ 5 mm。\n'
                           '停止会急停机械臂；夹爪保留最后目标，请单独确认夹爪和所夹物体状态。')
        grip_hint.setWordWrap(True)
        layout.addWidget(grip_hint)
        self.status = QLabel('未启动；不会自动设置主从角色、使能或调零。')
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.log = LogView()
        self.log.setReadOnly(True)
        layout.addWidget(self.log, 1)
        buttons = QGridLayout()
        self.start_button = QPushButton('开始转发（从臂将运动）')
        self.stop_button = QPushButton('停止转发并急停从臂')
        self.stop_button.setEnabled(False)
        self.back_button = QPushButton('返回控制台')
        for i, button in enumerate((self.start_button, self.stop_button, self.back_button)):
            buttons.addWidget(button, 0, i)
        layout.addLayout(buttons)
        self.start_button.clicked.connect(self.start_forwarding)
        self.stop_button.clicked.connect(self.stop_forwarding)
        self.back_button.clicked.connect(self.reject)

    def start_forwarding(self):
        if self.worker is not None:
            return
        try:
            config = ForwardConfig(self.leader.text().strip(), self.follower.text().strip(),
                                   self.joint_limits, self.gripper.isChecked(),
                                   int(self.gripper_max.currentText()))
        except ValueError as exc:
            self.append_report(f'[配置无效] {exc}')
            return
        self.worker = ForwardWorker(config, self)
        self.worker.report.connect(self.append_report)
        self.worker.finished.connect(self.worker_finished)
        for widget in (self.leader, self.follower, self.gripper, self.gripper_max, self.start_button):
            widget.setEnabled(False)
        self.stop_button.setEnabled(True)
        self.append_report('[正在启动] 点击停止可终止；未完成检查前不发送运动目标。')
        self.worker.start()

    def append_report(self, message: str):
        self.status.setText(message)
        self.log.append(message)

    def stop_forwarding(self):
        if self.worker is not None:
            self.worker.request_stop()
            self.stop_button.setEnabled(False)

    def worker_finished(self):
        self.worker.deleteLater()
        self.worker = None
        for widget in (self.leader, self.follower, self.gripper, self.start_button):
            widget.setEnabled(True)
        self.gripper_max.setEnabled(self.gripper.isChecked())
        self.stop_button.setEnabled(False)

    def reject(self):
        if self.worker is not None:
            self.stop_forwarding()
            self.append_report('[正在停止] 等待转发线程退出后，再点击返回或关闭窗口。')
            return
        super().reject()

    def closeEvent(self, event):
        if self.worker is not None:
            self.reject()
            event.ignore()
        else:
            event.accept()
