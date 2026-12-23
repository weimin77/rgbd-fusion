"""Loopback-only RGB-D workstation. The browser owns the webcam, the local service owns SSH."""
import argparse
import json
import os
import subprocess
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import cv2
import numpy as np

import fusion

ROOT = Path(__file__).resolve().parent
DATA = ROOT / 'data'
frames = deque(maxlen=20)
condition = threading.Condition()
editing = threading.Lock()
LOGIN_FAILED = '连接失败，请运行 Check.cmd 检查密码、设备公钥和板端程序'
status = '已关闭'
owner = worker = None
last_poll = 0
camera = None
process = None
stop = threading.Event()


def board_ssh(host, command, *, terminal=False):
    """Build the same OpenSSH invocation for diagnostics and streaming."""
    args = ['ssh', '-tt' if terminal else '-T', '-oConnectTimeout=5',
            '-oServerAliveInterval=3', '-oServerAliveCountMax=2']
    env = None
    if board_password:
        helper = ROOT / 'runtime' / 'AskPass.exe'
        if not helper.is_file():
            raise FileNotFoundError('缺少 runtime/AskPass.exe，请完整解压 Windows 便携版')
        env = dict(os.environ, SSH_ASKPASS=str(helper), SSH_ASKPASS_REQUIRE='force',
                   DISPLAY='rgbd', RGBD_SSH_PASSWORD=board_password)
        args.extend(['-oBatchMode=no', '-oPreferredAuthentications=password',
                     '-oNumberOfPasswordPrompts=1', '-oStrictHostKeyChecking=yes',
                     '-oUserKnownHostsFile=board_known_hosts'])
    else:
        args.append('-oBatchMode=yes')
    return dict(args=[*args, '--', host, command], cwd=ROOT, env=env)


# Keep the password out of command lines, web responses and browser launches.
board_password = os.environ.pop('RGBD_SSH_PASSWORD', '') if os.name == 'nt' else ''


def acquire(host):
    global process, status
    while not stop.is_set():
        try:
            with condition:
                if stop.is_set():
                    return
                # A remote terminal turns Ctrl+C into SIGINT for StopMeasurement.
                command = ('stty -echo -onlcr; exec /workspace/tmf8829_demo --i2c /dev/i2c-3 '
                           '--addr 0x41 --mode 0x47 --clusters')
                process = subprocess.Popen(**board_ssh(host, command, terminal=True),
                                           stdin=subprocess.PIPE, stdout=subprocess.PIPE)
            with process as child:
                for line in child.stdout:
                    if stop.is_set() or not line.startswith(b'{'):
                        continue
                    now = time.monotonic()
                    try:
                        f = fusion.from_board(json.loads(line))
                    except (ValueError, KeyError, TypeError) as exc:
                        status = str(exc)
                        continue
                    with condition:
                        frames.append((now, f))
                        condition.notify_all()
                status = 'SSH 已断开，请检查开发板连接'
        except OSError as exc:
            status = str(exc)
        with condition:
            if board_password and not frames:
                status = LOGIN_FAILED
                condition.notify_all()
                return
        stop.wait(2)


# Called under editing so a new session cannot reuse a retiring worker.
def stop_capture(server):
    global owner, worker, process, status
    with condition:
        stop.set()
        child = process
    if child and child.poll() is None:
        try:
            child.stdin.write(b'\x03')
            child.stdin.flush()
            child.wait(timeout=2)
        except (OSError, ValueError, subprocess.TimeoutExpired):
            child.kill()
    if worker:
        worker.join()
    with condition:
        frames.clear()
        server.pair = (None, None)
        owner = worker = process = None
        status = '已关闭'


def start_capture(server, session):
    global owner, worker, status, last_poll
    if owner:
        if owner == session:
            return
        raise ValueError('另一工作台正在采集，请先在该页面关闭')
    owner = session
    status = '正在连接 dToF'
    stop.clear()
    worker = threading.Thread(target=acquire, args=(server.board_host,), daemon=True)
    worker.start()
    with condition:
        condition.wait_for(lambda: frames or status == LOGIN_FAILED, timeout=10)
        if frames:
            last_poll = time.monotonic()
            return
        reason = status
    stop_capture(server)
    raise ValueError('dToF 启动超时，请检查 SSH 和 I²C 连接。' if reason == '正在连接 dToF' else reason)


def nearest(target):
    with condition:
        condition.wait_for(lambda: frames and frames[-1][0] >= target, timeout=.15)
        if not frames:
            raise ValueError(status)
        ts, f = min(frames, key=lambda item: abs(item[0] - target))
        if abs(ts - target) > .15:
            raise ValueError('深度帧超时，请重新冻结')
        return dict(f, arrival_delta_ms=round((ts-target)*1000, 1))


def samples():
    return sorted(DATA.glob('sample-*.npz'))


def action(path, body):
    global camera
    if path == '/freeze':
        frame = nearest(time.monotonic())
        img = cv2.imdecode(np.frombuffer(body, np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            raise ValueError('RGB 解码失败')
        return dict(frame=frame, image=img)
    if path == '/solve':
        model = fusion.solve(samples())
        tmp = DATA / 'model.tmp'
        tmp.write_text(json.dumps(model, indent=2))
        tmp.replace(DATA / 'model.json')
        camera = model
        return model
    if path == '/undo':
        files = samples()
        if files:
            files[-1].rename(files[-1].with_suffix('.bak'))
        return {}
    raise ValueError('未知操作')


class Workstation(ThreadingHTTPServer):
    def service_actions(self):
        # A crashed browser may never send its pagehide beacon.
        if owner and time.monotonic() - last_poll > 8 and editing.acquire(blocking=False):
            try:
                if owner and time.monotonic() - last_poll > 8:
                    stop_capture(self)
            finally:
                editing.release()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, value, mime='application/json', code=200):
        payload = json.dumps(value, allow_nan=False).encode() if isinstance(value, dict) else value
        self.send_response(code)
        self.send_header('Content-Type', mime)
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Length', str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def allowed(self):
        host = self.headers.get('Host')
        return host in (f'localhost:{self.server.server_port}', f'127.0.0.1:{self.server.server_port}')

    def do_GET(self):
        if not self.allowed():
            return self.send_error(403)
        if self.path in ('/', '/app.js', '/cloud', '/cloud.js', '/board.svg'):
            filename, mime = {'/': ('index.html','text/html; charset=utf-8'),
                              '/cloud': ('cloud.html','text/html; charset=utf-8'),
                              '/cloud.js': ('cloud.js','text/javascript'),
                              '/app.js': ('app.js','text/javascript'),
                              '/board.svg': ('board.svg','image/svg+xml')}[self.path]
            return self.reply((ROOT / filename).read_bytes(), mime)
        if self.path == '/board':
            with editing:
                files = samples()
                if files:
                    with np.load(files[0]) as first:
                        rows, cols, square = fusion.board_params(first)
                    return self.reply(dict(rows=rows, cols=cols, square=square))
            return self.reply({})
        if self.path not in ('/live', '/live?xyz=1'):
            return self.send_error(404)
        self.live()

    def live(self):
        global last_poll
        session = self.headers.get('X-Capture-Session', '').encode()
        with condition:
            if session and session == owner:
                last_poll = time.monotonic()
            latest = frames[-1] if frames else None
        model = camera
        info = dict(count=len(samples()), model=model, expired=bool(session and session != owner))
        if latest is None or time.monotonic()-latest[0] > 1:
            return self.reply(dict(info, error=status if not latest else '深度流中断，正在等待新帧'))
        self.reply(dict(info, **fusion.preview(latest[1], model, include_xyz=self.path == '/live?xyz=1')))

    def do_POST(self):
        if not self.allowed() or self.headers.get('Origin') != 'http://' + self.headers['Host']:
            return self.send_error(403)
        if self.path not in ('/start', '/stop', '/freeze', '/sample', '/save', '/solve', '/undo'):
            return self.send_error(404)
        size = int(self.headers.get('Content-Length', 0))
        if not 0 <= size <= 10_000_000:
            return self.send_error(413)
        body = self.rfile.read(size)
        try:
            with editing:
                if self.path in ('/start', '/stop'):
                    if not 1 <= len(body) <= 64:
                        raise ValueError('无效的采集会话')
                    if self.path == '/start':
                        start_capture(self.server, body)
                    elif owner == body:
                        stop_capture(self.server)
                    result = {}
                elif self.path == '/freeze':
                    pair = action(self.path, body)
                    token = str(time.time_ns())
                    self.server.pair = (token, pair)
                    result = dict(token=token, **fusion.preview(pair['frame'], camera, image=pair['image']),
                                  delta=pair['frame']['arrival_delta_ms'])
                elif self.path in ('/sample', '/save'):
                    opts = json.loads(body)
                    token, pair = self.server.pair
                    if pair is None or opts['token'] != token:
                        raise ValueError('请重新冻结')
                    if self.path == '/sample':
                        result = fusion.sample(DATA, token, pair, opts, samples())
                    else:
                        result = fusion.save(DATA, token, pair, camera)
                else:
                    result = action(self.path, body)
                self.reply(dict(result, count=len(samples())))
        except (ValueError, KeyError, OSError, cv2.error, TypeError, np.linalg.LinAlgError) as exc:
            self.reply(dict(error=str(exc)), code=400)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    host_file = DATA / 'board.local'
    default_host = host_file.read_text().strip() if host_file.exists() else 'pico-max'
    parser.add_argument('--host', default=default_host)
    parser.add_argument('--port', default=8869, type=int)
    parser.add_argument('--open-browser', action='store_true', help='启动后打开本机工作台')
    parser.add_argument('--check-board', action='store_true', help='检查 SSH 和板端采集程序后退出')
    args = parser.parse_args()
    if args.check_board:
        check = 'test -x /workspace/tmf8829_demo && test -e /dev/i2c-3 && command -v stty'
        raise SystemExit(subprocess.run(**board_ssh(args.host, check)).returncode)
    DATA.mkdir(exist_ok=True)
    if (DATA / 'model.json').exists():
        camera = json.loads((DATA / 'model.json').read_text())
    server = Workstation(('127.0.0.1', args.port), Handler)
    server.pair = (None, None)
    server.board_host = args.host
    url = f'http://localhost:{server.server_port}'
    print(url, flush=True)
    if args.open_browser:
        import webbrowser
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        with editing:
            stop_capture(server)
        server.server_close()
