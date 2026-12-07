"""Finite diagnostic intervention; never changes the installed gate or its verdicts."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import time

# Only experiment helpers come from this directory. The shared package is installed.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from load_monitor import Load, TelemetryMonitor

PROFILE = "public-linux-x64-4cpu-prepared-ext4-v2"
BRANCH = "refs/heads/experiment/io-contention-moderate-20261207"
CANDIDATE = "d59bf460beb5377b0bd63f1594d02af2b84713a3"
AUTHORITY = "627eb74ba7c77c218e442cfc005b328a98591de6"
SHARED = "3231e3785325387b3babb5862cf2fe005058ffa9"


class UnconfirmedTermination(RuntimeError):
    """The disposable VM must retire; later conditions cannot be compared."""


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, sort_keys=True, indent=2) + "\n")


def command(argv, stdout, stderr, timeout):
    with stdout.open("wb") as out, stderr.open("wb") as err:
        result = subprocess.run(argv, stdout=out, stderr=err, timeout=timeout)
    return result.returncode


def receive(candidate, root_a, directory):
    code = command([sys.executable, "-I", "-B",
                    str(candidate / "scripts/publication_workflow_control.py"),
                    "receive-databases", str(root_a)],
                   directory / "receiving.json", directory / "receiving.stderr", 150)
    record = json.loads((directory / "receiving.json").read_text())
    if code or record.get("all_received") is not True:
        raise RuntimeError("original database allocations not confirmed received")
    evidence = root_a / "publication-case-evidence"
    if evidence.exists():
        shutil.copytree(evidence, directory / "fixture-evidence")
        # This copy retains every original before clearing only owned diagnostic logs.
        shutil.rmtree(evidence)


def cohort(args, root_a, writer, directory, loaded):
    name = directory.name
    record = {"name": name, "loaded": loaded, "raw_budget_ns": 78_000_000_000,
              "operation": "publish16_p1_cold_core", "partial_diagnostic": True,
              "started_ns": time.monotonic_ns(), "load_started_ns": None,
              "load_trigger": "first all-operation directory, created only after admission"}
    load = Load(writer / name, mode="disk", rate_mib=16, max_seconds=900) if loaded else None
    if load is not None:
        load.prepare()
    monitor = TelemetryMonitor(interval=0.25, max_seconds=900)
    monitor.start()
    argv = [sys.executable, "-I", "-B", "-m", "all_policy", "performance",
            "--authority", str(args.authority), "--approved-revision", AUTHORITY,
            "--repository", "nashspence/riverhog", "--subject", str(args.candidate),
            "--storage", PROFILE + "=" + str(root_a),
            "--operation", "publish16_p1_cold_core"]
    process = None
    load_started = False
    try:
        with (directory / "performance.json").open("wb") as out, \
             (directory / "performance.stderr").open("wb") as err:
            process = subprocess.Popen(argv, stdout=out, stderr=err, start_new_session=True)
            deadline = time.monotonic() + 900
            while process.poll() is None:
                if load is not None and not load_started and any(root_a.glob("all-operation-*")):
                    load.start()
                    load_started = True
                    record["load_started_ns"] = time.monotonic_ns()
                if time.monotonic() >= deadline:
                    record["external_watchdog"] = True
                    record["descendant_termination_unconfirmed"] = True
                    os.killpg(process.pid, signal.SIGKILL)
                    break
                time.sleep(0.05)
            record["exit_code"] = process.wait(timeout=10)
    finally:
        if process is not None and process.poll() is None:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait(timeout=10)
        if load_started:
            load_receipt = load.stop()
            save(directory / "load.json", load_receipt)
            if not load_receipt.get("joined") or not load_receipt.get("final_receipt_received") or load_receipt.get("error") or load_receipt.get("forced_actions"):
                record["external_watchdog"] = True
                record["load_termination_or_validity_unconfirmed"] = True
        save(directory / "telemetry.json", monitor.stop())
        record["finished_ns"] = time.monotonic_ns()
        save(directory / "condition.json", record)
    if record.get("external_watchdog"):
        raise UnconfirmedTermination("external watchdog: stop all later conditions; no clean receiving claim")
    print(json.dumps({"condition": name, "exit_code": record["exit_code"],
                      "load_started": record["load_started_ns"] is not None}), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--authority", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--worker", type=int, choices=(1, 2, 3), required=True)
    args = parser.parse_args()
    args.candidate, args.authority = args.candidate.resolve(), args.authority.resolve()
    args.output.mkdir(parents=True, exist_ok=True)
    from all_policy.performance import prepared_storage
    from all_policy.performance.runner import source_info
    plan = {"schema": 1, "purpose": "diagnostic disk contention intervention",
            "candidate_revision": CANDIDATE, "approved_authority": AUTHORITY,
            "shared_revision": SHARED, "shared_source": source_info(),
            "worker": args.worker, "budget_ns": 78_000_000_000,
            "load": "one cyclic 128MiB file, 1MiB buffered writes with fdatasync, capped at 16MiB/s",
            "load_location": "different filesystem, same root backing device as prepared images",
            "sequence": ["quiet", "load", "quiet"] if args.worker != 2 else ["load", "quiet", "load"],
            "selected_operation": "publish16_p1_cold_core", "repetitions_per_cohort": 3,
            "unchanged_gates": True, "full_consumer_qualification": False,
            "github": {key: os.environ.get(key) for key in
                       ("GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT", "GITHUB_SHA", "GITHUB_REF",
                        "GITHUB_REPOSITORY", "RUNNER_NAME", "ImageOS", "ImageVersion")}}
    save(args.output / "plan.json", plan)
    for path, expected in ((args.candidate, CANDIDATE), (args.authority, AUTHORITY)):
        actual = subprocess.check_output(["git", "-C", str(path), "rev-parse", "HEAD"], text=True).strip()
        if actual != expected:
            raise ValueError("frozen checkout differs")
    writer = Path("/var/tmp") / ("all-io-contention-" + os.environ["GITHUB_RUN_ID"] + "-" + str(args.worker))
    writer.mkdir(mode=0o700)
    if writer.stat().st_dev != Path("/").stat().st_dev:
        raise RuntimeError("stressor must share actual backing root filesystem")
    helper = args.candidate / "scripts/publication_workflow_control.py"
    try:
        if command([sys.executable, "-I", "-B", str(helper), "installation", str(args.candidate)],
                   args.output / "installation-before.json", args.output / "installation-before.stderr", 60):
            raise RuntimeError("initial installed source audit failed")
        # Fresh owned storage for every condition prevents failed fixture WAL from
        # changing later capacity. Setup/cleanup remain outside all product clocks.
        for index, condition in enumerate(plan["sequence"], start=1):
            directory = args.output / (f"{index}-{condition}" if index else "micro")
            directory.mkdir()
            context = None
            unsafe = False
            try:
                try:
                    context = prepared_storage.setup("nashspence/all", [BRANCH],
                        f"io-{args.worker}-{index}", directory / "preparation.json")
                except prepared_storage.PreparationError as error:
                    context = error.context
                    raise
                root_a, root_b = Path(context["root_loop_a"]), Path(context["root_loop_b"])
                save(directory / "resource-paths.json", {"root_a": str(root_a), "root_b": str(root_b),
                     "writer": str(writer), "writer_device": writer.stat().st_dev})
                if condition == "micro":
                    micro = Path(__file__).with_name("micro_experiment.py")
                    code = command([sys.executable, "-I", "-B", str(micro), "--root-a", str(root_a),
                                    "--output", str(directory / "measurements.json")],
                                   directory / "stdout", directory / "stderr", 300)
                    save(directory / "exit.json", {"exit_code": code})
                else:
                    cohort(args, root_a, writer, directory, condition == "load")
                prepared_storage.verify(context, directory / "postflight.json")
            except UnconfirmedTermination:
                unsafe = True
                raise
            finally:
                if unsafe:
                    save(directory / "termination.json", {"confirmed": False,
                         "disposition": "abort experiment; disposable VM teardown required"})
                elif context is not None:
                    if context.get("status") in {"prepared", "verified"}:
                        receive(args.candidate, Path(context["root_loop_a"]), directory)
                    prepared_storage.cleanup(context, directory / "cleanup.json")
        if command([sys.executable, "-I", "-B", str(helper), "installation", str(args.candidate)],
                   args.output / "installation-after.json", args.output / "installation-after.stderr", 60):
            raise RuntimeError("final installed source audit failed")
        before = json.loads((args.output / "installation-before.json").read_text())
        after = json.loads((args.output / "installation-after.json").read_text())
        save(args.output / "installation-comparison.json", {"unchanged": before == after})
        if before != after:
            raise RuntimeError("installed product inventory changed")
    except BaseException as error:
        save(args.output / "experiment-error.json", {"type": type(error).__name__, "error": str(error)})
        raise
    finally:
        if writer.exists():
            shutil.rmtree(writer)
        paths = sorted(p for p in args.output.rglob("*") if p.is_file())
        save(args.output / "SHA256SUMS.json", {str(p.relative_to(args.output)):
             hashlib.sha256(p.read_bytes()).hexdigest() for p in paths})


if __name__ == "__main__":
    main()
