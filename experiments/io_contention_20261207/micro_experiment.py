"""Diagnostic contention study; never grants or changes performance approval.

Use the installed, unchanged shared package and an actually prepared resource.
All three fixed phases and all observations are retained, including failures.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time

from all_policy.performance import prepared_storage, profiles, runner

PHASES = ("quiet", "contended", "recovered")
PAYLOAD = bytes(range(256)) * 256  # 64 KiB per fresh object, 16 objects.


def save(path, record):
    temporary = path.with_suffix(path.suffix + ".partial")
    temporary.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")
    os.replace(temporary, path)


def monitor_module():
    # The spawned load worker must import its module under its real name.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import load_monitor
    return load_monitor


def observe(root, repeat):
    """Time publication through each file and containing-directory fsync."""
    directory = Path(tempfile.mkdtemp(prefix="contention-objects-", dir=root))
    row = {"repeat": repeat, "objects": 16, "bytes_per_object": len(PAYLOAD),
           "elapsed_ns": None, "verified": False, "error": None}
    directory_fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    start = None
    try:
        row["started_monotonic_ns"] = time.monotonic_ns()
        start = time.perf_counter_ns()
        for i in range(16):
            pending, final = directory / f"pending-{i:02}", directory / f"item-{i:02}"
            with pending.open("xb", buffering=0) as stream:
                view = memoryview(PAYLOAD)
                while view:
                    written = stream.write(view)
                    if not written:
                        raise RuntimeError("short publication write")
                    view = view[written:]
                os.fsync(stream.fileno())
            os.replace(pending, final)
            os.fsync(directory_fd)
        row["elapsed_ns"] = time.perf_counter_ns() - start
        row["finished_monotonic_ns"] = time.monotonic_ns()
        check_start = time.perf_counter_ns()
        names = [f"item-{i:02}" for i in range(16)]
        if sorted(p.name for p in directory.iterdir()) != names:
            raise RuntimeError("publication inventory mismatch")
        expected = hashlib.sha256(PAYLOAD).hexdigest()
        for name in names:
            if hashlib.sha256((directory / name).read_bytes()).hexdigest() != expected:
                raise RuntimeError("published bytes mismatch")
        row.update(verified=True, verification_ns=time.perf_counter_ns() - check_start,
                   payload_sha256=expected)
    except Exception as error:
        if row["elapsed_ns"] is None and start is not None:
            row["elapsed_ns"] = time.perf_counter_ns() - start
        row["error"] = f"{type(error).__name__}: {error}"
    finally:
        os.close(directory_fd)
        shutil.rmtree(directory)
        descriptor = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
    return row


def replay(path, output):
    """Synthetic decision sensitivity, not replayed native observations."""
    original_bytes = path.read_bytes()
    record = json.loads(original_bytes)
    results = {"kind": "synthetic_admission_sensitivity_only",
               "original_sha256": hashlib.sha256(original_bytes).hexdigest(),
               "original_path": str(path), "profiles_source": runner.source_info(),
               "whole_preflight_watchdog_exercised": False,
               "limitation": "Changed durations test the admission predicate only; a real slow preflight can hit the separate runner watchdog.",
               "cases": []}
    for root, original in record["preflights"].items():
        for multiplier in (1, 100, 1000):
            changed = copy.deepcopy(original)
            for evidence in (changed, changed["prepared_pair"]["evidence"]):
                evidence["samples_ns"]["fdatasync64"] = [
                    n * multiplier for n in evidence["samples_ns"]["fdatasync64"]]
            results["cases"].append({"root": root, "sync_time_multiplier": multiplier,
                "admission": profiles.admit(profiles.PREPARED_EXT4, changed),
                "synthetic_sync_samples_ns": changed["samples_ns"]["fdatasync64"]})
    if hashlib.sha256(path.read_bytes()).hexdigest() != results["original_sha256"]:
        raise RuntimeError("original evidence changed")
    save(output, results)
    return results


def run(root, output, rate_mib=None):
    resource = prepared_storage.inspect(root)
    if resource.get("errors"):
        raise RuntimeError("actual prepared resource required: " + str(resource["errors"]))
    if resource.get("selected_role") != "root_loop_a":
        raise RuntimeError("the predetermined loop A is required")
    other = Path(resource["resource_roots"]["root_loop_b"])
    for target in (root, other):
        if output.is_relative_to(target):
            raise RuntimeError("control evidence must be outside both measured mounts")
    helper = monitor_module()
    record = {"schema": "io-contention-micro/1", "diagnostic_only": True,
        "profile_approval_granted": False, "phase_order": list(PHASES), "phases": [],
        "repetitions": 3, "shared_source": runner.source_info(), "resource": resource,
        "load_rate_mib": rate_mib, "load_root": str(other), "errors": [],
        "completion": "16 fresh 64KiB file fsyncs, renames and directory fsyncs; verification outside clock"}
    save(output, record)
    with tempfile.TemporaryDirectory(prefix="contention-neighbor-", dir=other) as directory:
        load = helper.Load(directory, mode="disk", rate_mib=rate_mib, max_seconds=180)
        load.prepare()  # Preallocate before baseline; no capacity/setup confound.
        try:
            for name in PHASES:
                phase = {"name": name, "observations": [], "error": None}
                record["phases"].append(phase)
                monitor = None
                try:
                    if name == "contended":
                        load.start()
                        phase["load_pid"] = load.pid
                    time.sleep(1)  # Fixed, declared settling interval in every phase.
                    monitor = helper.TelemetryMonitor(interval=0.25, max_seconds=180,
                        process_ids=(load.pid,) if name == "contended" else ())
                    monitor.start()
                    phase["preflight_started_monotonic_ns"] = time.monotonic_ns()
                    phase["preflight"] = profiles.collect(root)
                    phase["preflight_finished_monotonic_ns"] = time.monotonic_ns()
                    phase["admission"] = profiles.admit(profiles.PREPARED_EXT4, phase["preflight"])
                    save(output, record)
                    if phase["admission"]["admitted"]:
                        for repeat in range(3):
                            phase["observations"].append(observe(root, repeat))
                            save(output, record)
                    phase["postflight_resource"] = prepared_storage.inspect(root)
                except Exception as error:
                    phase["error"] = f"{type(error).__name__}: {error}"
                    record["errors"].append(name + ": " + phase["error"])
                finally:
                    if monitor is not None:
                        phase["telemetry"] = monitor.stop()
                    if name == "contended":
                        phase["load"] = load.stop()
                        if (not phase["load"].get("joined") or phase["load"].get("error")
                                or phase["load"].get("stop_reason") != "requested_stop"
                                or not phase["load"].get("completed_fdatasync")):
                            record["errors"].append("contended: load was not sustained and cleanly stopped")
                    save(output, record)
        finally:
            load.stop()
    record["complete"] = not record["errors"] and len(record["phases"]) == 3 and all(
        p.get("admission", {}).get("admitted") and len(p["observations"]) == 3
        and all(r["verified"] and not r["error"] for r in p["observations"])
        and not p.get("postflight_resource", {}).get("errors", ["missing"])
        for p in record["phases"])
    save(output, record)
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root-a", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--load-rate-mib", type=float)
    parser.add_argument("--replay-preflight", type=Path)
    args = parser.parse_args()
    args.output = args.output.resolve()
    with args.output.open("x"):
        pass
    if args.replay_preflight:
        replay(args.replay_preflight.resolve(), args.output)
        return 0
    if args.root_a is None:
        parser.error("--root-a is required for native observations")
    record = run(args.root_a.resolve(strict=True), args.output, args.load_rate_mib)
    print(json.dumps({"diagnostic_only": True, "complete": record["complete"],
                      "output": str(args.output)}))
    return 0 if record["complete"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
