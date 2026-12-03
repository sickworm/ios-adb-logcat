"""Resolve actual running iOS executable paths to installed bundle identifiers."""
import asyncio
import json
import logging
from pathlib import Path
import tempfile
from urllib.parse import unquote, urlparse

LOG = logging.getLogger('ios-adb-logcat')


def resolve_packages(apps, processes):
    roots = sorted(((unquote(urlparse(a['url']).path).rstrip('/') + '/', a['bundleIdentifier'])
                    for a in apps if a.get('url') and a.get('bundleIdentifier')), reverse=True)
    result = {}
    for process in processes:
        path = unquote(urlparse(process.get('executable', '')).path)
        matches = [(root, bundle) for root, bundle in roots if path.startswith(root)]
        if matches:
            # Longest containing app wins. Equal-length conflicting roots are ambiguous.
            length = max(len(root) for root, _ in matches)
            bundles = {bundle for root, bundle in matches if len(root) == length}
            if len(bundles) == 1:
                result[int(process['processIdentifier'])] = next(iter(bundles))
    return result


async def device_info(udid, kind):
    with tempfile.TemporaryDirectory(prefix='ios-adb-') as temp:
        output = Path(temp) / 'info.json'
        proc = await asyncio.create_subprocess_exec('xcrun', 'devicectl', 'device', 'info', kind,
            '--device', udid, '--json-output', str(output), stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL)
        try:
            await asyncio.wait_for(proc.wait(), 15)
            if proc.returncode:
                raise RuntimeError(f'devicectl {kind} exited {proc.returncode}')
            return json.loads(output.read_text())['result']
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()


class PackageRegistry:
    def __init__(self, udid):
        self.udid = udid
        self.packages = {}
        self.changed = asyncio.Condition()
        self.revision = 0

    async def run(self):
        apps = []
        refresh_at = 0
        warned = False
        while True:
            try:
                if asyncio.get_running_loop().time() >= refresh_at:
                    apps = (await device_info(self.udid, 'apps'))['apps']
                    refresh_at = asyncio.get_running_loop().time() + 30
                processes = (await device_info(self.udid, 'processes'))['runningProcesses']
                packages = resolve_packages(apps, processes)
                warned = False
            except (OSError, RuntimeError, ValueError, KeyError, asyncio.TimeoutError) as exc:
                if not warned:
                    LOG.warning('Package discovery unavailable: %s', exc)
                    warned = True
                packages = {}
            async with self.changed:
                if packages != self.packages:
                    self.packages = packages
                    self.revision += 1
                    self.changed.notify_all()
                    LOG.info('Resolved %d application processes', len(packages))
            await asyncio.sleep(3)

    async def tracker(self):
        previous = {}
        revision = -1
        while True:
            async with self.changed:
                await self.changed.wait_for(lambda: revision != self.revision)
                current = self.packages.copy()
                revision = self.revision
            lines = [f'- {pid}\n' for pid in previous if previous[pid] != current.get(pid)]
            lines += [f'+ {pid} {bundle}\n' for pid, bundle in current.items() if previous.get(pid) != bundle]
            previous = current
            if lines:
                yield ''.join(lines).encode()
