"""Bounded external load and passive telemetry for the I/O contention experiment.

Nothing starts on import. Prepare disk loads BEFORE the quiet/admission window;
start them at the declared intervention point. Each instance starts once. Stop
retains its owned file so unlink/writeback cannot contaminate a recovery cohort;
call cleanup() after all measurements. Buffered writes and fdatasync are reported
honestly: this is controlled guest I/O, not a simulation of a hypervisor tenant.
"""
from __future__ import annotations

import json
import math
import multiprocessing as mp
import os
from pathlib import Path
import resource
import tempfile
import threading
import time
from typing import Any


MIB = 1024 * 1024
FILE_BYTES = 128 * MIB
CHUNK_BYTES = MIB
HARD_MAX_SECONDS = 900.0


def _bounded_seconds(value: float) -> float:
    value = float(value)
    if not math.isfinite(value) or not 0 < value <= HARD_MAX_SECONDS:
        raise ValueError(f"max_seconds must be finite and in (0, {HARD_MAX_SECONDS}]")
    return value


def _json_output(path: str | Path | None, value: Any) -> None:
    if path is None:
        return
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + f".tmp-{os.getpid()}")
    temporary.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")
    os.replace(temporary, path)


def _process_snapshot(pid: int) -> dict[str, Any]:
    result: dict[str, Any] = {"pid": pid}
    try:
        text = Path(f"/proc/{pid}/stat").read_text()
        fields = text[text.rfind(")") + 2:].split()  # starts at stat field 3
        result.update(state=fields[0], utime_ticks=int(fields[11]),
                      stime_ticks=int(fields[12]), children_utime_ticks=int(fields[13]),
                      children_stime_ticks=int(fields[14]), starttime_ticks=int(fields[19]),
                      resident_pages=int(fields[21]), blkio_delay_ticks=int(fields[39]))
    except (OSError, ValueError, IndexError) as exc:
        result["stat_error"] = f"{type(exc).__name__}: {exc}"
    try:
        result["io"] = {key: int(value) for key, value in
                        (line.split(":", 1) for line in Path(f"/proc/{pid}/io").read_text().splitlines())}
    except (OSError, ValueError) as exc:
        result["io_error"] = f"{type(exc).__name__}: {exc}"
    return result


def _load_worker(path: str | None, mode: str, rate_mib: float | None,
                 max_seconds: float, stop_event: Any, channel: Any,
                 counters: Any) -> None:
    """Separate sibling of the shared runner; never a runner-owned child."""
    started = time.monotonic()
    started_wall = time.time()
    deadline = started + max_seconds
    fd = None
    error = None
    reason = "watchdog"
    first_write_ns = None
    last_sync_ns = None
    sync_total_ns = 0
    sync_max_ns = 0
    cpu_iterations = 0
    sync_histogram_bounds_ms = [0.1, 0.25, 0.5, 1, 2, 5, 10, 20, 50, 100, 250, 500, 1000]
    sync_histogram = [0] * (len(sync_histogram_bounds_ms) + 1)
    try:
        if mode == "disk":
            fd = os.open(path, os.O_WRONLY | os.O_CLOEXEC)
            if os.fstat(fd).st_size != FILE_BYTES:
                raise RuntimeError("owned stress file no longer has its prepared extent")
            block = os.urandom(CHUNK_BYTES)
        channel.send({"kind": "ready", "pid": os.getpid(),
                      "started_monotonic": started, "started_unix": started_wall,
                      "deadline_monotonic": deadline})
        while time.monotonic() < deadline and not stop_event.is_set():
            if mode == "quiet":
                stop_event.wait(min(0.1, max(0, deadline - time.monotonic())))
                continue
            if mode == "cpu":
                # Fixed small working set; stop/watchdog checked every bounded batch.
                value = 1
                for _ in range(10_000):
                    value = (value * 1664525 + 1013904223) & 0xFFFFFFFF
                cpu_iterations += 10_000
                counters[2] = cpu_iterations
                continue
            if first_write_ns is None:
                first_write_ns = time.monotonic_ns()
            offset = int(counters[0] % FILE_BYTES)
            written = 0
            while written < CHUNK_BYTES:
                count = os.pwrite(fd, memoryview(block)[written:], offset + written)
                if count <= 0:
                    raise OSError("pwrite returned no progress")
                written += count
                counters[0] += count
            sync_start = time.monotonic_ns()
            os.fdatasync(fd)
            last_sync_ns = time.monotonic_ns()
            sync_ns = last_sync_ns - sync_start
            counters[1] += 1
            sync_total_ns += sync_ns
            sync_max_ns = max(sync_max_ns, sync_ns)
            sync_ms = sync_ns / 1_000_000
            bucket = next((i for i, edge in enumerate(sync_histogram_bounds_ms)
                           if sync_ms <= edge), len(sync_histogram_bounds_ms))
            sync_histogram[bucket] += 1
            if rate_mib is not None:
                due = started + counters[0] / (rate_mib * MIB)
                stop_event.wait(max(0, min(due, deadline) - time.monotonic()))
        if stop_event.is_set():
            reason = "requested_stop"
    except BaseException as exc:
        error = f"{type(exc).__name__}: {exc}"
        reason = "worker_error"
    finally:
        if fd is not None:
            os.close(fd)
        ended = time.monotonic()
        usage = resource.getrusage(resource.RUSAGE_SELF)
        result = {"kind": "finished", "pid": os.getpid(), "mode": mode,
                  "io_mode": "buffered_pwrite_fdatasync_per_1MiB" if mode == "disk" else None,
                  "bytes_written": int(counters[0]), "completed_fdatasync": int(counters[1]),
                  "cpu_iterations": cpu_iterations, "started_monotonic": started,
                  "ended_monotonic": ended, "elapsed_seconds": ended - started,
                  "started_unix": started_wall, "ended_unix": time.time(),
                  "first_write_monotonic_ns": first_write_ns,
                  "last_fdatasync_monotonic_ns": last_sync_ns,
                  "fdatasync_total_ns": sync_total_ns, "fdatasync_max_ns": sync_max_ns,
                  "fdatasync_histogram_upper_ms": sync_histogram_bounds_ms + [None],
                  "fdatasync_histogram_counts": sync_histogram,
                  "cpu_user_seconds": usage.ru_utime, "cpu_system_seconds": usage.ru_stime,
                  "maxrss_kib": usage.ru_maxrss, "stop_reason": reason, "error": error,
                  "process_snapshot": _process_snapshot(os.getpid())}
        try:
            channel.send(result)
        except (BrokenPipeError, EOFError, OSError):
            pass
        channel.close()


class Load:
    """One bounded intervention. prepare() is intentionally separate from start()."""

    def __init__(self, directory: str | Path, output: str | Path | None = None,
                 mode: str = "disk", rate_mib: float | None = None,
                 max_seconds: float = HARD_MAX_SECONDS):
        if mode not in {"disk", "cpu", "quiet"}:
            raise ValueError("mode must be disk, cpu or quiet")
        if rate_mib is not None and (not math.isfinite(rate_mib) or rate_mib <= 0):
            raise ValueError("rate_mib must be a positive finite number or None")
        self.directory = Path(directory)
        self.output = output
        self.mode = mode
        self.rate_mib = rate_mib
        self.max_seconds = _bounded_seconds(max_seconds)
        self.path: Path | None = None
        self.preparation: dict[str, Any] | None = None
        self._identity = None
        self._ctx = mp.get_context("spawn")
        self._stop_event = self._ctx.Event()
        self._counters = self._ctx.RawArray("Q", 3)
        self._process = None
        self._channel = None
        self._ready = None
        self._result = None
        self._stop_lock = threading.Lock()
        self._watchdog_cancel = threading.Event()
        self._watchdog_requested = False
        self._watchdog = None

    @property
    def pid(self) -> int | None:
        return self._process.pid if self._process is not None else None

    def prepare(self) -> dict[str, Any]:
        if self.preparation is not None:
            return self.preparation
        if self._process is not None:
            raise RuntimeError("prepare must precede process start")
        started = time.monotonic()
        if self.mode == "disk":
            self.directory.mkdir(parents=True, exist_ok=True)
            fd, name = tempfile.mkstemp(prefix="all-io-contention-", suffix=".bin",
                                        dir=self.directory)
            self.path = Path(name)
            try:
                if hasattr(os, "posix_fallocate"):
                    os.posix_fallocate(fd, 0, FILE_BYTES)
                else:
                    os.ftruncate(fd, FILE_BYTES)
                # Materialize extents and drain preparation outside measurements.
                for offset in range(0, FILE_BYTES, CHUNK_BYTES):
                    block = os.urandom(CHUNK_BYTES)
                    written = 0
                    while written < CHUNK_BYTES:
                        count = os.pwrite(fd, memoryview(block)[written:], offset + written)
                        if count <= 0:
                            raise OSError("preparation pwrite returned no progress")
                        written += count
                os.fdatasync(fd)
                stat = os.fstat(fd)
                self._identity = (stat.st_dev, stat.st_ino)
            except BaseException:
                os.close(fd)
                self.path.unlink(missing_ok=True)
                self.path = None
                raise
            else:
                os.close(fd)
            directory_fd = os.open(self.directory, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        self.preparation = {"path": str(self.path) if self.path else None,
                            "file_bytes": FILE_BYTES if self.mode == "disk" else 0,
                            "preparation_bytes_written": FILE_BYTES if self.mode == "disk" else 0,
                            "elapsed_seconds": time.monotonic() - started,
                            "completed_monotonic": time.monotonic(),
                            "device_inode": self._identity}
        return self.preparation

    def start(self) -> "Load":
        if self._process is not None:
            raise RuntimeError("a Load instance starts only once")
        if self.preparation is None:
            raise RuntimeError("call prepare() before admission, then start() at intervention")
        if self.path is not None:
            stat = self.path.stat()
            if (stat.st_dev, stat.st_ino) != self._identity or stat.st_size != FILE_BYTES:
                raise RuntimeError("prepared load file identity or extent changed")
        receiving, sending = self._ctx.Pipe(duplex=False)
        self._channel = receiving
        self._process = self._ctx.Process(target=_load_worker,
            args=(str(self.path) if self.path else None, self.mode, self.rate_mib,
                  self.max_seconds, self._stop_event, sending, self._counters),
            name="all-io-contention-load", daemon=True)
        self._process.start()
        sending.close()
        if not receiving.poll(10):
            report = self.stop()
            raise RuntimeError(f"load did not become ready: {report}")
        self._ready = receiving.recv()
        if self._ready.get("kind") != "ready":
            self.stop()
            raise RuntimeError(f"load startup failed: {self._ready}")
        # An independent parent thread also enforces the deadline if a write or
        # fdatasync stalls inside the child's cooperative watchdog. A kernel
        # uninterruptible task can still outlive SIGKILL; joined records that.
        self._watchdog = threading.Thread(target=self._enforce_deadline,
                                         name="io-load-watchdog", daemon=True)
        self._watchdog.start()
        return self

    def _enforce_deadline(self) -> None:
        remaining = max(0, self._ready["deadline_monotonic"] - time.monotonic())
        if not self._watchdog_cancel.wait(remaining):
            self._watchdog_requested = True
            self.stop()

    def stop(self) -> dict[str, Any]:
        with self._stop_lock:
            return self._stop_once()

    def _stop_once(self) -> dict[str, Any]:
        if self._result is not None:
            return self._result
        requested = time.monotonic()
        self._watchdog_cancel.set()
        self._stop_event.set()
        forced = []
        before_stop = _process_snapshot(self.pid) if self.pid is not None else None
        if self._process is not None:
            self._process.join(timeout=3)
            if self._process.is_alive():
                forced.append("terminate")
                self._process.terminate()
                self._process.join(timeout=2)
            if self._process.is_alive():
                forced.append("kill")
                self._process.kill()
                self._process.join(timeout=2)
        messages = []
        if self._channel is not None:
            while self._channel.poll():
                try:
                    messages.append(self._channel.recv())
                except EOFError:
                    break
            self._channel.close()
        finished = next((item for item in messages if item.get("kind") == "finished"), {})
        self._result = {**finished, "mode": self.mode, "rate_mib": self.rate_mib,
                        "max_seconds": self.max_seconds, "preparation": self.preparation,
                        "ready": self._ready, "stop_requested_monotonic": requested,
                        "stop_completed_monotonic": time.monotonic(), "forced_actions": forced,
                        "parent_watchdog_requested": self._watchdog_requested,
                        "joined": self._process is None or not self._process.is_alive(),
                        "exitcode": self._process.exitcode if self._process is not None else None,
                        "final_receipt_received": bool(finished), "before_stop": before_stop,
                        "bytes_written": int(self._counters[0]),
                        "completed_fdatasync": int(self._counters[1]),
                        "cpu_iterations": int(self._counters[2]),
                        "file_retained_until_cleanup": str(self.path) if self.path else None}
        if not finished:
            self._result["stop_reason"] = "forced_or_missing_receipt" if self._process else "not_started"
        _json_output(self.output, self._result)
        return self._result

    def cleanup(self) -> None:
        if self._process is not None and self._process.is_alive():
            raise RuntimeError("cannot unlink load file while worker is alive")
        if self.path is not None and self.path.exists():
            stat = self.path.stat()
            if (stat.st_dev, stat.st_ino) != self._identity:
                raise RuntimeError("refusing to remove changed load file")
            self.path.unlink()

    def __enter__(self) -> "Load":
        self.prepare()
        return self.start()

    def __exit__(self, *_: Any) -> None:
        self.stop()


class TelemetryMonitor:
    """250ms snapshots, kept in bounded memory; output is written only on stop()."""

    def __init__(self, output: str | Path | None = None, interval: float = 0.25,
                 max_seconds: float = HARD_MAX_SECONDS, process_ids: tuple[int, ...] = (),
                 max_serialized_bytes: int = 64 * MIB):
        if not math.isfinite(interval) or not 0.1 <= interval <= 10:
            raise ValueError("interval must be finite and between 0.1 and 10 seconds")
        self.output = output
        self.interval = interval
        self.max_seconds = _bounded_seconds(max_seconds)
        self.max_serialized_bytes = min(int(max_serialized_bytes), 64 * MIB)
        if self.max_serialized_bytes <= 0:
            raise ValueError("max_serialized_bytes must be positive")
        self.process_ids = set(process_ids)
        self._stop_event = threading.Event()
        self._lock = threading.Lock()
        self._thread = None
        self._samples: list[dict[str, Any]] = []
        self._serialized_bytes = 0
        self._result = None
        self._reason = None
        self._started = None
        self._ended = None

    def add_pid(self, pid: int) -> None:
        with self._lock:
            self.process_ids.add(int(pid))

    def _snapshot(self) -> dict[str, Any]:
        sample: dict[str, Any] = {"monotonic_ns": time.monotonic_ns(), "unix": time.time()}
        for name in ("io", "cpu", "memory"):
            try:
                sample[f"pressure_{name}"] = {
                    fields[0]: {key: float(value) if key != "total" else int(value)
                                for key, value in (token.split("=", 1) for token in fields[1:])}
                    for fields in (line.split() for line in Path(f"/proc/pressure/{name}").read_text().splitlines())}
            except (OSError, ValueError, IndexError) as exc:
                sample[f"pressure_{name}_error"] = str(exc)
        for name in ("diskstats", "stat", "vmstat"):
            try:
                lines = [line.split() for line in Path(f"/proc/{name}").read_text().splitlines()]
                if name == "diskstats":
                    sample[name] = {row[2]: {"major": int(row[0]), "minor": int(row[1]),
                                            "fields": [int(value) for value in row[3:]]}
                                    for row in lines}
                elif name == "stat":
                    # Aggregate CPU only; omit per-CPU and per-interrupt arrays.
                    sample[name] = {row[0]: [int(value) for value in
                                             (row[1:2] if row[0] in {"intr", "softirq"} else row[1:])]
                                    for row in lines if row[0] == "cpu" or not row[0].startswith("cpu")}
                else:
                    sample[name] = {row[0]: int(row[1]) for row in lines}
            except (OSError, ValueError, IndexError) as exc:
                sample[name + "_error"] = str(exc)
        with self._lock:
            pids = sorted(self.process_ids)
        sample["processes"] = [_process_snapshot(pid) for pid in pids]
        sample["capture_elapsed_ns"] = time.monotonic_ns() - sample["monotonic_ns"]
        return sample

    def _run(self) -> None:
        self._started = time.monotonic()
        deadline = self._started + self.max_seconds
        due = self._started
        try:
            while not self._stop_event.is_set() and time.monotonic() < deadline:
                sample = self._snapshot()
                size = len(json.dumps(sample, separators=(",", ":")))
                if self._serialized_bytes + size > self.max_serialized_bytes:
                    self._reason = "serialized_memory_cap"
                    break
                self._samples.append(sample)
                self._serialized_bytes += size
                due += self.interval
                # Do not create a burst of catch-up snapshots after scheduling stalls.
                due = max(due, time.monotonic())
                self._stop_event.wait(max(0, min(due, deadline) - time.monotonic()))
            if self._reason is None:
                self._reason = "requested_stop" if self._stop_event.is_set() else "watchdog"
        except BaseException as exc:
            self._reason = f"monitor_error: {type(exc).__name__}: {exc}"
        finally:
            self._ended = time.monotonic()

    def start(self) -> "TelemetryMonitor":
        if self._thread is not None:
            raise RuntimeError("a TelemetryMonitor instance starts only once")
        self._thread = threading.Thread(target=self._run, name="io-contention-telemetry", daemon=True)
        self._thread.start()
        return self

    def stop(self) -> dict[str, Any]:
        if self._result is not None:
            return self._result
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
        self._result = {"interval_seconds": self.interval, "max_seconds": self.max_seconds,
                        "started_monotonic": self._started, "ended_monotonic": self._ended,
                        "stop_reason": self._reason or "not_started",
                        "joined": self._thread is None or not self._thread.is_alive(),
                        "sample_count": len(self._samples), "samples": self._samples,
                        "serialized_sample_bytes": self._serialized_bytes,
                        "max_serialized_bytes": self.max_serialized_bytes,
                        "clock_ticks_per_second": os.sysconf("SC_CLK_TCK"),
                        "stat_scope": "aggregate CPU, aggregate interrupts; no per-CPU arrays",
                        "io_scope": "guest-visible device/process counters; no hypervisor attribution",
                        "output_written_after_sampling": str(self.output) if self.output else None}
        _json_output(self.output, self._result)
        return self._result

    def __enter__(self) -> "TelemetryMonitor":
        return self.start()

    def __exit__(self, *_: Any) -> None:
        self.stop()
