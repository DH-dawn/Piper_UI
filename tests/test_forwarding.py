"""Offline forwarding tests: real V3 parsing, fake buses, no hardware I/O."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from collections import deque
from dataclasses import replace
import struct
import threading
import time
import unittest
import uuid
from unittest.mock import patch

import can
from piper_sdk import C_PiperInterface_V3
from PyQt5.QtWidgets import QApplication

from scripts.forwarding import ForwardConfig, ForwardFault, ForwardState, ForwardWorker, JOINT_IDS
from scripts.forward_dialog import ForwardDialog
from scripts.port_lease import PortLease


LIMITS = ((-150000, 150000), (0, 179000), (-154000, 0),
          (-104000, 104000), (-69000, 69000), (-120000, 120000))
JOINTS = (1000, 2000, -3000, 4000, -5000, 6000)


def frame(aid, data, stamp=100.0):
    return can.Message(arbitration_id=aid, is_extended_id=False, data=data, timestamp=stamp)


def joint_frames(values=JOINTS, feedback=False, stamp=100.0):
    ids = (0x2A5, 0x2A6, 0x2A7) if feedback else JOINT_IDS
    return [frame(aid, struct.pack('>ii', *values[i * 2:i * 2 + 2]), stamp) for i, aid in enumerate(ids)]


def feedback_frames(stamp=100.0, enabled=True, status=0, gripper=False):
    frames = [frame(0x2A1, bytes((1, status, 1, 0, 0, 0, 0, 0)), stamp)]
    frames += joint_frames(feedback=True, stamp=stamp)
    frames += [frame(0x260 + i, bytes((0, 230, 0, 30, 25, 0x40 if enabled else 0, 0, 0)), stamp)
               for i in range(1, 7)]
    if gripper:
        frames.append(frame(0x2A8, struct.pack('>iHBB', 40000, 0, 0x40, 0), stamp))
    return frames


def offline_feedback():
    return C_PiperInterface_V3(f'test-forward-{uuid.uuid4().hex}', judge_flag=False,
                               can_auto_init=False, log_to_file=False)


class ForwardStateTests(unittest.TestCase):
    def setUp(self):
        self.config = ForwardConfig('can0', 'can1', LIMITS)
        self.feedback = offline_feedback()
        self.state = ForwardState(self.config, self.feedback)

    def populate(self, now=0, enabled=True, status=0):
        for message in joint_frames():
            self.state.receive(message, True, now, 100)
        for message in feedback_frames(enabled=enabled, status=status, gripper=self.config.gripper):
            self.state.receive(message, False, now, 100)
        if self.config.gripper:
            self.state.receive(frame(0x159, struct.pack('>iHBB', 40000, 2500, 3, 0)), True, now, 100)

    def test_real_parser_and_complete_joint_targets_without_opening_can(self):
        self.populate()
        self.assertEqual(self.state.targets(0), (JOINTS, None))
        self.assertIsNone(self.feedback.GetCanBus())

    def test_initial_cached_and_incomplete_source_never_sent(self):
        self.assertIsNone(self.state.targets(0))
        self.populate()
        del self.state.source[0x157]
        self.assertIsNone(self.state.targets(0))

    def test_partial_refresh_does_not_replay_previous_pair(self):
        self.populate()
        self.state.mark_sent(0, JOINTS, None)
        self.assertIsNone(self.state.targets(.01))
        for message in joint_frames()[:2]:
            self.state.receive(message, True, .02, 100)
        self.assertIsNone(self.state.targets(.02))
        self.state.receive(joint_frames()[2], True, .02, 100)
        self.assertEqual(self.state.targets(.02), (JOINTS, None))

    def test_missing_one_joint_frame_stops_despite_other_live_frames(self):
        self.populate()
        self.state.mark_sent(0, JOINTS, None)
        for message in feedback_frames():
            self.state.receive(message, False, .21, 100)
        for message in joint_frames()[:2]:
            self.state.receive(message, True, .21, 100)
        with self.assertRaisesRegex(ForwardFault, '未完整更新'):
            self.state.targets(.21)

    def test_each_follower_motor_feedback_is_required(self):
        self.populate()
        del self.state.target_stamps[0x266]
        self.assertIsNone(self.state.targets(0))

    def test_disabled_or_faulted_follower_is_rejected(self):
        for enabled, status in ((False, 0), (True, 1), (True, 7)):
            with self.subTest(enabled=enabled, status=status):
                self.populate(enabled=enabled, status=status)
                with self.assertRaises(ForwardFault):
                    self.state.targets(0)

    def test_motor_fault_stops_even_if_overall_status_is_still_normal(self):
        self.populate()
        self.state.receive(frame(0x263, bytes((0, 230, 0, 30, 25, 0x41, 0, 0))), False, 0, 100)
        with self.assertRaisesRegex(ForwardFault, '关节 3 驱动反馈异常'):
            self.state.targets(0)

    def test_initial_alignment_and_absolute_limits(self):
        self.populate()
        for first in (5000, 151000):
            for message in joint_frames((first, *JOINTS[1:])):
                self.state.receive(message, True, .01, 100)
            with self.assertRaises(ForwardFault):
                self.state.targets(.01)

    def test_target_jump_stops_instead_of_clamping_or_replaying(self):
        self.populate()
        self.state.mark_sent(0, JOINTS, None)
        for message in joint_frames((2000, *JOINTS[1:])):
            self.state.receive(message, True, .02, 100)
        with self.assertRaisesRegex(ForwardFault, '30°/s'):
            self.state.targets(.02)

    def test_old_invalid_and_conflicting_frames_are_rejected(self):
        messages = [(frame(0x155, bytes(8), 99), True),
                    (frame(0x155, bytes(4)), True),
                    (frame(0x155, bytes(8)), False),
                    (frame(0x150, bytes(8)), True),
                    (can.Message(is_error_frame=True), True)]
        for message, leader in messages:
            with self.subTest(message=message, leader=leader):
                with self.assertRaises(ForwardFault):
                    self.state.receive(message, leader, 0, 100)

    def test_master_mode_enable_and_calibration_are_not_forwarded(self):
        for aid in (0x151, 0x470, 0x471, 0x475):
            self.state.receive(frame(aid, bytes(8)), True, 0, 100)
        self.assertFalse(self.state.source)

    def test_optional_gripper_caps_effort_without_clear_or_zero(self):
        self.config = replace(self.config, gripper=True)
        self.state = ForwardState(self.config, self.feedback)
        self.populate()
        self.assertEqual(self.state.targets(0), (JOINTS, (40000, 1000)))
        for width, code, zero in ((40000, 3, 0xAE), (40000, 5, 0), (101000, 1, 0), (40000, 0, 0)):
            self.state.receive(frame(0x159, struct.pack('>iHBB', width, 1000, code, zero)), True, 0, 100)
            with self.assertRaises(ForwardFault):
                self.state.targets(0)


class FakeBus:
    def __init__(self, messages=(), on_send=None):
        self.messages = deque(messages)
        self.sent = []
        self.on_send = on_send

    def recv(self, timeout=0):
        return self.messages.popleft() if self.messages else None

    def send(self, message, timeout):
        self.sent.append(message)
        if self.on_send is not None:
            self.on_send(message)


class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.worker = ForwardWorker(ForwardConfig('can0', 'can1', LIMITS))

    def test_stop_after_full_target_sends_estop_and_receives_ack(self):
        source = FakeBus(joint_frames(stamp=time.time()))
        def on_send(message):
            if message.arbitration_id == 0x157:
                self.worker.request_stop()
            if message.arbitration_id == 0x150:
                target.messages.append(frame(0x2A1, bytes((1, 1, 1, 0, 0, 0, 0, 0)), time.time()))
        target = FakeBus(feedback_frames(stamp=time.time()), on_send)
        self.worker.run_buses(source, target)
        self.assertEqual([msg.arbitration_id for msg in target.sent], [0x151, *JOINT_IDS, 0x150])
        self.assertEqual(bytes(target.sent[0].data), bytes((1, 1, 20, 0, 0, 0, 0, 0)))
        self.assertFalse(source.sent)

    def test_partial_send_failure_still_attempts_estop(self):
        source = FakeBus(joint_frames(stamp=time.time()))
        def on_send(message):
            if message.arbitration_id == 0x156:
                raise can.CanOperationError('fake bus failure')
            if message.arbitration_id == 0x150:
                target.messages.append(frame(0x2A1, bytes((1, 1, 1, 0, 0, 0, 0, 0)), time.time()))
        target = FakeBus(feedback_frames(stamp=time.time()), on_send)
        with self.assertRaises(can.CanOperationError):
            self.worker.run_buses(source, target)
        self.assertEqual(target.sent[-1].arbitration_id, 0x150)

    def test_cancel_before_start_never_sends(self):
        self.worker.request_stop()
        source, target = FakeBus(), FakeBus()
        self.worker.run_buses(source, target)
        self.assertFalse(source.sent or target.sent)

    def test_busy_second_port_prevents_bus_open_and_releases_first_port(self):
        lease = PortLease('can1')
        try:
            with patch('scripts.forwarding.can.Bus') as bus:
                self.worker.run()
                self.assertFalse(bus.called)
            first = PortLease('can0')
            first.close()
        finally:
            lease.close()

    def test_gripper_output_is_width_only_without_zero_or_clear_flags(self):
        self.worker = ForwardWorker(replace(self.worker.config, gripper=True))
        source = FakeBus([*joint_frames(stamp=time.time()),
                          frame(0x159, struct.pack('>iHBB', 40000, 2500, 3, 0), time.time())])
        def on_send(message):
            if message.arbitration_id == 0x159:
                self.worker.request_stop()
            if message.arbitration_id == 0x150:
                target.messages.append(frame(0x2A1, bytes((1, 1, 1, 0, 0, 0, 0, 0)), time.time()))
        target = FakeBus(feedback_frames(stamp=time.time(), gripper=True), on_send)
        self.worker.run_buses(source, target)
        grip = [message for message in target.sent if message.arbitration_id == 0x159]
        self.assertEqual(len(grip), 1)
        self.assertEqual(struct.unpack('>iHBB', grip[0].data), (40000, 1000, 1, 0))

    def test_stop_write_failure_is_reported(self):
        def fail(message):
            raise can.CanOperationError('fake stop failure')
        target = FakeBus(on_send=fail)
        messages = []
        self.worker.report.connect(messages.append)
        self.worker.stop_follower(target)
        self.assertTrue(any('停止发送失败' in msg for msg in messages))

    def test_virtual_bus_stream_and_source_dropout_stop(self):
        """Use python-can's in-memory buses; never open SocketCAN or a real arm."""
        leader_channel, follower_channel = uuid.uuid4().hex, uuid.uuid4().hex
        leader_robot = can.Bus(interface='virtual', channel=leader_channel)
        leader_bridge = can.Bus(interface='virtual', channel=leader_channel)
        follower_robot = can.Bus(interface='virtual', channel=follower_channel)
        follower_bridge = can.Bus(interface='virtual', channel=follower_channel)
        stop_device = threading.Event()
        commands = []
        failures = []
        def simulate_devices():
            began = time.monotonic()
            while not stop_device.is_set():
                # Keep follower feedback alive after deliberately stopping leader data.
                if time.monotonic() - began < .12:
                    for message in joint_frames():
                        leader_robot.send(message)
                for message in feedback_frames():
                    follower_robot.send(message)
                while True:
                    message = follower_robot.recv(timeout=0)
                    if message is None:
                        break
                    commands.append(message)
                    if message.arbitration_id == 0x150:
                        follower_robot.send(frame(0x2A1, bytes((1, 1, 1, 0, 0, 0, 0, 0))))
                        return
                stop_device.wait(.005)
        def run_bridge():
            try:
                self.worker.run_buses(leader_bridge, follower_bridge)
            except ForwardFault as exc:
                failures.append(str(exc))
        device = threading.Thread(target=simulate_devices)
        bridge = threading.Thread(target=run_bridge)
        try:
            device.start()
            bridge.start()
            bridge.join(timeout=2)
            self.assertFalse(bridge.is_alive())
            self.assertTrue(any('未完整更新' in reason for reason in failures))
            self.assertEqual(commands[0].arbitration_id, 0x151)
            self.assertEqual(commands[-1].arbitration_id, 0x150)
            self.assertTrue(all(message.arbitration_id in (0x151, *JOINT_IDS, 0x150) for message in commands))
            values = [struct.unpack('>ii', message.data) for message in commands if message.arbitration_id == 0x155]
            self.assertTrue(values and all(value == JOINTS[:2] for value in values))
        finally:
            self.worker.request_stop()
            stop_device.set()
            device.join(timeout=2)
            bridge.join(timeout=2)
            for bus in (leader_robot, leader_bridge, follower_robot, follower_bridge):
                bus.shutdown()


class LeaseTests(unittest.TestCase):
    def test_exclusive_until_closed_and_invalid_names_rejected(self):
        name = f't{uuid.uuid4().hex[:12]}'
        first = PortLease(name)
        try:
            with self.assertRaises(OSError):
                PortLease(name)
        finally:
            first.close()
        second = PortLease(name)
        second.close()
        second.close()
        with self.assertRaises(ValueError):
            PortLease('../can0')


class DialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_open_is_passive_and_same_port_cannot_start(self):
        with patch('scripts.forward_dialog.ForwardWorker') as worker:
            dialog = ForwardDialog(LIMITS)
            self.assertFalse(worker.called)
            self.assertFalse(dialog.gripper.isChecked())
            dialog.follower.setText('can0')
            dialog.start_forwarding()
            self.assertFalse(worker.called)
            self.assertIn('同一 CAN', dialog.status.text())
            dialog.close()


if __name__ == '__main__':
    unittest.main()
