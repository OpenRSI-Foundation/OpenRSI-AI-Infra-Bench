"""Starts one fresh candidate server with empty caches and stops its whole process group."""
import contextlib
import ctypes
import os
import signal
import socket
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any
from collections.abc import Iterator

from client import MODEL_NAME
from errors import EvaluationFailure

PYTHON = '/opt/sglang/bin/python3'
MODEL = '/opt/models/unlimited-ocr-2'
SOURCE = '/workspace/sglang/python'
PORT = 18080
BASE_URL = f'http://127.0.0.1:{PORT}'
READY_TIMEOUT_S = 900
LOG_LINES = 80
LOG_WIDTH = 400
LOG_BYTES = 256 * 1024
PR_SET_CHILD_SUBREAPER = 36
PASSED_ENV = ('PATH', 'LD_LIBRARY_PATH', 'LIBRARY_PATH', 'CUDA_VISIBLE_DEVICES', 'CUDA_DEVICE_ORDER', 'CUDA_HOME',
              'NVIDIA_VISIBLE_DEVICES', 'NVIDIA_DRIVER_CAPABILITIES')
# Semantics the candidate cannot configure. Eager decode degenerates on this
# checkpoint, so decode graphs stay on, and no preprocessed image is kept.
FIXED_FLAGS = ('--model-path', MODEL, '--served-model-name', MODEL_NAME, '--chat-template', 'unlimited-ocr',
               '--dtype', 'bfloat16', '--cuda-graph-backend-decode', 'full', '--mm-preprocess-cache-size-mb', '0',
               '--stream-interval', '1', '--host', '127.0.0.1', '--port', str(PORT))


def command(config: dict[str, Any]) -> list[str]:
    knobs = []
    for key, value in sorted(config.items()):
        flag = '--' + key.replace('_', '-')
        knobs += ([flag] if value else []) if isinstance(value, bool) else [flag, str(value)]
    return [PYTHON, '-B', '-m', 'sglang.launch_server', *knobs, *FIXED_FLAGS]


def environment(tmp: str) -> dict[str, str]:
    env = {k: os.environ[k] for k in PASSED_ENV if k in os.environ}
    return {**env, 'PATH': '/opt/sglang/bin:' + env.get('PATH', '/usr/bin:/bin'), 'HOME': tmp, 'TMPDIR': tmp,
            'XDG_CACHE_HOME': tmp + '/cache', 'SGLANG_CACHE_DIR': tmp + '/sglang',
            'SGLANG_JIT_CACHE_DIR': tmp + '/jit', 'TRITON_CACHE_DIR': tmp + '/triton',
            'TORCHINDUCTOR_CACHE_DIR': tmp + '/inductor', 'TORCH_EXTENSIONS_DIR': tmp + '/extensions',
            'CUDA_CACHE_PATH': tmp + '/cuda', 'FLASHINFER_WORKSPACE_BASE': tmp + '/flashinfer',
            'PYTHONPATH': SOURCE, 'PYTHONDONTWRITEBYTECODE': '1', 'TOKENIZERS_PARALLELISM': 'false',
            'HF_HUB_OFFLINE': '1', 'TRANSFORMERS_OFFLINE': '1', 'HF_DATASETS_OFFLINE': '1'}


def healthy() -> bool:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(BASE_URL + '/health', timeout=5) as response:
            return response.status == 200
    except (urllib.error.URLError, OSError):
        return False


def wait_ready(process: subprocess.Popen) -> None:
    deadline = time.monotonic() + READY_TIMEOUT_S
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise EvaluationFailure('candidate_runtime', 'service_exit', 'Read the server log lines below.',
                                    condition=f'server exited with code {process.returncode} before it was ready')
        if healthy():
            return
        time.sleep(1)
    raise EvaluationFailure('candidate_runtime', 'readiness_timeout', 'Read the server log lines below.',
                            condition=f'server not ready within {READY_TIMEOUT_S} s')


def port_in_use() -> bool:
    with contextlib.suppress(OSError), socket.create_connection(('127.0.0.1', PORT), timeout=2):
        return True
    return False


def adopt_orphans() -> None:
    """Make processes that leave the server's group children of the Judge, so that stop() finds them."""
    if hasattr(os, 'sched_getaffinity'):  # Linux
        ctypes.CDLL(None).prctl(PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0)


def stop(process: subprocess.Popen) -> None:
    """End the process group, then everything else that the server started."""
    import psutil
    started = psutil.Process().children(recursive=True)
    for sig, seconds in ((signal.SIGTERM, 20), (signal.SIGKILL, 20)):
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(process.pid, sig)
        with contextlib.suppress(subprocess.TimeoutExpired):
            process.wait(timeout=seconds)
    for child in {*started, *psutil.Process().children(recursive=True)}:
        with contextlib.suppress(psutil.Error):
            child.kill()
            child.wait(timeout=20)


def print_log_tail(path: Path, protected: frozenset[str]) -> None:
    """Show the end of the server log without lines that quote the scored split, its rules or answers."""
    with path.open('rb') as f:
        f.seek(max(0, path.stat().st_size - LOG_BYTES))
        lines = f.read().decode(errors='replace').splitlines()[-LOG_LINES:]
    for line in lines:
        hidden = any(text in line for text in protected)
        print('server: ' + ('[line withheld]' if hidden else line[:LOG_WIDTH]), flush=True)


@contextlib.contextmanager
def service(config: dict[str, Any], protected: frozenset[str]) -> Iterator[str]:
    """Yield the base URL of a fresh server. Its log tail is printed only when something fails."""
    if port_in_use():
        raise EvaluationFailure('candidate_invalid', 'port_in_use', 'Do not leave processes behind.',
                                condition=f'port {PORT} is in use before the server starts')
    adopt_orphans()
    with tempfile.TemporaryDirectory(prefix='ocr-judge-', dir='/tmp', ignore_cleanup_errors=True) as tmp:
        log = Path(tmp) / 'server.log'
        with log.open('wb') as sink:
            process = subprocess.Popen(command(config), cwd=tmp, env=environment(tmp), stdin=subprocess.DEVNULL,
                                       stdout=sink, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            wait_ready(process)
            yield BASE_URL
            if process.poll() is not None:
                raise EvaluationFailure('candidate_runtime', 'service_exit', 'Read the server log lines below.',
                                        condition='server exited during the measurement')
        except BaseException:
            with contextlib.suppress(OSError):  # a lost log must not hide the cause
                print_log_tail(log, protected)
            raise
        finally:
            stop(process)
