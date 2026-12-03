"""中文控件与按字体计算尺寸的布局辅助函数。"""
from PyQt5.QtWidgets import (
    QPushButton, QTextEdit, QComboBox, QSlider, QLabel, QFrame,
    QGroupBox, QGridLayout, QSizePolicy,
)
from PyQt5.QtCore import Qt

TEXT_ZH = {
    'Find CAN Port': '查找 CAN 接口', 'Activate CAN Port': '激活 CAN 接口',
    'Slave': '从臂（控制）', 'Master': '主臂（示教）',
    'Enable': '使能', 'Disable': '失能', 'Reset': '复位（失电）',
    'Go Zero': '机械臂回零', 'Gripper Zero': '设置夹爪零点',
    'Config Init': '初始化参数', 'Stop': '停止', 'Joint Ctrl': '关节控制',
    'Teach pendant stroke': '示教行程比例（%）', 'Gripper stroke': '夹爪行程（mm）',
    'Confirm': '应用', 'Gripper\ndisable\nand\nclear err': '夹爪失能清错',
    'Gripper control': '夹爪开合（mm）', 'hardware version': '读取固件版本',
    'Status information reading': '读取数据类型', 'Max Acc Limit': '读取最大加速度',
    'Angle Speed Limit': '角度与速度限位', 'Joint Status': '关节状态',
    'Gripper Status': '夹爪状态', 'Piper Status': '机械臂状态',
    'FK': '正运动学', 'Read End Pose': '末端位姿', 'Start': '开始',
    'Installation position': '机械臂安装方向', 'Parallel': '水平正装',
    'Left': '左侧安装', 'Right': '右侧安装', 'Enable flag': '关节使能（J1 → J6）',
    'Can fps': 'CAN 接收频率（Hz）', 'Cancel': '取消进程', 'Close': '关闭窗口',
}


def zh(text):
    return TEXT_ZH.get(text, text)


class WidgetCreator:
    def create_button(self, text, size=(150, 40), enabled=True):
        button = QPushButton(zh(text))
        button.setMinimumSize(
            max(button.sizeHint().width(), button.fontMetrics().horizontalAdvance(zh(text)) + 32),
            max(button.sizeHint().height(), button.fontMetrics().height() + 22),
        )
        button.setSizePolicy(QSizePolicy.MinimumExpanding, QSizePolicy.Fixed)
        button.setEnabled(enabled)
        return button

    def create_text_edit(self, size=(100, 40), enabled=True, read_only=False):
        editor = QTextEdit()
        # 单行数值框保留 QTextEdit API，但去掉原来挤占空间的滚动箭头。
        height = max(42, editor.fontMetrics().height() + 20)
        editor.setMinimumSize(max(60, size[0] // 2), height)
        editor.setMaximumHeight(height)
        editor.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        editor.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        editor.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        editor.setEnabled(enabled)
        editor.setReadOnly(read_only)
        return editor

    def create_combo_box(self, items=None, size=(200, 40), enabled=True):
        combo = QComboBox()
        if items:
            combo.addItems([zh(item) for item in items])
        combo.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        combo.setMinimumContentsLength(4)
        combo.setSizePolicy(QSizePolicy.MinimumExpanding, QSizePolicy.Fixed)
        combo.setMinimumHeight(max(38, combo.sizeHint().height()))
        combo.setEnabled(enabled)
        return combo

    def create_slider(self, min_value=0, max_value=100, value=0,
                      orientation='horizontal', enabled=True, size=(300, 0)):
        slider = QSlider(Qt.Horizontal if orientation == 'horizontal' else Qt.Vertical)
        slider.setRange(min_value, max_value)
        slider.setValue(value)
        slider.setEnabled(enabled)
        if orientation == 'horizontal':
            slider.setMinimumWidth(140)
            slider.setMinimumHeight(30)
            slider.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        else:
            slider.setMinimumHeight(140)
        return slider

    def create_label(self, text, size=(100, 40)):
        label = QLabel(zh(text))
        label.setMinimumWidth(label.fontMetrics().horizontalAdvance(zh(text)))
        label.setMinimumHeight(label.sizeHint().height())
        label.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        return label

    def create_frame(self, frame_shape=QFrame.Box, line_width=1):
        if line_width:
            return QGroupBox()
        frame = QFrame()
        frame.setFrameShape(QFrame.NoFrame)
        return frame

    def add_layout_to_frame(self, frame, widgets):
        layout = QGridLayout(frame)
        layout.setContentsMargins(12, 16, 12, 12)
        layout.setHorizontalSpacing(10)
        layout.setVerticalSpacing(10)
        for entry in widgets:
            if len(entry) not in (3, 5):
                raise ValueError('控件布局参数必须包含 3 或 5 项')
            layout.addWidget(*entry)
