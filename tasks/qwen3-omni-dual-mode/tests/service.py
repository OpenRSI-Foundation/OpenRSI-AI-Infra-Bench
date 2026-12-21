"""Starts one fresh SGLang-Omni server with empty caches and stops its whole process group."""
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
from collections.abc import Iterator
from pathlib import Path

from errors import EvaluationFailure

PYTHON = '/opt/sglang/bin/python3'
CANDIDATE = '/workspace/sglang-omni'
ASSETS = '/opt/omni-assets'
PORT = 18180
BASE_URL = f'http://127.0.0.1:{PORT}'
READY_TIMEOUT_S = 1500
LOG_LINES = 80
LOG_WIDTH = 400
LOG_BYTES = 256 * 1024
PR_SET_CHILD_SUBREAPER = 36
PASSED_ENV = ('PATH', 'LD_LIBRARY_PATH', 'LIBRARY_PATH', 'CUDA_VISIBLE_DEVICES', 'CUDA_DEVICE_ORDER', 'CUDA_HOME',
              'NVIDIA_VISIBLE_DEVICES', 'NVIDIA_DRIVER_CAPABILITIES')


def environment(tmp: str, source: str) -> dict[str, str]:
    """Offline Hub cache of the image, a private home and empty compiler caches."""
    env = {k: os.environ[k] for k in PASSED_ENV if k in os.environ}
    hub = f'{ASSETS}/huggingface'
    return {**env, 'PATH': '/opt/sglang/bin:' + env.get('PATH', '/usr/bin:/bin'), 'HOME': tmp, 'TMPDIR': tmp,
            'XDG_CACHE_HOME': tmp + '/cache', 'SGLANG_CACHE_DIR': tmp + '/sglang',
            'SGLANG_JIT_CACHE_DIR': tmp + '/jit', 'TRITON_CACHE_DIR': tmp + '/triton',
            'TORCHINDUCTOR_CACHE_DIR': tmp + '/inductor', 'TORCH_EXTENSIONS_DIR': tmp + '/extensions',
            'CUDA_CACHE_PATH': tmp + '/cuda', 'FLASHINFER_WORKSPACE_BASE': tmp + '/flashinfer',
            'NUMBA_CACHE_DIR': tmp + '/numba', 'HF_MODULES_CACHE': tmp + '/hf-modules',
            'HF_HOME': hub, 'HF_HUB_CACHE': hub + '/hub', 'HF_DATASETS_CACHE': tmp + '/datasets',
            'HF_HUB_OFFLINE': '1', 'TRANSFORMERS_OFFLINE': '1', 'HF_DATASETS_OFFLINE': '1',
            'HF_HUB_DISABLE_TELEMETRY': '1', 'SGLANG_OMNI_TORCH_COMPILE_DEFAULT': '0',
            'PYTHONPATH': source, 'PYTHONDONTWRITEBYTECODE': '1', 'PYTHONNOUSERSITE': '1',
            'TOKENIZERS_PARALLELISM': 'false', 'NO_PROXY': '127.0.0.1,localhost', 'no_proxy': '127.0.0.1,localhost'}


def ready() -> bool:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(BASE_URL + '/v1/models', timeout=5) as response:
            return response.status == 200
    except (urllib.error.URLError, OSError):
        return False


def wait_ready(process: subprocess.Popen, category: str) -> float:
    started = time.monotonic()
    deadline = started + READY_TIMEOUT_S
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise EvaluationFailure(category, 'service_exit', 'Read the server log lines below.',
                                    condition=f'server exited with code {process.returncode} before it was ready')
        if ready():
            return time.monotonic() - started
        time.sleep(2)
    raise EvaluationFailure(category, 'readiness_timeout', 'Read the server log lines below.',
                            condition=f'server not ready within {READY_TIMEOUT_S} s')


def port_in_use() -> bool:
    with contextlib.suppress(OSError), socket.create_connection(('127.0.0.1', PORT), timeout=2):
        return True
    return False


def adopt_orphans() -> None:
    """Make processes that leave the server's group children of the Judge, so that stop() finds them."""
    ctypes.CDLL(None).prctl(PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0)


def stop(process: subprocess.Popen) -> None:
    """End the process group, then everything else that the server started."""
    import psutil
    started = psutil.Process().children(recursive=True)
    for sig, seconds in ((signal.SIGTERM, 30), (signal.SIGKILL, 20)):
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(process.pid, sig)
        with contextlib.suppress(subprocess.TimeoutExpired):
            process.wait(timeout=seconds)
    for child in {*started, *psutil.Process().children(recursive=True)}:
        with contextlib.suppress(psutil.Error):
            child.kill()
            child.wait(timeout=20)


def print_log_tail(path: Path, protected: frozenset[str]) -> None:
    """Show the end of the server log without lines that quote the scored texts."""
    with path.open('rb') as f:
        f.seek(max(0, path.stat().st_size - LOG_BYTES))
        lines = f.read().decode(errors='replace').splitlines()[-LOG_LINES:]
    for line in lines:
        hidden = any(text in line for text in protected)
        print('server: ' + ('[line withheld]' if hidden else line[:LOG_WIDTH]), flush=True)


@contextlib.contextmanager
def service(model: str, name: str, args: list[str], *, source: str = CANDIDATE,
            category: str = 'candidate_runtime', protected: frozenset[str] = frozenset()
            ) -> Iterator[dict[str, object]]:
    """Yield facts about a fresh server. Its log tail is printed only when something fails.

    `category` is what a failure of this server counts as: the candidate's own server, or the
    Judge's ASR server that runs the stock source.
    """
    if port_in_use():
        raise EvaluationFailure('candidate_invalid', 'port_in_use', 'Do not leave processes behind.',
                                condition=f'port {PORT} is in use before the server starts')
    adopt_orphans()
    with tempfile.TemporaryDirectory(prefix='omni-judge-', dir='/tmp', ignore_cleanup_errors=True) as tmp:
        log = Path(tmp) / 'server.log'
        argv = [PYTHON, '-B', '-m', 'sglang_omni.cli', 'serve', '--model-path', model, '--model-name', name,
                '--host', '127.0.0.1', '--port', str(PORT), *args]
        with log.open('wb') as sink:
            process = subprocess.Popen(argv, cwd=tmp, env=environment(tmp, source), stdin=subprocess.DEVNULL,
                                       stdout=sink, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            facts = {'startup_s': round(wait_ready(process, category), 1), 'url': BASE_URL, 'port': PORT}
            yield facts
            if process.poll() is not None:
                raise EvaluationFailure(category, 'service_exit', 'Read the server log lines below.',
                                        condition='server exited during the measurement')
        except BaseException:
            with contextlib.suppress(OSError):  # a lost log must not hide the cause
                print_log_tail(log, protected)
            raise
        finally:
            stop(process)
