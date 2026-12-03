"""Run with QT_QPA_PLATFORM=offscreen python -m unittest discover -s tests -v.
All SDK writes and process execution are faked; no CAN interface is opened.
"""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import tempfile
import math
import time
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch
from PyQt5.QtWidgets import QApplication, QPushButton, QMessageBox
from scripts.runtime_status import FeedbackMonitor, ActionTracker
from scripts.log_view import LogView
from scripts.app_resources import resource_path, system_environment
from piper_ui import MainWindow


def sdk_fixture():
    flags = NS(driver_enable_status=True, voltage_too_low=False, motor_overheating=False,
               driver_overcurrent=False, driver_overheating=False, sensor_status=False, driver_error_status=False)
    sdk = NS()
    sdk.status = NS(time_stamp=100.0, arm_status=NS(arm_status=0, err_code=0, ctrl_mode=1, motion_status=0))
    sdk.joints = NS(time_stamp=100.0, joint_state=NS(**{f'joint_{i}': 1000 * i for i in range(1, 7)}))
    sdk.motors = NS(time_stamp=100.0, **{f'motor_{i}': NS(can_id=0x260 + i, foc_status=flags) for i in range(1, 7)})
    sdk.gripper = NS(time_stamp=100.0, gripper_state=NS(grippers_val=40000, mode=0, foc_status=flags))
    sdk.teaching = NS(time_stamp=0.0, joint_ctrl=NS(**{f'joint_{i}': i * 1000 for i in range(1, 7)}))
    sdk.GetArmStatus = lambda: sdk.status
    sdk.GetArmJointMsgs = lambda: sdk.joints
    sdk.GetArmLowSpdInfoMsgs = lambda: sdk.motors
    sdk.GetArmGripperMsgs_V3 = lambda: sdk.gripper
    sdk.GetArmJointCtrl = lambda: sdk.teaching
    sdk.GetCanFps = lambda: 0.0
    sdk.connects, sdk.disconnects, sdk.writes = [], [], []
    sdk.ConnectPort = lambda *a, **k: sdk.connects.append((a, k))
    sdk.DisconnectPort = lambda *a, **k: sdk.disconnects.append((a, k))
    for method in ('EnableArm', 'DisableArm', 'GripperCtrl', 'GripperTeachingPendantParamConfig',
                   'MotionCtrl_1', 'MotionCtrl_2', 'JointCtrl', 'MasterSlaveConfig'):
        setattr(sdk, method, lambda *a, _method=method: sdk.writes.append((_method, a)))
    return sdk


def snap_fixture():
    return FeedbackMonitor().read(sdk_fixture(), now=0, wall=100)


class PackagingEnvironmentTests(unittest.TestCase):
    def test_helper_scripts_resolve_independently_of_working_directory(self):
        for name in ('can_activate.sh', 'find_all_can_port.sh'):
            self.assertTrue(resource_path(name).is_file())
            self.assertTrue(resource_path(name).is_absolute())

    def test_frozen_external_command_restores_system_library_path(self):
        with patch('sys.frozen', True, create=True), patch.dict(os.environ, {
                'LD_LIBRARY_PATH': '/bundle/_internal', 'LD_LIBRARY_PATH_ORIG': '/system/original',
                'QT_PLUGIN_PATH': '/bundle/qt', 'PYTHONPATH': '/developer/path', 'PATH': '/usr/bin'}, clear=True):
            env = system_environment()
            self.assertEqual(env['LD_LIBRARY_PATH'], '/system/original')
            self.assertEqual(env['PATH'], '/usr/bin')
            self.assertNotIn('QT_PLUGIN_PATH', env)
            self.assertNotIn('PYTHONPATH', env)
            self.assertEqual(os.environ['LD_LIBRARY_PATH'], '/bundle/_internal')

    def test_frozen_command_without_original_removes_bundle_path(self):
        with patch('sys.frozen', True, create=True), patch.dict(os.environ, {'LD_LIBRARY_PATH': '/bundle'}, clear=True):
            self.assertNotIn('LD_LIBRARY_PATH', system_environment())

    def test_source_command_preserves_environment(self):
        with patch('sys.frozen', False, create=True), patch.dict(os.environ, {'LD_LIBRARY_PATH': '/source/lib'}, clear=True):
            self.assertEqual(system_environment()['LD_LIBRARY_PATH'], '/source/lib')


class MonitorTests(unittest.TestCase):
    def test_master_control_stream_is_live_without_slave_feedback(self):
        sdk = sdk_fixture()
        for source in (sdk.status, sdk.joints, sdk.motors, sdk.gripper):
            source.time_stamp = 0
        sdk.teaching.time_stamp = 100
        snapshot = FeedbackMonitor().read(sdk, 0, 100)
        self.assertTrue(snapshot.connected)
        self.assertTrue(snapshot.teaching_connected)
        self.assertFalse(snapshot.feedback_connected)
        self.assertEqual(snapshot.teaching_joints, (1, 2, 3, 4, 5, 6))

    def test_feedback_to_teaching_transition_and_real_stream_timeout(self):
        sdk = sdk_fixture(); monitor = FeedbackMonitor()
        self.assertTrue(monitor.read(sdk, 0, 100).feedback_connected)
        sdk.teaching.time_stamp = 103
        snapshot = monitor.read(sdk, 3, 103)
        self.assertTrue(snapshot.connected)
        self.assertFalse(snapshot.feedback_connected)
        self.assertTrue(snapshot.teaching_connected)
        sdk.GetCanFps = lambda: 2300
        self.assertFalse(monitor.read(sdk, 6, 106).connected)

    def test_reconnect_ignores_cached_master_control_frames(self):
        sdk = sdk_fixture(); sdk.teaching.time_stamp = 100
        monitor = FeedbackMonitor(); monitor.prime(sdk)
        self.assertFalse(monitor.read(sdk, 0, 100).connected)
        sdk.teaching.time_stamp = 100.1
        snapshot = monitor.read(sdk, .1, 100.1)
        self.assertTrue(snapshot.teaching_connected)
        self.assertFalse(snapshot.feedback_connected)

    def test_zero_fps_does_not_mean_disconnect(self):
        snapshot = snap_fixture()
        self.assertEqual(snapshot.fps, 0)
        self.assertTrue(snapshot.connected)

    def test_timeout_and_recovery_with_advancing_timestamps(self):
        sdk = sdk_fixture(); monitor = FeedbackMonitor()
        self.assertTrue(monitor.read(sdk, 0, 100).connected)
        self.assertTrue(monitor.read(sdk, 1.9, 101.9).connected)
        self.assertFalse(monitor.read(sdk, 2.1, 102.1).connected)
        sdk.status.time_stamp = sdk.joints.time_stamp = 103
        self.assertTrue(monitor.read(sdk, 3, 103).connected)

    def test_positive_fps_cannot_hide_frozen_status(self):
        sdk = sdk_fixture(); sdk.GetCanFps = lambda: 2300
        monitor = FeedbackMonitor(); monitor.read(sdk, 0, 100)
        sdk.joints.time_stamp = 103
        self.assertFalse(monitor.read(sdk, 3, 103).connected)

    def test_zero_or_stale_startup_cache_is_not_live(self):
        sdk = sdk_fixture()
        self.assertFalse(FeedbackMonitor().read(sdk, 0, 200).connected)
        sdk.status.time_stamp = 0
        self.assertFalse(FeedbackMonitor().read(sdk, 0, 100).connected)

    def test_all_six_motor_reports_required(self):
        sdk = sdk_fixture(); sdk.motors.motor_6.can_id = 0
        self.assertFalse(FeedbackMonitor().read(sdk, 0, 100).fresh['motors'])

    def test_reconnect_requires_new_frames_even_if_cache_is_recent(self):
        sdk = sdk_fixture(); monitor = FeedbackMonitor()
        monitor.prime(sdk)
        self.assertFalse(monitor.read(sdk, 0, 100).connected)
        sdk.status.time_stamp = sdk.joints.time_stamp = 100.1
        self.assertTrue(monitor.read(sdk, .1, 100.1).connected)


class ActionTests(unittest.TestCase):
    def setUp(self):
        self.lines = []; self.now = 0
        self.tracker = ActionTracker(self.lines.append, clock=lambda: self.now)
        self.snap = snap_fixture()

    def observe(self, **changes):
        self.now += .1
        self.snap = replace(self.snap, stamps={k: v + 1 for k, v in self.snap.stamps.items()}, **changes)
        self.tracker.update(self.snap)

    def test_reach_flag_without_matching_position_is_not_complete(self):
        self.tracker.start('joints', '回零', 'joints', (0,) * 6, self.snap)
        for _ in range(5): self.observe()
        self.assertIn('joints', self.tracker.pending)
        self.assertFalse(any('动作已完成' in line for line in self.lines))

    def test_only_three_new_matching_observations_complete(self):
        self.tracker.start('joints', '目标', 'joints', self.snap.joints, self.snap)
        for _ in range(6): self.tracker.update(self.snap)
        self.assertEqual(self.tracker.pending['joints']['count'], 0)
        self.observe(); self.observe()
        self.assertIn('joints', self.tracker.pending)
        self.observe()
        self.assertNotIn('joints', self.tracker.pending)
        self.assertIn('动作已完成', self.lines[-1])

    def test_stale_feedback_cannot_complete(self):
        self.tracker.start('joints', '目标', 'joints', self.snap.joints, self.snap)
        for _ in range(4): self.observe(fresh={k: False for k in self.snap.fresh})
        self.assertIn('joints', self.tracker.pending)

    def test_estop_or_fault_cannot_complete_motion(self):
        for changes in ({'arm_status': 1}, {'error': 1}, {'motion_status': 1}, {'control_mode': 0}):
            self.tracker.start('joints', '目标', 'joints', self.snap.joints, self.snap)
            for _ in range(4): self.observe(**changes)
            self.assertIn('joints', self.tracker.pending)
            self.snap = snap_fixture()

    def test_timeout_contains_actual_target_and_signed_error(self):
        self.tracker.start('joints', '回零', 'joints', (0,) * 6, self.snap)
        self.now = 11; self.tracker.update(self.snap)
        self.assertIn('超时未确认', self.lines[-1])
        self.assertIn('实际 [1.0, 2.0, 3.0, 4.0, 5.0, 6.0]', self.lines[-1])
        self.assertIn('[-1.0, -2.0, -3.0, -4.0, -5.0, -6.0]', self.lines[-1])

    def test_timeout_explicitly_marks_stale_position(self):
        self.tracker.start('gripper', '夹爪', 'gripper', (50,), self.snap)
        self.now = 11
        self.tracker.update(replace(self.snap, fresh={k: False for k in self.snap.fresh}))
        self.assertIn('反馈已过期', self.lines[-1])
        self.assertIn('[10.0]mm', self.lines[-1])

    def test_gripper_angle_mode_is_not_mm(self):
        self.tracker.start('gripper', '夹爪', 'gripper', (40,), self.snap)
        for _ in range(4): self.observe(gripper_mode=1)
        self.now = 11; self.tracker.update(self.snap)
        self.assertIn('角度模式', self.lines[-1])
        self.assertIn('误差不可用', self.lines[-1])

    def test_gripper_disabled_or_fault_cannot_complete(self):
        for changes in ({'gripper_enabled': False}, {'gripper_fault': True}):
            self.tracker.start('gripper', '夹爪', 'gripper', (40,), self.snap)
            for _ in range(4): self.observe(**changes)
            self.assertIn('gripper', self.tracker.pending)
            self.snap = snap_fixture()

    def test_gripper_and_enable_confirmation(self):
        for key, target in (('gripper', (40,)), ('enabled', (1,)), ('arm_status', (0,))):
            self.tracker.start(key, key, key, target, self.snap)
        for _ in range(3): self.observe()
        self.assertFalse(self.tracker.pending)

    def test_latest_slider_target_replaces_previous(self):
        self.tracker.start('joints', '旧目标', 'joints', (0,) * 6, self.snap, stream=True)
        self.tracker.start('joints', '新目标', 'joints', self.snap.joints, self.snap, stream=True)
        for _ in range(3): self.observe()
        self.assertIn('新目标', self.lines[-1])
        self.assertFalse(any('动作已完成] 旧目标' in line for line in self.lines))

    def test_cancel_is_not_completion(self):
        self.tracker.start('joints', '目标', 'joints', self.snap.joints, self.snap)
        self.tracker.cancel_all('手动重连')
        self.assertIn('未确认完成', self.lines[-1])
        self.assertFalse(self.tracker.pending)


class QtTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.sdk = sdk_fixture()
        self.sdk.status.time_stamp = self.sdk.joints.time_stamp = self.sdk.motors.time_stamp = self.sdk.gripper.time_stamp = time.time()
        self.factory = patch('piper_ui.C_PiperInterface_V3', return_value=self.sdk)
        self.factory.start()
        self.window = MainWindow()
        self.window.status_timer.stop()
        self.window.is_found = True
        self.window.port_matches = [['can0', '3-2.3:1.0', 'True']]
        self.window.port_combobox.blockSignals(True)
        self.window.port_combobox.addItem('can0')
        self.window.port_combobox.blockSignals(False)
        self.window.name_edit.setPlainText('can0')
        self.window.create_piper_interface('can0', False)
        for source in (self.sdk.status, self.sdk.joints, self.sdk.motors, self.sdk.gripper):
            source.time_stamp += .001
        self.window.poll_status()

    def tearDown(self):
        self.window.close()
        self.factory.stop()
        self.app.processEvents()

    def test_poll_never_reopens_or_disconnects_and_zero_fps_is_live(self):
        for _ in range(30): self.window.poll_status()
        self.assertEqual(len(self.sdk.connects), 1)
        self.assertEqual(len(self.sdk.disconnects), 0)
        self.assertEqual(self.window.connection_badge.text(), '已连接')
        self.assertFalse(self.sdk.writes)

    def test_gripper_stroke_defaults_to_100_and_applies_on_confirmation(self):
        self.assertEqual(self.window.gripper_combobox.currentText(), '100')
        self.assertEqual(self.window.gripper_slider.maximum(), 70)
        self.window.confirm_gripper_teaching_pendant_param_config()
        self.assertEqual(self.window.gripper_slider.maximum(), 100)
        self.assertIn(('GripperTeachingPendantParamConfig', (100, 100)), self.sdk.writes)

    def enter_master(self):
        with patch('piper_ui.QMessageBox.question', return_value=QMessageBox.Yes), patch('piper_ui.time.sleep'):
            self.window.arm_combobox.setCurrentIndex(1)

    def test_enter_master_recognizes_control_stream_without_reopening_can(self):
        self.enter_master()
        self.assertEqual(self.sdk.writes, [('MotionCtrl_1', (2, 0, 0)), ('MasterSlaveConfig', (0xFA, 0, 0, 0))])
        self.sdk.teaching.time_stamp = time.time()
        self.window.poll_status()
        self.assertTrue(self.window.master_flag)
        self.assertEqual(self.window.connection_badge.text(), '已连接')
        self.assertEqual(self.window.arm_badge.text(), '示教输出')
        self.assertEqual(self.window.enable_badge.text(), '使能未知')
        self.assertTrue(self.window.arm_combobox.isEnabled())
        self.assertFalse(self.window.button_enable.isEnabled())
        self.assertFalse(self.window.joint_control_window.isEnabled())
        self.assertTrue(self.window.button_start_print.isEnabled())
        self.assertIn('主臂示教输出', self.window.read_joint_status())
        self.assertIn('状态未知', self.window.read_piper_status())
        self.assertEqual(len(self.sdk.connects), 1)
        self.assertFalse(self.sdk.disconnects)

    def test_can_switch_back_to_slave_even_when_all_data_stops(self):
        self.enter_master()
        self.window.connect_started = 0
        self.window.poll_status()
        self.assertEqual(self.window.connection_badge.text(), '数据中断')
        self.assertTrue(self.window.arm_combobox.isEnabled())
        self.sdk.writes.clear()
        with patch('piper_ui.QMessageBox.question', return_value=QMessageBox.Yes), patch('piper_ui.time.sleep') as pause:
            self.window.arm_combobox.setCurrentIndex(0)
        self.assertEqual(self.sdk.writes, [('MasterSlaveConfig', (0xFC, 0, 0, 0)),
                                           ('MotionCtrl_1', (2, 0, 0)), ('MotionCtrl_2', (1, 1, 100, 0))])
        self.assertEqual([call.args[0] for call in pause.call_args_list], [.3, .6])
        self.assertFalse(self.window.master_flag)
        self.assertFalse(self.sdk.disconnects)

    def test_detect_existing_master_stream_without_sending_role_commands(self):
        self.window.monitor.seen = {k: (v, -100) for k, (v, _) in self.window.monitor.seen.items()}
        self.sdk.teaching.time_stamp = time.time()
        self.window.poll_status()
        self.assertTrue(self.window.master_flag)
        self.assertEqual(self.window.arm_combobox.currentIndex(), 1)
        self.assertEqual(self.window.arm_badge.text(), '示教输出')
        self.assertFalse(self.sdk.writes)

    def test_external_switch_back_to_slave_reenables_ui_from_fresh_can_feedback(self):
        self.enter_master()
        self.assertTrue(self.window.master_flag)
        self.sdk.writes.clear()
        self.sdk.status.arm_status.ctrl_mode = 1
        for source in (self.sdk.status, self.sdk.joints, self.sdk.motors, self.sdk.gripper):
            source.time_stamp += 1

        self.window.poll_status()

        self.assertFalse(self.window.master_flag)
        self.assertFalse(self.window.mode_requested)
        self.assertEqual(self.window.arm_combobox.currentIndex(), 0)
        self.assertTrue(self.window.joint_control_window.isEnabled())
        self.assertIn('角色已切换', self.window.text_edit.toPlainText())
        self.assertFalse(self.sdk.writes)

    def test_cancel_role_switch_restores_selection_and_sends_nothing(self):
        self.window.flag = 1
        with patch('piper_ui.QMessageBox.question', return_value=QMessageBox.No):
            self.window.arm_combobox.setCurrentIndex(1)
        self.assertFalse(self.window.master_flag)
        self.assertEqual(self.window.arm_combobox.currentIndex(), 0)
        self.assertFalse(self.sdk.writes)
        self.enter_master()
        self.sdk.writes.clear()
        with patch('piper_ui.QMessageBox.question', return_value=QMessageBox.No):
            self.window.arm_combobox.setCurrentIndex(0)
        self.assertTrue(self.window.master_flag)
        self.assertEqual(self.window.arm_combobox.currentIndex(), 1)
        self.assertFalse(self.sdk.writes)

    def test_failed_role_switch_leaves_selection_usable(self):
        def fail(*args):
            raise OSError('role write failed')
        self.sdk.MasterSlaveConfig = fail
        self.enter_master()
        self.assertFalse(self.window.mode_switching)
        self.assertTrue(self.window.arm_combobox.isEnabled())
        self.assertEqual(self.window.arm_combobox.currentIndex(), 0)
        self.assertIn('指令发送失败', self.window.text_edit.toPlainText())
        self.assertFalse(self.sdk.disconnects)

    def test_failed_prime_does_not_leave_mode_switch_locked(self):
        def fail():
            raise OSError('role cache read failed')
        self.sdk.GetArmJointCtrl = fail
        self.enter_master()
        self.assertFalse(self.window.mode_switching)
        self.assertTrue(self.window.arm_combobox.isEnabled())
        self.assertFalse(self.sdk.writes)

    def test_timeout_disables_motion_keeps_receive_and_recovers(self):
        self.window.connect_started = 0
        self.window.monitor.seen = {k: (v, -100) for k, (v, _) in self.window.monitor.seen.items()}
        self.window.poll_status()
        self.assertEqual(self.window.connection_badge.text(), '数据中断')
        self.assertFalse(self.window.joint_control_window.isEnabled())
        self.assertEqual(self.window.enable_badge.text(), '使能未知')
        self.assertEqual(len(self.sdk.disconnects), 0)
        for source in (self.sdk.status, self.sdk.joints, self.sdk.motors, self.sdk.gripper): source.time_stamp += 1
        self.window.poll_status()
        self.assertEqual(self.window.connection_badge.text(), '已连接')
        self.assertEqual(len(self.sdk.connects), 1)

    def test_badges_estop_partial_enable_and_errors(self):
        self.sdk.status.arm_status.arm_status = 1
        self.window.poll_status()
        self.assertEqual(self.window.arm_badge.text(), '急停')
        self.assertFalse(self.window.joint_control_window.isEnabled())
        self.sdk.motors.motor_6 = NS(can_id=0x266, foc_status=NS(driver_enable_status=False))
        self.window.poll_status()
        self.assertEqual(self.window.enable_badge.text(), '部分使能 5/6')

    def test_same_port_discovery_does_not_reconnect(self):
        self.window.apply_discovery('接口名称: can0\n端口号: 3-2.3:1.0\n是否已激活: True\n')
        self.assertEqual(len(self.sdk.connects), 1)
        self.assertFalse(self.sdk.disconnects)

    def test_manual_reconnect_exactly_once(self):
        self.window.button_reconnect.click()
        self.assertEqual(len(self.sdk.disconnects), 1)
        self.assertEqual(len(self.sdk.connects), 2)
        self.assertFalse(self.sdk.writes)
        self.assertEqual(self.window.connection_badge.text(), '等待反馈')

    def test_second_window_cannot_open_an_owned_port(self):
        other = MainWindow()
        other.status_timer.stop()
        try:
            other.create_piper_interface('can0', False)
            self.assertIsNone(other.piper)
            self.assertIn('占用', other.text_edit.toPlainText())
            self.assertEqual(len(self.sdk.connects), 1)
            self.assertFalse(self.sdk.writes)
        finally:
            other.close()

    def test_forward_dialog_releases_manual_connection_without_writes(self):
        with patch('piper_ui.ForwardDialog') as dialog:
            self.window.open_forwarding()
            dialog.return_value.exec_.assert_called_once()
        self.assertIsNone(self.window.piper)
        self.assertIsNone(self.window.port_lease)
        self.assertEqual(len(self.sdk.disconnects), 1)
        self.assertFalse(self.sdk.writes)

    def test_activation_cannot_rename_a_port_owned_by_forwarder(self):
        from scripts.port_lease import PortLease
        lease = PortLease('can1')
        try:
            self.window.password = 'unit-test-only'
            self.window.name_edit.setPlainText('can1')
            with patch.object(self.window, 'start_can_process') as start:
                self.window.run_activatecan()
                self.assertFalse(start.called)
            self.assertIn('占用', self.window.text_edit.toPlainText())
            self.assertFalse(self.window.activation_leases)
        finally:
            lease.close()

    def test_activation_waits_for_script_success_before_connecting(self):
        self.window.password = 'unit-test-only'
        with patch.object(self.window, 'start_can_process') as start:
            self.window.run_activatecan()
            self.assertEqual(len(self.sdk.connects), 1)
            self.assertIsNone(self.window.piper)
            callback = start.call_args.args[2]
            callback('activation done')
            self.assertEqual(len(self.sdk.connects), 2)

    def test_discovery_and_reconnect_do_nothing_during_process(self):
        with patch.object(self.window, 'start_can_process') as start:
            self.window.process = NS()
            self.window.run_findcan()
            self.window.reconnect_can()
            self.assertFalse(start.called)
            self.assertEqual(len(self.sdk.connects), 1)
            self.window.process = None

    def test_receiver_must_exit_before_reconnect(self):
        receiver = NS(is_alive=lambda: True, join=lambda **kwargs: None)
        self.sdk._can_deal_th = receiver
        self.window.reconnect_can()
        self.assertEqual(len(self.sdk.connects), 1)
        self.assertIn('旧接收线程尚未退出', self.window.text_edit.toPlainText())
        del self.sdk._can_deal_th

    def test_joint_slider_remains_immediate(self):
        self.window.joint_control_window.sliders[0].setValue(100)
        self.assertEqual([name for name, _ in self.sdk.writes], ['MotionCtrl_2', 'JointCtrl'])
        self.assertIn('joints', self.window.actions.pending)
        self.assertIn('指令已发送', self.window.text_edit.toPlainText())

    def test_home_resets_all_slider_targets_without_extra_commands(self):
        panel = self.window.joint_control_window
        for slider, value in zip(panel.sliders, (100, 200, -300, 400, 500, -600)):
            slider.setValue(value)
        self.sdk.writes.clear()
        self.window.button_go_zero.click()
        self.assertEqual(self.sdk.writes, [
            ('MotionCtrl_2', (1, 1, 100, 0)), ('JointCtrl', (0, 0, 0, 0, 0, 0))])
        self.assertEqual([slider.value() for slider in panel.sliders], [0] * 6)
        self.assertTrue(all('0.000°' in label.text() for label in panel.value_labels))
        self.assertEqual(self.window.actions.pending['joints']['target'], (0,) * 6)

    def test_single_slider_after_home_does_not_resend_other_old_targets(self):
        panel = self.window.joint_control_window
        for slider, value in zip(panel.sliders, (100, 200, -300, 400, 500, -600)):
            slider.setValue(value)
        self.window.button_go_zero.click()
        self.sdk.writes.clear()
        panel.sliders[3].setValue(100)
        self.assertEqual(self.sdk.writes, [
            ('MotionCtrl_2', (1, 1, 50, 0)), ('JointCtrl', (0, 0, 0, 100, 0, 0))])

    def test_degree_default_sends_correct_sdk_units(self):
        panel = self.window.joint_control_window
        self.assertEqual(panel.unit_combo.currentData(), 'deg')
        self.assertEqual(panel.sliders[0].singleStep(), 1000)
        panel.sliders[0].setValue(90000)
        self.assertEqual(self.sdk.writes[-1], ('JointCtrl', (90000, 0, 0, 0, 0, 0)))
        self.assertIn('90.000°', panel.value_labels[0].text())

    def test_unit_switch_only_changes_display_and_preserves_exact_targets(self):
        panel = self.window.joint_control_window
        targets = (12345, 23456, -34567, 45678, 34567, -56789)
        for slider, target in zip(panel.sliders, targets):
            slider.setValue(target)
        self.sdk.writes.clear()
        for _ in range(30):
            panel.unit_combo.setCurrentIndex(1)
            self.assertEqual(panel._targets_mdeg, list(targets))
            self.assertIn(' rad', panel.value_labels[0].text())
            self.assertEqual(panel.sliders[0].value(), round(math.radians(targets[0] / 1000) * 1_000_000))
            panel.unit_combo.setCurrentIndex(0)
            self.assertEqual([slider.value() for slider in panel.sliders], list(targets))
        self.assertFalse(self.sdk.writes)

    def test_radian_slider_sends_correct_target(self):
        panel = self.window.joint_control_window
        panel.unit_combo.setCurrentIndex(1)
        self.assertFalse(self.sdk.writes)
        panel.sliders[0].setValue(round(math.pi / 2 * 1_000_000))
        self.assertEqual(self.sdk.writes, [
            ('MotionCtrl_2', (1, 1, 50, 0)), ('JointCtrl', (90000, 0, 0, 0, 0, 0))])
        self.assertIn('1.571 rad', panel.value_labels[0].text())

    def test_radian_edit_preserves_other_axes_after_unit_conversion(self):
        panel = self.window.joint_control_window
        targets = [12345, 23456, -34567, 45678, 34567, -56789]
        for slider, target in zip(panel.sliders, targets):
            slider.setValue(target)
        self.sdk.writes.clear()
        panel.unit_combo.setCurrentIndex(1)
        panel.sliders[3].setValue(150000)
        targets[3] = round(math.degrees(.15) * 1000)
        self.assertEqual(self.sdk.writes[-1], ('JointCtrl', tuple(targets)))
        self.assertEqual(len(self.sdk.writes), 2)
        panel.unit_combo.setCurrentIndex(0)
        self.assertEqual([slider.value() for slider in panel.sliders], targets)
        self.assertEqual(len(self.sdk.writes), 2)

    def test_home_in_radian_mode_resets_without_extra_commands(self):
        panel = self.window.joint_control_window
        panel.unit_combo.setCurrentIndex(1)
        for slider, value in zip(panel.sliders, (100000, 200000, -300000, 400000, 500000, -600000)):
            slider.setValue(value)
        self.sdk.writes.clear()
        self.window.button_go_zero.click()
        self.assertEqual(self.sdk.writes, [
            ('MotionCtrl_2', (1, 1, 100, 0)), ('JointCtrl', (0, 0, 0, 0, 0, 0))])
        self.assertTrue(all('0.000 rad' in label.text() for label in panel.value_labels))
        panel.unit_combo.setCurrentIndex(0)
        self.assertEqual([slider.value() for slider in panel.sliders], [0] * 6)
        self.assertEqual(len(self.sdk.writes), 2)

    def test_random_position_has_same_physical_bounds_in_both_units(self):
        panel = self.window.joint_control_window
        with patch('scripts.joint_control_window.random.randint', side_effect=lambda low, high: (low + high) // 2):
            panel.random_button.click()
            degree_command = self.sdk.writes[-1]
            self.assertEqual(len(self.sdk.writes), 2)
            panel.unit_combo.setCurrentIndex(1)
            self.sdk.writes.clear()
            panel.random_button.click()
            self.assertEqual(self.sdk.writes[-1], degree_command)
            self.assertEqual(len(self.sdk.writes), 2)

    def test_unit_switch_preserves_joint_limits(self):
        panel = self.window.joint_control_window
        degree_limits = [(slider.minimum(), slider.maximum()) for slider in panel.sliders]
        panel.unit_combo.setCurrentIndex(1)
        for slider, (low, high) in zip(panel.sliders, degree_limits):
            self.assertEqual(slider.minimum(), round(math.radians(low / 1000) * 1_000_000))
            self.assertEqual(slider.maximum(), round(math.radians(high / 1000) * 1_000_000))
        panel.unit_combo.setCurrentIndex(0)
        self.assertEqual([(slider.minimum(), slider.maximum()) for slider in panel.sliders], degree_limits)
        self.assertFalse(self.sdk.writes)

    def test_failed_home_does_not_reset_targets_or_claim_home_started(self):
        panel = self.window.joint_control_window
        panel.sliders[0].setValue(100)
        targets = [slider.value() for slider in panel.sliders]
        self.window.actions.cancel_all('test setup')
        def fail(*args):
            raise OSError('home send failed')
        self.sdk.JointCtrl = fail
        self.window.button_go_zero.click()
        self.assertEqual([slider.value() for slider in panel.sliders], targets)
        self.assertNotIn('joints', self.window.actions.pending)
        self.assertIn('指令发送失败', self.window.text_edit.toPlainText())

    def test_joint_panel_is_embedded_and_has_no_duplicate_zero_button(self):
        panel = self.window.joint_control_window
        self.assertIs(panel.parentWidget(), self.window.joint_control_frame)
        self.assertFalse(panel.isWindow())
        self.assertFalse(any('回零' in button.text() for button in panel.findChildren(QPushButton)))
        self.assertEqual(self.window.button_go_zero.text(), '机械臂回零')

    def test_read_menu_opens_without_sending_commands(self):
        self.window.button_read_info.click()
        self.assertTrue(self.window.read_dialog.isVisible())
        self.assertTrue(self.window.read_dialog.isAncestorOf(self.window.read_frame))
        self.assertFalse(self.sdk.writes)
        back = next(b for b in self.window.read_dialog.findChildren(QPushButton) if b.text() == '返回主界面')
        back.click()
        self.assertFalse(self.window.read_dialog.isVisible())

    def test_reconnect_keeps_panel_in_layout_without_sending_zero(self):
        panel = self.window.joint_control_window
        self.window.reconnect_can()
        self.assertIs(self.window.joint_control_window, panel)
        self.assertIs(panel.parentWidget(), self.window.joint_control_frame)
        self.assertIs(panel.piper, self.sdk)
        self.assertFalse(panel.isEnabled())
        self.assertFalse(self.sdk.writes)

    def test_enable_button_sends_and_waits_for_confirmation(self):
        self.window.button_enable.click()
        self.assertIn(('EnableArm', (7,)), self.sdk.writes)
        self.assertIn('enable', self.window.actions.pending)
        self.assertNotIn('动作已完成', self.window.text_edit.toPlainText())

    def test_write_failure_is_logged_without_completion(self):
        def fail(*args): raise OSError('write test failed')
        self.sdk.EnableArm = fail
        self.window.button_enable.click()
        self.assertIn('指令发送失败', self.window.text_edit.toPlainText())
        self.assertNotIn('enable', self.window.actions.pending)

    def test_log_pause_clear_export_keeps_receiving(self):
        editor = LogView(); editor.resize(300, 100); editor.show()
        toolbar = editor.toolbar(self.window)
        for i in range(100): editor.append(f'行{i}')
        pause = next(b for b in toolbar.findChildren(QPushButton) if b.text() == '暂停滚动')
        pause.click(); editor.verticalScrollBar().setValue(0)
        for i in range(10): editor.append(f'新增{i}')
        self.assertFalse(editor.follow)
        self.assertEqual(editor.verticalScrollBar().value(), 0)
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / '日志.txt'; editor.save_to(path)
            self.assertIn('新增9', path.read_text(encoding='utf-8'))
        pause.click(); self.assertTrue(editor.follow)
        clear = next(b for b in toolbar.findChildren(QPushButton) if b.text() == '清空')
        clear.click(); self.assertEqual(editor.toPlainText(), '')
        editor.close()

    def test_read_error_keeps_last_position_but_marks_it_stale(self):
        old = self.window.snapshot.joints
        def fail(): raise OSError('read test failed')
        self.sdk.GetArmStatus = fail
        self.window.poll_status()
        self.assertEqual(self.window.snapshot.joints, old)
        self.assertFalse(self.window.snapshot.connected)
        self.assertIn('反馈读取失败', self.window.text_edit.toPlainText())


class RealSdkOfflineTest(unittest.TestCase):
    def test_v3_master_control_frames_are_live_without_feedback(self):
        import can
        from piper_sdk import C_PiperInterface_V3
        sdk = C_PiperInterface_V3('ui-master-parser-test', judge_flag=False, can_auto_init=False, log_to_file=False)
        stamp = time.time()
        for aid, values in ((0x155, (1000, -2000)), (0x156, (3000, -4000)), (0x157, (5000, -6000))):
            data = b''.join(value.to_bytes(4, 'big', signed=True) for value in values)
            sdk.ParseCANFrame(can.Message(timestamp=stamp, arbitration_id=aid, is_extended_id=False, data=data))
        snapshot = FeedbackMonitor().read(sdk)
        self.assertTrue(snapshot.connected)
        self.assertFalse(snapshot.feedback_connected)
        self.assertTrue(snapshot.teaching_connected)
        self.assertEqual(snapshot.teaching_joints, (1, -2, 3, -4, 5, -6))
        self.assertIsNone(sdk.GetCanBus())

    def test_v3_parser_units_and_fields_without_bus(self):
        import can
        from piper_sdk import C_PiperInterface_V3
        sdk = C_PiperInterface_V3('ui-parser-test', judge_flag=False, can_auto_init=False, log_to_file=False)
        self.assertIsNone(sdk.GetCanBus())
        stamp = time.time()
        frames = {0x2A1: bytes([1, 0, 1, 0, 0, 0, 0, 0]),
                  0x2A5: (1000).to_bytes(4, 'big', signed=True) + (-2000).to_bytes(4, 'big', signed=True),
                  0x2A6: bytes(8), 0x2A7: bytes(8),
                  0x2A8: (40000).to_bytes(4, 'big') + bytes([0, 0, 0x40, 0])}
        for i in range(1, 7): frames[0x260 + i] = bytes([0, 230, 0, 30, 25, 0x40, 0, 0])
        for aid, data in frames.items(): sdk.ParseCANFrame(can.Message(timestamp=stamp, arbitration_id=aid, is_extended_id=False, data=data))
        snapshot = FeedbackMonitor().read(sdk)
        self.assertTrue(snapshot.connected)
        self.assertEqual(snapshot.joints[:2], (1.0, -2.0))
        self.assertEqual(snapshot.gripper, 40.0)
        self.assertTrue(snapshot.gripper_enabled)
        self.assertTrue(all(snapshot.enabled))
        self.assertTrue(snapshot.fresh['motors'])
        self.assertIsNone(sdk.GetCanBus())
