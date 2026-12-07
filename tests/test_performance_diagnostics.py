"""Advisory collection cannot approve a resource, rescue a miss or own product work."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

import test_performance as example
from all_policy.performance import diagnostics as diagnostic, runner
from all_policy.performance.contracts import BINDINGS_PATH, load_authority
from all_policy.performance.profiles import CORE
import test_whole_operation as whole


class CounterTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.proc, self.sys = self.root / "proc", self.root / "sys"
        self.write(self.proc / "stat", "cpu 1 2 3 4 5 6 7 8 9 10\n")
        for kind in ("cpu", "io", "memory"):
            self.write(self.proc / "pressure" / kind, "some avg10=0.00 total=123\nfull avg10=0.00 total=45\n")
        pid = os.getpid()
        # stat field 14/15 are user/system ticks; field 22 binds PID reuse.
        fields = ["S"] + ["0"] * 49
        fields[11], fields[12], fields[19] = "7", "5", "99"
        self.write(self.proc / str(pid) / "stat", f"{pid} (private process name) " + " ".join(fields))
        self.write(self.proc / str(pid) / "task" / str(pid) / "children", "")
        self.collector = diagnostic.Collector(proc=self.proc, sys=self.sys)

    def write(self, path, text):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def device(self, number, name, *, partition=None):
        node = self.sys / "block" / name
        self.write(node / "dev", number)
        self.write(node / "stat", " ".join(str(i) for i in range(17)))
        link = self.sys / "dev/block" / number
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(node, target_is_directory=True)
        if partition is not None:
            self.write(node / "partition", "1")
            self.write(node.parent / "dev", partition)
        return node

    def test_passive_counters_bind_selected_and_prepared_backing_layers_without_paths(self):
        measured = self.root / "measured"
        measured.mkdir()
        info = measured.stat()
        number = f"{os.major(info.st_dev)}:{os.minor(info.st_dev)}"
        disk = f"{os.major(info.st_dev) + 1}:0"
        backing = f"{os.major(info.st_dev) + 1}:1"
        self.device(number, "loop0")
        self.device(disk, "disk")
        self.device(backing, "disk/part1", partition=disk)
        metadata = {"mount": {"maj:min": number}, "prepared_storage": {
            "binding_sha256": "a" * 64, "manifest_sha256": "b" * 64,
            "resource_roots": {"root_loop_a": str(measured)},
            "verification": {"root": {"maj:min": backing}, "mounts": {"a": {"mount": {"maj:min": number}}}}}}
        self.collector.bind(CORE, measured, {"metadata": metadata})
        with diagnostic.capture(self.collector), diagnostic.phase("operation", operation="cold", repeat=2):
            self.collector.sample(force=True)
        self.assertEqual(set(self.collector.devices), {number, disk, backing})
        self.assertIn({"from": backing, "to": disk, "relationship": "partition_parent"}, self.collector.edges)
        self.assertIn({"from": number, "to": backing, "relationship": "prepared_backing_filesystem"}, self.collector.edges)
        self.assertTrue(all(row["matches_preflight"] for row in self.collector.resources))
        row = self.collector.samples[0]
        self.assertEqual(row["pressure_total_us"]["io"], {"some": 123, "full": 45})
        self.assertEqual(row["host_cpu_ticks"], list(range(1, 11)))
        self.assertEqual(row["owned_process_cpu"]["observed_lifetime_cpu_ticks"], 12)
        self.assertEqual(self.collector.samples[-1]["owned_process_cpu"]["observed_lifetime_cpu_ticks"], 12)
        output = self.root / "output"
        output.mkdir()
        path = output / "diagnostic.json"
        result = {"verdict": "miss", "repository": "nashspence/example", "candidate_revision": "c" * 40}
        receipt = self.collector.publish(path, result)
        raw = path.read_bytes()
        record = json.loads(raw)
        self.assertEqual(receipt["sha256"], hashlib.sha256(raw).hexdigest())
        self.assertEqual(record["result_sha256"], hashlib.sha256(json.dumps(result, sort_keys=True).encode()).hexdigest())
        self.assertNotIn(str(self.root), raw.decode())
        self.assertNotIn("private process name", raw.decode())
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertIn("never additive", record["coverage"]["device_totals"])
        with self.assertRaises(ValueError):
            self.collector.publish(measured / "invalid-destination.json", result)
        self.assertFalse((measured / "invalid-destination.json").exists())
        measured.rmdir()
        self.collector.sample(force=True)
        self.assertEqual(self.collector.samples[-1]["resource_identity_matches"], [None, None])

    def test_missing_malformed_and_changed_device_counters_are_missing_not_zero(self):
        self.device("8:0", "disk")
        self.collector._add_device("8:0")
        self.write(self.proc / "stat", "bad")
        self.write(self.proc / "pressure/io", "full total=42")
        self.write(self.sys / "block/disk/stat", "1 2")
        self.collector.sample(force=True)
        row = self.collector.samples[0]
        self.assertIsNone(row["host_cpu_ticks"])
        self.assertIsNone(row["pressure_total_us"]["io"])
        self.assertIsNone(row["block_stats"]["8:0"])
        self.assertGreater(len(self.collector.errors), 2)
        self.collector.devices["8:0"]["sysfs_inode"] += 1
        self.collector.sample(force=True)
        self.assertIsNone(self.collector.samples[-1]["block_stats"]["8:0"])
        with patch.object(diagnostic, "_read", side_effect=OSError("private hostname and secret path")):
            self.collector.sample(force=True)
        packet = json.dumps(self.collector.samples) + json.dumps(self.collector.errors)
        self.assertNotIn("private hostname", packet)
        self.assertNotIn("secret path", packet)

    def test_observation_retention_input_and_process_work_have_finite_caps(self):
        with patch.object(diagnostic, "MAX_SAMPLES", 2), patch.object(diagnostic, "MAX_EVENTS", 3), \
                patch.object(diagnostic, "MAX_PROCESS_IDENTITIES", 0):
            for _ in range(5):
                self.collector.sample(force=True)
                self.collector.event("boundary")
        self.assertEqual(len(self.collector.samples), 2)
        self.assertEqual(len(self.collector.events), 3)
        self.assertEqual(self.collector.overflow["samples"], 3)
        self.assertEqual(self.collector.overflow["events"], 2)
        self.assertGreater(self.collector.overflow["process_identities"], 0)
        path = self.root / "oversized"
        path.write_bytes(b"x" * 9)
        with patch.object(diagnostic, "MAX_READ_BYTES", 8), self.assertRaises(ValueError):
            diagnostic._read(path)
        with patch.object(diagnostic, "MAX_SIDECAR_BYTES", 2), self.assertRaises(ValueError):
            self.collector.publish(self.root / "output.json", {})
        self.assertFalse((self.root / "output.json").exists())

    def test_sampler_timeout_does_not_extend_original_wait_or_busy_loop_after_failure(self):
        class Selector:
            def __init__(self):
                self.calls = []
            def select(self, seconds):
                self.calls.append(seconds)
                time.sleep(seconds)
                return []
        selector = Selector()
        with diagnostic.capture(self.collector), patch.object(self.collector, "sample", side_effect=ValueError("private detail")):
            self.assertEqual(diagnostic.select(selector, 0.001), [])
        self.assertTrue(self.collector.disabled)
        self.assertEqual(len(selector.calls), 1)
        self.assertLessEqual(selector.calls[0], 0.001)
        self.assertEqual(self.collector.errors, {"observer_sample:ValueError": 1})


class LifecycleTests(unittest.TestCase):
    setUp = example.CommonTests.setUp
    commit = example.CommonTests.commit
    fixture = example.CommonTests.fixture
    approved = whole.WholeOperationTests.approved

    def run_diagnostic(self, authority, path):
        with patch.object(runner, "_preflight", return_value=example.evidence()):
            return runner.run_suite(authority, self.subject, {CORE: self.storage}, diagnostic_path=path)

    def test_real_cold_and_warm_boundaries_periodic_samples_and_final_receiving(self):
        authority = self.approved()
        path = self.root / "diagnostics.json"
        original_publish = diagnostic.Collector.publish
        def publish(observer, destination, result):
            self.assertIsNone(diagnostic._CURRENT.get())
            self.assertEqual(runner._owned_children(), set())
            self.assertEqual(list(self.storage.iterdir()), [])
            self.assertFalse(path.exists())
            return original_publish(observer, destination, result)
        with patch.object(diagnostic, "INTERVAL_NS", 10_000_000), \
                patch.object(diagnostic.Collector, "publish", publish):
            result = self.run_diagnostic(authority, path)
        self.assertEqual(result["verdict"], "pass")
        self.assertEqual(result["diagnostics"]["state"], "written")
        self.assertEqual(result["operations"]["warm"]["decision"]["budget_ns"], 78_000_000_000)
        packet = json.loads(path.read_text())
        operation_samples = [row for row in packet["samples"] if row["phase"] and row["phase"]["name"] == "operation"
                             and row["phase"]["operation"] == "warm" and row["phase"]["repeat"] == 1]
        self.assertGreater(len(operation_samples), 2)
        phases = {row["phase"]["name"] for row in packet["events"] if row["phase"]}
        self.assertTrue({"startup", "operation", "verification", "drain", "command_receiving", "worker_receiving",
                         "workspace_cleanup", "final_receiving"}.issubset(phases), phases)
        timers = [event for event in packet["events"] if event["kind"] == "timer_stop"
                  and event["phase"]["name"] == "operation"]
        self.assertEqual(len(timers), 6)
        for name in ("cold", "warm"):
            self.assertTrue(all(row["completed"] and row["verified"] for row in result["operations"][name]["observations"]))
        self.assertGreater(packet["collection_cpu_ns"], 0)
        self.assertGreater(packet["collection_wall_ns"], 0)
        self.assertGreater(packet["max_sample_gap_ns"], 0)
        original = {key: value for key, value in result.items() if key != "diagnostics"}
        self.assertEqual(packet["result_sha256"], hashlib.sha256(json.dumps(original, sort_keys=True).encode()).hexdigest())

    def test_preparation_error_is_bound_to_its_original_phase_without_starting_a_timer(self):
        self.approved()
        path = self.subject / BINDINGS_PATH
        bindings = json.loads(path.read_text())
        bindings["operations"]["cold"]["prepare"] = ["{python}", "-c", "raise SystemExit(7)"]
        path.write_text(json.dumps(bindings))
        authority = load_authority(self.subject, self.commit(), "nashspence/example")
        result = self.run_diagnostic(authority, self.root / "preparation-failure.json")
        cold = result["operations"]["cold"]
        self.assertEqual(cold["decision"]["verdict"], "failed")
        self.assertTrue(all(row["elapsed_ns"] is None and not row["completed"] for row in cold["observations"]))
        packet = json.loads((self.root / "preparation-failure.json").read_text())
        cold_events = [row for row in packet["events"] if row["phase"] and row["phase"]["operation"] == "cold"]
        self.assertTrue(any(row["phase"]["name"] == "preparation" for row in cold_events))
        self.assertFalse(any(row["phase"]["name"] == "operation" for row in cold_events))
        self.assertEqual(runner._owned_children(), set())

    def test_diagnostic_unavailability_and_write_error_cannot_rewrite_product_verdict(self):
        authority = self.approved()
        cases = [("sample", ValueError("private path")), ("publish", OSError("private hostname"))]
        for index, (method, error) in enumerate(cases):
            with self.subTest(method=method), patch.object(diagnostic.Collector, method, side_effect=error):
                result = self.run_diagnostic(authority, self.root / f"diagnostics-{index}.json")
            self.assertEqual(result["verdict"], "pass", result)
            self.assertEqual(runner._owned_children(), set())
            self.assertNotIn("private", json.dumps(result["diagnostics"]))
            if method == "sample":
                packet = json.loads((self.root / f"diagnostics-{index}.json").read_text())
                self.assertTrue(packet["sampling_disabled"])
            else:
                self.assertEqual(result["diagnostics"]["state"], "unavailable")
        with patch.object(diagnostic, "Collector", side_effect=OSError("private path")):
            result = self.run_diagnostic(authority, self.root / "construction-error.json")
        self.assertEqual(result["verdict"], "pass")
        self.assertEqual(result["diagnostics"], {"state": "unavailable", "error": "OSError"})

    def test_miss_keeps_original_observations(self):
        authority = self.fixture()
        missed = self.run_diagnostic(authority, self.root / "missed.json")
        self.assertEqual(missed["operations"]["warm"]["decision"]["verdict"], "miss")
        self.assertGreater(missed["operations"]["warm"]["observations"][1]["elapsed_ns"], 100_000_000)

    def test_watchdog_failure_keeps_incomplete_observation_and_receives_work(self):
        authority = self.approved()
        real_wait = runner._wait
        def wait(process, deadline, timeout_seconds=30):
            if timeout_seconds == 120:
                raise TimeoutError("synthetic operation watchdog")
            return real_wait(process, deadline, timeout_seconds)
        with patch.object(runner, "_wait", side_effect=wait):
            failed = self.run_diagnostic(authority, self.root / "failed.json")
        self.assertEqual(failed["verdict"], "failed")
        rows = failed["operations"]["cold"]["observations"]
        self.assertEqual(len(rows), 1)
        self.assertFalse(rows[0]["completed"])
        self.assertFalse(rows[0]["verified"])
        self.assertIn("TimeoutError", rows[0]["error"])
        self.assertEqual(runner._owned_children(), set())
        self.assertEqual(list(self.storage.iterdir()), [])
        self.assertEqual(failed["diagnostics"]["state"], "written")

    def test_off_has_no_collector_and_bad_destination_cannot_run_or_overwrite(self):
        authority = self.approved()
        with patch.object(diagnostic, "Collector", side_effect=AssertionError("disabled")), \
                patch.object(runner, "_preflight", return_value=example.evidence()):
            result = runner.run_suite(authority, self.subject, {CORE: self.storage})
        self.assertEqual(result["verdict"], "pass")
        self.assertNotIn("diagnostics", result)
        existing = self.root / "original.json"
        existing.write_text("original")
        for destination in (existing, self.subject / "diag.json", self.storage / "diag.json"):
            with self.subTest(destination=destination), patch.object(runner, "_preflight") as preflight, self.assertRaises(ValueError):
                runner.run_suite(authority, self.subject, {CORE: self.storage}, diagnostic_path=destination)
            preflight.assert_not_called()
        self.assertEqual(existing.read_text(), "original")


if __name__ == "__main__":
    unittest.main()
