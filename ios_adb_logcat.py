"""Local, deliberately limited adbd implementation for iOS system logs."""
import argparse
import asyncio
import contextlib
import datetime as dt
import logging
import os
import re
import shlex
import shutil
import struct
from pathlib import Path
from collections import deque
from dataclasses import dataclass
from package_registry import PackageRegistry

LOG = logging.getLogger('ios-adb-logcat')
HEADER = struct.Struct('<6I')
MAX_PAYLOAD = 4096
TRACKER_PATH = "/data/local/tmp/.studio/process-tracker"
TRACKER_SETUP = "mkdir -p /data/local/tmp/.studio; chmod 755 /data/local/tmp/.studio; chown shell:shell /data/local/tmp/.studio"
SYSLOG = re.compile(r'^(\w{3}\s+\d+\s+\d\d:\d\d:\d\d(?:\.\d+)?)\s+(.+)\[(\d+)\]\s+<(\w+)>:\s?(.*)$')
LEVELS = {'debug': 'D', 'info': 'I', 'notice': 'I', 'default': 'I', 'warning': 'W', 'error': 'E', 'fault': 'F', 'critical': 'F', 'alert': 'F', 'emergency': 'F'}


@dataclass(frozen=True)
class Record:
    timestamp: float
    pid: int
    process: str
    level: str
    message: str

    def render(self, epoch=True):
        stamp = f'{self.timestamp:.3f}' if epoch else dt.datetime.fromtimestamp(self.timestamp).strftime('%m-%d %H:%M:%S.%f')[:-3]
        # TID is unavailable in this collector. Zero is an explicit unknown sentinel.
        tag = self.process.replace('\n', ' ').replace(']', '_')
        return f'[ {stamp} {self.pid:5d}:    0 {self.level}/{tag} ]\n{self.message}\n\n'.encode()


def parse_line(line, now=None):
    match = SYSLOG.match(line)
    if not match:
        return None
    stamp, process, pid, level, message = match.groups()
    now = now or dt.datetime.now()
    fmt = '%Y %b %d %H:%M:%S.%f' if '.' in stamp else '%Y %b %d %H:%M:%S'
    try:
        date = dt.datetime.strptime(f'{now.year} {stamp}', fmt)
        if date - now > dt.timedelta(days=180):
            date = date.replace(year=date.year - 1)
    except ValueError:
        return None
    return Record(date.timestamp(), int(pid), process.removesuffix('()'), LEVELS.get(level.lower(), 'I'), message)


class Collector:
    def __init__(self, udid, capacity):
        self.udid = udid
        self.records = deque(maxlen=capacity)
        self.changed = asyncio.Condition()
        self.sequence = 0
        self.processes = {}
        self.online = False

    async def run(self):
        while True:
            proc = None
            try:
                proc = await asyncio.create_subprocess_exec('idevicesyslog', '--no-colors', '-x', '-u', self.udid, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, limit=1024*1024)
                async def errors():
                    async for line in proc.stderr:
                        LOG.warning('collector: %s', line.decode(errors='replace').rstrip())
                stderr_task = asyncio.create_task(errors())
                try:
                    async for raw in proc.stdout:
                        line = raw.decode(errors='replace').rstrip('\r\n')
                        if line.startswith('[connected:'):
                            self.online = True
                            LOG.info('iPhone collector connected')
                        record = parse_line(line)
                        if record:
                            self.online = True
                            self.processes[record.pid] = record.process
                            async with self.changed:
                                self.sequence += 1
                                self.records.append((self.sequence, record))
                                self.changed.notify_all()
                    await proc.wait()
                finally:
                    stderr_task.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await stderr_task
            except (OSError, ValueError) as exc:
                LOG.warning('collector failed: %s', exc)
            finally:
                self.online = False
                if proc and proc.returncode is None:
                    proc.terminate()
                    try:
                        await asyncio.wait_for(proc.wait(), 2)
                    except asyncio.TimeoutError:
                        proc.kill()
                        await proc.wait()
            LOG.warning('iPhone stream ended; retrying in 2 seconds')
            await asyncio.sleep(2)

    async def stream(self, count=None, dump=False):
        cursor = self.sequence
        snapshot = list(self.records)
        if count is not None:
            snapshot = snapshot[-count:]
        for _, record in snapshot:
            yield record
        if dump:
            return
        while True:
            async with self.changed:
                await self.changed.wait_for(lambda: self.sequence > cursor)
                snapshot = [(seq, record) for seq, record in self.records if seq > cursor]
                cursor = self.sequence
            for _, record in snapshot:
                yield record

    def clear(self):
        self.records.clear()


class Stream:
    def __init__(self, connection, local, remote):
        self.connection, self.local, self.remote = connection, local, remote
        self.ack = asyncio.Event()
        self.closed = False
        self.task = None
        self.input = asyncio.StreamReader()
        self.received = 0

    async def write(self, data):
        for offset in range(0, len(data), MAX_PAYLOAD):
            if self.closed:
                raise ConnectionError('closed stream')
            self.ack.clear()
            await self.connection.packet('WRTE', self.local, self.remote, data[offset:offset+MAX_PAYLOAD])
            await asyncio.wait_for(self.ack.wait(), 30)


class Connection:
    def __init__(self, reader, writer, bridge):
        self.reader, self.writer, self.bridge = reader, writer, bridge
        self.streams = {}
        self.next_id = 1
        self.lock = asyncio.Lock()

    async def packet(self, command, arg0=0, arg1=0, data=b''):
        code = int.from_bytes(command.encode(), 'little')
        async with self.lock:
            self.writer.write(HEADER.pack(code, arg0, arg1, len(data), sum(data) & 0xffffffff, code ^ 0xffffffff) + data)
            await self.writer.drain()

    async def run(self):
        try:
            while True:
                code, a0, a1, size, checksum, magic = HEADER.unpack(await self.reader.readexactly(24))
                if magic != code ^ 0xffffffff or size > 1024*1024:
                    raise ValueError('invalid ADB packet')
                data = await self.reader.readexactly(size)
                command = code.to_bytes(4, 'little').decode('ascii')
                if command == 'CNXN':
                    banner = f'device::ro.product.name=ios_logcat;ro.product.model={self.bridge.model};ro.product.device=ios_logcat;features=shell_v2;\0'
                    await self.packet('CNXN', 0x01000000, MAX_PAYLOAD, banner.encode())
                elif command == 'OPEN':
                    local = self.next_id
                    self.next_id += 1
                    stream = Stream(self, local, a0)
                    self.streams[local] = stream
                    await self.packet('OKAY', local, a0)
                    service = data.rstrip(b'\0').decode(errors='replace')
                    LOG.info('ADB request: %s', service)
                    stream.task = asyncio.create_task(self.serve(stream, service))
                elif command == 'OKAY' and a1 in self.streams:
                    self.streams[a1].ack.set()
                elif command == 'WRTE':
                    stream = self.streams.get(a1)
                    if stream:
                        stream.received += len(data)
                        if stream.received > 8 * 1024 * 1024:
                            raise ValueError('ADB input limit exceeded')
                        stream.input.feed_data(data)
                    await self.packet('OKAY', a1, a0)
                elif command == 'CLSE':
                    stream = self.streams.pop(a1, None)
                    if stream:
                        stream.closed = True
                        stream.task.cancel()
                        await self.packet('CLSE', a1, a0)
        except (asyncio.IncompleteReadError, ConnectionError, ValueError, OSError) as exc:
            LOG.debug('ADB disconnected: %s', exc)
        finally:
            tasks = []
            for stream in list(self.streams.values()):
                stream.closed = True
                stream.task.cancel()
                tasks.append(stream.task)
            await asyncio.gather(*tasks, return_exceptions=True)
            self.writer.close()
            with contextlib.suppress(OSError):
                await self.writer.wait_closed()

    async def receive_tracker(self, stream):
        """Accept only Studio's tracker upload, discard bytes; execute our own tracker."""
        async def read(size):
            return await asyncio.wait_for(stream.input.readexactly(size), 15)
        async def fail(message):
            data = message.encode()
            await stream.write(b'FAIL' + struct.pack('<I', len(data)) + data)
        command, size = struct.unpack('<4sI', await read(8))
        if command != b'SEND' or size > 4096:
            await fail('only tracker SEND supported')
            return
        path = (await read(size)).decode(errors='replace').rsplit(',', 1)[0]
        if path != TRACKER_PATH:
            await fail('only Studio process-tracker upload supported')
            return
        total = 0
        while True:
            command, size = struct.unpack('<4sI', await read(8))
            if command == b'DONE':
                await stream.write(b'OKAY' + struct.pack('<I', 0))
                return
            total += size
            if command != b'DATA' or size > 65536 or total > 4 * 1024 * 1024:
                await fail('invalid tracker upload')
                return
            await read(size)

    async def serve(self, stream, service):
        v2 = service.startswith(('shell,v2,', 'shell,v2:'))
        async def output(data, channel=1):
            if v2:
                data = struct.pack('<BI', channel, len(data)) + data
            await stream.write(data)
        status = 0
        try:
            if service == 'sync:':
                await self.receive_tracker(stream)
                return
            if service == 'track-jdwp':
                await stream.write(b'0000')
                await asyncio.Future()
            if not service.startswith(('shell:', 'shell,', 'exec:')):
                raise ValueError(f'unsupported service: {service}')
            command = service.split(':', 1)[1]
            async for data in self.bridge.execute(command):
                await output(data)
        except asyncio.CancelledError:
            stream.closed = True
            raise
        except ValueError as exc:
            status = 1
            await output(f'ios-adb-logcat: {exc}\n'.encode(), 2)
        except (ConnectionError, asyncio.TimeoutError, asyncio.IncompleteReadError):
            return
        finally:
            if not stream.closed:
                with contextlib.suppress(ConnectionError, OSError, asyncio.TimeoutError):
                    if v2:
                        await stream.write(struct.pack('<BIB', 3, 1, status))
                    await self.packet('CLSE', stream.local, stream.remote)
                self.streams.pop(stream.local, None)


class Bridge:
    def __init__(self, collector, name, version):
        self.collector = collector
        self.registry = PackageRegistry(collector.udid)
        self.model = 'iPhone_' + re.sub(r'[^A-Za-z0-9_-]', '_', name)
        self.props = {'ro.build.version.sdk': '30', 'ro.build.version.release': '11', 'ro.product.manufacturer': 'Apple', 'ro.product.model': self.model, 'ro.product.name': 'ios_logcat', 'ro.product.device': 'ios_logcat', 'ro.product.cpu.abi': 'arm64-v8a', 'ro.product.cpu.abilist': 'arm64-v8a', 'ro.serialno': collector.udid, 'ro.build.type': 'user', 'ro.debuggable': '0', 'sys.boot_completed': '1', 'ro.build.version.codename': 'REL', 'ios.version': version, 'ios.device.name': name, 'ro.sf.lcd_density': '320'}

    async def execute(self, command):
        # adb logcat wraps the command in a fixed export/exec preamble.
        command = re.sub(r'^export ANDROID_LOG_TAGS=(?:"[^"\n]*"|\'[^\'\n]*\');\s*exec\s+', '', command)
        args = shlex.split(command)
        if not args:
            raise ValueError('interactive shell unavailable')
        if command == TRACKER_SETUP:
            return
        if args[0] == TRACKER_PATH and len(args) == 3 and args[1] == '--interval' and args[2].isdigit():
            async for event in self.registry.tracker():
                yield event
        elif args[0] == 'getprop':
            result = self.props.get(args[1], '') + '\n' if len(args) > 1 else ''.join(f'[{k}]: [{v}]\n' for k, v in self.props.items())
            yield result.encode()
        elif args[0] == 'logcat':
            if '-c' in args:
                self.collector.clear()
                return
            if '-g' in args:
                yield b'main: ring buffer is 16 MiB (16 MiB consumed), max entry is 65536 B, max payload is 65536 B\n'
                return
            count = None
            for flag in ('-t', '-T'):
                if flag in args:
                    try:
                        count = max(1, int(args[args.index(flag)+1]))
                    except (ValueError, IndexError):
                        raise ValueError('only numeric -t/-T history counts supported')
            async for record in self.collector.stream(count, '-d' in args or '-t' in args):
                yield record.render('epoch' in args)
        elif args == ['pm', 'list', 'features']:
            yield b'feature:android.hardware.type.handheld\n'
        elif args[0] == 'echo':
            yield (' '.join(args[1:])+'\n').encode()
        elif args[0] == 'date' and args[1:] == ['+%s']:
            yield f'{int(dt.datetime.now().timestamp())}\n'.encode()
        elif args[0] in ('ps', 'pidof'):
            if args[0] == 'ps':
                yield ('USER PID PPID VSZ RSS WCHAN ADDR S NAME\n'+''.join(f'mobile {pid} 1 0 0 0 0 S {name}\n' for pid, name in self.collector.processes.copy().items())).encode()
            else:
                yield (' '.join(str(pid) for pid, name in self.collector.processes.items() if name in args[1:])+'\n').encode()
        else:
            raise ValueError(f'unsupported command: {command}')


async def query(*args):
    proc = await asyncio.create_subprocess_exec(*args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    out, err = await proc.communicate()
    if proc.returncode:
        raise RuntimeError(err.decode(errors='replace').strip())
    return out.decode().strip()


async def run(args):
    for tool in ('idevice_id', 'ideviceinfo', 'idevicesyslog', 'adb'):
        if not shutil.which(tool):
            raise RuntimeError(f'missing executable: {tool}')
    devices = (await query('idevice_id', '-l')).splitlines()
    udid = args.udid
    if not udid:
        if len(devices) != 1:
            raise RuntimeError(f'choose --udid from connected devices: {devices}')
        udid = devices[0]
    name = await query('ideviceinfo', '-u', udid, '-k', 'DeviceName')
    version = await query('ideviceinfo', '-u', udid, '-k', 'ProductVersion')
    collector = Collector(udid, args.buffer)
    bridge = Bridge(collector, name, version)
    task = asyncio.create_task(collector.run())
    package_task = asyncio.create_task(bridge.registry.run())
    connections = set()
    async def accept(reader, writer):
        current = asyncio.current_task()
        connections.add(current)
        try:
            await Connection(reader, writer, bridge).run()
        finally:
            connections.discard(current)
    server = await asyncio.start_server(accept, '127.0.0.1', args.port)
    target = f'127.0.0.1:{args.port}'
    try:
        LOG.info('Device: %s / iOS %s / %s', name, version, udid)
        LOG.info('Listening on %s', target)
        if not args.no_connect:
            LOG.info('%s', await query('adb', 'connect', target))
        if getattr(args, 'ready_file', None):
            Path(args.ready_file).write_text(str(os.getpid()))
        # start_server already accepts connections. serve_forever cancellation
        # waits for active clients on Python 3.14 before reaching our cleanup.
        await asyncio.Future()
    finally:
        # Python 3.14 Server.wait_closed waits for clients: close them first.
        server.close()
        if getattr(args, 'ready_file', None):
            Path(args.ready_file).unlink(missing_ok=True)
        task.cancel()
        package_task.cancel()
        for connection in list(connections):
            connection.cancel()
        await asyncio.gather(task, package_task, *list(connections), return_exceptions=True)
        await server.wait_closed()
        if not args.no_connect:
            with contextlib.suppress(Exception):
                await query('adb', 'disconnect', target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ready-file', help=argparse.SUPPRESS)
    parser.add_argument('--udid')
    parser.add_argument('--port', type=int, default=15555)
    parser.add_argument('--buffer', type=int, default=20000)
    parser.add_argument('--no-connect', action='store_true')
    parser.add_argument('--verbose', action='store_true')
    args = parser.parse_args()
    if args.buffer <= 0:
        parser.error('--buffer must be positive')
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    try:
        asyncio.run(run(args))
    except KeyboardInterrupt:
        pass
    except (RuntimeError, OSError) as exc:
        parser.exit(1, f'{exc}\n')


if __name__ == '__main__':
    main()
