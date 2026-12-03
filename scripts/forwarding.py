"""One-way PiPER joint forwarding; all CAN I/O stays in a dedicated thread.

Only motion targets are reconstructed. Master mode/enable/reset/calibration
frames are never copied to the follower. No hardware is opened on import.
"""
from contextlib import ExitStack
from dataclasses import dataclass
import math
import re
import struct
import threading
import time
import uuid

import can
from piper_sdk import C_PiperInterface_V3
from PyQt5.QtCore import QThread, pyqtSignal

from scripts.port_lease import PortLease

JOINT_IDS = (0x155, 0x156, 0x157)
FEEDBACK_IDS = (0x2A1, 0x2A5, 0x2A6, 0x2A7, *range(0x261, 0x267))
# Commands observed on the destination imply another controller or a shared bus.
COMMAND_IDS = (0x150, 0x151, *range(0x152, 0x160), 0x470, 0x471)


@dataclass(frozen=True)
class ForwardConfig:
    leader: str
    follower: str
    joint_limits: tuple[tuple[int, int], ...]
    gripper: bool = False
    gripper_max_mm: int = 100
    # New bridge settings; the existing manual-control settings are unchanged.
    hz: int = 50
    timeout: float = 0.2
    startup_timeout: float = 5.0
    speed_percent: int = 20
    initial_error_mdeg: int = 3000
    tracking_error_mdeg: int = 10000
    max_target_speed_mdeg_s: int = 30000
    gripper_effort: int = 1000

    def __post_init__(self):
        # UI text is an external boundary; reject invalid names before starting
        # a thread or acquiring any resources.
        if any(not re.fullmatch(r'[a-zA-Z0-9_-]{1,15}', port) for port in (self.leader, self.follower)):
            raise ValueError('CAN 接口名称无效')
        if self.leader == self.follower:
            raise ValueError('主臂和从臂不能使用同一 CAN 接口')
        if len(self.joint_limits) != 6 or any(low >= high for low, high in self.joint_limits):
            raise ValueError('必须提供六关节有效限位，单位为 0.001°')


class ForwardFault(RuntimeError):
    """A condition requiring a latched stop and manual restart."""


class ForwardState:
    """Validate a complete set of new joint frames before each transmission."""
    def __init__(self, config: ForwardConfig, feedback):
        self.config = config
        self.feedback = feedback
        self.source = {}
        self.target_stamps = {}
        self.source_sequence = 0
        self.sent_sequence = {}
        self.last_joints = None
        self.last_gripper = None
        self.last_sent_at = None
        self.started = False

    def receive(self, message, leader: bool, now: float, wall: float):
        if message.is_error_frame:
            raise ForwardFault('CAN 错误帧，已终止转发')
        if message.is_extended_id or message.is_remote_frame:
            return
        aid = message.arbitration_id
        relevant = (*JOINT_IDS, 0x150, 0x159) if leader else (*FEEDBACK_IDS, 0x2A8, *COMMAND_IDS)
        if aid not in relevant:
            return
        if message.is_fd or len(message.data) != 8:
            raise ForwardFault(f'无效 CAN 帧 0x{aid:03X}，需要经典 CAN 8 字节报文')
        # Reject frames queued before startup or delayed by an overloaded receiver.
        if not math.isfinite(message.timestamp) or abs(wall - message.timestamp) > self.config.timeout:
            raise ForwardFault(f'收到过期 CAN 帧 0x{aid:03X}')
        if leader:
            if aid == 0x150:
                raise ForwardFault('主臂发出停止／复位指令')
            if aid == 0x159 and not self.config.gripper:
                return
            self.source_sequence += 1
            self.source[aid] = (bytes(message.data), now, self.source_sequence)
        else:
            if aid in COMMAND_IDS:
                raise ForwardFault('从臂总线上检测到其他控制指令；请检查双开控制台或两臂 CAN 直连')
            self.feedback.ParseCANFrame(message)
            self.target_stamps[aid] = now

    def targets(self, now: float):
        cfg = self.config
        source_ids = (*JOINT_IDS, 0x159) if cfg.gripper else JOINT_IDS
        target_ids = (*FEEDBACK_IDS, 0x2A8) if cfg.gripper else FEEDBACK_IDS
        fresh = all(aid in self.source and now - self.source[aid][1] <= cfg.timeout for aid in source_ids)
        fresh &= all(aid in self.target_stamps and now - self.target_stamps[aid] <= cfg.timeout for aid in target_ids)
        if not fresh:
            if self.started:
                raise ForwardFault('主臂指令或从臂反馈超过 200 ms 未完整更新')
            return None
        status = self.feedback.GetArmStatus().arm_status
        motors = self.feedback.GetArmLowSpdInfoMsgs()
        if status.arm_status != 0 or status.err_code != 0 or status.ctrl_mode != 1:
            raise ForwardFault('从臂必须处于正常、无故障的 CAN 控制模式；请先完成配置')
        if not all(getattr(motors, f'motor_{i}').foc_status.driver_enable_status for i in range(1, 7)):
            raise ForwardFault('从臂六关节尚未全部使能；请先在控制台手动使能')
        for i in range(1, 7):
            flags = getattr(motors, f'motor_{i}').foc_status
            if any(getattr(flags, key) for key in (
                    'voltage_too_low', 'motor_overheating', 'driver_overcurrent',
                    'driver_overheating', 'collision_status', 'driver_error_status', 'stall_status')):
                raise ForwardFault(f'从臂关节 {i} 驱动反馈异常')
        joints = tuple(value for aid in JOINT_IDS for value in struct.unpack('>ii', self.source[aid][0]))
        measured = self.feedback.GetArmJointMsgs().joint_state
        for i, (value, (low, high)) in enumerate(zip(joints, cfg.joint_limits), 1):
            if not low <= value <= high:
                raise ForwardFault(f'主臂关节 {i} 目标超出当前控制台限位')
            error_limit = cfg.tracking_error_mdeg if self.started else cfg.initial_error_mdeg
            if abs(value - getattr(measured, f'joint_{i}')) > error_limit:
                raise ForwardFault(f'关节 {i} 主从偏差过大；启动前需各轴相差 ≤ 3°，运行中 ≤ 10°')
        grip = None
        if cfg.gripper:
            width, effort, code, zero = struct.unpack('>iHBB', self.source[0x159][0])
            if code not in (1, 3) or zero != 0 or not 0 <= width <= cfg.gripper_max_mm * 1000 or effort > 5000:
                raise ForwardFault('主臂夹爪指令不是有效的已使能宽度目标；不转发失能、角度模式或调零指令')
            state = self.feedback.GetArmGripperMsgs_V3().gripper_state
            flags = state.foc_status
            if state.mode != 0 or not flags.driver_enable_status or any(getattr(flags, key) for key in (
                    'voltage_too_low', 'motor_overheating', 'driver_overcurrent',
                    'driver_overheating', 'sensor_status', 'driver_error_status')):
                raise ForwardFault('从臂夹爪必须处于已使能、无故障的宽度模式')
            if abs(width - state.grippers_val) > (10000 if self.started else 5000):
                raise ForwardFault('夹爪主从偏差过大；启动前 ≤ 5 mm，运行中 ≤ 10 mm')
            grip = (width, min(effort, cfg.gripper_effort))
        if not all(self.source[aid][2] > self.sent_sequence.get(aid, 0) for aid in source_ids):
            return None  # Never replay a cached target, including partial joint updates.
        if self.last_sent_at is not None:
            dt = now - self.last_sent_at
            if any(abs(a - b) > cfg.max_target_speed_mdeg_s * dt for a, b in zip(joints, self.last_joints)):
                raise ForwardFault('主臂关节目标变化超过 30°/s，请慢速拖动后手动重新开始')
            if grip is not None and abs(grip[0] - self.last_gripper) > 50000 * dt:
                raise ForwardFault('夹爪目标变化超过 50 mm/s')
        return joints, grip

    def mark_sent(self, now: float, joints: tuple, gripper):
        self.started = True
        self.last_sent_at = now
        self.last_joints = joints
        self.last_gripper = gripper[0] if gripper is not None else None
        self.sent_sequence = {aid: value[2] for aid, value in self.source.items()}


def send(bus, aid: int, data: bytes):
    bus.send(can.Message(arbitration_id=aid, is_extended_id=False, data=data), timeout=0.02)


def drain(bus, state: ForwardState, leader: bool, stop: threading.Event):
    for _ in range(256):
        if stop.is_set():
            return
        message = bus.recv(timeout=0)
        if message is None:
            return
        state.receive(message, leader, time.monotonic(), time.time())
    raise ForwardFault('CAN 接收队列拥塞，停止转发')


class ForwardWorker(QThread):
    report = pyqtSignal(str)

    def __init__(self, config: ForwardConfig, parent=None):
        super().__init__(parent)
        self.config = config
        self.stop_requested = threading.Event()

    def request_stop(self):
        self.stop_requested.set()

    def run(self):
        # SDK/SocketCAN are external boundaries: any failure must stop motion,
        # be reported, and release both ports instead of escaping a Qt thread.
        try:
            with ExitStack() as stack:
                for port in sorted((self.config.leader, self.config.follower)):
                    stack.callback(PortLease(port).close)
                source_ids = (*JOINT_IDS, 0x150, 0x159)
                target_ids = (*FEEDBACK_IDS, 0x2A8, *COMMAND_IDS)
                buses = []
                for port, ids in ((self.config.leader, source_ids), (self.config.follower, target_ids)):
                    bus = can.Bus(interface='socketcan', channel=port, receive_own_messages=False,
                                  can_filters=[dict(can_id=aid, can_mask=0x7FF, extended=False) for aid in ids])
                    stack.callback(bus.shutdown)
                    buses.append(bus)
                self.run_buses(*buses)
        except Exception as exc:
            self.report.emit(f'[转发失败] {exc}；不会自动重新开始。')

    def run_buses(self, leader, follower):
        feedback = C_PiperInterface_V3(f'forward-{uuid.uuid4().hex}', judge_flag=False,
                                       can_auto_init=False, log_to_file=False)
        state = ForwardState(self.config, feedback)
        armed = False
        started_at = time.monotonic()
        deadline = started_at
        cycles = 0
        last_report = started_at
        self.report.emit('[转发准备] 等待新主臂指令及完整从臂反馈；未发送使能、模式配置或运动目标。')
        try:
            while not self.stop_requested.is_set():
                now = time.monotonic()
                if now - deadline > self.config.timeout:
                    raise ForwardFault('转发线程调度超时')
                drain(leader, state, True, self.stop_requested)
                drain(follower, state, False, self.stop_requested)
                now = time.monotonic()
                targets = state.targets(now)
                if self.stop_requested.is_set():
                    break
                if targets is not None:
                    joints, gripper = targets
                    if not armed:
                        # Position/velocity mode, never the master's MIT mode.
                        armed = True  # Also stop if the first write only partially succeeds.
                        send(follower, 0x151, bytes((1, 1, self.config.speed_percent, 0, 0, 0, 0, 0)))
                    for i, aid in enumerate(JOINT_IDS):
                        send(follower, aid, struct.pack('>ii', *joints[i * 2:i * 2 + 2]))
                    if gripper is not None:
                        send(follower, 0x159, struct.pack('>iHBB', *gripper, 1, 0))
                    state.mark_sent(now, joints, gripper)
                    cycles += 1
                elif not armed and now - started_at > self.config.startup_timeout:
                    raise ForwardFault('5 秒内未收到完整新数据；检查主臂角色、从臂反馈和 CAN 接线')
                if now - last_report >= 1.0:
                    self.report.emit(f'[转发状态] {self.config.leader} → {self.config.follower}；累计发送 {cycles} 组目标。')
                    last_report = now
                deadline += 1 / self.config.hz
                if deadline < time.monotonic():
                    # Skip missed ticks rather than emitting a catch-up burst.
                    deadline = time.monotonic() + 1 / self.config.hz
                self.stop_requested.wait(max(0, deadline - time.monotonic()))
        finally:
            if armed:
                self.stop_follower(follower)
            else:
                self.report.emit('[已停止] 未发送过运动目标。')

    def stop_follower(self, follower):
        try:
            stop_wall = time.time()
            send(follower, 0x150, bytes((1, 0, 0, 0, 0, 0, 0, 0)))
            until = time.monotonic() + 0.5
            while time.monotonic() < until:
                message = follower.recv(timeout=0.02)
                if (message is not None and not message.is_extended_id and not message.is_error_frame
                        and not message.is_remote_frame and message.arbitration_id == 0x2A1
                        and len(message.data) == 8 and message.timestamp >= stop_wall and message.data[1] == 1):
                    self.report.emit('[已停止] 从臂电子急停反馈已收到；重新使用前需手动复位、使能。')
                    return
            self.report.emit('[停止未确认] 已发送电子急停，但未收到确认；请检查实机并使用硬件急停。')
        except (can.CanError, OSError) as exc:
            self.report.emit(f'[停止发送失败] {exc}；请立即使用硬件急停。')
