"""User-facing command and local service lifecycle."""
import argparse
import fcntl
import os
from pathlib import Path
import platform
import shutil
import signal
import subprocess
import sys
import time

STATE = Path.home() / 'Library/Application Support/ios-adb-logcat'
SERVER = Path(__file__).with_name('ios_adb_logcat.py')


def environment():
    candidates = [Path(os.environ.get(k, '')) / 'platform-tools' for k in ('ANDROID_HOME', 'ANDROID_SDK_ROOT') if os.environ.get(k)]
    candidates += [Path.home() / 'Library/Android/sdk/platform-tools', Path('/opt/homebrew/bin'), Path('/usr/local/bin')]
    os.environ['PATH'] = os.environ.get('PATH', '') + os.pathsep + os.pathsep.join(str(p) for p in candidates if p.is_dir())


def doctor():
    environment()
    ok = platform.system() == 'Darwin' and sys.version_info >= (3, 11)
    print(f'{"OK" if ok else "FAIL"} macOS / Python 3.11+: {platform.system()} / {platform.python_version()}')
    for name in ('adb', 'idevice_id', 'ideviceinfo', 'idevicesyslog'):
        path = shutil.which(name)
        print(f'{"OK" if path else "FAIL"} {name}: {path or "missing"}')
        ok = bool(path) and ok
    try:
        p = subprocess.run(['xcrun', '--find', 'devicectl'], capture_output=True, text=True, timeout=10)
        found = p.returncode == 0
        print(f'{"OK" if found else "FAIL"} devicectl: {p.stdout.strip() or "install full Xcode and select it with xcode-select"}')
        ok = found and ok
        if shutil.which('idevice_id'):
            p = subprocess.run(['idevice_id', '-l'], capture_output=True, text=True, timeout=10)
            devices = p.stdout.splitlines()
            print(f'INFO connected USB iPhones: {len(devices)}' + (' (connect and trust your Mac before start)' if not devices else ''))
    except (OSError, subprocess.TimeoutExpired) as exc:
        print(f'FAIL environment check: {exc}')
        ok = False
    if not ok:
        print('Install missing tools: brew install libimobiledevice; brew install --cask android-platform-tools')
    return ok


def alive(pid):
    try:
        p = subprocess.run(['ps', '-p', str(pid), '-o', 'command='], capture_output=True, text=True, timeout=5)
        return p.returncode == 0 and str(SERVER) in p.stdout
    except (OSError, subprocess.TimeoutExpired):
        return False


def main():
    parser = argparse.ArgumentParser(description='iPhone logs in Android Studio native Logcat')
    parser.add_argument('action', nargs='?', default='start', choices=['start', 'stop', 'restart', 'status', 'doctor', 'logs', 'run'])
    parser.add_argument('--port', type=int, default=15555)
    parser.add_argument('--udid')
    parser.add_argument('--buffer', type=int, default=20000)
    parser.add_argument('--verbose', action='store_true')
    args = parser.parse_args()
    if not 1 <= args.port <= 65535 or args.buffer <= 0:
        parser.error('port must be 1..65535 and buffer must be positive')
    environment()
    if args.action == 'doctor':
        raise SystemExit(0 if doctor() else 1)
    STATE.mkdir(parents=True, exist_ok=True, mode=0o700)
    pidfile = STATE / f'{args.port}.pid'
    ready = STATE / f'{args.port}.ready'
    logfile = STATE / f'{args.port}.log'
    if args.action == 'logs':
        if not logfile.exists():
            parser.exit(1, 'No logs yet. Run ios-adb-logcat start first.\n')
        os.execvp('tail', ['tail', '-n', '50', '-f', str(logfile)])
    server_args = ['--port', str(args.port), '--buffer', str(args.buffer)]
    if args.udid:
        server_args += ['--udid', args.udid]
    if args.verbose:
        server_args += ['--verbose']
    if args.action == 'run':
        if not doctor():
            raise SystemExit(1)
        os.execv(sys.executable, [sys.executable, str(SERVER), *server_args])
    with (STATE / f'{args.port}.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            pid = int(pidfile.read_text())
        except (OSError, ValueError):
            pid = None
        running = pid is not None and alive(pid)
        if args.action == 'status':
            print(f'running pid={pid}, device=127.0.0.1:{args.port}' if running else 'stopped')
            return
        if args.action in ('stop', 'restart'):
            if running:
                os.kill(pid, signal.SIGINT)
                deadline = time.monotonic() + 10
                while alive(pid) and time.monotonic() < deadline:
                    time.sleep(.1)
                if alive(pid):
                    parser.exit(1, f'Service did not stop; PID {pid}. See {logfile}\n')
            pidfile.unlink(missing_ok=True)
            ready.unlink(missing_ok=True)
            print('stopped')
            if args.action == 'stop':
                return
            running = False
        if running:
            print(f'already running pid={pid}, device=127.0.0.1:{args.port}')
            return
        if not doctor():
            raise SystemExit(1)
        ready.unlink(missing_ok=True)
        with logfile.open('ab') as output:
            proc = subprocess.Popen([sys.executable, str(SERVER), *server_args, '--ready-file', str(ready)], stdin=subprocess.DEVNULL, stdout=output, stderr=output, start_new_session=True)
        pidfile.write_text(str(proc.pid))
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                pidfile.unlink(missing_ok=True)
                parser.exit(1, f'Start failed:\n{logfile.read_text(errors="replace")[-2000:]}\n')
            if ready.exists() and ready.read_text().strip() == str(proc.pid):
                print(f'Started: 127.0.0.1:{args.port} (PID {proc.pid}). Select this device in Android Studio Logcat.')
                print(f'Logs: {logfile}')
                return
            time.sleep(.1)
        os.kill(proc.pid, signal.SIGINT)
        parser.exit(1, f'Start timed out. See {logfile}\n')


if __name__ == '__main__':
    main()
