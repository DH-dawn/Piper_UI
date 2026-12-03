"""Passive SDK snapshots and feedback-based action reporting (no CAN writes)."""
from dataclasses import dataclass
import time


@dataclass(frozen=True)
class Snapshot:
    stamps: dict
    fresh: dict
    fps: float
    arm_status: int
    error: int
    motion_status: int
    control_mode: int
    enabled: tuple
    joints: tuple
    gripper: float
    gripper_mode: int
    gripper_enabled: bool
    gripper_fault: bool
    teaching_joints: tuple = ()

    @property
    def feedback_connected(self):
        return self.fresh['status'] and self.fresh['joints']

    @property
    def teaching_connected(self):
        return self.fresh.get('teaching', False)

    @property
    def connected(self):
        return self.feedback_connected or self.teaching_connected


class FeedbackMonitor:
    """Use advancing feedback timestamps, never instantaneous FPS, for liveness."""
    def __init__(self, timeout=2.0):
        self.timeout = timeout
        self.reset()

    def reset(self):
        self.seen = {}

    def prime(self, sdk):
        """The SDK reuses instances per CAN port; ignore their pre-connect cache."""
        sources = dict(status=sdk.GetArmStatus(), joints=sdk.GetArmJointMsgs(),
                       motors=sdk.GetArmLowSpdInfoMsgs(), gripper=sdk.GetArmGripperMsgs_V3(),
                       teaching=sdk.GetArmJointCtrl())
        self.seen = {name: (float(source.time_stamp), float('-inf'))
                     for name, source in sources.items()}

    def read(self, sdk, now=None, wall=None):
        now = time.monotonic() if now is None else now
        wall = time.time() if wall is None else wall
        status = sdk.GetArmStatus()
        joints = sdk.GetArmJointMsgs()
        motors = sdk.GetArmLowSpdInfoMsgs()
        gripper = sdk.GetArmGripperMsgs_V3()
        teaching = sdk.GetArmJointCtrl()
        sources = dict(status=status, joints=joints, motors=motors, gripper=gripper, teaching=teaching)
        stamps, fresh = {}, {}
        for name, source in sources.items():
            stamp = float(source.time_stamp)
            stamps[name] = stamp
            previous = self.seen.get(name)
            # A cached SDK object must not count as new data after reconnecting.
            if stamp > 0 and (previous is None or stamp > previous[0]):
                if previous is not None or abs(wall - stamp) <= self.timeout:
                    self.seen[name] = (stamp, now)
            seen = self.seen.get(name)
            fresh[name] = bool(seen and now - seen[1] <= self.timeout)
        arm = status.arm_status
        motor_list = [getattr(motors, f'motor_{i}') for i in range(1, 7)]
        # can_id=0 means this driver has never supplied any feedback.
        fresh['motors'] &= all(m.can_id == 0x260 + i for i, m in enumerate(motor_list, 1))
        grip = gripper.gripper_state
        flags = grip.foc_status
        return Snapshot(
            stamps, fresh, round(sdk.GetCanFps(), 1), int(arm.arm_status),
            int(arm.err_code), int(arm.motion_status), int(arm.ctrl_mode),
            tuple(bool(m.foc_status.driver_enable_status) for m in motor_list),
            tuple(getattr(joints.joint_state, f'joint_{i}') / 1000.0 for i in range(1, 7)),
            grip.grippers_val / 1000.0, int(grip.mode), bool(flags.driver_enable_status),
            any(getattr(flags, name) for name in (
                'voltage_too_low', 'motor_overheating', 'driver_overcurrent',
                'driver_overheating', 'sensor_status', 'driver_error_status')),
            tuple(getattr(teaching.joint_ctrl, f'joint_{i}') / 1000.0 for i in range(1, 7)),
        )


class ActionTracker:
    """Targets are observed, never executed here. New slider targets replace old ones."""
    def __init__(self, log, clock=time.monotonic):
        self.log = log
        self.clock = clock
        self.pending = {}
        self.last_sent_log = {}

    def start(self, key, label, kind, target, snapshot=None, timeout=10.0, stream=False):
        now = self.clock()
        old = self.pending.get(key)
        if old and not stream:
            self.log(f'[跟踪结束] {old["label"]}：被新指令替代，未确认完成。')
        self.pending[key] = dict(label=label, kind=kind, target=tuple(target),
                                 deadline=now + timeout, stamps=dict(snapshot.stamps) if snapshot else {},
                                 count=0, last_stamp=None)
        if not stream or now - self.last_sent_log.get(key, -100) >= 0.5:
            self.log(f'[指令已发送] {label}；等待新反馈确认。')
            self.last_sent_log[key] = now

    def cancel_all(self, reason):
        for action in self.pending.values():
            self.log(f'[跟踪结束] {action["label"]}：{reason}，未确认完成。')
        self.pending.clear()

    @staticmethod
    def detail(action, snapshot):
        if snapshot is None:
            return '无实际位置反馈；误差不可用'
        if action['kind'] == 'joints':
            actual = snapshot.joints
            unit, fresh = '°', snapshot.fresh['joints']
        elif action['kind'] == 'gripper':
            if snapshot.gripper_mode != 0:
                return f'夹爪反馈为角度模式，实际 {snapshot.gripper:.3f}°；开合误差不可用'
            actual = (snapshot.gripper,)
            unit, fresh = 'mm', snapshot.fresh['gripper']
        else:
            return f'实际关节 {list(snapshot.joints)}°；使能 {list(snapshot.enabled)}；机械臂状态 {snapshot.arm_status}；故障码 {snapshot.error}；运动目标误差不适用'
        errors = [round(t - a, 3) for t, a in zip(action['target'], actual)]
        return (f'目标 {list(action["target"])}{unit}；实际 {[round(a, 3) for a in actual]}{unit}；'
                f'误差（目标−实际）{errors}{unit}；位置反馈{"新鲜" if fresh else "已过期，仅供排查"}')

    def update(self, snapshot):
        now = self.clock()
        for key, a in list(self.pending.items()):
            kind = a['kind']
            channels = {'joints': ('status', 'joints'), 'gripper': ('status', 'gripper'),
                        'enabled': ('motors',), 'arm_status': ('status',)}[kind]
            eligible = snapshot is not None and all(
                snapshot.fresh[c] and snapshot.stamps[c] > a['stamps'].get(c, 0) for c in channels)
            matched = False
            if eligible:
                if kind == 'joints':
                    matched = (snapshot.arm_status == 0 and snapshot.error == 0 and
                               snapshot.control_mode == 1 and snapshot.motion_status == 0 and
                               all(abs(t - p) <= 0.5 for t, p in zip(a['target'], snapshot.joints)))
                elif kind == 'gripper':
                    matched = (snapshot.arm_status == 0 and snapshot.error == 0 and
                               snapshot.gripper_mode == 0 and snapshot.gripper_enabled and
                               not snapshot.gripper_fault and abs(a['target'][0] - snapshot.gripper) <= 0.5)
                elif kind == 'enabled':
                    matched = all(flag == bool(a['target'][0]) for flag in snapshot.enabled)
                else:
                    matched = snapshot.arm_status == a['target'][0]
            stamp = tuple(snapshot.stamps[c] for c in channels) if snapshot else None
            if not matched:
                a['count'] = 0
            elif stamp != a['last_stamp']:
                a['count'] += 1
            a['last_stamp'] = stamp
            # Require three fresh observations; the SDK's default reach-target flag is insufficient.
            if a['count'] >= 3:
                text = '动作已完成' if kind in ('joints', 'gripper') else '状态已确认'
                self.log(f'[{text}] {a["label"]}；{self.detail(a, snapshot)}。')
                del self.pending[key]
            elif now >= a['deadline']:
                self.log(f'[超时未确认] {a["label"]}；{self.detail(a, snapshot)}。')
                del self.pending[key]
