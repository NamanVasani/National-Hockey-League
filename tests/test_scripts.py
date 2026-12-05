"""Run every legacy test script under one pytest runner.

The project's checks are standalone scripts (``python test_x.py`` / ``node test_x.js``).
Each one runs in its own subprocess so their module-level setup stays isolated.
"""
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PY_SCRIPTS = sorted(ROOT.glob('test_*.py'))
JS_SCRIPTS = sorted([*ROOT.glob('test_*.js'), *ROOT.glob('test_*.mjs')])


def _command(script):
    if script.suffix == '.py':
        if '__main__' in script.read_text(encoding='utf-8'):
            return [sys.executable, script.name]
        return [sys.executable, '-m', 'pytest', '-q', '-p', 'no:cacheprovider', script.name]
    return ['node', script.name]


@pytest.mark.parametrize('script', PY_SCRIPTS + JS_SCRIPTS, ids=lambda path: path.name)
def test_script(script):
    if script.suffix != '.py' and not shutil.which('node'):
        pytest.skip('node is not installed')
    # JS checks shell out to `python3`; make sure it is the same interpreter running pytest.
    env = {**os.environ, 'PATH': f"{Path(sys.executable).parent}{os.pathsep}{os.environ.get('PATH', '')}"}
    result = subprocess.run(_command(script), cwd=ROOT, env=env, capture_output=True, text=True, timeout=900)
    assert result.returncode == 0, f'{script.name} exited {result.returncode}\n{result.stdout[-4000:]}\n{result.stderr[-4000:]}'
