# Piper_sdk_ui

[English](README%28EN%29.md)

本项目的 GitHub 仓库为 [DH-dawn/Piper_UI](https://github.com/DH-dawn/Piper_UI)。

## 上游来源

本项目是基于松灵机器人（AgileX Robotics）官方 PiPER 遥操作示例和控制脚本改进的社区版本。界面和 CAN 配置脚本基于官方 [`agilexrobotics/Piper_sdk_ui`](https://github.com/agilexrobotics/Piper_sdk_ui) 的 [上游提交 `958f855`](https://github.com/agilexrobotics/Piper_sdk_ui/commit/958f855ee68d434f17375bbef9552943798db7e3)。双臂设置和报文定义参考了官方 [`piper_sdk` 双臂遥操作示例](https://github.com/agilexrobotics/piper_sdk/blob/master/assets/double_piper.MD)。感谢松灵机器人与上游贡献者。

上游 `Piper_sdk_ui` 在该提交未声明项目级许可证。SDK 和其他依赖各自保留原许可证。

## 相比上游的改进

- **双臂遥操作**：一个窗口同时使用两个独立的 USB-CAN 接口，把主臂六个关节角逐轴发送给从臂。夹爪宽度可选同步。
- **转发保护**：检查主从初始姿态、目标限位、从臂使能和报文时效。停止、断流或故障时尝试发送电子急停，并报告是否收到确认。同一用户启动的控制台和转发窗口通过端口锁避免同时占用同一接口。
- **V3 接口和连接状态**：切换到 `piper_sdk.C_PiperInterface_V3`。分别识别主臂示教输出和从臂反馈，显示使能、故障、急停和数据中断状态，支持手动重连。
- **中文界面与操作反馈**：六关节控制集成到主界面，支持度／弧度和回零后滑块同步。日志区分指令发送与反馈确认，支持暂停滚动和导出。
- **打包和验证**：提供 Ubuntu 22.04 x86_64 的 `.deb` 和便携包构建脚本，加入 Qt 界面、CAN 报文解析和虚拟 CAN 转发的离线检查。双臂转发尚未经真机验证。

## 连接、状态与日志

启动方式见[源码安装及运行](#源码安装及运行)。

- CAN 只在首次选择、激活接口或点击“手动重连”时建立连接。SDK 持续接收，界面每 100 ms 读取缓存；瞬时零帧率不会断开或重新初始化。
- 从臂使用新的状态和关节反馈判断连接，主臂使用新的关节控制流；有效数据超过 2 秒未更新时，顶部显示红色“数据中断”。数据恢复后自动更新显示；期间不自动重连。需要重新打开接口时点击“手动重连”。重连后必须收到新数据才显示已连接。
- 顶部同时显示正常／急停／异常和六关节使能状态；过期反馈显示“未知”，部分使能显示数量。
- 主臂（示教）按 `0x155～0x157` 控制流判断接收是否正常；主臂没有普通状态反馈时显示“示教输出／使能未知”，不使用旧的正常状态、使能数据。下拉框在主臂模式或数据中断时仍可用于切回从臂，取消切换则恢复原选择；切换不自动断开 CAN。若在机械臂端切回从臂，软件收到新的 CAN 控制模式（`ctrl_mode=1`）及关节反馈后会自动更新角色并恢复可用控件，但不会自动使能或发送运动指令。首次连接到已在输出示教数据的机械臂时，仅监听并提示主臂类型，不自动发送模式设置。主从报文区别见[官方说明](https://github.com/agilexrobotics/piper_sdk/blob/master/assets/double_piper.MD)。
- 主臂模式可在“信息读取与安装方向”中读取“关节状态”，显示的是主臂示教控制流中的目标角，而非普通电机反馈；不自动启用关节滑块或夹爪运动控制。切回从臂会等待复位后再设置位置速度模式，未发送使能或关节目标。
- 六关节滑块直接显示在主界面中间。“信息读取与安装方向”入口位于底部，点击打开二级窗口，使用“返回主界面”关闭该窗口。回零操作统一使用主界面“机械臂回零”。
- 关节控制底部左侧可选择度（°）或弧度（rad），右侧为“随机位置”；默认使用度。切换单位只更新角度、限位和滑块刻度，不发送指令，也不改变六个关节的目标。随机位置在两种单位下使用相同的物理范围，一次发送完整目标。
- “机械臂回零”指令发送成功后，六个滑块及数值同步为零目标，且同步不会额外发送指令；之后单独拖动关节不会重新发送其他关节的回零前目标。实际回零完成仍依据新反馈确认。
- 操作日志、反馈数据各自支持清空、暂停／恢复滚动、UTF-8 文本导出。暂停滚动仍继续记录，界面最多保留 10000 个文本段落；导出当前保留内容。
- 关节和夹爪滑块保持立即发送目标。日志先显示“指令已发送”；连续 3 次新反馈满足目标误差（关节每轴 ≤ 0.5°，夹爪 ≤ 0.5 mm）及状态条件，才显示“动作已完成”。拖动期间只跟踪最新目标，发送日志最多每 0.5 秒一条。
- 普通运动 10 秒、机械臂回零 20 秒未确认时，日志列出目标、实际位置及“目标−实际”误差，过期位置会明确标注。超时判断只报告结果，不自动发送急停或失能。使能、失能、急停依据反馈记录“状态已确认”；配置和校准指令没有充分反馈时只报告已发送。

离线回归检查（不会连接 CAN，不会发送真实控制指令）：

```bash
QT_QPA_PLATFORM=offscreen python -m unittest discover -s tests -v
```

## 主臂到从臂的数据转发

用于两条 PiPER 分别通过独立 USB-CAN 接电脑，例如主臂 `can0`、从臂 `can1`。
这是电脑单向转发，不能同时把两条臂的 CAN 总线直接连通。当前使用 V3 协议及默认 CAN ID，
用于同一台电脑上的双接口配置。可运行当前源码或使用基于当前源码构建的安装包。
六关节按一对一角度映射直接跟随，不经过 FK 或 IK；要求两条臂型号、关节方向与零点一致。

1. 在控制台连接 `can0`，将其设为“主臂（示教）”，确认收到新的“示教输出”。
2. 连接 `can1`，将其设为“从臂（控制）”，完成手动使能，确认正常、无故障。
   初始姿态须安全且接近：六个关节的主从角度差均不超过 3°。不要按示教按钮启动轨迹录制／回放。
3. 点击底部“主从数据转发”。当前控制台会释放 CAN 连接；关闭其他占用这两个接口的控制台窗口。
   输入主臂、从臂接口，点击“开始转发（从臂将运动）”。打开窗口本身不发送控制指令。
4. 慢速拖动主臂。默认只同步六关节；选择“同步夹爪”才同步夹爪宽度。
   同步夹爪前须在控制台手动使能从臂夹爪，确认两侧使用宽度模式，选定 70/100 mm 最大总开口，
   起始开口相差不超过 5 mm。转发力矩最多 1 N·m，不传递调零或清错标志。
5. 点击“停止转发并急停从臂”。等待线程结束后返回控制台并手动重连。
   发出过运动目标后，无论手动停止、关闭窗口请求、断流或出错，都会尝试向从臂发送电子急停并等待反馈；
   反馈未确认或发送失败会明确报告。恢复使用须手动复位、重新使能并再次点击开始。
   急停不自动停止夹爪，夹爪保留最后目标；请单独确认夹爪及所夹物体状态。

转发线程独立于界面，按单调时钟每秒检查最多 50 次；实际发送组数显示在日志中，未测量真实机械臂响应频率。
只有 `0x155/0x156/0x157` 三帧都在上次发送后更新，才发送新六关节目标；不会不断重放 SDK 缓存。
首次收到完整新数据前最多等待 5 秒，不自动配置角色、使能、复位或对齐两臂。
输出使用位置速度模式、速度比例 20%，不直接复制主臂的 MIT 模式或使能等配置指令。
复用关节滑块的现有限位；关节目标变化超过 30°/s、跟随偏差超过 10°、任一必要报文超过 200 ms 未更新、
从臂异常／失能或发现其他控制指令时停止。夹爪目标变化上限 50 mm/s、运行开口偏差上限 10 mm。
这些是新增转发的保守软件检查，不是经实机测定的限力或碰撞保护。

同一用户运行的本版本控制台与转发窗口通过端口锁互斥，避免同时写入同一接口；
占用期间也不能从另一个本版本控制台重命名／激活对应接口。第三方程序和旧版安装包不遵守该锁，运行转发前需关闭它们。
目前仅完成离线测试，未经真机验证。

## Ubuntu 软件包

构建脚本会在 `dist/` 生成 `.deb` 安装包、便携 `.tar.gz` 和 `SHA256SUMS`。发布包仅收录当前所需运行文件、源码、测试、构建配方和许可资料。`dist/`、构建缓存和 Python 缓存由 Git 忽略。

- `piper-control_1.0.6+20261203_amd64.deb`：用于 Ubuntu 22.04、Intel/AMD 64 位电脑。使用 `sudo apt install ./piper-control_1.0.6+20261203_amd64.deb` 安装，应用程序菜单中会出现“Piper 机械臂控制台”。
- `PiperControl-1.0.6+20261203-ubuntu22.04-x86_64.tar.gz`：便携版，完整解压后运行 `./start.sh`，可使用 `./install-desktop.sh` 添加当前用户的应用菜单入口。

无需在目标电脑安装 Python、Conda、PyQt5 或 SDK。系统仍需 CAN 工具、桌面库、中文字体，以及对 USB-CAN 适配器的内核驱动支持；`.deb` 声明了系统依赖，联网使用 `apt install` 时自动安装。详细步骤见压缩包内的 `使用说明.txt`。包不支持 Windows、macOS、ARM，也未验证 Ubuntu 20.04 或其他发行版。

打包后的离线自检：`./PiperControl --self-test`。自检只解析模拟 CAN 帧并检查界面、资源及系统脚本，不打开真实 CAN 总线。启动器日志保存在 `~/.local/state/piper-control/startup.log`。

重新构建时，在 Ubuntu 22.04 x86_64 上，使用已有且经过验证的 `piper` 环境创建临时构建环境：

```bash
python -m venv --system-site-packages /tmp/piper-ui-build-env
/tmp/piper-ui-build-env/bin/python -m pip install -r packaging/requirements-build.txt
/tmp/piper-ui-build-env/bin/python packaging/build_release.py
```

构建过程不会安装生成的 `.deb`，也不会修改现有 Conda 包。产物包括本地 UI 源码、构建脚本、版本清单、第三方许可文本和 SHA-256 校验文件。

## 源码安装及运行

从当前 GitHub 仓库克隆或下载源码，在项目根目录执行。以下环境使用 Python 3.10 和 `piper_sdk` V3 接口，离线验证使用 `piper_sdk` 预发行版 `0.7.0a1`。

安装系统依赖

```bash
sudo apt update -y
sudo apt install -y can-utils ethtool
sudo apt install -y qt5-qmake qtbase5-dev
```

python环境搭建

```bash
conda create -n piper_sdk_ui python=3.10 -y
conda activate piper_sdk_ui
python -m pip install python-can 'piper_sdk==0.7.0a1' PyQt5
```

## 2 快速使用

激活conda环境

```bash
conda activate piper_sdk_ui
```

运行ui文件

```bash
python piper_ui.py
```

你也可以将命令写入系统环境变量

查看虚拟环境所在路径

```shell
conda env list | grep piper_sdk_ui
```

显示一般如下

```shell
piper_sdk_ui                    /home/agilex/miniconda3/envs/piper_sdk_ui
```

然后操作如下，注意这里使用的bash，如果需要其它shell可能有细微区别，这里不赘述

```shell
echo "alias pui='$HOME/miniconda3/envs/piper_sdk_ui/bin/python ~/Piper_sdk_ui/piper_ui.py'" >> ~/.bashrc
source ~/.bashrc
```

然后即可以使用全局指令来打开ui

```shell
pui
```

### 2.2 功能

|Operation |Action|
|---|---|
|Find CAN Port按钮|寻找当前Can端口，需要输入root密码|
|（can0 / can*）选项|根据对应端口选择要操作的机械臂，显示端口是否被激活|
|can口重命名输入框|输入或更改端口名字，激活后应用|
|Activate CAN Port按钮|激活端口（按照表格顺序，在此之后的所有功能激活端口后才可以使用）|
|Enable按钮|机械臂使能|
|Disable按钮|机械臂失能|
|Reset按钮|机械臂重置，需要在设定为示教模式后执行一次（注意：重置后机械臂会掉落）|
|Gripper Zero按钮|机械臂夹爪零点设定|
|Go Zero按钮|机械臂前往零点|
|关节控制区|主界面六个滑块分别控制六个关节，支持度／弧度与随机位置|
|主从数据转发|配置两条臂的接口，手动开始或停止关节跟随，可选同步夹爪|
|（Slave / Master）选项|机械臂设置为从臂/主臂（主臂即为示教模式）|
|Config init按钮|机械臂设置全部关节限位、关节最大速度、关节加速度为默认值|
|Stop按钮|机械臂缓慢下落，使用后需要reset，并重新使能两次|
|hardware version按钮|输出（更新）机械臂主控固件版本在右上方文字框|
|Teach pendant stroke滑块|示教夹抓百分比放大100%-200%（设置主臂，值显示在右侧文字框）|
|夹爪行程选项|选择夹爪行程后点击“应用夹爪参数”|
|Gripper control滑块|夹爪使能并控制张合，值显示在右侧文字框|
|Gripper disable and clear err|夹爪失能清错（当夹爪过热保护报错时使用）|
|Status information reading选项|Start按钮开始/Stop停止（打印在右下文字框，并不断更新）|
| |Angle Speed Limit：读取机械臂的所有电机的最大角度和速度限制|
| |Joint Status：读取关节角消息|
| |Gripper Status：读取机械臂夹爪状态|
| |Piper Status：机械臂状态读取(不同模式状态)|
| |FK：读取机械臂控制及反馈信息各关节正解|
|Max Acc Limit按钮|打印当前关节最大加速度限制在右下角文字框|
|Installation position选项|选择机械臂安装方向（选择后confirm确认）|
| |Parallel：水平正装|
| |Left：侧装左|
| |Right：侧装右|
|Joint enable status 文本框|六位显示关节使能状态（1为使能，0为失能，底座上数第一个关节在前）|
|Cancel按钮|取消当前操作|
|Exit按钮|关闭窗口|

## Q$A

- **报错** ：libGL error: MESA-LOADER: failed to open iris: /usr/lib/dri/iris_dri.so: 无法打开共享目标文件: 没有那个文件或目录 (search paths /usr/lib/x86_64-linux-gnu/dri:\$${ORIGIN}/dri:/usr/lib/dri, suffix _dri)

- **解决** ：

    ```bash
    conda activate pyqt5
    conda install -c conda-forge gcc
    ```

## 注意事项

- 需要先激活can设备，并且设置正确的波特率，才可以读取机械臂消息或者控制机械臂
- `C_PiperInterface_V3` 接收已激活的 CAN 接口名称，可用 `ip link` 查看。
- 有时执行can发送，终端反馈Message NOT sent，是can模块没有成功连接设备，先检查模块与机械臂的连接状态，然后将机械臂断电后上电，再尝试发送
