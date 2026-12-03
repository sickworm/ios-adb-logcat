# iOS ADB Logcat

**English** | [简体中文](README.zh-CN.md)

Stream iPhone logs into Android Studio's **native Logcat** through a local ADB-compatible device. No IDE plugin or app changes required. The Python code uses only the standard library; log collection uses an installed copy of libimobiledevice.

![iPhone logs in Android Studio native Logcat](screenshot.png)

## Scope

The current product focuses on **iPhone logging in Logcat**: live logs, buffered history, clearing, and package identification. Device properties, a limited shell, and process tracking provide the compatibility that Logcat needs. This is a limited ADB implementation, not a general-purpose iOS device management tool.

## One-prompt AI installation

Paste this prompt into your coding assistant:

> Install and start iOS ADB Logcat from https://github.com/sickworm/ios-adb-logcat on my Mac: read its README, clone the repository and run install.sh, use my existing Homebrew to install missing dependencies, add ios-adb-logcat to PATH, run doctor, connect my only USB iPhone and verify adb log output; let me choose if multiple devices are connected, ask me to handle device trust or Xcode first-run setup when needed, and finish with the Android Studio Logcat device selection and filter instructions.

## Install

Requires macOS, full Xcode, and a USB iPhone that trusts your Mac. The installer checks Python 3.11+, adb, libimobiledevice, and devicectl. It reuses existing tools and uses an existing Homebrew installation to install missing Python, libimobiledevice, or Android platform-tools. If Homebrew or full Xcode is missing, follow the printed instructions and rerun the installer.

```sh
git clone https://github.com/sickworm/ios-adb-logcat.git ios-adb-logcat
cd ios-adb-logcat
./install.sh
export PATH="$HOME/.local/bin:$PATH"  # Apply to this terminal immediately

ios-adb-logcat doctor
ios-adb-logcat start
```

The installer installs the Python package into `~/.local/share/ios-adb-logcat/venv`, links the command to `~/.local/bin/ios-adb-logcat`, and adds PATH entries to `~/.zprofile` and `~/.zshrc` without duplicates. New zsh terminals can use the command directly. For other shells, add `~/.local/bin` to PATH yourself. Once installed, run the command from any directory. The installer does not use sudo or create a login/startup service.

To update: run `ios-adb-logcat stop`, update the source, rerun `./install.sh`, then start again.

## Usage

```sh
ios-adb-logcat start       # Start in the background; select the only connected iPhone
ios-adb-logcat status      # Show service status
ios-adb-logcat stop        # Stop and wait for exit
ios-adb-logcat restart     # Restart
ios-adb-logcat doctor      # Check tools and connected USB devices
ios-adb-logcat logs        # Follow service diagnostics; Ctrl+C stops following
ios-adb-logcat run         # Run in foreground; Ctrl+C stops the service

# With multiple phones, choose a UDID and a distinct port per instance
idevice_id -l
ios-adb-logcat start --udid <UDID> --port 15556
ios-adb-logcat status --port 15556
ios-adb-logcat stop --port 15556
```

`start` checks the environment and waits for service readiness. Startup errors are reported directly. Omitting the subcommand defaults to `start`. If you originally supplied a UDID or a custom buffer size, supply those options again when using `restart`.

The service listens only on `127.0.0.1`, defaults to port 15555, and runs `adb connect` automatically on startup. Background logs and PID files live in `~/Library/Application Support/ios-adb-logcat/`, separated by port. `doctor` also searches standard Android SDK and Homebrew tool directories. Without a phone, it can still check the software environment; `start` requires a connected phone. Multiple phones require an explicit UDID.

In Android Studio's Logcat **Devices** dropdown, select `Apple iPhone_… (127.0.0.1:15555)`.

### Filters and fields

Use `package:mine` when your Android project's applicationId matches the iOS bundle ID. Otherwise, use `package:<iOS bundle ID>` explicitly. For example, if your app uses `com.example.app` on both platforms and its iOS process is named `MyApp`:

```text
package:mine
package:com.example.app
tag~:^MyApp
level:ERROR
tag~:^MyApp level:ERROR
```

Tag contains the collector's process/image label, such as `MyApp(CFNetwork)`. Message text is preserved. PID comes from the collector; unavailable TID is represented as 0. Identified processes show their real bundle ID in the package/process columns; unidentified processes show a value such as `pid-14244`. Hide unnecessary columns using Logcat's Formatting Options.

### Command-line verification

```sh
adb devices -l
adb -s 127.0.0.1:15555 logcat -v long -v epoch -d -t 10
adb -s 127.0.0.1:15555 logcat -v long -v epoch
adb -s 127.0.0.1:15555 logcat -c
```

Only long/epoch log formats are implemented. Numeric `-t`/`-T` values control history size; `-d` dumps and exits; `-c` clears the bridge's in-memory history. The default buffer holds the latest 20,000 records; adjust it with `--buffer`. Older records are evicted when full, and slow consumers may miss evicted records. Phone log messages are not saved to disk by the bridge. Clearing does not delete system logs on the iPhone.

## Implementation and limitations

- **USB iPhone:** idevice_id/ideviceinfo discover device identity; idevicesyslog collects logs continuously and retries two seconds after a stream ends. After restarting the ADB server, reconnect with `adb connect 127.0.0.1:15555`.
- **Package discovery:** devicectl refreshes installed apps every 30 seconds and running processes every three seconds. Full installation paths associate PIDs with bundle IDs, distinguishing different installed versions with the same executable name. New processes have a polling delay; already-parsed historical rows do not automatically receive updated package names. Query failures clear current mappings and degrade gracefully without blocking logs.
- **`package:mine`:** Android Studio derives “mine” from the current Android project's applicationIds. It matches iOS logs when their bundle ID is the same; otherwise use an explicit package filter.
- **ADB compatibility:** CNXN/OPEN/OKAY/WRTE/CLSE, multiplexed streams, per-packet acknowledgements, shell v1/v2, exit codes, getprop, logcat, read-only ps/pidof, empty JDWP tracking, and Studio process-tracker events. Only the fixed tracker upload path is accepted; uploaded binary bytes are discarded and Python supplies compatible events. Uploaded code is never executed on the Mac or phone. Other services/commands fail explicitly and are never passed to the host shell.
- **Compatibility identity:** Android API 30 / Android 11 are fixed compatibility values that select Logcat's text path. Read the actual iOS version using `getprop ios.version`. Do not select the bridge as an APK deployment target. Studio's process-tracker upload is treated only as a compatibility handshake; other Android helpers are rejected.
- **Collection coverage:** visibility depends on idevicesyslog; private fields may remain redacted. Records with timestamp/process/level headers are parsed; standalone continuation lines are not yet assembled. Xcode debugger stdout forwarding, simulator collection, wireless device discovery, and separate subsystem/category fields are not implemented.
- **Unsupported device operations:** general-purpose shell, file transfer, app installation, screenshots, screen recording, and debugging.

## Development and validation

```sh
python3 -m unittest discover -s tests -v
python3 -m py_compile ios_adb_logcat.py package_registry.py cli.py manage.py
bash -n install.sh
```

Tests cover real syslog formatting, year rollover, Logcat's strict three-digit millisecond headers, history/clear/live subscriptions, command restrictions, ADB shell v2 wire interaction, distinct installations sharing an executable name, PID reuse events, and tracker upload path restrictions.

Validated locally on 2026-12-03: installation, PATH command discovery, doctor, background start/stop/restart, and iPhone 11 / iOS 26.5.2 with Android Studio Rabbit 2. Device validation covered ADB connection, real logs, native Logcat rendering, package columns, and `tag~:` / `package:mine` filters. Unplug/replug behavior has not been validated. Simulators are not supported yet.

## Design

A device-protocol bridge reuses the native Logcat UI while keeping adaptation in a standalone local service. It requires maintaining a limited set of responses for IDE device probes. Fixed API 30 selects the text log path; output follows long/epoch formatting strictly. PIDs are preserved, unknown TIDs use an explicit sentinel, and bundle IDs come only from actual installation-path associations. Studio's existing non-JDWP process-tracker protocol supplies package information without simulating a Java debugger.

Collection and device transport are separated: Collector owns shared in-memory history, Bridge handles supported commands, and Connection/Stream implement ADB transport and backpressure. Future simulator or pymobiledevice3 collectors can reuse the same log model.

## License

[MIT](LICENSE) © sickworm.
