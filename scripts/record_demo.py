"""Record the README demo from the real app (real model, real saved predictions).

Starts an isolated server on a free port (no background worker), signs in a local
demo account, walks through the main NHL pages with Playwright video recording,
then writes docs/media/demo.mp4 and docs/media/demo.gif.

    pip install playwright imageio-ffmpeg && python -m playwright install chromium
    python scripts/record_demo.py          # needs data/ (see docs/DATA.md)

Use a copy of data/ — the demo account is added to its SQLite database.
"""
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

import auth  # noqa: E402
from production import create_application  # noqa: E402
from waitress import create_server  # noqa: E402

OUT = ROOT / 'docs' / 'media'
PAGES = [  # (path, seconds to linger, optional scroll)
    ('/', 7, True), ('/predictions', 8, True), ('/performance', 7, True), ('/model', 7, True),
    ('/?sport=football', 5, False), ('/goal-prediction', 5, False),
]


def free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def ffmpeg():
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def main():
    from playwright.sync_api import sync_playwright
    port = free_port()
    application = create_application(start_worker=False, port=port)
    server = create_server(application, host='127.0.0.1', port=port, threads=8)
    threading.Thread(target=server.run, daemon=True).start()
    try:
        user = auth.create_user('demo@iceedge.local', 'demo-password-not-secret')
    except auth.AuthError:
        user = {'id': auth.verify_user('demo@iceedge.local', 'demo-password-not-secret')['id']}
    token = auth.issue_session(user['id'])
    base = f'http://127.0.0.1:{port}'
    raw = Path(tempfile.mkdtemp())
    with sync_playwright() as p:
        browser = p.chromium.launch()
        context = browser.new_context(viewport={'width': 1280, 'height': 720}, record_video_dir=str(raw),
                                      record_video_size={'width': 1280, 'height': 720})
        context.add_cookies([{'name': 'ie_session', 'value': token, 'url': base}])
        page = context.new_page()
        for path, linger, scroll in PAGES:
            page.goto(base + path, wait_until='networkidle', timeout=60000)
            time.sleep(linger * (.5 if scroll else 1))
            if scroll:
                for _ in range(6):
                    page.mouse.wheel(0, 260)
                    time.sleep(linger * .5 / 6)
        video = page.video.path()
        context.close()
        browser.close()
    OUT.mkdir(parents=True, exist_ok=True)
    exe = ffmpeg()
    subprocess.run([exe, '-y', '-loglevel', 'error', '-i', video, '-vf', 'fps=24,scale=1280:-2', '-an',
                    '-c:v', 'libx264', '-crf', '28', '-preset', 'slow', '-pix_fmt', 'yuv420p', '-movflags', '+faststart',
                    str(OUT / 'demo.mp4')], check=True)
    subprocess.run([exe, '-y', '-loglevel', 'error', '-i', video, '-vf',
                    'fps=6,scale=640:-2:flags=lanczos,split[a][b];[a]palettegen=max_colors=64[p];[b][p]paletteuse=dither=bayer:bayer_scale=4',
                    '-loop', '0', str(OUT / 'demo.gif')], check=True)
    shutil.rmtree(raw, ignore_errors=True)
    for name in ('demo.mp4', 'demo.gif'):
        print(name, f'{(OUT / name).stat().st_size / 1e6:.1f} MB')


if __name__ == '__main__':
    main()
