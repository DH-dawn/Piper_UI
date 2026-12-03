"""Offline smoke checks shipped with the executable; never open a CAN bus."""
import json
import subprocess
import sys
import time
from PyQt5.QtCore import QTimer, QTranslator
from scripts.app_resources import resource_path, system_environment


def check_bundle(app, window):
    import can
    from can.interfaces.socketcan import SocketcanBus
    from can.interface import _get_class_for_interface
    from piper_sdk import C_PiperInterface_V3
    from scripts.runtime_status import FeedbackMonitor

    assert _get_class_for_interface('socketcan') is SocketcanBus

    for name in ('find_all_can_port.sh', 'can_activate.sh'):
        path = resource_path(name)
        assert path.is_file(), f'Missing resource: {name}'
        subprocess.run(['/bin/bash', '-n', str(path)], check=True, env=system_environment())
    if getattr(sys, 'frozen', False):
        translator = QTranslator(app)
        assert translator.load(str(resource_path('translations/qtbase_zh_CN.qm'))), 'Missing Chinese Qt translation'
    sdk = C_PiperInterface_V3('package-offline-check', judge_flag=False, can_auto_init=False, log_to_file=False)
    assert sdk.GetCanBus() is None
    stamp = time.time()
    frames = {0x2A1: bytes([1, 0, 1, 0, 0, 0, 0, 0]),
              0x2A5: (1000).to_bytes(4, 'big') + (-2000).to_bytes(4, 'big', signed=True),
              0x2A6: bytes(8), 0x2A7: bytes(8),
              0x2A8: (40000).to_bytes(4, 'big') + bytes([0, 0, 0x40, 0])}
    for i in range(1, 7):
        frames[0x260 + i] = bytes([0, 230, 0, 30, 25, 0x40, 0, 0])
    for aid, data in frames.items():
        sdk.ParseCANFrame(can.Message(timestamp=stamp, arbitration_id=aid, is_extended_id=False, data=data))
    snapshot = FeedbackMonitor().read(sdk)
    assert snapshot.connected and snapshot.joints[:2] == (1.0, -2.0)
    assert snapshot.gripper == 40 and all(snapshot.enabled)
    master_sdk = C_PiperInterface_V3('package-master-offline-check', judge_flag=False, can_auto_init=False, log_to_file=False)
    for aid, values in ((0x155, (1000, -2000)), (0x156, (3000, -4000)), (0x157, (5000, -6000))):
        data = b''.join(value.to_bytes(4, 'big', signed=True) for value in values)
        master_sdk.ParseCANFrame(can.Message(timestamp=stamp, arbitration_id=aid, is_extended_id=False, data=data))
    master_snapshot = FeedbackMonitor().read(master_sdk)
    assert master_snapshot.connected and master_snapshot.teaching_connected
    assert not master_snapshot.feedback_connected
    assert master_snapshot.teaching_joints == (1, -2, 3, -4, 5, -6)
    assert master_sdk.GetCanBus() is None
    window.resize(1200, 850)
    panel = window.joint_control_window
    assert panel.unit_combo.currentData() == 'deg'
    panel.sliders[0].setValue(90000)
    panel.unit_combo.setCurrentIndex(1)
    assert '1.571 rad' in panel.value_labels[0].text()
    panel.unit_combo.setCurrentIndex(0)
    assert panel.sliders[0].value() == 90000
    # Exercise the homing target synchronization without a bound CAN source.
    for slider, value in zip(window.joint_control_window.sliders, (100, 200, -300, 400, 500, -600)):
        slider.setValue(value)
    window.joint_control_window.reset_targets()
    assert all(slider.value() == 0 for slider in window.joint_control_window.sliders)
    window.show()
    window.open_read_info_menu()
    app.processEvents()
    assert window.read_dialog.isVisible() and len(window.joint_control_window.sliders) == 6
    assert window.piper is None and sdk.GetCanBus() is None
    window.read_dialog.close()
    if '--screenshot' in sys.argv:
        index = sys.argv.index('--screenshot')
        assert window.grab().save(sys.argv[index + 1])
    QTimer.singleShot(100, window.close)
    QTimer.singleShot(200, app.quit)
    app.exec_()
    print(json.dumps(dict(result='PASS', frozen=bool(getattr(sys, 'frozen', False)),
                         socketcan_backend=SocketcanBus.__name__, can_opened=False,
                         resources='OK', chinese_ui='OK', sdk_v3_parser='OK',
                         home_target_sync='OK', angle_units='deg/rad', teaching_stream='OK'), ensure_ascii=False))
    return 0
