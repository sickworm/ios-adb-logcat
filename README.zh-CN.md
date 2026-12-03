# iOS ADB Logcat

[English](README.md) | **简体中文**

用 Python 在 Mac 上模拟一个精简 adbd，把 iPhone 系统日志送进 Android Studio **原生 Logcat**。无需 IDE 插件，无需修改手机 App。Python 无第三方依赖，采集复用系统已安装的 libimobiledevice。

![iPhone logs in Android Studio native Logcat](screenshot.png)

## 功能范围

当前产品功能是将 iPhone 真机日志接入 Android Studio 原生 Logcat。支持实时日志、历史缓冲、清空与包名识别；ADB 设备身份、有限 shell 命令和进程跟踪用于支持 Logcat，不提供完整 ADB 设备管理能力。

## 一句话交给 AI 安装

复制下面这句话给编码助手即可：

> 请在我的 Mac 上安装并启动 https://github.com/sickworm/ios-adb-logcat 的 iOS ADB Logcat：先阅读 README，克隆仓库并执行 install.sh，允许通过已有 Homebrew 安装缺失依赖，将 ios-adb-logcat 加入 PATH，运行 doctor 检查环境，连接唯一的 USB iPhone 并验证 adb 日志；如果有多台设备让我选择，遇到手机信任、Xcode 首次初始化等需要人工操作的步骤再提示我，最后给出 Android Studio Logcat 的设备和过滤用法。

## 安装

需要 macOS、完整 Xcode 和一台已信任 Mac 的 USB iPhone。安装脚本会检查 Python 3.11+、adb、libimobiledevice 和 devicectl；复用现有工具，并通过已有 Homebrew 安装缺失的 Python、libimobiledevice、Android platform-tools。Homebrew 或完整 Xcode 未安装时，脚本会给出提示，完成后重新执行即可。

```sh
git clone https://github.com/sickworm/ios-adb-logcat.git ios-adb-logcat
cd ios-adb-logcat
./install.sh
export PATH="$HOME/.local/bin:$PATH"  # 当前终端立即生效

ios-adb-logcat doctor
ios-adb-logcat start
```

安装脚本将 Python 包安装到 `~/.local/share/ios-adb-logcat/venv`，命令链接到 `~/.local/bin/ios-adb-logcat`，并幂等地把 PATH 添加到 `~/.zprofile` 和 `~/.zshrc`。新开的 zsh 终端直接可用；其他 shell 请自行将 `~/.local/bin` 加入 PATH。安装完可以从任意目录使用，无需保留当前工作目录。不需要 sudo，不创建开机启动项。

更新：先 `ios-adb-logcat stop`，更新源码后重新运行 `./install.sh`，再启动。

## 使用

```sh
ios-adb-logcat start       # 后台启动；自动选择唯一连接的 iPhone
ios-adb-logcat status      # 查看状态
ios-adb-logcat stop        # 停止并等待退出
ios-adb-logcat restart     # 重启
ios-adb-logcat doctor      # 检查环境与 USB 设备数量
ios-adb-logcat logs        # 持续查看服务诊断日志，Ctrl+C 退出查看
ios-adb-logcat run         # 前台运行，Ctrl+C 停止服务

# 多台手机时指定；每个实例使用不同端口
idevice_id -l
ios-adb-logcat start --udid <UDID> --port 15556
ios-adb-logcat status --port 15556
ios-adb-logcat stop --port 15556
```

`start` 每次启动前检查环境，等待服务就绪；启动失败会直接显示错误，不会仅报告“已启动”。省略子命令时默认 start。`restart` 若原先指定了 UDID 或自定义 buffer，需要再次传入相应参数。

服务只监听 127.0.0.1，默认端口 15555，启动时自动执行 adb connect。后台日志与 PID 在 `~/Library/Application Support/ios-adb-logcat/`，按端口区分。`doctor` 会自动寻找标准 Android SDK 和 Homebrew 工具目录，减少 PATH 配置负担。未连接手机时 doctor 可检查软件环境，start 会提示连接设备；多台设备需显式指定 UDID。

在 Android Studio Logcat 的 Devices 中选 `Apple iPhone_… (127.0.0.1:15555)`，可直接使用 `package:mine` 查看当前工程对应的 iOS 应用日志。

例如，当两端标识均为 `com.example.app` 且 iOS 进程名为 `MyApp` 时，可用：

```text
package:mine
package:com.example.app
tag~:^MyApp
level:ERROR
tag~:^MyApp level:ERROR
```

Tag 保存采集器输出的进程/镜像名（如 `MyApp(CFNetwork)`），消息保留原文。PID 为采集值，TID 未知时固定为 0。已识别的进程在包名/进程列显示真实 bundle ID（例如 `com.example.app`）；无法识别时显示 `pid-14244`。可以在 Logcat 的 Formatting Options 中隐藏无用列。

命令行验证：

```sh
adb devices -l
adb -s 127.0.0.1:15555 logcat -v long -v epoch -d -t 10
adb -s 127.0.0.1:15555 logcat -v long -v epoch
adb -s 127.0.0.1:15555 logcat -c
```

只实现 long/epoch 日志格式；数值 -t/-T 控制历史条数，-d 读取后退出，-c 清除桥接内存历史。默认保留最近 20000 条，`--buffer` 可调整；缓冲区满后淘汰旧日志，慢消费者也可能跳过被淘汰日志。不落盘保存手机日志。清空不会删除 iPhone 上的系统日志。

## 当前实现与边界

- USB iPhone：idevice_id/ideviceinfo 发现身份，idevicesyslog 持续采集，断流后每 2 秒重试。重启 ADB server 后可手动执行 `adb connect 127.0.0.1:15555`。
- 包名识别：通过 devicectl 每 30 秒刷新安装应用、每 3 秒刷新运行进程，用完整安装目录将 PID 映射到 bundle ID。同名不同安装版本不会按名称混配；新进程识别存在轮询延迟，已解析的历史行不会自动改写包名。查询失败时清除当前映射并降级，不阻断日志采集。
- `package:mine` 的 mine 由 Android Studio 当前工程的 applicationId 决定；iOS bundle ID 与它一致时直接生效，标识不同的项目使用 `package:<iOS bundle ID>`。
- ADB：CNXN/OPEN/OKAY/WRTE/CLSE、多路流、逐包 ACK、shell v1/v2、退出码；getprop、logcat、只读 ps/pidof、空 JDWP 跟踪；兼容 Studio process-tracker 的事件流。仅接收该 tracker 固定路径的上传并丢弃二进制，由 Python 提供同协议事件，不在 Mac 或手机执行上传文件。其他服务/命令明确失败，不执行宿主 shell。
- Android API 30 / Android 11 为固定兼容身份，选择原生 Logcat 文本读取路径；真实 iOS 版本保存在 `getprop ios.version`。这不具备 Android 运行能力，请勿将桥接设备作为 APK 部署目标。IDE 的 process-tracker 上传仅作为兼容握手处理，其他 Android 辅助程序会被拒绝。
- 采集依赖 idevicesyslog 实际可见内容；隐私字段可能显示 private。当前解析有时间/进程/级别头的记录，不带头的独立续行尚未组装。未实现 Xcode 调试器 stdout 转发、模拟器采集、无线设备发现、iOS subsystem/category 的独立字段。
- 暂无通用 shell、文件传输、安装、截图、屏幕录制或调试器能力。

## 开发验证

```sh
python3 -m unittest discover -s tests -v
python3 -m py_compile ios_adb_logcat.py package_registry.py cli.py manage.py
bash -n install.sh
```

测试覆盖真实 syslog 格式、跨年、Logcat 严格三位毫秒头、历史/清空/持续订阅、命令白名单、完整 ADB shell v2 报文交互、同名安装版本的路径区分、PID 复用事件与 tracker 上传路径限制。

2026-12-03 已验证本机安装、PATH 命令入口、doctor、后台启停与重启。已在本机 iPhone 11 / iOS 26.5.2 和 Android Studio Rabbit 2 验证：ADB 连接、真实日志读取、原生 Logcat 展示、真实包名列以及 `tag~:` / `package:mine` 过滤。未进行拔线重插或模拟器行为验收。

## 设计依据

选择设备协议桥接以直接复用原生 Logcat UI。相比复制 IDE 内部类，把适配集中在独立本机服务；代价是需要为 IDE 实际探测维护有限的 ADB 响应。固定 API 30 避免进入 protobuf 日志读取路径，输出严格遵循 long/epoch 格式。PID 保真，未知 TID 使用明确占位值；bundle ID 仅来自真实安装路径关联。使用 Studio 原有非 JDWP process-tracker 协议提供包名，避免模拟 Java 调试器。

采集与设备服务分离：Collector 维护共享内存历史，Bridge 处理有限命令，Connection/Stream 实现 ADB 传输和背压。后续模拟器或 pymobiledevice3 采集器可以复用同一日志模型。

## 许可证

[MIT](LICENSE) © sickworm。
