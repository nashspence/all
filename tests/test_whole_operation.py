"""Whole-operation watchdogs are approved control bounds, never raw budgets.

Virtual parent-clock observations test the 30/78-second boundary without a slow
benchmark. Real fixture processes, completion, verification and receiving still
run; these synthetic controls are not profile admission or product measurements.
"""
import contextlib
import io
import json
import unittest
from unittest.mock import patch

import test_performance as example
from all_policy.performance import runner
from all_policy.performance.__main__ import main
from all_policy.performance.approval import ApprovalError
from all_policy.performance.contracts import BINDINGS_PATH, LIMITS_PATH, Watchdogs, load_authority
from all_policy.performance.profiles import CORE


WATCHDOGS = {"operation_timeout_ns": 120_000_000_000,
             "cohort_timeout_ns": 1_200_000_000_000}


class WholeOperationTests(unittest.TestCase):
    setUp = example.CommonTests.setUp
    commit = example.CommonTests.commit
    fixture = example.CommonTests.fixture
    run_admitted = example.CommonTests.run_admitted

    def approved(self, watchdogs=WATCHDOGS):
        self.fixture()
        limits = json.loads((self.subject / LIMITS_PATH).read_text())
        for row in limits["operations"].values():
            row["max_wall_ns"] = 78_000_000_000
        (self.subject / LIMITS_PATH).write_text(json.dumps(limits))
        bindings = json.loads((self.subject / BINDINGS_PATH).read_text())
        bindings["watchdogs"] = watchdogs
        (self.subject / BINDINGS_PATH).write_text(json.dumps(bindings))
        return load_authority(self.subject, self.commit(), "nashspence/example")

    def test_small_ci_defaults_and_actual_transport_timeouts_remain_thirty_seconds(self):
        authority = self.fixture()
        self.assertEqual(authority.watchdogs, Watchdogs())
        with patch.object(runner, "_remaining", wraps=runner._remaining) as remaining:
            result = self.run_admitted(authority)
        self.assertEqual({call.args[1] for call in remaining.call_args_list if len(call.args) > 1}, {30})
        self.assertEqual(result["watchdogs"], dict(operation_timeout_ns=30_000_000_000,
                                                 cohort_timeout_ns=300_000_000_000,
                                                 control_timeout_ns=30_000_000_000))
        self.assertEqual(result["coverage"]["state"], "complete")

    def test_explicit_watchdogs_are_strict_finite_reviewed_binding_inputs(self):
        bad = [None, {}, [], dict(WATCHDOGS, extra=1), {"operation_timeout_ns": 120_000_000_000}]
        bad += [dict(WATCHDOGS, operation_timeout_ns=value)
                for value in (True, 0, -1, 30_000_000_000, 601_000_000_000, 120.0, "120")]
        bad += [dict(WATCHDOGS, cohort_timeout_ns=value)
                for value in (True, 0, 300_000_000_000, 3_601_000_000_000, 1200.0, "1200")]
        bad += [dict(operation_timeout_ns=600_000_000_000, cohort_timeout_ns=600_000_000_000)]
        for value in bad:
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.approved(value)
        self.assertEqual(self.approved().watchdogs.operation_timeout_ns, 120_000_000_000)

    def test_unapproved_candidate_watchdog_and_budget_edits_do_not_activate(self):
        authority = self.approved()
        bindings = json.loads((self.subject / BINDINGS_PATH).read_text())
        bindings["watchdogs"]["operation_timeout_ns"] = 600_000_000_000
        (self.subject / BINDINGS_PATH).write_text(json.dumps(bindings))
        limits = json.loads((self.subject / LIMITS_PATH).read_text())
        limits["operations"]["warm"]["max_wall_ns"] = 999_000_000_000
        (self.subject / LIMITS_PATH).write_text(json.dumps(limits))
        candidate = self.commit()
        pinned = load_authority(self.subject, authority.revision, "nashspence/example")
        result = self.run_admitted(pinned)
        self.assertEqual(result["candidate_revision"], candidate)
        self.assertEqual(result["authority_revision"], authority.revision)
        self.assertEqual(result["bindings_sha256"], authority.bindings_sha256)
        self.assertEqual(result["watchdogs"]["operation_timeout_ns"], 120_000_000_000)
        self.assertEqual(result["operations"]["warm"]["decision"]["budget_ns"], 78_000_000_000)

    def test_complete_virtual_long_operations_and_completed_misses_use_original_three(self):
        authority = self.approved()
        real_wait, real_receive = runner._wait, runner._Worker.receive
        for seconds, verdict in ((45, "pass"), (79, "miss")):
            with self.subTest(seconds=seconds):
                clock = [0]
                receive_calls = []
                def wait(process, deadline, timeout_seconds=30):
                    code = real_wait(process, deadline, timeout_seconds)
                    if timeout_seconds == 120:
                        clock[0] += seconds * 1_000_000_000
                    return code
                def receive(worker, kind, repeat=None, witness=False, timeout_seconds=30):
                    value = real_receive(worker, kind, repeat, witness, timeout_seconds)
                    receive_calls.append((kind, timeout_seconds))
                    if kind == "complete":
                        clock[0] += seconds * 1_000_000_000
                    return value
                with patch.object(runner.time, "perf_counter_ns", side_effect=lambda: clock[0]), \
                        patch.object(runner, "_wait", side_effect=wait), \
                        patch.object(runner._Worker, "receive", receive), \
                        patch.object(runner, "_remaining", wraps=runner._remaining) as remaining:
                    result = self.run_admitted(authority)
                self.assertEqual(result["verdict"], verdict, result)
                self.assertEqual([timeout for kind, timeout in receive_calls if kind == "complete"], [120] * 3)
                self.assertTrue(all(timeout == 30 for kind, timeout in receive_calls if kind != "complete"))
                self.assertIn(120, {call.args[1] for call in remaining.call_args_list if len(call.args) > 1})
                for row in result["operations"].values():
                    self.assertEqual(row["decision"]["samples_ns"], [seconds * 1_000_000_000] * 3)
                    self.assertEqual(row["decision"]["raw_max_ns"], seconds * 1_000_000_000)
                    self.assertEqual(row["decision"]["budget_ns"], 78_000_000_000)
                    self.assertTrue(all(o["completed"] and o["verified"] and not o["error"]
                                        for o in row["observations"]))
                self.assertEqual(result["watchdogs"]["cohort_timeout_ns"], 1_200_000_000_000)

    def test_cohort_deadline_still_clips_long_operations_and_refuses_expired_launches(self):
        with patch.object(runner.time, "monotonic", return_value=100):
            self.assertEqual(runner._remaining(178, 120), 78)
            self.assertEqual(runner._remaining(178), 30)
            self.assertEqual(runner._remaining(112, 120), 12)
            with self.assertRaises(TimeoutError):
                runner._remaining(100, 120)
            with patch.object(runner.subprocess, "Popen") as launch, self.assertRaises(TimeoutError):
                runner._command(["unused"], self.subject, self.storage, 99, timeout_seconds=120)
            launch.assert_not_called()

    def test_operation_timeout_preserves_incomplete_original_and_receives_children_without_retry(self):
        authority = self.approved()
        real_wait = runner._wait
        def timeout(process, deadline, timeout_seconds=30):
            if timeout_seconds == 120:
                raise TimeoutError("synthetic operation watchdog exhaustion")
            return real_wait(process, deadline, timeout_seconds)
        with patch.object(runner, "_wait", side_effect=timeout):
            result = self.run_admitted(authority)
        self.assertEqual(result["verdict"], "failed")
        cold = result["operations"]["cold"]
        self.assertEqual(len(cold["observations"]), 1)
        self.assertFalse(cold["observations"][0]["completed"])
        self.assertFalse(cold["observations"][0]["verified"])
        self.assertIn("TimeoutError", cold["observations"][0]["error"])
        self.assertEqual(runner._owned_children(), set())

    def test_staged_selection_preserves_inventory_and_cannot_pass_complete_qualification(self):
        authority = self.approved()
        with patch.object(runner, "_preflight", return_value=example.evidence()):
            result = runner.run_suite(authority, self.subject, {CORE: self.storage}, operations=["cold"])
        self.assertEqual(result["verdict"], "unqualified")
        self.assertEqual(result["coverage"], dict(state="partial", required_operations=["cold", "warm"],
                                                  selected_operations=["cold"], unselected_operations=["warm"]))
        self.assertEqual(set(result["operations"]), {"cold"})
        self.assertEqual(result["operations"]["cold"]["decision"]["verdict"], "pass")
        self.assertEqual(len(result["operations"]["cold"]["observations"]), 3)
        complete = self.run_admitted(authority)
        self.assertEqual(complete["verdict"], "pass", complete)
        self.assertEqual(complete["coverage"]["state"], "complete")
        self.assertEqual(complete["coverage"]["unselected_operations"], [])

    def test_invalid_selection_is_rejected_before_approval_or_candidate_work(self):
        authority = self.approved()
        for selection in ([], ["cold", "cold"], ["unknown"], "cold", [True], [None]):
            with self.subTest(selection=selection), patch.object(runner, "require_current") as approve, \
                    patch.object(runner, "_measure") as measure, self.assertRaises(ValueError):
                runner.run_suite(authority, self.subject, {CORE: self.storage}, operations=selection)
            approve.assert_not_called()
            measure.assert_not_called()

    def test_whole_operation_still_requires_current_approval_and_actual_admission(self):
        authority = self.approved()
        with patch.object(runner, "require_current", side_effect=ApprovalError("unapproved source")), \
                patch.object(runner, "_preflight") as probe, self.assertRaises(ApprovalError):
            runner.run_suite(authority, self.subject, {CORE: self.storage})
        probe.assert_not_called()
        with patch.object(runner, "_preflight", return_value=example.evidence(filesystem="tmpfs")), \
                patch.object(runner, "_measure") as measure:
            result = runner.run_suite(authority, self.subject, {CORE: self.storage})
        self.assertEqual(result["verdict"], "unqualified")
        measure.assert_not_called()

    def test_changed_approved_adapter_fails_before_operation(self):
        authority = self.approved()
        (self.subject / "adapter.py").write_text(example.ADAPTER + "\nCHANGED = True\n")
        self.commit()
        result = self.run_admitted(authority)
        warm = result["operations"]["warm"]
        self.assertEqual(result["verdict"], "failed")
        self.assertEqual(warm["observations"], [])
        self.assertIn("independent approval", warm["excluded_stages"]["error"])

    def test_cli_reports_partial_exit_and_has_no_watchdog_override(self):
        authority = self.approved()
        arguments = ["--authority", str(self.subject), "--approved-revision", authority.revision,
                     "--repository", "nashspence/example", "--subject", str(self.subject),
                     "--storage", CORE + "=" + str(self.storage), "--operation", "cold"]
        with patch.object(runner, "_preflight", return_value=example.evidence()), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            status = main(arguments)
        self.assertEqual(status, 2)
        self.assertEqual(json.loads(out.getvalue())["coverage"]["state"], "partial")
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
            main(arguments + ["--operation-timeout-ns", "600000000000"])
        self.assertEqual(error.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
