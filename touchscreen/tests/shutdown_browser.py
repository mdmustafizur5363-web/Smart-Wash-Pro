"""Check the production touchscreen UI against an isolated server with mocked poweroff."""

import asyncio
import base64
from contextlib import nullcontext
import importlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from urllib.request import Request, urlopen

from websockets.asyncio.client import connect


KEY = b'\xca' * 32
PORT = 18092
BASE = f'http://127.0.0.1:{PORT}'
REPO = Path(__file__).resolve().parents[2]


def serve():
    from backend.app import main
    from backend.app.api import shutdown as api
    from backend.app.services.shutdown import ShutdownCoordinator
    from scripts.shutdown_credential import HEADER, KioskCredential
    import uvicorn

    assert os.environ['DATABASE_URL'].startswith('sqlite+aiosqlite:////tmp/bravion-kiosk-browser.')
    api.KIOSK_HOST = f'127.0.0.1:{PORT}'
    api.KIOSK_ORIGIN = BASE
    calls = []
    proof_log = Path(os.environ['BRAVION_BROWSER_PROOFS'])

    async def mock_poweroff(verify, _fd, accepted):
        await verify()
        await asyncio.sleep(0.3)
        calls.append('mocked')
        accepted.set_result(None)
        await asyncio.sleep(1)

    main.load_credential = lambda: KioskCredential(KEY)
    main.REPLAY_RUNTIME = proof_log.parent
    main.ShutdownCoordinator = lambda run, database: ShutdownCoordinator(run, database, nullcontext, mock_poweroff)

    @main.app.middleware('http')
    async def observe(request, call_next):
        if proof := request.headers.get(HEADER):
            with proof_log.open('a') as stream:
                stream.write(proof + '\n')
            assert proof not in str(request.url)
        return await call_next(request)

    @main.app.get('/__shutdown_test_calls')
    def count():
        return {'calls': len(calls)}

    uvicorn.run(main.app, host='127.0.0.1', port=PORT, access_log=True, proxy_headers=False)


def launch(profile):
    from scripts.shutdown_credential import KioskCredential

    sys.path.insert(0, str(REPO / 'scripts'))
    launcher = importlib.import_module('start_shutdown_kiosk')
    arguments = launcher.chromium_arguments(profile, BASE, (
        '--headless', '--no-sandbox', '--disable-dev-shm-usage', '--disable-background-networking',
        '--remote-debugging-port=0',
    ))
    pid, command, result = launcher.start_chromium(arguments)
    (profile.parent / 'chromium-pid').write_text(str(pid))
    try:
        launcher.ChromiumPipe(command, result).serve(BASE, KioskCredential(KEY))
    finally:
        os.close(command)
        os.close(result)
        os.kill(pid, 15)
        os.waitpid(pid, 0)


class Browser:
    def __init__(self, socket):
        self.socket = socket
        self.sequence = 0

    async def send(self, method, **params):
        self.sequence += 1
        await self.socket.send(json.dumps({'id': self.sequence, 'method': method, 'params': params}))
        while True:
            reply = json.loads(await asyncio.wait_for(self.socket.recv(), 8))
            if reply.get('id') == self.sequence:
                assert 'error' not in reply, reply
                return reply['result']

    async def js(self, expression):
        reply = await self.send('Runtime.evaluate', expression=expression, returnByValue=True, awaitPromise=True)
        assert 'exceptionDetails' not in reply, reply
        return reply['result'].get('value')

    async def wait(self, expression):
        for _ in range(60):
            if await self.js(f'Boolean({expression})'):
                return
            await asyncio.sleep(0.1)
        raise AssertionError(f'UI condition not reached: {expression}')


def calls():
    with urlopen(BASE + '/__shutdown_test_calls', timeout=3) as response:
        return json.load(response)['calls']


async def test_ui(debug_url, ordinary_url, work):
    trigger = "document.querySelector('.shutdown-trigger')"
    async with connect(ordinary_url) as socket:
        ordinary = Browser(socket)
        await ordinary.wait(f'{trigger}?.disabled && document.body.innerText.includes("Backend online")')
        assert await ordinary.js("""fetch('/api/v1/system/shutdown', {
            method: 'POST', headers: {'X-Bravion-Shutdown-Intent': 'kiosk'}
        }).then(response => response.status)""") == 403
        assert calls() == 0

    async with connect(debug_url, max_size=8 * 1024 * 1024) as socket:
        browser = Browser(socket)
        await browser.send('Page.enable')
        await browser.send('Emulation.setDeviceMetricsOverride', width=1024, height=600, deviceScaleFactor=1, mobile=False)
        modal = "document.querySelector('.shutdown-dialog')"
        await browser.wait(f'{trigger} && !{trigger}.disabled && !location.hash')
        assert await browser.js("""fetch('/api/v1/system/shutdown/access?spoof=1', {
            method: 'POST', headers: {'X-Bravion-Shutdown-Intent': 'kiosk'}
        }).then(response => response.status)""") == 403
        await browser.send('Page.reload')
        await browser.wait(f'{trigger} && !{trigger}.disabled && !location.hash')
        await browser.wait('document.querySelector(".home-grid")')
        layout = f'''(() => {{const box={trigger}.getBoundingClientRect(), header=document.querySelector('.app-header').getBoundingClientRect();
            return box.width>=44 && box.height>=44 && box.right<=header.right && box.top>=header.top
              && document.documentElement.scrollWidth<=innerWidth}})()'''
        assert await browser.js(layout)
        await browser.js(f'{trigger}.click()')
        await browser.wait(f'{modal}?.open')
        assert await browser.js('document.activeElement.textContent === "Cancel"')
        assert await browser.js(f'{modal}.innerText.includes("Are you sure you want to shut down BRAVION Smart Wash Pro?")')
        assert await browser.js(f'{modal}.getBoundingClientRect().bottom<=innerHeight')
        screenshot = await browser.send('Page.captureScreenshot', format='png')
        (work / 'shutdown-dialog-1024x600.png').write_bytes(base64.b64decode(screenshot['data']))
        await browser.js(f'{modal}.querySelector("button").click()')
        await browser.wait(f'!{modal}.open && document.activeElement==={trigger}')
        assert calls() == 0
        await browser.js(f'{trigger}.click()')
        await browser.wait(f'{modal}?.open')
        for event in ('rawKeyDown', 'keyUp'):
            await browser.send('Input.dispatchKeyEvent', type=event, key='Escape', code='Escape', windowsVirtualKeyCode=27)
        await browser.wait(f'!{modal}.open')
        assert calls() == 0
        await browser.send('Emulation.setDeviceMetricsOverride', width=390, height=640, deviceScaleFactor=1, mobile=False)
        assert await browser.js(layout)
        await browser.js(f'{trigger}.click()')
        await browser.wait(f'{modal}?.open')
        assert await browser.js(f'{modal}.getBoundingClientRect().bottom<=innerHeight')
        await browser.js(f'''(() => {{const button={modal}.querySelector('button.danger');button.click();button.click()}})()''')
        await browser.wait(f'{modal}.innerText.includes("Shutting down safely...")')
        assert calls() == 1
        await browser.wait(f'{modal}.innerText.includes("Shutdown was safely aborted")')
        history = json.dumps(await browser.send('Page.getNavigationHistory'))
        page = await browser.js('JSON.stringify({url: location.href, cookies: document.cookie, local: localStorage, session: sessionStorage})')
        proofs = (work / 'observed-proofs').read_text().splitlines()
        assert len(proofs) > 1 and len(set(proofs)) == len(proofs)
        chromium_pid = int((work / 'chromium-pid').read_text())
        locations = [history, page, Path(f'/proc/{chromium_pid}/cmdline').read_text(), (work / 'processes.log').read_text()]
        for proof in proofs:
            assert all(proof not in location for location in locations)
        assert KEY.hex() not in ''.join(locations)
        print('Browser PASS: private pipe, ordinary tab denied, clean URL/history/argv/logs/storage, reload, two layouts, confirmation, cancellation, duplicate suppression and abort recovery')


def main():
    work = Path(tempfile.mkdtemp(prefix='bravion-kiosk-browser.'))
    environment = {**os.environ, 'DATABASE_URL': f'sqlite+aiosqlite:///{work}/ui.sqlite3',
                   'HARDWARE_MODE': 'simulation', 'PYTHONDONTWRITEBYTECODE': '1', 'PYTHONPATH': str(REPO),
                   'BRAVION_BROWSER_PROOFS': str(work / 'observed-proofs')}
    children = []
    print(f'Browser test and screenshot: {work}', flush=True)
    with (work / 'processes.log').open('wb') as logs:
        try:
            children.append(subprocess.Popen([sys.executable, __file__, '--server'], cwd=REPO, env=environment,
                                             stdout=logs, stderr=logs))
            for _ in range(60):
                assert children[0].poll() is None, 'Isolated server did not bind'
                try:
                    assert calls() == 0
                    break
                except OSError:
                    time.sleep(0.1)
            else:
                raise RuntimeError('Isolated server did not start')
            profile = work / 'chromium'
            children.append(subprocess.Popen([sys.executable, __file__, '--launcher', str(profile)], cwd=REPO,
                                             env=environment, stdout=logs, stderr=logs, start_new_session=True))
            port_file = profile / 'DevToolsActivePort'
            for _ in range(80):
                if port_file.is_file():
                    break
                assert children[-1].poll() is None, 'Chromium launcher exited'
                time.sleep(0.1)
            port = int(port_file.read_text().splitlines()[0])
            with urlopen(f'http://127.0.0.1:{port}/json/list', timeout=3) as response:
                target = next(item for item in json.load(response) if item['type'] == 'page')
            with urlopen(Request(f'http://127.0.0.1:{port}/json/new?{BASE}/touchscreen/', method='PUT'), timeout=3) as response:
                ordinary = json.load(response)
            asyncio.run(test_ui(target['webSocketDebuggerUrl'], ordinary['webSocketDebuggerUrl'], work))
        finally:
            for child in reversed(children):
                if child.poll() is None:
                    if child is children[-1] and len(children) == 2:
                        os.killpg(child.pid, 15)
                    else:
                        child.terminate()
                child.wait(timeout=10)
            (work / 'observed-proofs').unlink(missing_ok=True)


if __name__ == '__main__':
    if '--server' in sys.argv:
        serve()
    elif '--launcher' in sys.argv:
        launch(Path(sys.argv[-1]))
    else:
        main()
