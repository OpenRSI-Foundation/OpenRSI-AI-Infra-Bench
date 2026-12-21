"""Single-GPU binding, 16 NUMA-local physical cores and foreign CPU load sampling."""
import os
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Self

from errors import EvaluationFailure

CORES = 16
MAX_FOREIGN_CORES = 2.0
MAX_USED_MIB = 1024
SAMPLE_SECONDS = 10.0
GPU_FIELDS = ('index', 'uuid', 'name', 'memory.total', 'memory.used', 'driver_version', 'pci.bus_id')
CPU_ROOT = Path('/sys/devices/system/cpu')
TICKS_PER_SECOND = os.sysconf('SC_CLK_TCK')


@dataclass(frozen=True)
class Core:
    cpu: int
    nodes: tuple[int, ...]
    busy: int


def infrastructure(code: str, hint: str, condition: str = '') -> EvaluationFailure:
    return EvaluationFailure('infrastructure', code, hint, condition=condition)


def query_gpus() -> list[dict[str, str]]:
    try:
        out = subprocess.run(['nvidia-smi', '--query-gpu=' + ','.join(GPU_FIELDS), '--format=csv,noheader,nounits'],
                             check=True, text=True, capture_output=True, timeout=30).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        raise infrastructure('gpu_query_failed', 'Check the NVIDIA driver and the container GPU runtime.',
                             type(exc).__name__) from None
    return [dict(zip(GPU_FIELDS, (s.strip() for s in line.split(',')))) for line in out.splitlines() if line.strip()]


def assigned_gpus() -> list[str] | None:
    """UUIDs or indices that the harness reserved for the Judge; None when it names none.

    Without a device fence, nvidia-smi also lists the GPU of the work container.
    """
    names = os.environ.get('RSI_HARNESS_EXPECTED_GPU_UUIDS', '').strip() or os.environ.get('CUDA_VISIBLE_DEVICES')
    return None if names is None else [x.strip() for x in names.split(',') if x.strip()]


def select_gpu() -> dict[str, str]:
    rows, assigned = query_gpus(), assigned_gpus()
    if assigned is not None:
        rows = [r for r in rows if r['uuid'] in assigned or r['index'] in assigned]
    if len(rows) != 1 or (assigned is not None and len(assigned) != 1):
        raise infrastructure('gpu_count_mismatch', 'Expose exactly the one GPU reserved for this run.',
                             f'{len(rows)} GPUs match')
    if int(rows[0]['memory.used']) > MAX_USED_MIB:
        raise infrastructure('gpu_busy', 'Stop every process that still uses the GPU, then submit again.',
                             f"{rows[0]['memory.used']} MiB in use before launch")
    return rows[0]


def wait_gpu_idle(seconds: float = 60) -> None:
    """A killed server frees its memory a moment later; the next one sizes its KV cache by what is free."""
    deadline = time.monotonic() + seconds
    while True:
        try:
            select_gpu()
            return
        except EvaluationFailure as exc:
            if exc.code != 'gpu_busy' or time.monotonic() > deadline:
                raise
        time.sleep(1)


def busy_ticks() -> dict[int, int]:
    """Non-idle ticks of each logical CPU since boot."""
    ticks = {}
    for line in Path('/proc/stat').read_text().splitlines():
        if line.startswith('cpu') and line[3:4].isdigit():
            name, *values = line.split()
            numbers = [int(v) for v in values[:8]]
            ticks[int(name[3:])] = sum(numbers) - numbers[3] - numbers[4]
    return ticks


def core_key(cpu: int) -> tuple[str, str]:
    topology = CPU_ROOT / f'cpu{cpu}/topology'
    return (topology / 'physical_package_id').read_text().strip(), (topology / 'core_id').read_text().strip()


def physical_cores(allowed: list[int]) -> list[Core]:
    """One logical CPU per physical core, with its NUMA nodes and current load."""
    before = busy_ticks()
    time.sleep(0.2)
    after = busy_ticks()
    siblings: dict[tuple[str, str], list[int]] = {}
    for cpu in allowed:
        siblings.setdefault(core_key(cpu), []).append(cpu)
    return [Core(cpu=min(cpus),
                 nodes=tuple(sorted(int(n.name[4:]) for n in (CPU_ROOT / f'cpu{min(cpus)}').glob('node[0-9]*'))),
                 busy=sum(after.get(c, 0) - before.get(c, 0) for c in cpus))
            for cpus in siblings.values()]


def gpu_node(bus_id: str) -> int | None:
    domain, _, rest = bus_id.lower().partition(':')
    path = Path('/sys/bus/pci/devices') / f'{domain[-4:]}:{rest}' / 'numa_node'
    node = int(path.read_text()) if path.is_file() else -1
    return node if node >= 0 else None


def choose_cores(cores: list[Core], preferred: int | None) -> list[int]:
    """The least busy cores of the GPU's node, else of one node, else of the whole host."""
    if len(cores) < CORES:
        raise infrastructure('cpu_cores', f'Reserve at least {CORES} distinct physical CPU cores.',
                             f'{len(cores)} physical cores available')
    nodes = sorted({n for c in cores for n in c.nodes}, key=lambda n: (n != preferred, n))
    pools = [[c for c in cores if n in c.nodes] for n in nodes] + [cores]
    pool = next(p for p in pools if len(p) >= CORES)
    return sorted(c.cpu for c in sorted(pool, key=lambda c: (c.busy, c.cpu))[:CORES])


def parse_lane(text: str) -> list[int]:
    """CPU list such as `0-7,16-23`."""
    cpus = []
    for part in text.split(','):
        first, _, last = part.strip().partition('-')
        cpus += range(int(first), int(last or first) + 1)
    return cpus


def bind_hardware() -> dict[str, object]:
    gpu = select_gpu()
    os.environ['CUDA_DEVICE_ORDER'] = 'PCI_BUS_ID'
    os.environ['CUDA_VISIBLE_DEVICES'] = gpu['index']
    allowed = sorted(os.sched_getaffinity(0))
    manual = os.environ.get('RSI_OMNI_CPU_LANES', '').strip()
    lane = parse_lane(manual) if manual else choose_cores(physical_cores(allowed), gpu_node(gpu['pci.bus_id']))
    if len(set(lane)) != CORES or not set(lane) <= set(allowed) or len({core_key(c) for c in lane}) != CORES:
        raise infrastructure('cpu_lane', f'RSI_OMNI_CPU_LANES must name {CORES} allowed CPUs on distinct physical cores.')
    os.sched_setaffinity(0, set(lane))
    return {'gpu_name': gpu['name'], 'gpu_uuid': gpu['uuid'], 'gpu_memory_mib': int(gpu['memory.total']),
            'driver': gpu['driver_version'], 'cpu_affinity': sorted(lane)}


def process_ticks() -> dict[tuple[str, str], tuple[int, int]]:
    """(own, reaped children's) CPU ticks of every process this container can see, by PID and start time."""
    ticks = {}
    for stat in Path('/proc').glob('[0-9]*/stat'):
        try:
            fields = stat.read_text().rpartition(')')[2].split()
        except OSError:
            continue  # the process ended between listing and reading
        user, system, child_user, child_system = (int(v) for v in fields[11:15])
        ticks[stat.parent.name, fields[19]] = user + system, child_user + child_system
    return ticks


def ticks_between(before: dict[tuple[str, str], tuple[int, int]],
                  after: dict[tuple[str, str], tuple[int, int]]) -> int:
    """Ticks used by the container between two readings.

    Plain totals would fall when a process ends without being waited for, and
    the whole load of that window would then look foreign.
    """
    own = sum(after[p][0] - before.get(p, (0, 0))[0] for p in after)
    reaped = sum(after[p][1] - before.get(p, (0, 0))[1] for p in after)
    ended = sum(sum(before[p]) for p in before.keys() - after.keys())
    return own + max(0, reaped - ended)


class ContentionSampler:
    """Cores' worth of load on the pinned CPUs that comes from outside the container.

    Used around request passes only: while a server starts, short-lived compiler
    processes would be counted as foreign.
    """

    def __init__(self, cpus: list[int]) -> None:
        self._cpus = cpus
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.windows: list[float] = []
        self.error: str | None = None

    def _read(self) -> tuple[float, int, dict[tuple[str, str], tuple[int, int]]]:
        busy = busy_ticks()
        return time.monotonic(), sum(busy[c] for c in self._cpus), process_ticks()

    def _run(self) -> None:
        try:
            last = self._read()
            while not self._stop.wait(SAMPLE_SECONDS):
                now = self._read()
                foreign = now[1] - last[1] - ticks_between(last[2], now[2])
                self.windows.append(max(0.0, foreign / TICKS_PER_SECOND / (now[0] - last[0])))
                last = now
        except (OSError, ValueError, KeyError) as exc:
            self.error = type(exc).__name__

    def __enter__(self) -> Self:
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=30)

    def summary(self) -> dict[str, object]:
        return {'windows': len(self.windows), 'error': self.error,
                'peak_foreign_cores': max(self.windows, default=0.0),
                'mean_foreign_cores': sum(self.windows) / len(self.windows) if self.windows else 0.0}

    def check(self) -> None:
        found = self.summary()
        if self.error or not self.windows or found['peak_foreign_cores'] > MAX_FOREIGN_CORES:
            raise infrastructure('cpu_contention', 'Keep other work off the pinned CPU cores and submit again.',
                                 f'{found} (limit {MAX_FOREIGN_CORES} foreign cores)')
