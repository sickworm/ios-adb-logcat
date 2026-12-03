import asyncio
import struct
import unittest
from package_registry import PackageRegistry, resolve_packages
from ios_adb_logcat import Connection, TRACKER_PATH


class MappingTest(unittest.TestCase):
    def test_same_executable_name_different_installations(self):
        apps = [
            {'url': 'file:///Apps/one/MyApp.app/', 'bundleIdentifier': 'com.example.app'},
            {'url': 'file:///Apps/two/MyApp.app/', 'bundleIdentifier': 'com.example.app.debug'},
        ]
        processes = [
            {'executable': 'file:///Apps/one/MyApp.app/MyApp', 'processIdentifier': 11},
            {'executable': 'file:///Apps/two/MyApp.app/MyApp', 'processIdentifier': 12},
            {'executable': 'file:///Apps/one/MyApp.app.other/MyApp', 'processIdentifier': 13},
        ]
        self.assertEqual(resolve_packages(apps, processes), {11: 'com.example.app', 12: 'com.example.app.debug'})
        self.assertEqual(resolve_packages(apps + [{'url': apps[0]['url'], 'bundleIdentifier': 'other'}], processes), {12: 'com.example.app.debug'})


class TrackerTest(unittest.IsolatedAsyncioTestCase):
    async def test_pid_reuse_and_process_removal(self):
        registry = PackageRegistry('test')
        registry.packages = {11: 'com.example.app'}
        tracker = registry.tracker()
        self.assertEqual(await anext(tracker), b'+ 11 com.example.app\n')
        pending = asyncio.create_task(anext(tracker))
        await asyncio.sleep(0)
        async with registry.changed:
            registry.packages = {11: 'com.example.app.debug'}
            registry.revision += 1
            registry.changed.notify_all()
        self.assertEqual(await pending, b'- 11\n+ 11 com.example.app.debug\n')
        await tracker.aclose()

    async def test_sync_upload_is_discarded_and_other_paths_rejected(self):
        class InputStream:
            def __init__(self, path):
                self.input = asyncio.StreamReader()
                path = (path + ',320').encode()
                self.input.feed_data(b'SEND' + struct.pack('<I', len(path)) + path + b'DATA' + struct.pack('<I', 3) + b'elf' + b'DONE' + struct.pack('<I', 0))
                self.output = b''
            async def write(self, data):
                self.output += data
        connection = Connection(None, None, None)
        stream = InputStream(TRACKER_PATH)
        await connection.receive_tracker(stream)
        self.assertEqual(stream.output, b'OKAY\0\0\0\0')
        stream = InputStream('/tmp/anything')
        await connection.receive_tracker(stream)
        self.assertTrue(stream.output.startswith(b'FAIL'))
