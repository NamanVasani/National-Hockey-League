"""Server settings: the local .env loader and command-line options."""

import argparse
import os
import shlex
from pathlib import Path


def load_environment(path):
    """Load local server settings without executing shell expressions."""
    if not path.is_file():
        return
    for line in path.read_text(encoding='utf-8').splitlines():
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        key, separator, value = line.partition('=')
        key = key.strip()
        if not separator or not key.replace('_', '').isalnum() or not key[0].isalpha():
            raise ValueError('Invalid environment setting.')
        parts = shlex.split(value, comments=True)
        if len(parts) > 1:
            raise ValueError(f'Quote values containing spaces for {key}.')
        os.environ.setdefault(key, parts[0] if parts else '')


def parse_args(description=None):
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument('--host', default='127.0.0.1', choices=['127.0.0.1', 'localhost'])
    parser.add_argument('--port', type=int, default=8000)
    parser.add_argument('--data-dir', type=Path)
    parser.add_argument('--model', type=Path)
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error('--port must be between 1024 and 65535')
    return args
