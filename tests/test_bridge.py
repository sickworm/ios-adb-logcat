import asyncio
import datetime as dt
import unittest
import re
from ios_adb_logcat import Bridge, Collector, Connection, HEADER, Record, parse_line


class ParserTest(unittest.TestCase):
    def test_real_device_format(self):
        r = parse_line('Dec  3 15:01:10.000734 kernel()[0] <Notice>: hello 中文', dt.datetime(2026, 12, 3))
        self.assertEqual((r.pid, r.process, r.level, r.message), (0, 'kernel', 'I', 'hello 中文'))
        self.assertIn(b'I/kernel', r.render())
        self.assertRegex(r.render().splitlines()[0].decode(), r'^\[ +\d+\.\d{3} +\d+: *\w+ +[VDIWEAF]/.* +]$')

    def test_year_rollover(self):
        r = parse_line('Dec 31 23:59:59 app[12] <Error>: failure', dt.datetime(2027, 1, 1))
        self.assertEqual(dt.datetime.fromtimestamp(r.timestamp).year, 2026)
        self.assertIsNone(parse_line('[connected:udid]'))


class BridgeTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.collector = Collector('test', 2)
        self.bridge = Bridge(self.collector, 'Test iPhone', '26.5')

    async def test_history_clear_and_live(self):
        for i in range(3):
            self.collector.sequence += 1
            self.collector.records.append((i+1, Record(100+i, i, 'app', 'I', str(i))))
        data = b''.join([x async for x in self.bridge.execute('export ANDROID_LOG_TAGS="\'\'"; exec logcat -v long -v epoch -t 1')])
        self.assertIn(b'\n2\n', data)
        self.assertNotIn(b'\n1\n', data)
        self.assertEqual([x async for x in self.bridge.execute('logcat -c')], [])
        self.assertFalse(self.collector.records)
        stream = self.collector.stream()
        pending = asyncio.create_task(anext(stream))
        await asyncio.sleep(0)
        async with self.collector.changed:
            self.collector.sequence += 1
            self.collector.records.append((self.collector.sequence, Record(103, 8, 'app', 'E', 'live')))
            self.collector.changed.notify_all()
        self.assertEqual((await asyncio.wait_for(pending, 1)).message, 'live')
        await stream.aclose()

    async def test_command_never_executes_host_shell(self):
        with self.assertRaises(ValueError):
            _ = [x async for x in self.bridge.execute('rm -rf /tmp/example')]

    async def test_real_adb_shell_v2_transport(self):
        # Exercises wire framing with the same abbreviated service Studio uses.
        handlers = set()
        async def accept(r, w):
            task = asyncio.current_task()
            handlers.add(task)
            try:
                await Connection(r, w, self.bridge).run()
            finally:
                handlers.discard(task)
        server = await asyncio.start_server(accept, '127.0.0.1', 0)
        r, w = await asyncio.open_connection('127.0.0.1', server.sockets[0].getsockname()[1])
        async def send(cmd, a0=0, a1=0, data=b''):
            c = int.from_bytes(cmd.encode(), 'little')
            w.write(HEADER.pack(c, a0, a1, len(data), sum(data), c ^ 0xffffffff)+data)
            await w.drain()
        async def read():
            c, a0, a1, n, _, _ = HEADER.unpack(await r.readexactly(24))
            return c.to_bytes(4, 'little'), a0, a1, await r.readexactly(n)
        await send('CNXN', 0x01000000, 4096, b'host::\0')
        self.assertEqual((await read())[0], b'CNXN')
        await send('OPEN', 7, 0, b'shell,v2:getprop ro.build.version.sdk\0')
        cmd, local, _, _ = await read()
        self.assertEqual(cmd, b'OKAY')
        cmd, _, _, data = await read()
        self.assertEqual(data, b'\x01\x03\x00\x00\x0030\n')
        await send('OKAY', 7, local)
        _, _, _, exit_packet = await read()
        self.assertEqual(exit_packet, b'\x03\x01\x00\x00\x00\x00')
        await send('OKAY', 7, local)
        self.assertEqual((await read())[0], b'CLSE')
        w.close()
        await w.wait_closed()
        server.close()
        await server.wait_closed()
        await asyncio.gather(*list(handlers))
