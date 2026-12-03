import os
import sys
import time
import re
import subprocess
from dataclasses import replace
from functools import wraps
from PyQt5.QtWidgets import (QWidget, QApplication, QGridLayout, QTextEdit, QFrame, QMessageBox, QInputDialog, QLineEdit, QVBoxLayout, QHBoxLayout, QGroupBox, QScrollArea, QSplitter, QLabel, QSizePolicy, QBoxLayout, QDialog)
from PyQt5.QtGui import QTextCursor, QFont, QFontDatabase
from PyQt5.QtCore import Qt, QProcess, QTranslator, QLibraryInfo, QTimer, QProcessEnvironment

from piper_sdk import C_PiperInterface_V3
from scripts.log_view import LogView
from scripts.runtime_status import FeedbackMonitor, ActionTracker
from scripts.WidgetCreator import WidgetCreator
from scripts.joint_control_window import JointControlWindow
from scripts.app_resources import resource_path, system_environment
from scripts.port_lease import PortLease
from scripts.forward_dialog import ForwardDialog

def command_slot(function):
    """Report SDK write failures without terminating the Qt event loop."""
    @wraps(function)
    def wrapped(self):
        try:
            return function(self)
        except Exception as exc:
            self.text_edit.append(f'[指令发送失败] {function.__name__}：{exc}；请检查实际状态。')
    return wrapped


class MainWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.init_variables()   # 初始化变量和标志
        self.init_ui()          # 初始化界面控件
        self.init_layout()      # 布局控件
        self.init_connections() # 连接信号与槽
        self.status_timer = QTimer(self)
        self.status_timer.setInterval(100)
        self.status_timer.timeout.connect(self.poll_status)
        self.status_timer.start()
        self.read_timer = QTimer(self)
        self.read_timer.setInterval(200)
        self.read_timer.timeout.connect(self.poll_reading)

    def init_variables(self):
        # 初始化各类标志和变量
        self.is_found = False         # 是否查找到端口
        self.is_activated = False     # 端口是否激活
        self.is_enable = False        # 夹爪行程是否设置
        self.master_flag = False      # 主从臂标志（True 表示主臂）
        self.mode_switching = False
        self.mode_requested = False
        self.selected_port = 0        # 默认选中第 0 个端口
        self.selected_arm = None      # 主/从臂模式
        self.port_matches = []        # 存储查找到的端口信息，每个元素为 [端口名称, 端口号, 是否激活]
        self.piper = None             # piper 接口对象
        self.port_lease = None
        self.password = None          # 密码
        self.Teach_pendant_stroke = 100   # 示教器行程
        self.start_button_pressed = False  # 信息读取开始标志
        self.flag = None              # 主从切换确认标志
        self.gripper = 0
        self.connected_port = None
        self.monitor = FeedbackMonitor(timeout=2.0)
        self.snapshot = None
        self.actions = ActionTracker(lambda text: self.text_edit.append(text))
        self.connection_state = '未连接'
        self.connect_started = None
        self.process = None
        self.activation_leases = []
        self.read_function = None
        self.last_poll_error = None

    def init_ui(self):
        self.setWindowTitle('Piper 机械臂控制台')
        families = QFontDatabase().families()
        for family in ('Noto Sans CJK SC', 'Source Han Sans SC', 'Microsoft YaHei', 'WenQuanYi Micro Hei'):
            if family in families:
                QApplication.instance().setFont(QFont(family, 11))
                break
        self.resize(1200, 850)
        self.setMinimumSize(760, 560)
        self.setStyleSheet("""
            QGroupBox { font-weight: 600; border: 1px solid #cbd5e1;
                border-radius: 6px; margin-top: 14px; padding: 14px 10px 10px; }
            QGroupBox::title { subcontrol-origin: margin; left: 12px; padding: 0 4px; }
            QPushButton { padding: 6px 10px; }
            QComboBox { padding: 4px 8px; }
            QPushButton:disabled, QComboBox:disabled { color: #737b87; }
            QTextEdit { padding: 3px; background: white; }
        """)
        self.setWindowFlags(Qt.Window | Qt.WindowMinimizeButtonHint | Qt.WindowMaximizeButtonHint |
                            Qt.WindowCloseButtonHint | Qt.WindowSystemMenuHint)
        # 窗口居中
        screen_geometry = QApplication.primaryScreen().availableGeometry()
        self.resize(min(1200, max(760, screen_geometry.width() - 80)),
                    min(850, max(560, screen_geometry.height() - 80)))
        self.move(screen_geometry.x() + (screen_geometry.width() - self.width()) // 2,
                  screen_geometry.y() + (screen_geometry.height() - self.height()) // 2)
        self.layout = QVBoxLayout(self)
        self.text_edit = LogView()  # 时间戳操作日志
        # 实例化控件创建
        self.widget_creator = WidgetCreator()
        # 创建各部分控件
        self.create_can_port_widgets()
        self.create_arm_selection_widgets()
        self.create_activation_widgets()
        self.create_gripper_teaching_widgets()
        self.create_hardware_widgets()
        self.create_read_info_widgets()
        self.create_extra_widgets()
        self.joint_control_window = JointControlWindow(None, parent=self, embedded=True)
        self.joint_control_window.setEnabled(False)
        self.joint_control_window.command_sent.connect(self.on_joint_command)
        self.joint_control_window.command_failed.connect(self.text_edit.append)

    def init_layout(self):
        # 分组采用伸缩布局；小窗口通过滚动区显示，不再裁切控件。
        self.layout.setContentsMargins(12, 10, 12, 10)
        self.layout.setSpacing(10)
        header = QHBoxLayout()
        title = QLabel('Piper 机械臂控制台')
        title.setStyleSheet('font-size: 17pt; font-weight: 600;')
        header.addWidget(title)
        header.addStretch()
        self.connection_badge = QLabel('未连接')
        self.arm_badge = QLabel('状态未知')
        self.enable_badge = QLabel('使能未知')
        for badge in (self.connection_badge, self.arm_badge, self.enable_badge):
            badge.setAlignment(Qt.AlignCenter)
            badge.setMinimumWidth(110)
            header.addWidget(badge)
            self.paint_badge(badge, badge.text(), 'gray')
        # Reserve the native title-bar button area, so the final badge ends
        # slightly left of the minimize button in the user's desktop layout.
        header.addSpacing(96)
        self.layout.addLayout(header)

        scroll = QScrollArea()
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidgetResizable(True)
        content = QWidget()
        sections = QVBoxLayout(content)
        sections.setContentsMargins(0, 0, 6, 0)
        sections.setSpacing(12)
        scroll.setWidget(content)
        self.layout.addWidget(scroll)

        top = QHBoxLayout()
        self._top_sections = top
        connection = QGroupBox('CAN 连接')
        connection_grid = QGridLayout(connection)
        connection_grid.addWidget(QLabel('CAN 接口'), 0, 0)
        connection_grid.addWidget(self.port_combobox, 0, 1)
        connection_grid.addWidget(QLabel('接口名称'), 0, 2)
        connection_grid.addWidget(self.name_edit, 0, 3)
        connection_grid.addWidget(self.button_findcan, 1, 0, 1, 2)
        connection_grid.addWidget(self.button_activatecan, 1, 2, 1, 2)
        connection_grid.addWidget(self.button_reconnect, 2, 0, 1, 4)
        connection_grid.setColumnStretch(1, 1)
        connection_grid.setColumnStretch(3, 1)
        top.addWidget(connection, 1)

        actions = QGroupBox('机械臂操作')
        action_grid = QGridLayout(actions)
        widgets = (self.button_enable, self.button_disable, self.button_reset,
                   self.button_piper_stop, self.button_go_zero, self.button_gripper_zero,
                   self.button_config_init, self.arm_combobox)
        control_width = max(max(widget.minimumWidth(), widget.sizeHint().width()) for widget in widgets)
        control_height = max(max(widget.minimumHeight(), widget.sizeHint().height()) for widget in widgets)
        for index, widget in enumerate(widgets):
            widget.setMinimumWidth(control_width)
            widget.setFixedHeight(control_height)
            widget.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            action_grid.addWidget(widget, index // 4, index % 4)
        for column in range(4):
            action_grid.setColumnMinimumWidth(column, control_width)
            action_grid.setColumnStretch(column, 1)
        top.addWidget(actions, 1)
        sections.addLayout(top)

        middle = QHBoxLayout()
        self._middle_sections = middle
        middle.addWidget(self.gripper_teaching_frame, 4)
        self.joint_control_frame = QGroupBox('关节控制')
        joint_layout = QVBoxLayout(self.joint_control_frame)
        joint_layout.addWidget(self.joint_control_window)
        middle.addWidget(self.joint_control_frame, 4)
        status = QGroupBox('实时状态')
        status_grid = QVBoxLayout(status)
        status_grid.addWidget(self.hardware_edit)
        status_grid.addWidget(self.button_hardware)
        status_grid.addWidget(self.enable_status_edit_frame)
        status_grid.addStretch()
        middle.addWidget(status, 3)
        sections.addLayout(middle)

        logs = QSplitter(Qt.Horizontal)
        for heading, editor in (('操作日志', self.text_edit), ('反馈数据', self.message_edit)):
            group = QGroupBox(heading)
            group_layout = QVBoxLayout(group)
            editor.setReadOnly(True)
            editor.setMinimumHeight(160)
            editor.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
            group_layout.addWidget(editor.toolbar(group))
            group_layout.addWidget(editor)
            logs.addWidget(group)
        logs.setChildrenCollapsible(False)
        logs.setStretchFactor(0, 1)
        logs.setStretchFactor(1, 1)
        sections.addWidget(logs, 1)

        footer = QHBoxLayout()
        hint = QLabel('关节使能顺序：J1 → J6；CAN 频率为各类报文总和。')
        hint.setWordWrap(True)
        footer.addWidget(hint, 1)
        self.button_forward = self.widget_creator.create_button('主从数据转发')
        footer.addWidget(self.button_forward)
        footer.addWidget(self.button_read_info)
        footer.addWidget(self.button_cancel)
        footer.addWidget(self.button_close)
        self.layout.addLayout(footer)
        self.hardware_edit.setPlainText('尚未读取固件版本')
        self.enable_status_edit.setPlainText('000000')
        self.can_fps_edit.setPlainText('0')
        self.slider_text_edit.setPlainText('100')
        self.gripper_slider_edit.setPlainText('0')
        self.name_edit.setPlaceholderText('例如 can0')
        self.port_combobox.setMinimumWidth(170)
        self.hardware_edit.setMinimumHeight(70)
        self.hardware_edit.setMaximumHeight(90)
        self.button_piper_stop.setText('电子急停')
        self.button_stop_print.setText('停止读取')
        self.button_start_print.setText('开始读取')
        self.button_confirm.setText('应用夹爪参数')
        self.button_installpos_confirm.setText('应用安装方向')
        self.arm_combobox.setToolTip('从臂：接受控制；主臂：主从随动示教输入，仅上报控制流。此处选择请求角色，实际数据类型见顶部状态；切换会复位失电。')
        self.button_reset.setToolTip('复位会使机械臂失电，操作前必须可靠支撑机械臂及负载。')
        self.button_read_info.setToolTip('打开数据读取、最大加速度查询和机械臂安装方向设置。')

    def resizeEvent(self, event):
        super().resizeEvent(event)
        # 窄窗口改成纵向分组，使用纵向滚动而不是挤压文字。
        if hasattr(self, '_top_sections'):
            direction = QBoxLayout.TopToBottom if self.width() < 1100 else QBoxLayout.LeftToRight
            self._top_sections.setDirection(direction)
            self._middle_sections.setDirection(direction)

    def init_connections(self):
        # 连接各控件信号和对应槽函数
        self.button_findcan.clicked.connect(self.run_findcan)
        self.button_activatecan.clicked.connect(self.run_activatecan)
        self.button_reconnect.clicked.connect(self.reconnect_can)
        self.button_enable.clicked.connect(self.run_enable)
        self.button_disable.clicked.connect(self.run_disable)
        self.button_reset.clicked.connect(self.run_reset)
        self.button_go_zero.clicked.connect(self.run_go_zero)
        self.button_gripper_zero.clicked.connect(self.run_gripper_zero)
        self.button_config_init.clicked.connect(self.run_config_init)
        self.button_piper_stop.clicked.connect(self.run_piper_stop)
        self.slider.valueChanged.connect(self.update_stroke)
        self.button_confirm.clicked.connect(self.confirm_gripper_teaching_pendant_param_config)
        self.button_gripper_clear_err.clicked.connect(self.gripper_clear_err)
        self.button_hardware.clicked.connect(self.readhardware)
        self.button_read_info.clicked.connect(self.open_read_info_menu)
        self.button_forward.clicked.connect(self.open_forwarding)
        self.button_read_acc_limit.clicked.connect(self.read_max_acc_limit)
        self.button_start_print.clicked.connect(self.Confirmation_of_message_reading_type_options)
        self.button_stop_print.clicked.connect(self.stop_print)
        self.button_installpos_confirm.clicked.connect(self.installation_position_config)
        self.arm_combobox.currentIndexChanged.connect(self.on_arm_mode_combobox_select)
        self.port_combobox.currentIndexChanged.connect(self.on_port_combobox_select)
        self.button_cancel.clicked.connect(self.cancel_process)
        self.button_close.clicked.connect(self.close)
        self.gripper_slider.valueChanged.connect(self.update_gripper)

    # ==============================
    # 创建各部分控件的函数
    # ==============================
    def create_can_port_widgets(self):
        # 查找 CAN 端口相关控件
        self.button_reconnect = self.widget_creator.create_button('手动重连', enabled=False)
        self.button_findcan = self.widget_creator.create_button('Find CAN Port')
        self.port_combobox = self.widget_creator.create_combo_box(size=(150, 40))
        self.name_edit = self.widget_creator.create_text_edit(size=(150, 40))
        self.button_activatecan = self.widget_creator.create_button('Activate CAN Port', enabled=self.is_found)

    def create_arm_selection_widgets(self):
        # 主/从臂选择下拉框
        self.arm_combobox = self.widget_creator.create_combo_box(
        items=["Slave", "Master"], 
        size=(150, 40),
        enabled=self.is_found and self.is_activated
        )

    def create_activation_widgets(self):
        # 机械臂操作相关按钮：使能、失能、重置、到零点、夹爪归零、参数初始化、关节控制
        self.button_enable = self.widget_creator.create_button(text="Enable", enabled=self.is_found and self.is_activated)
        self.button_disable = self.widget_creator.create_button(text="Disable", enabled=self.is_found and self.is_activated)
        self.button_reset = self.widget_creator.create_button(text="Reset", enabled=self.is_found and self.is_activated)
        self.button_go_zero = self.widget_creator.create_button(text="Go Zero", enabled=self.is_found and self.is_activated)
        self.button_gripper_zero = self.widget_creator.create_button(text="Gripper Zero", enabled=self.is_found and self.is_activated)
        self.button_config_init = self.widget_creator.create_button(text="Config Init", enabled=self.is_found and self.is_activated)
        self.button_piper_stop = self.widget_creator.create_button(text="Stop", enabled=self.is_found and self.is_activated)

    def create_gripper_teaching_widgets(self):
        # 夹爪及示教器参数设置框
        self.gripper_teaching_frame = self.widget_creator.create_frame(frame_shape=QFrame.Box,line_width=1)
        # 示教器行程滑块、标签及显示框
        self.slider_label = self.widget_creator.create_label("Teach pendant stroke", size=(150, 15))
        self.slider = self.widget_creator.create_slider(min_value=100, max_value=200, value=100, orientation='horizontal', enabled=self.is_found and self.is_activated)
        self.slider_text_edit = self.widget_creator.create_text_edit(size=(60, 30), read_only=True)
        # 夹爪行程下拉框
        self.gripper_combobox_label = self.widget_creator.create_label("Gripper stroke", size=(150, 15))
        self.gripper_combobox = self.widget_creator.create_combo_box(items=["70", "0", "100"], size=(60, 30), enabled=self.is_found and self.is_activated)
        self.gripper_combobox.setCurrentIndex(2)
        self.gripper_combobox_level = \
        self.widget_creator.create_combo_box(items=["1","2","3","4","5","6","7","8","9","10"], size=(40, 20), enabled=self.is_found and self.is_activated)
        self.button_confirm = self.widget_creator.create_button(text="Confirm", size=(80, 40), enabled=self.is_found and self.is_activated)
        # 夹爪清错按钮
        self.button_gripper_clear_err = self.widget_creator.create_button(text="Gripper\ndisable\nand\nclear err", size=(60, 80), enabled=self.is_found and self.is_activated)
        # 夹爪控制滑块
        self.gripper_slider_label = self.widget_creator.create_label("Gripper control", size=(150, 15))
        self.gripper_slider = self.widget_creator.create_slider(min_value=0, max_value=70, value=0, orientation='horizontal', enabled=self.is_enable)
        self.gripper_slider_edit = self.widget_creator.create_text_edit(size=(60, 30), read_only=True)
        gripper_teaching_layout = [
            (self.slider_label, 0, 0, 1, 3),
            (self.slider, 1, 0, 1, 2), (self.slider_text_edit, 1, 2),
            (self.gripper_combobox_label, 2, 0),
            (self.gripper_combobox, 2, 1),
            (QLabel('示教摩擦等级'), 3, 0), (self.gripper_combobox_level, 3, 1),
            (self.button_confirm, 4, 0, 1, 2), (self.button_gripper_clear_err, 4, 2),
            (self.gripper_slider_label, 5, 0, 1, 3),
            (self.gripper_slider, 6, 0, 1, 2), (self.gripper_slider_edit, 6, 2)
        ]
        self.widget_creator.add_layout_to_frame(self.gripper_teaching_frame, gripper_teaching_layout)
        self.gripper_teaching_frame.setTitle('夹爪与示教参数')

    def create_hardware_widgets(self):
        # 硬件版本显示相关控件
        self.button_hardware = self.widget_creator.create_button("hardware version", size=(150, 40), enabled=self.is_found and self.is_activated)
        self.hardware_edit = self.widget_creator.create_text_edit(size=(150, 40), enabled=True, read_only=True)

    def create_read_info_widgets(self):
        # 信息读取区域
        self.read_frame = self.widget_creator.create_frame(frame_shape=QFrame.Box, line_width=1)
        self.Status_information_reading_label = self.widget_creator.create_label('Status information reading',size=(150,40))
        self.button_read_acc_limit = self.widget_creator.create_button('Max Acc Limit', size=(120, 40), enabled=self.is_found and self.is_activated)
        self.read_combobox = self.widget_creator.create_combo_box(
            items=["Angle Speed Limit", "Joint Status", "Gripper Status", "Piper Status", "FK", "Read End Pose"],
            size=(150, 40),
            enabled=self.is_found and self.is_activated and not self.start_button_pressed
        )
        self.button_start_print = self.widget_creator.create_button('Start', size=(80, 40), enabled=self.is_found and self.is_activated)
        self.button_stop_print = self.widget_creator.create_button('Stop', size=(80, 40), enabled=self.is_found and self.is_activated and self.start_button_pressed)
        self.installpos_combobox_lable = self.widget_creator.create_label('Installation position',size=(120,40))
        self.installpos_combobox = self.widget_creator.create_combo_box(
            items=["Parallel", "Left", "Right"],
            size=(150, 40),
            enabled=self.is_found and self.is_activated
        )
        self.button_installpos_confirm = self.widget_creator.create_button('Confirm', size=(80, 40), enabled=self.is_found and self.is_activated)
        # 创建 QTextEdit
        self.message_edit = LogView()
        # 将信息读取相关控件添加到布局中
        read_layout = [
            (self.Status_information_reading_label, 0, 0, 1, 2),
            (self.read_combobox, 1, 0, 1, 2),
            (self.button_start_print, 2, 0), (self.button_stop_print, 2, 1),
            (self.button_read_acc_limit, 3, 0, 1, 2),
            (self.installpos_combobox_lable, 4, 0, 1, 2),
            (self.installpos_combobox, 5, 0, 1, 2),
            (self.button_installpos_confirm, 6, 0, 1, 2)
        ]
        self.widget_creator.add_layout_to_frame(self.read_frame, read_layout)
        self.read_frame.setTitle('信息读取与安装方向')
        self.button_read_info = self.widget_creator.create_button('信息读取与安装方向')
        self.read_dialog = QDialog(self)
        self.read_dialog.setWindowTitle('信息读取与安装方向')
        self.read_dialog.resize(520, 600)
        self.read_dialog.setMinimumSize(400, 380)
        menu_layout = QVBoxLayout(self.read_dialog)
        menu_scroll = QScrollArea()
        menu_scroll.setWidgetResizable(True)
        menu_scroll.setFrameShape(QFrame.NoFrame)
        menu_scroll.setWidget(self.read_frame)
        menu_layout.addWidget(menu_scroll)
        close_menu = self.widget_creator.create_button('返回主界面')
        close_menu.clicked.connect(self.read_dialog.accept)
        menu_layout.addWidget(close_menu)

    def create_extra_widgets(self):
        # 关节使能状态显示 can帧率显示及取消、退出按钮
        self.enable_status_edit_lable = self.widget_creator.create_label('Enable flag', size=(150, 20))
        self.enable_status_edit = self.widget_creator.create_text_edit(size=(120, 30), enabled=True, read_only=True)
        self.can_fps_edit_lable = self.widget_creator.create_label('Can fps', size=(150, 20))
        self.can_fps_edit = self.widget_creator.create_text_edit(size=(120, 30), enabled=True, read_only=True)
        self.enable_status_edit_frame = self.widget_creator.create_frame(line_width=0)
        enable_status_edit_layout = [(self.enable_status_edit_lable, 0, 0),(self.enable_status_edit, 1, 0),
                                     (self.can_fps_edit_lable, 2, 0),(self.can_fps_edit, 3, 0)]
        self.widget_creator.add_layout_to_frame(self.enable_status_edit_frame,enable_status_edit_layout)

        self.button_cancel = self.widget_creator.create_button('Cancel', size=(150, 40), enabled=True)
        self.button_close = self.widget_creator.create_button('Close', size=(150, 40), enabled=True)

    # ==============================
    # 集中更新界面状态的方法
    # ==============================
    def update_ui_states(self):
        ready = bool(self.snapshot and self.snapshot.feedback_connected)
        link_ready = bool(self.snapshot and self.snapshot.connected)
        self.base_state = ready
        # Keep a way back to slave mode even if master mode has no 0x2Ax data.
        self.arm_combobox.setEnabled(self.piper is not None and self.process is None and not self.mode_switching)
        for widget in (self.button_enable, self.button_disable,
                       self.button_reset, self.button_go_zero, self.button_gripper_zero,
                       self.button_config_init, self.slider, self.gripper_combobox,
                       self.gripper_combobox_level, self.button_confirm,
                       self.installpos_combobox, self.button_installpos_confirm,
                       self.button_gripper_clear_err):
            widget.setEnabled(ready and not self.master_flag and not self.mode_switching)
        # Stop remains available even when feedback is interrupted.
        self.button_piper_stop.setEnabled(self.piper is not None and not self.master_flag)
        for widget in (self.button_read_acc_limit, self.button_hardware):
            widget.setEnabled(ready)
        self.read_combobox.setEnabled(link_ready and not self.start_button_pressed and not self.mode_switching)
        self.button_start_print.setEnabled(link_ready and not self.start_button_pressed and not self.mode_switching)
        self.button_stop_print.setEnabled(self.start_button_pressed)
        self.name_edit.setEnabled(self.is_found and self.process is None)
        self.port_combobox.setEnabled(self.process is None)
        self.button_reconnect.setEnabled(self.is_found and self.process is None)
        self.button_findcan.setEnabled(self.process is None)
        self.button_activatecan.setEnabled(self.is_found and self.process is None)
        self.button_forward.setEnabled(self.process is None and not self.mode_switching)
        self.is_enable = bool(ready and self.snapshot.fresh['motors'] and all(self.snapshot.enabled))
        motion_ready = bool(self.is_enable and self.snapshot.arm_status == 0 and self.snapshot.error == 0
                            and not self.master_flag and not self.mode_switching)
        self.gripper_slider.setEnabled(motion_ready)
        window = getattr(self, 'joint_control_window', None)
        if window is not None:
            window.setEnabled(motion_ready)

    # ==============================
    # 以下为各功能模块的槽函数和业务逻辑
    # ==============================
    def open_forwarding(self):
        if self.process is not None or not self.release_connection('进入主从数据转发'):
            return
        self.text_edit.append('[提示] 已释放当前连接；转发窗口关闭后请手动重连，不会自动恢复控制。')
        dialog = ForwardDialog(tuple(self.joint_control_window.target_limits), self)
        dialog.exec_()
        dialog.deleteLater()

    # 弹出主从臂切换确认框
    def prompt_for_master_slave_config(self):
        reply = QMessageBox.question(self, "切换主从模式",
                                     "确认切换主从模式？\n切换前请将机械臂置于安全姿态，并可靠支撑机械臂及负载。\n切换会自动复位，机械臂可能失电下落。",
                                     QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if reply == QMessageBox.Yes:
            self.flag = 1  # 确认后设置标志为 1
        else:
            self.flag = 0
            self.text_edit.append("[错误] 操作已取消。")

    # 弹出密码输入框
    # def prompt_for_password(self):
    #     self.password, ok = QInputDialog.getText(self, "管理员权限", "请输入本机 sudo 密码：", QLineEdit.Password)
    #     if not ok or not self.password:
    #         self.text_edit.append("[提示] 未输入密码或操作已取消。")
    #         return None
    #     return self.password
        # 弹出密码输入框并验证密码
    def prompt_for_password(self):
        while True:
            self.password, ok = QInputDialog.getText(self, "管理员权限", "请输入本机 sudo 密码：", QLineEdit.Password)
            
            if not ok or not self.password:
                self.text_edit.append("[提示] 未输入密码或操作已取消。")
                return None
            
            # 验证密码是否正确
            if not self.verify_sudo_password(self.password):
                QMessageBox.warning(self, "错误", "密码错误，请重新输入。")
                continue  # 密码错误时重新输入
            return self.password

    # 验证密码函数，通过sudo验证
    def verify_sudo_password(self, password):
        try:
            process = subprocess.Popen(
                ['sudo', '-S', '-v'],  # '-S'表示从标准输入读取密码，'-v'验证密码有效性
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=system_environment()
            )

            # 将密码传递给sudo进程
            stdout, stderr = process.communicate(input=f"{password}\n".encode())

            # 检查返回码，若为非零表示密码错误
            if process.returncode != 0:
                return False  # 密码错误
            return True  # 密码正确

        except Exception as e:
            print(f"Error: {e}")
            return False
    def start_can_process(self, script, arguments, finished):
        if self.process is not None:
            self.text_edit.append('[提示] CAN 后台任务尚未结束。')
            return
        process = QProcess(self)
        environment = QProcessEnvironment()
        for key, value in system_environment().items():
            environment.insert(key, value)
        process.setProcessEnvironment(environment)
        self.process = process
        chunks = []

        def read_output():
            chunks.append(bytes(process.readAllStandardOutput()).decode('utf-8', errors='replace'))

        def done(code, status):
            read_output()
            error = bytes(process.readAllStandardError()).decode('utf-8', errors='replace').strip()
            output = ''.join(chunks)
            self.process = None
            self.release_activation_leases()
            if output.strip():
                self.text_edit.append(output)
            if code == 0 and status == QProcess.NormalExit:
                finished(output)
            else:
                self.text_edit.append(f'[错误] CAN 后台任务失败（退出码 {code}）：{error}')
            self.update_ui_states()
            process.deleteLater()

        process.readyReadStandardOutput.connect(read_output)
        process.finished.connect(done)

        def failed(error):
            if error == QProcess.FailedToStart:
                self.process = None
                self.release_activation_leases()
                self.text_edit.append(f'[错误] 无法启动 CAN 后台任务：{process.errorString()}')
                self.update_ui_states()
                process.deleteLater()

        process.errorOccurred.connect(failed)
        script_path = str(resource_path(script))
        # Pass the password through stdin, never shell interpolation or process arguments.
        process.start('sudo', ['-S', '-p', '', 'bash', script_path, *arguments])
        process.write((self.password + '\n').encode())
        process.closeWriteChannel()
        self.update_ui_states()

    def run_findcan(self):
        if self.process is not None:
            return
        if not self.password and not self.prompt_for_password():
            return
        self.start_can_process('find_all_can_port.sh', [], self.apply_discovery)

    def apply_discovery(self, output):
        matches = re.findall(r'接口名称:\s*(\w+)\s*端口号:\s*([\w.-]+:\d+\.\d+)\s*是否已激活:\s*(\S+)', output)
        old_port = self.connected_port
        self.port_matches = [list(row) for row in matches]
        self.port_combobox.blockSignals(True)
        self.port_combobox.clear()
        for name, usb, active in matches:
            self.port_combobox.addItem(f'{name}  已激活：{active}')
        selected = next((i for i, row in enumerate(matches) if row[0] == old_port), 0)
        if matches:
            self.port_combobox.setCurrentIndex(selected)
        self.port_combobox.blockSignals(False)
        self.is_found = bool(matches)
        if matches:
            self.on_port_combobox_select()
        else:
            self.text_edit.append('[提示] 未发现 CAN 接口。现有连接不自动关闭，请检查 USB 和电源。')
        self.text_edit.append(f'共找到 {len(matches)} 个 CAN 接口。')
        self.update_ui_states()

    def run_activatecan(self):
        if self.process is not None or not (0 <= self.selected_port < len(self.port_matches)):
            return
        if not self.password and not self.prompt_for_password():
            return
        name = self.name_edit.toPlainText().strip()
        if not re.fullmatch(r'[a-zA-Z0-9_-]{1,15}', name):
            self.text_edit.append('[错误] CAN 接口名称无效。')
            return
        usb = self.port_matches[self.selected_port][1]
        old_name = self.port_matches[self.selected_port][0]
        if not self.release_connection('重新激活 CAN 接口'):
            return
        try:
            # A second window must not rename/reconfigure an interface in use
            # by a forwarder. Hold both names until the helper exits.
            for port in sorted({old_name, name}):
                self.activation_leases.append(PortLease(port))
        except OSError as exc:
            self.release_activation_leases()
            self.text_edit.append(f'[激活失败] {exc}')
            return

        def activated(output):
            self.release_activation_leases()
            self.port_matches[self.selected_port] = [name, usb, 'True']
            self.port_combobox.setItemText(self.selected_port, f'{name}  已激活：True')
            self.is_activated = True
            self.create_piper_interface(name, False)

        self.start_can_process('can_activate.sh', [name, '1000000', usb], activated)

    def release_activation_leases(self):
        for lease in self.activation_leases:
            lease.close()
        self.activation_leases.clear()

    def release_connection(self, reason):
        self.actions.cancel_all(reason)
        self.read_timer.stop()
        self.start_button_pressed = False
        self.joint_control_window.bind_piper(None)
        old = self.piper
        old_port = self.connected_port
        self.piper = None
        self.connected_port = None
        self.snapshot = None
        self.mode_requested = False
        self.master_flag = False
        self.restore_mode_selection()
        self.monitor.reset()
        self.connect_started = None
        if old is not None:
            try:
                old.DisconnectPort(thread_timeout=1.0)
                # SDK 0.7.0a1 checks 'can_deal_th' instead of '_can_deal_th'
                # in DisconnectPort. Wait for its receiver after closing the bus
                # before opening it again, so two receive loops cannot race.
                receiver = getattr(old, '_can_deal_th', None)
                if receiver is not None and receiver.is_alive():
                    receiver.join(timeout=1.0)
                    if receiver.is_alive():
                        raise RuntimeError('旧接收线程尚未退出，请稍后手动重连')
            except Exception as exc:
                self.text_edit.append(f'[错误] 关闭旧 CAN 连接失败：{exc}')
                self.piper = old
                self.connected_port = old_port
                self.render_status()
                return False
        if self.port_lease is not None:
            self.port_lease.close()
            self.port_lease = None
        self.render_status()
        return True

    def create_piper_interface(self, port: str, is_virtual: bool):
        if self.piper is not None and self.connected_port == port:
            return self.piper
        if self.piper is not None:
            if not self.release_connection('切换 CAN 接口'):
                return
        try:
            self.port_lease = PortLease(port)
            sdk = C_PiperInterface_V3(port, is_virtual)
            self.piper = sdk
            self.connected_port = port
            self.monitor.reset()
            self.monitor.prime(sdk)
            self.snapshot = None
            self.connect_started = time.monotonic()
            sdk.ConnectPort()
            self.joint_control_window.bind_piper(sdk)
            self.text_edit.append(f'[连接] 已打开 {port}，等待机械臂反馈。')
        except Exception as exc:
            self.text_edit.append(f'[连接失败] {port}：{exc}；请检查后手动重连。')
            self.release_connection('连接失败')
        self.render_status()
        return self.piper

    def reconnect_can(self):
        if self.process is not None or not (0 <= self.selected_port < len(self.port_matches)):
            return
        port = self.port_matches[self.selected_port][0]
        if not self.release_connection('手动重连'):
            return
        self.create_piper_interface(port, False)

    @staticmethod
    def paint_badge(label, text, color):
        colors = {'green': ('#dcfce7', '#166534'), 'red': ('#fee2e2', '#991b1b'),
                  'amber': ('#fef3c7', '#92400e'), 'gray': ('#e2e8f0', '#334155')}
        bg, fg = colors[color]
        label.setText(text)
        label.setStyleSheet(f'background:{bg}; color:{fg}; border-radius:6px; padding:8px; font-weight:600;')

    def poll_status(self):
        if self.piper is not None:
            try:
                self.snapshot = self.monitor.read(self.piper)
                self.last_poll_error = None
            except Exception as exc:
                message = str(exc)
                if message != self.last_poll_error:
                    self.text_edit.append(f'[反馈读取失败] {message}')
                    self.last_poll_error = message
                if self.snapshot is not None:
                    self.snapshot = replace(self.snapshot, fresh={key: False for key in self.snapshot.fresh})
        self.render_status()
        self.actions.update(self.snapshot)

    def render_status(self):
        snap = self.snapshot
        if snap and snap.feedback_connected and snap.control_mode == 1:
            if self.master_flag:
                self.text_edit.append('[角色已切换] 检测到新的从臂 CAN 控制模式反馈；可按当前使能和状态使用软件控制。')
            if self.master_flag or self.mode_requested:
                self.master_flag = False
                self.mode_requested = False
                self.restore_mode_selection()
        elif snap and snap.teaching_connected and not snap.feedback_connected and not self.mode_requested:
            self.master_flag = True
            self.restore_mode_selection()
        waiting = self.connect_started is not None and time.monotonic() - self.connect_started <= self.monitor.timeout
        connected = bool(snap and snap.connected)
        state = '已连接' if connected else ('等待反馈' if waiting else ('数据中断' if self.piper else '未连接'))
        color = 'green' if connected else ('red' if state == '数据中断' else 'gray')
        self.paint_badge(self.connection_badge, state, color)
        self.connection_badge.setToolTip('从臂检查状态/关节反馈；主臂监听 0x155～0x157 示教控制流。超过 2 秒未更新显示数据中断，接收保持运行。')
        if state != self.connection_state:
            self.text_edit.append(f'[连接状态] {state}' + ('；持续等待反馈，可点击手动重连。' if state == '数据中断' else '。'))
            self.connection_state = state
        if snap and snap.fresh['status']:
            text = '急停' if snap.arm_status == 1 else ('正常' if snap.arm_status == 0 and snap.error == 0 else f'异常 0x{snap.arm_status:02X}')
            self.paint_badge(self.arm_badge, text, 'green' if text == '正常' else 'red')
            self.arm_badge.setToolTip(f'故障码：{snap.error}；控制模式：{snap.control_mode}；运动状态：{snap.motion_status}')
        else:
            text = '示教输出' if snap and snap.teaching_connected else '状态未知'
            self.paint_badge(self.arm_badge, text, 'amber' if text == '示教输出' else 'gray')
            self.arm_badge.setToolTip('主臂示教控制流已收到；未收到普通状态反馈，无法据此确认急停或故障状态。' if text == '示教输出' else '状态反馈已过期或尚未收到。')
        if snap and snap.feedback_connected and snap.fresh['motors']:
            count = sum(snap.enabled)
            text = '已使能' if count == 6 else ('未使能' if count == 0 else f'部分使能 {count}/6')
            self.paint_badge(self.enable_badge, text, 'green' if count == 6 else 'amber')
            self.enable_status_edit.setPlainText(''.join(str(int(v)) for v in snap.enabled))
        else:
            self.paint_badge(self.enable_badge, '使能未知', 'gray')
            self.enable_status_edit.setPlainText('未知（反馈过期）')
        self.can_fps_edit.setPlainText(str(snap.fps) if snap else '—')
        self.update_ui_states()

    def on_joint_command(self, values):
        target = tuple(v / 1000.0 for v in values)
        self.actions.start('joints', f'关节目标 {list(target)}°', 'joints', target, self.snapshot, stream=True)

    @command_slot
    def run_enable(self):
        self.piper.EnableArm(7)
        self.piper.GripperCtrl(0, 1000, 0x01, 0)
        self.actions.start('enable', '六关节使能', 'enabled', (1,), self.snapshot)

    @command_slot
    def run_disable(self):
        self.piper.DisableArm(7)
        self.piper.GripperCtrl(0, 1000, 0x02, 0)
        self.actions.cancel_all('已发送失能指令')
        self.actions.start('enable', '六关节失能', 'enabled', (0,), self.snapshot)

    @command_slot
    def run_reset(self):
        self.piper.MotionCtrl_1(0x02, 0, 0)
        self.actions.cancel_all('已发送复位指令')
        self.text_edit.append('[指令已发送] 复位（失电）；复位过程未作完成判定。')
    
    @command_slot
    def run_piper_stop(self):
        self.piper.MotionCtrl_1(0x01, 0, 0)
        self.actions.cancel_all('已发送电子急停指令')
        self.actions.start('stop', '电子急停状态', 'arm_status', (1,), self.snapshot)

    @command_slot
    def run_go_zero(self):
        self.piper.MotionCtrl_2(0x01, 0x01, 100, 0x00)
        self.piper.JointCtrl(0, 0, 0, 0, 0, 0)
        # JointCtrl always sends six targets. Discard the old slider targets as
        # soon as the zero command succeeds, without emitting valueChanged.
        self.joint_control_window.reset_targets()
        self.actions.start('joints', '机械臂回零', 'joints', (0,) * 6, self.snapshot, timeout=20.0)

    @command_slot
    def run_gripper_zero(self):
        self.piper.GripperCtrl(0, 1000, 0x00, 0)
        time.sleep(1.5)
        self.piper.GripperCtrl(0, 1000, 0x00, 0xAE)
        self.text_edit.append('[指令已发送] 设置夹爪零点；未验证校准结果。')

    @command_slot
    def run_config_init(self):
        self.piper.ArmParamEnquiryAndConfig(0x01, 0x02, 0, 0, 0x02)
        self.piper.SearchAllMotorMaxAngleSpd()
        self.text_edit.append(str(self.piper.GetAllMotorAngleLimitMaxSpd()))
        self.text_edit.append("[指令已发送] 参数初始化；未验证配置结果。")
        time.sleep(0.01)

    def update_stroke(self):
        self.Teach_pendant_stroke = self.slider.value()
        self.slider_text_edit.clear()
        self.slider_text_edit.append(f"{self.Teach_pendant_stroke}")
        print(f"当前示教行程比例： {self.Teach_pendant_stroke}")

    @command_slot
    def confirm_gripper_teaching_pendant_param_config(self):
        self.teaching_fric = self.gripper_combobox_level.currentIndex() + 1
        if self.gripper_combobox.currentIndex() == 0:
            self.gripper_pendant = 70
            self.gripper_slider.setRange(0, 70)
        elif self.gripper_combobox.currentIndex() == 1:
            self.gripper_pendant = 0
            self.gripper_slider.setRange(0, 0)
        elif self.gripper_combobox.currentIndex() == 2:
            self.gripper_pendant = 100
            self.gripper_slider.setRange(0, 100)
        # self.piper.GripperTeachingPendantParamConfig(self.Teach_pendant_stroke, self.gripper_pendant, self.teaching_fric)
        # self.text_edit.append(f"示教行程比例： {self.Teach_pendant_stroke}\n \
        #                     夹爪行程： {self.gripper_pendant}\n \
        #                     Teaching fric: {self.teaching_fric}")
        self.piper.GripperTeachingPendantParamConfig(self.Teach_pendant_stroke, self.gripper_pendant)
        self.text_edit.append(f"[指令已发送] 示教行程比例： {self.Teach_pendant_stroke}\n \
                            夹爪行程： {self.gripper_pendant}\n")

    def update_text(self, edit):
        cursor = edit.textCursor()
        cursor.movePosition(QTextCursor.End)
        edit.setTextCursor(cursor)
        edit.ensureCursorVisible()
    
    def read_max_acc_limit(self):
        self.piper.SearchAllMotorMaxAccLimit()
        self.message_edit.append(f"{self.piper.GetAllMotorMaxAccLimit()}")

    def read_max_angle_speed(self):
        if not self.snapshot or not self.snapshot.feedback_connected:
            return '[无普通反馈] 主臂示教模式请读取“关节状态”，该项显示接收到的示教输出。'
        self.piper.SearchAllMotorMaxAngleSpd()
        return f"{self.piper.GetAllMotorAngleLimitMaxSpd()}"

    def read_joint_status(self):
        if self.master_flag or (self.snapshot and not self.snapshot.feedback_connected):
            if self.snapshot and self.snapshot.teaching_connected:
                return f'[主臂示教输出，单位：度；非普通电机反馈]\n{list(self.snapshot.teaching_joints)}'
            return '[示教输出已过期] 当前没有新关节控制报文。'
        return f"{self.piper.GetArmJointMsgs()}"

    def read_gripper_status(self):
        if not self.snapshot or not self.snapshot.feedback_connected:
            return '[无普通夹爪反馈] 主臂输出为控制报文，不能当作夹爪状态反馈。'
        return f"{self.piper.GetArmGripperMsgs()}"

    def read_piper_status(self):
        if not self.snapshot or not self.snapshot.fresh['status']:
            return '[状态未知] 未收到新的普通状态反馈。'
        return f"{self.piper.GetArmStatus()}"
    
    def getfk(self):
        if not self.snapshot or not self.snapshot.feedback_connected:
            return '[无普通反馈] 当前没有有效反馈正运动学数据。'
        feedback = self.piper.GetFK('feedback')
        control = self.piper.GetFK('control')
        joint_data = {
            "Feedback": {f"Joint {i + 1}": feedback[i] for i in range(len(feedback))},
            "Control": {f"Joint {i + 1}": control[i] for i in range(len(control))}
        }
        return (f"Feedback:\n" + 
                "\n".join([f"  {joint}: {value}" for joint, value in joint_data["Feedback"].items()]) + 
                f"\nControl:\n" + 
                "\n".join([f"  {joint}: {value}" for joint, value in joint_data["Control"].items()]))
    
    def read_end_pose(self):
        if not self.snapshot or not self.snapshot.feedback_connected:
            return '[无普通反馈] 当前没有有效末端位姿反馈。'
        return f"{self.piper.GetArmEndPoseMsgs()}"
    
    def update_label(self, data):
        self.message_edit.append(' '.join(map(str, data)) if isinstance(data, tuple) else str(data))

    def Confirmation_of_message_reading_type_options(self):
        actions = (self.read_max_angle_speed, self.read_joint_status, self.read_gripper_status,
                   self.read_piper_status, self.getfk, self.read_end_pose)
        index = max(0, self.read_combobox.currentIndex())
        self.read_function = actions[index]
        self.start_button_pressed = True
        self.read_timer.start()
        self.text_edit.append(f'[读取] 开始读取{self.read_combobox.currentText()}。')
        self.update_ui_states()

    def poll_reading(self):
        if self.read_function and self.piper:
            try:
                self.update_label(self.read_function())
            except Exception as exc:
                self.text_edit.append(f'[读取失败] {exc}')
                self.stop_print()

    def stop_print(self):
        self.read_timer.stop()
        self.start_button_pressed = False
        self.text_edit.append('[读取] 已停止读取。')
        self.update_ui_states()

    @command_slot
    def gripper_ctrl(self):
        self.piper.GripperCtrl(abs(self.gripper * 1000), 1000, 0x01, 0)
        self.actions.start('gripper', f'夹爪开合 {self.gripper} mm', 'gripper',
                           (abs(self.gripper),), self.snapshot, stream=True)

    @command_slot
    def gripper_clear_err(self):
        self.piper.GripperCtrl(abs(self.gripper * 1000), 1000, 0x02, 0)
        self.text_edit.append('[指令已发送] 夹爪失能及清错；未验证清错结果。')

    def readhardware(self):
        """
        读取硬件版本信息，并显示在 hardware_edit 控件中。
        """
        time.sleep(0.1)
        if self.piper:
            version = self.piper.GetPiperFirmwareVersion()
            self.hardware_edit.setText(f"{version}")

    def open_read_info_menu(self):
        self.read_dialog.show()
        self.read_dialog.raise_()
        self.read_dialog.activateWindow()

    def update_gripper(self):
        self.gripper = self.gripper_slider.value()
        self.gripper_slider_edit.clear()
        self.gripper_slider_edit.append(f"{self.gripper}")
        self.gripper_ctrl()

    @command_slot
    def installation_position_config(self):
        if self.installpos_combobox.currentIndex() == 0:
            self.piper.MotionCtrl_2(0x01, 0x01, 0, 0, 0, 0x01)
            mode = "Parallel"
        elif self.installpos_combobox.currentIndex() == 1:
            self.piper.MotionCtrl_2(0x01, 0x01, 0, 0, 0, 0x02)
            mode = "Left"
        elif self.installpos_combobox.currentIndex() == 2:
            self.piper.MotionCtrl_2(0x01, 0x01, 0, 0, 0, 0x03)
            mode = "Right"
        self.text_edit.append(f"[指令已发送] 安装方向：{self.installpos_combobox.currentText()}")

    def on_arm_mode_combobox_select(self):
        if self.piper is None or self.mode_switching:
            self.restore_mode_selection()
            return
        self.selected_arm = "slave" if self.arm_combobox.currentIndex() == 0 else "master"
        self.text_edit.append(f"已选择模式：{self.arm_combobox.currentText()}")
        try:
            self.master_slave_config()
        finally:
            self.restore_mode_selection()

    def restore_mode_selection(self):
        previous = self.arm_combobox.blockSignals(True)
        try:
            self.arm_combobox.setCurrentIndex(1 if self.master_flag else 0)
        finally:
            self.arm_combobox.blockSignals(previous)

    def update_ui_states_master(self):
        self.update_ui_states()

    @command_slot
    def master_slave_config(self):
        self.flag = 0
        self.prompt_for_master_slave_config()
        if self.flag != 1:
            return
        self.flag = 0
        self.actions.cancel_all('切换主从模式')
        self.read_timer.stop()
        self.start_button_pressed = False
        self.mode_switching = True
        try:
            self.monitor.prime(self.piper)
            self.snapshot = None
            self.connect_started = time.monotonic()
            self.update_ui_states()
            if self.selected_arm == "master":
                self.piper.MotionCtrl_1(0x02, 0, 0)
                time.sleep(0.6) # 最小为0.51
                self.piper.MasterSlaveConfig(0xFA, 0, 0, 0)
                self.master_flag = True
                self.read_combobox.setCurrentIndex(1)
                self.text_edit.append('[指令已发送] 主臂（示教）：等待主臂控制流；普通状态/使能反馈可能不再上报。')
            elif self.selected_arm == "slave":
                self.piper.MasterSlaveConfig(0xFC, 0, 0, 0)
                time.sleep(0.3) # 最小为0.21
                self.piper.MotionCtrl_1(0x02, 0, 0)
                time.sleep(0.6) # 等待复位完成后再设置位置速度模式
                self.piper.MotionCtrl_2(0x01, 0x01, 100, 0x00)#位置速度模式
                self.master_flag = False
                self.text_edit.append('[指令已发送] 从臂（控制）：等待新的普通反馈；未发送使能或运动目标。')
            self.mode_requested = True
        finally:
            self.mode_switching = False
            self.render_status()

    def on_port_combobox_select(self):
        index = self.port_combobox.currentIndex()
        if not (0 <= index < len(self.port_matches)):
            return
        self.selected_port = index
        name, usb, active = self.port_matches[index]
        self.name_edit.setPlainText(name)
        self.is_activated = active == 'True'
        if self.connected_port != name:
            if self.piper is not None:
                if not self.release_connection('切换 CAN 接口'):
                    return
            if self.is_activated:
                self.create_piper_interface(name, False)
        self.update_ui_states()

    def cancel_process(self):
        if self.process is not None and self.process.state() != QProcess.NotRunning:
            self.process.terminate()
            self.text_edit.append('[提示] 已请求取消 CAN 后台任务。')
        else:
            self.text_edit.append('[提示] 当前没有可取消的后台进程。')

    def closeEvent(self, event):
        self.status_timer.stop()
        self.read_timer.stop()
        self.read_dialog.close()
        self.release_connection('关闭软件连接')
        if self.process is not None:
            self.process.terminate()
            if not self.process.waitForFinished(500):
                self.process.kill()
                self.process.waitForFinished(500)
        self.release_activation_leases()
        event.accept()

# 运行程序的入口函数
def main():
    if '--self-test' in sys.argv:
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    app = QApplication(sys.argv)
    translator = QTranslator(app)
    if (translator.load(str(resource_path('translations/qtbase_zh_CN.qm'))) or
            translator.load('qtbase_zh_CN', QLibraryInfo.location(QLibraryInfo.TranslationsPath))):
        app.installTranslator(translator)
    window = MainWindow()
    if '--self-test' in sys.argv:
        from scripts.bundle_checks import check_bundle
        return check_bundle(app, window)
    window.show()
    sys.exit(app.exec_())

if __name__ == '__main__':
    sys.exit(main())
