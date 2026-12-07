"""Bounded, advisory Linux observations made by the existing single-threaded parent.

No sampling thread, subprocess, candidate import or write runs inside a timer.
Guest-visible pressure/device totals include product work and unrelated activity;
layered device counters overlap. They cannot identify an external contender or
excuse a raw miss. Missing observations are missing, never zero.
"""
from contextlib import contextmanager
from contextvars import ContextVar
import hashlib
import json
import os
from pathlib import Path
import re
import resource
import time

INTERVAL_NS = 2_000_000_000
MAX_SAMPLES = 2048
MAX_EVENTS = 2048
MAX_DEVICES = 16
MAX_PROCESSES = 64
MAX_PROCESS_IDENTITIES = 512
MAX_READ_BYTES = 262144
MAX_SIDECAR_BYTES = 32 * 1024**2
BLOCK_FIELDS = ("reads", "reads_merged", "sectors_read", "read_ms", "writes", "writes_merged",
                "sectors_written", "write_ms", "in_flight", "io_ms", "weighted_io_ms",
                "discards", "discards_merged", "sectors_discarded", "discard_ms", "flushes", "flush_ms")
CPU_FIELDS = ("user", "nice", "system", "idle", "iowait", "irq", "softirq", "steal", "guest", "guest_nice")
_CURRENT = ContextVar("performance_diagnostics", default=None)


def _read(path):
    with Path(path).open("rb") as stream:
        raw = stream.read(MAX_READ_BYTES + 1)
    if len(raw) > MAX_READ_BYTES:
        raise ValueError("bounded diagnostic input exceeded")
    return raw.decode("ascii")


def _device(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,10}:[0-9]{1,10}", value):
        raise ValueError("invalid device number")
    return value


class Collector:
    def __init__(self, *, proc=Path("/proc"), sys=Path("/sys")):
        self.proc, self.sys, self.disabled = proc, sys, False
        self.started = time.perf_counter_ns()
        self.next_sample = self.started
        self.samples, self.events, self.resources, self.devices, self.edges = [], [], [], {}, []
        self.errors, self.overflow = {}, {}
        self.stack, self.process_cpu, self.root_paths = [], {}, []
        self.observed_cpu_ticks = 0
        self.collection_wall_ns = self.collection_cpu_ns = self.collection_calls = 0
        self.max_gap_ns, self.previous_sample = 0, None
        self.tick_hz = os.sysconf("SC_CLK_TCK")

    def _error(self, category, error):
        # Fixed categories and exception classes only: exception messages may
        # contain paths, process names or other private deployment identity.
        key = category + ":" + type(error).__name__
        if key in self.errors or len(self.errors) < 64:
            self.errors[key] = self.errors.get(key, 0) + 1
        else:
            self.overflow["error_categories"] = self.overflow.get("error_categories", 0) + 1

    def _try(self, category, action):
        try:
            return action()
        except Exception as error:
            self._error(category, error)
            return None

    @contextmanager
    def _cost(self):
        wall, cpu = time.perf_counter_ns(), time.process_time_ns()
        try:
            yield
        finally:
            self.collection_wall_ns += time.perf_counter_ns() - wall
            self.collection_cpu_ns += time.process_time_ns() - cpu
            self.collection_calls += 1

    def _add_device(self, number):
        number = _device(number)
        if number in self.devices:
            return
        if len(self.devices) >= MAX_DEVICES:
            self.overflow["devices"] = self.overflow.get("devices", 0) + 1
            return
        path = self.sys / "dev/block" / number
        identity = path.stat().st_ino
        self.devices[number] = {"sysfs_inode": identity}
        node = path.resolve(strict=True)
        related = []
        if (node / "partition").exists():
            related.append(("partition_parent", node.parent / "dev"))
        slaves = node / "slaves"
        if slaves.exists():
            for index, slave in enumerate(slaves.iterdir()):
                if index >= MAX_DEVICES:
                    self.overflow["topology"] = self.overflow.get("topology", 0) + 1
                    break
                related.append(("slave", slave / "dev"))
        for kind, device_file in related:
            parent = _device(_read(device_file).strip())
            edge = {"from": number, "to": parent, "relationship": kind}
            if edge not in self.edges:
                self.edges.append(edge)
            self._try("topology", lambda: self._add_device(parent))

    def bind(self, profile, root, evidence):
        """Bind only admitted/preflight identities; emit roles and numbers, no paths."""
        with self._cost():
            def bind():
                metadata = evidence.get("metadata", {})
                prepared = metadata.get("prepared_storage", {})
                mounts = [("selected", root, metadata.get("mount", {}))]
                verification = prepared.get("verification", {})
                roles = prepared.get("resource_roots", {})
                for label in ("a", "b"):
                    if "root_loop_" + label in roles:
                        mounts.append(("prepared_" + label, Path(roles["root_loop_" + label]),
                                       verification.get("mounts", {}).get(label, {}).get("mount", {})))
                backing = verification.get("root", {}).get("maj:min")
                if backing:
                    self._try("topology", lambda: self._add_device(backing))
                for role, path, mount in mounts:
                    info = Path(path).stat()
                    number = f"{os.major(info.st_dev)}:{os.minor(info.st_dev)}"
                    expected = mount.get("maj:min")
                    row = {"profile": profile, "role": role, "device": number,
                           "inode": info.st_ino, "preflight_device": expected,
                           "matches_preflight": None if expected is None else number == expected}
                    for key in ("binding_sha256", "manifest_sha256"):
                        value = prepared.get(key)
                        if isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value):
                            row[key] = value
                    row["bound_at_ns"] = time.perf_counter_ns() - self.started
                    self.resources.append(row)
                    self.root_paths.append(Path(path))
                    self._try("topology", lambda: self._add_device(number))
                    if role.startswith("prepared_") and backing:
                        edge = {"from": number, "to": _device(backing), "relationship": "prepared_backing_filesystem"}
                        if edge not in self.edges:
                            self.edges.append(edge)
            self._try("binding", bind)

    def event(self, kind, *, timer_ns=None):
        with self._cost():
            if len(self.events) >= MAX_EVENTS:
                self.overflow["events"] = self.overflow.get("events", 0) + 1
                return
            row = {"at_ns": time.perf_counter_ns() - self.started, "kind": kind,
                   "phase": self.stack[-1] if self.stack else None}
            if timer_ns is not None:
                row["timer_at_ns"] = timer_ns - self.started
            self.events.append(row)

    def _owned_cpu(self):
        # Snapshot a bounded main-thread descendant tree, never all system tasks.
        # Short-lived or other-thread-spawned children can be missed; this is an
        # observed lower bound, separate from waited-for RUSAGE_CHILDREN totals.
        pending, seen = [os.getpid()], set()
        while pending and len(seen) < MAX_PROCESSES:
            pid = pending.pop()
            if pid in seen:
                continue
            seen.add(pid)
            def read_process():
                stat = _read(self.proc / str(pid) / "stat").rsplit(")", 1)[1].split()
                identity = (pid, int(stat[19]))
                ticks = int(stat[11]) + int(stat[12])
                if identity in self.process_cpu or len(self.process_cpu) < MAX_PROCESS_IDENTITIES:
                    prior = self.process_cpu.get(identity, 0)
                    self.observed_cpu_ticks += max(0, ticks - prior)
                    self.process_cpu[identity] = max(prior, ticks)
                else:
                    self.overflow["process_identities"] = self.overflow.get("process_identities", 0) + 1
                children = _read(self.proc / str(pid) / "task" / str(pid) / "children").split()
                pending.extend(int(child) for child in children[:MAX_PROCESSES])
                if len(children) > MAX_PROCESSES:
                    self.overflow["processes"] = self.overflow.get("processes", 0) + 1
            self._try("owned_process", read_process)
        if pending:
            self.overflow["processes"] = self.overflow.get("processes", 0) + 1
        return {"visited": len(seen), "observed_lifetime_cpu_ticks": self.observed_cpu_ticks}

    def sample(self, *, force=False):
        now = time.perf_counter_ns()
        if not force and now < self.next_sample:
            return
        self.next_sample = now + INTERVAL_NS
        if len(self.samples) >= MAX_SAMPLES:
            self.overflow["samples"] = self.overflow.get("samples", 0) + 1
            return
        with self._cost():
            if self.previous_sample is not None:
                self.max_gap_ns = max(self.max_gap_ns, now - self.previous_sample)
            self.previous_sample = now
            row = {"at_ns": now - self.started, "phase": self.stack[-1] if self.stack else None}
            def cpu():
                fields = _read(self.proc / "stat").splitlines()[0].split()
                if fields[0] != "cpu" or len(fields) < 9:
                    raise ValueError("invalid CPU counters")
                return [int(n) for n in fields[1:11]]
            row["host_cpu_ticks"] = self._try("cpu", cpu)
            row["pressure_total_us"] = {}
            for kind in ("cpu", "io", "memory"):
                def pressure():
                    result = {}
                    for line in _read(self.proc / "pressure" / kind).splitlines():
                        fields = line.split()
                        if fields[0] in ("some", "full"):
                            values = dict(item.split("=", 1) for item in fields[1:])
                            result[fields[0]] = int(values["total"])
                    if "some" not in result:
                        raise ValueError("missing pressure counter")
                    return result
                row["pressure_total_us"][kind] = self._try("pressure_" + kind, pressure)
            for name, who in (("parent_cpu_ns", resource.RUSAGE_SELF), ("waited_children_cpu_ns", resource.RUSAGE_CHILDREN)):
                def usage():
                    data = resource.getrusage(who)
                    return {"user": int(data.ru_utime * 1_000_000_000), "system": int(data.ru_stime * 1_000_000_000)}
                row[name] = self._try(name, usage)
            row["owned_process_cpu"] = self._owned_cpu()
            row["resource_identity_matches"] = []
            for path, identity in zip(self.root_paths, self.resources):
                def matches():
                    info = path.stat()
                    return (info.st_ino == identity["inode"] and
                            f"{os.major(info.st_dev)}:{os.minor(info.st_dev)}" == identity["device"])
                row["resource_identity_matches"].append(self._try("resource_identity", matches))
            row["block_stats"] = {}
            for number, identity in self.devices.items():
                def block():
                    node = self.sys / "dev/block" / number
                    if node.stat().st_ino != identity["sysfs_inode"]:
                        raise ValueError("device identity changed")
                    fields = _read(node / "stat").split()
                    if len(fields) < 11:
                        raise ValueError("incomplete block counters")
                    return [int(n) for n in fields[:len(BLOCK_FIELDS)]]
                row["block_stats"][number] = self._try("block_stat", block)
            row["read_finished_ns"] = time.perf_counter_ns() - self.started
            self.samples.append(row)

    def publish(self, path, result):
        _observe(self, "final_sample", lambda: self.sample(force=True))
        path = Path(path).resolve()
        if any(path.is_relative_to(root.resolve()) for root in self.root_paths):
            raise ValueError("diagnostics must be outside both prepared resources")
        finished = time.perf_counter_ns()
        tail = finished - (self.previous_sample if self.previous_sample is not None else self.started)
        packet = {"schema": 1, "purpose": "advisory; no verdict or environmental eligibility authority",
                  "clock": "perf_counter_ns; relative to observer start; counter reads are not atomic",
                  "interval_ns": INTERVAL_NS, "tick_hz": self.tick_hz,
                  "limits": {"samples": MAX_SAMPLES, "events": MAX_EVENTS, "devices": MAX_DEVICES,
                             "processes_per_sample": MAX_PROCESSES, "process_identities": MAX_PROCESS_IDENTITIES},
                  "identity": {key: result.get(key) for key in ("repository", "candidate_revision", "authority_revision", "limits_sha256", "bindings_sha256")},
                  "result_sha256": hashlib.sha256(json.dumps(result, sort_keys=True).encode()).hexdigest(),
                  "shared_package_sha256": result.get("shared_source", {}).get("package_sha256"),
                  "resources": self.resources, "devices": self.devices, "device_edges": self.edges,
                  "cpu_fields": CPU_FIELDS, "block_fields": BLOCK_FIELDS,
                  "collection_wall_ns": self.collection_wall_ns, "collection_cpu_ns": self.collection_cpu_ns,
                  "collection_calls": self.collection_calls, "max_sample_gap_ns": max(self.max_gap_ns, tail),
                  "first_sample_at_ns": self.samples[0]["at_ns"] if self.samples else None,
                  "unobserved_tail_ns": tail,
                  "errors": self.errors, "overflow": self.overflow, "sampling_disabled": self.disabled,
                  "coverage": {"device_totals": "guest-visible aggregate, overlapping layers; never additive",
                               "owned_cpu": "main-thread descendants observed while alive; lower bound; parent included",
                               "waited_children_cpu": "only received children; overlaps observed process CPU; never additive",
                               "observer_cost": "measured collection only; periodic wait wakeups also cost work; no subtraction",
                               "external_interference": "not causally identified; guest counters may omit hypervisor activity",
                               "outer_storage_lifecycle": "preparation/postflight outside this runner is not observed",
                               "counter_differences": "cumulative raw counters; reset/wrap invalidates a delta; guest CPU overlaps user CPU"},
                  "events": self.events, "samples": self.samples}
        raw = (json.dumps(packet, sort_keys=True) + "\n").encode()
        if len(raw) > MAX_SIDECAR_BYTES:
            raise ValueError("diagnostic sidecar exceeded bound")
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        return {"state": "written", "sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw),
                "samples": len(self.samples), "events": len(self.events),
                "collection_cpu_ns": self.collection_cpu_ns, "collection_wall_ns": self.collection_wall_ns,
                "errors": sum(self.errors.values()), "overflow": dict(self.overflow)}


def _observe(observer, category, action):
    if observer.disabled:
        return
    try:
        action()
    except Exception as error:
        observer._error("observer_" + category, error)
        observer.disabled = True


@contextmanager
def capture(observer):
    token = _CURRENT.set(observer)
    try:
        yield observer
    finally:
        _CURRENT.reset(token)


@contextmanager
def phase(name, *, operation=None, repeat=None):
    observer = _CURRENT.get()
    if observer is None:
        yield
        return
    enclosing = observer.stack[-1] if observer.stack else {}
    observer.stack.append({"name": name, "operation": operation if operation is not None else enclosing.get("operation"),
                           "repeat": repeat if repeat is not None else enclosing.get("repeat")})
    _observe(observer, "enter", lambda: observer.event("enter"))
    _observe(observer, "sample", lambda: observer.sample(force=True))
    try:
        yield
    finally:
        _observe(observer, "sample", lambda: observer.sample(force=True))
        _observe(observer, "leave", lambda: observer.event("leave"))
        observer.stack.pop()


def mark(kind, timestamp):
    observer = _CURRENT.get()
    if observer is not None:
        _observe(observer, "mark", lambda: observer.event(kind, timer_ns=timestamp))


def bind(profile, root, evidence):
    observer = _CURRENT.get()
    if observer is not None:
        _observe(observer, "bind", lambda: observer.bind(profile, root, evidence))


def select(selector, seconds):
    observer = _CURRENT.get()
    if observer is None:
        return selector.select(seconds)
    until = time.monotonic() + seconds
    while True:
        if observer.disabled:
            return selector.select(max(0, until - time.monotonic()))
        remaining = until - time.monotonic()
        if remaining <= 0:
            return []
        _observe(observer, "sample", observer.sample)
        if observer.disabled:
            continue
        remaining = until - time.monotonic()
        if remaining <= 0:
            return []
        interval = max(0, (observer.next_sample - time.perf_counter_ns()) / 1_000_000_000)
        events = selector.select(min(remaining, interval))
        if events:
            return events
