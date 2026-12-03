# Piper_sdk_ui

[中文](README.MD)

Project repository on GitHub: [DH-dawn/Piper_UI](https://github.com/DH-dawn/Piper_UI).

## Upstream sources

This community adaptation builds on AgileX Robotics' official PiPER teleoperation example and control scripts. The UI and CAN setup scripts are based on [agilexrobotics/Piper_sdk_ui](https://github.com/agilexrobotics/Piper_sdk_ui) at [commit `958f855`](https://github.com/agilexrobotics/Piper_sdk_ui/commit/958f855ee68d434f17375bbef9552943798db7e3). The two arm configuration and CAN messages follow the [official `piper_sdk` teleoperation example](https://github.com/agilexrobotics/piper_sdk/blob/master/assets/double_piper.MD). Thanks to AgileX Robotics and the upstream contributors.

The upstream UI repository does not declare a project license at that commit. The SDK and other dependencies retain their respective licenses.

## Improvements over upstream

- **Two arm teleoperation.** One window uses two independent USB-CAN interfaces to send the leader's six joint angles directly to the follower. Gripper width synchronization is optional.
- **Forwarding checks.** The bridge checks initial alignment, target limits, follower enable state and data freshness. It attempts an electronic stop on shutdown, data loss or faults and reports whether the arm acknowledged it. A port lock prevents this version's windows under the same user from sharing an interface.
- **V3 SDK and feedback.** Uses `C_PiperInterface_V3`, distinguishes leader teaching output from follower feedback, and shows enable state, faults, electronic stop and data loss. Supports manual reconnection.
- **Chinese interface and operation logs.** Six joint sliders are integrated into the main window, with degree and radian display and slider synchronization after homing. The logs distinguish sent commands from confirmed results and support pausing scroll and text export.
- **Packaging and offline verification.** Build scripts produce an Ubuntu 22.04 x86_64 `.deb` and portable archive. The source includes offline tests for the UI, CAN parsing and virtual CAN forwarding. Two arm forwarding has not been validated on hardware.

See the [forwarding instructions](README.MD#主臂到从臂的数据转发) and [Ubuntu packaging instructions](README.MD#ubuntu-软件包). The packages include the files needed to run, rebuild and verify this version. Git ignores generated archives and build caches.

## 1 Installation Method

Clone or download this repository and run the commands from the project root. The offline checks use Python 3.10 and the `piper_sdk` 0.7.0a1 pre-release with the V3 interface.

Install System Dependencies

```bash
sudo apt update -y
sudo apt install -y can-utils ethtool
sudo apt install -y qt5-qmake qtbase5-dev
```

Set Up Python Environment

```bash
conda create -n piper_sdk_ui python=3.10 -y
conda activate piper_sdk_ui
python -m pip install python-can 'piper_sdk==0.7.0a1' PyQt5
```

## 2 Quick Start

Activate the Conda Environment

```bash
conda activate piper_sdk_ui
```

Run the UI File

```bash
python piper_ui.py
```

### 2.1 You can also add the command to your system environment variables

Check the Path of the Virtual Environment

```shell
conda env list | grep piper_sdk_ui
```

Typical output might look like:

```shell
piper_sdk_ui                    /home/agilex/miniconda3/envs/piper_sdk_ui
```

Then proceed as follows. Note that bash is used here. If other shells are needed, there may be slight differences. I will not go into details here.

```shell
echo "alias pui='$HOME/miniconda3/envs/piper_sdk_ui/bin/python ~/Piper_sdk_ui/piper_ui.py'" >> ~/.bashrc
source ~/.bashrc
```

Then you can use the global command to open the ui

```shell
pui
```

### 2.2 Features

|Operation |Action|
|---|---|
|Find CAN Port Button|Search for the current CAN port (root password required)|
|(can0 / can*) Option|Select the robotic arm to operate based on the corresponding port; displays whether the port is activated|
|CAN Port Rename Input Box|Enter or modify the port name, applied after activation|
|Activate CAN Port Button|Activate the port (must be activated before using subsequent features)|
|Enable Button|Enable the robotic arm|
|Disable Button|Disable the robotic arm|
|Reset Button|Reset the robotic arm; must be executed once in teach mode (Note: The robotic arm will drop after resetting)|
|Gripper Zero Button|Set the gripper zero position|
|Go Zero Button|Move the robotic arm to the zero position|
|Joint controls|Six sliders in the main window, with degrees, radians and a random position button|
|Leader to follower forwarding|Select both CAN interfaces, start and stop joint following, and optionally synchronize gripper width|
|(Slave / Master) Option|Set the robotic arm as a slave or master (Master = Teach Mode)|
|Config Init Button|Set all joint limits, maximum joint speed, and joint acceleration to default values|
|Stop Button|The robotic arm will slowly lower; after using this, you need to reset and re-enable twice|
|Hardware Version Button|Displays (updates) the firmware version of the robotic arm’s main control in the upper-right text box|
|Teach Pendant Stroke Slider|Magnify the teaching gripper percentage between 100%-200% (Set as Master, value displayed in the right text box)|
|Gripper Stroke Option|Set the stroke of the current gripper (default is 100; confirm after selection)|
|Gripper Control Slider|Enable and control the gripper's opening and closing; value displayed in the right text box|
|Gripper Disable and Clear Error|Disable the gripper and clear errors (use in case of overheat protection error)|
|Status Information Reading Option|Start/Stop button (prints in the lower-right text box and continuously updates)|
| |Angle Speed Limit: Read the maximum angle and speed limits of all robotic arm motors|
| |Joint Status: Read joint angle data|
| |Gripper Status: Read the gripper's status|
| |Piper Status: Read the robotic arm’s operational status (various mode states)|
| |FK: Read the forward kinematics information for control and feedback of all joints|
|Max Acc Limit Button|Prints the current maximum acceleration limits of joints in the lower-right text box|
|Installation Position Option|Select the robotic arm's installation direction (confirm after selection)|
| |Parallel: Horizontal mounting|
| |Left: Side mounting (left)|
| |Right: Side mounting (right)|
|Joint Enable Status Text Box|Displays six joint enable statuses (1 = enabled, 0 = disabled, numbered from base upwards)|
|Cancel Button|Cancel the current operation|
|Exit Button|Close the window|

## Q&A

- **Error**:  
  ```  
  libGL error: MESA-LOADER: failed to open iris: /usr/lib/dri/iris_dri.so: cannot open shared object file: No such file or directory  
  (search paths /usr/lib/x86_64-linux-gnu/dri:\$${ORIGIN}/dri:/usr/lib/dri, suffix _dri)  
  ```  
- **Solution**:  
  ```bash
  conda activate pyqt5
  conda install -c conda-forge gcc
  ```

## Notes

- The CAN device must be activated, and the correct baud rate must be set before reading robotic arm messages or controlling the robotic arm.
- `C_PiperInterface_V3` takes the activated CAN interface name. Use `ip link` to find it.
- If CAN messages fail to send and the terminal outputs `Message NOT sent`, it indicates that the CAN module has not successfully connected to the device. Check the connection between the module and the robotic arm, power off the robotic arm, power it back on, and then try sending again.
