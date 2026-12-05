"""Re-encode UI animation videos so they loop with no visible jump.

The last ``fade`` seconds are cross-faded into the first ``fade`` seconds, so the
final frame flows straight into the first one. Audio is dropped (the UI plays
these muted) and large sources are scaled to at most 1920px wide.

    pip install imageio-ffmpeg      # free static ffmpeg, no system install
    python scripts/make_loop_safe.py web/ice-motion.mp4 ...
"""
import argparse
import re
import subprocess
import sys
from pathlib import Path


def ffmpeg():
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except ImportError:
        return 'ffmpeg'


def duration(exe, path):
    info = subprocess.run([exe, '-i', str(path)], capture_output=True, text=True).stderr
    h, m, s = re.search(r'Duration: (\d+):(\d+):([\d.]+)', info).groups()
    return int(h) * 3600 + int(m) * 60 + float(s)


def loop_safe(exe, path, fade):
    length = duration(exe, path)
    fade = min(fade, length / 4)
    out = path.with_suffix('.loop.mp4')
    graph = (f'[0:v]scale=\'min(1920,iw)\':-2,setsar=1,format=yuv420p,split[a][b];'
             f'[a]trim={fade}:{length},setpts=PTS-STARTPTS[body];'
             f'[b]trim=0:{fade},setpts=PTS-STARTPTS[head];'
             f'[body][head]xfade=transition=fade:duration={fade}:offset={length - 2 * fade:.3f}[v]')
    subprocess.run([exe, '-y', '-loglevel', 'error', '-i', str(path), '-filter_complex', graph, '-map', '[v]',
                    '-an', '-c:v', 'libx264', '-preset', 'slow', '-crf', '23', '-movflags', '+faststart',
                    str(out)], check=True)
    out.replace(path)
    print(f'{path}: {length:.2f}s -> {duration(exe, path):.2f}s loop-safe, {path.stat().st_size / 1e6:.1f} MB')


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('videos', nargs='+', type=Path)
    parser.add_argument('--fade', type=float, default=0.5, help='cross-fade seconds (default 0.5)')
    args = parser.parse_args()
    exe = ffmpeg()
    for video in args.videos:
        loop_safe(exe, video, args.fade)
    return 0


if __name__ == '__main__':
    sys.exit(main())
