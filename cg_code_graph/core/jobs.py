"""Worker count and pools for per-file extraction.

``CG_JOBS`` (and the removed ``CODEGRAPH_JOBS`` name, which is ignored) selects the
worker count. Unset: ``min(cpu_count, 8)``. ``1`` forces sequential in-process work.
File counts below ``MIN_FILES`` stay sequential so process-spawn cost does not dominate
small trees and the test suite.
"""
from __future__ import annotations

import atexit
import os
import pickle
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable, Iterable, TypeVar

from .env import get as cg_env

T = TypeVar("T")
R = TypeVar("R")

MIN_FILES = 24
MAX_JOBS = 8

_POOLS: list = []
_PROCS: list[subprocess.Popen] = []
_JOBS_OVERRIDE: int | None = None


def set_jobs(n: int | None) -> None:
    """CLI ``--jobs N`` override for this process. ``None`` clears it."""
    global _JOBS_OVERRIDE
    _JOBS_OVERRIDE = None if n is None else max(1, int(n))


def job_count() -> int:
    """Configured worker count, at least 1."""
    if _JOBS_OVERRIDE is not None:
        return _JOBS_OVERRIDE
    raw = cg_env("JOBS")
    if raw is not None and str(raw).strip() != "":
        try:
            n = int(str(raw).strip())
        except ValueError:
            n = 0
        if n >= 1:
            return n
    cpu = os.cpu_count() or 1
    return max(1, min(cpu, MAX_JOBS))


def parallel_enabled(n_items: int, *, jobs: int | None = None) -> bool:
    n = job_count() if jobs is None else jobs
    return n > 1 and n_items >= MIN_FILES


def shards(items: list[T], n: int) -> list[list[T]]:
    """Split ``items`` into ``n`` contiguous shards, preserving order."""
    if n <= 1 or len(items) <= 1:
        return [list(items)]
    n = min(n, len(items))
    size, extra = divmod(len(items), n)
    out, i = [], 0
    for k in range(n):
        take = size + (1 if k < extra else 0)
        out.append(items[i:i + take])
        i += take
    return [s for s in out if s]


def _track(ex):
    _POOLS.append(ex)
    return ex


def _stop_proc(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=5)


def shutdown_pools() -> None:
    """Join every pool and worker this process started. Safe to call more than once."""
    while _PROCS:
        proc = _PROCS.pop()
        try:
            _stop_proc(proc)
        except Exception:  # noqa: BLE001
            pass
    while _POOLS:
        ex = _POOLS.pop()
        try:
            ex.shutdown(wait=True, cancel_futures=True)
        except TypeError:
            ex.shutdown(wait=True)
        except Exception:  # noqa: BLE001
            pass


atexit.register(shutdown_pools)


def _importable(fn: Callable) -> tuple[str, str] | None:
    mod = getattr(fn, "__module__", None)
    qual = getattr(fn, "__qualname__", None)
    if not mod or not qual or "<" in qual or mod == "__main__":
        return None
    return mod, qual


def _map_processes(fn: Callable[[T], R], seq: list[T], workers: int) -> list[R]:
    """Run an importable ``fn`` in fresh interpreter subprocesses, one shard each."""
    spec = _importable(fn)
    if spec is None:
        return [fn(x) for x in seq]
    mod, qual = spec
    parts = shards(seq, workers)
    procs: list[subprocess.Popen] = []
    try:
        with tempfile.TemporaryDirectory(prefix="cg-jobs-") as td:
            root = Path(td)
            outs: list[Path] = []
            for i, part in enumerate(parts):
                inp, outp = root / f"in-{i}.pkl", root / f"out-{i}.pkl"
                inp.write_bytes(pickle.dumps(part, protocol=pickle.HIGHEST_PROTOCOL))
                proc = subprocess.Popen(
                    [sys.executable, "-m", "cg_code_graph.core.job_worker", mod, qual, str(inp), str(outp)],
                    stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
                procs.append(proc)
                _PROCS.append(proc)
                outs.append(outp)
            failed = False
            err = b""
            for proc in procs:
                _out, e = proc.communicate()
                if proc.returncode != 0:
                    failed = True
                    err = e or err
            for proc in procs:
                if proc in _PROCS:
                    _PROCS.remove(proc)
            if failed:
                raise RuntimeError(err.decode("utf-8", "replace")[-400:] or "extraction worker failed")
            result: list[R] = []
            for outp in outs:
                result.extend(pickle.loads(outp.read_bytes()))
            return result
    except Exception:
        for proc in procs:
            try:
                _stop_proc(proc)
            except Exception:  # noqa: BLE001
                pass
            if proc in _PROCS:
                _PROCS.remove(proc)
        return [fn(x) for x in seq]


def map_ordered(fn: Callable[[T], R], items: Iterable[T], *, jobs: int | None = None,
                processes: bool = True) -> list[R]:
    """Apply ``fn`` to each item. Results follow the input order.

    ``processes=True`` starts fresh interpreter workers (Python parse).
    ``processes=False`` uses a thread pool (tree-sitter parse: each thread owns
    its parser). Sequential when jobs is 1 or there are fewer than ``MIN_FILES``
    items.
    """
    seq = list(items)
    n = job_count() if jobs is None else jobs
    if not parallel_enabled(len(seq), jobs=n):
        return [fn(x) for x in seq]
    workers = min(n, len(seq))
    if processes:
        return _map_processes(fn, seq, workers)
    ex = _track(ThreadPoolExecutor(max_workers=workers))
    try:
        return list(ex.map(fn, seq))
    finally:
        try:
            ex.shutdown(wait=True, cancel_futures=True)
        except TypeError:
            ex.shutdown(wait=True)
        if ex in _POOLS:
            _POOLS.remove(ex)


def map_shards(fn: Callable[[list[T]], R], items: list[T], *, jobs: int | None = None) -> list[R]:
    """Run ``fn`` on contiguous shards in a thread pool (each shard is typically a subprocess)."""
    n = job_count() if jobs is None else jobs
    parts = shards(items, n if parallel_enabled(len(items), jobs=n) else 1)
    if len(parts) == 1:
        return [fn(parts[0])]
    ex = _track(ThreadPoolExecutor(max_workers=len(parts)))
    try:
        return list(ex.map(fn, parts))
    finally:
        try:
            ex.shutdown(wait=True, cancel_futures=True)
        except TypeError:
            ex.shutdown(wait=True)
        if ex in _POOLS:
            _POOLS.remove(ex)
