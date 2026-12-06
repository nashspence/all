"""The frozen workload checkout cannot supply an obsolete shared inspector."""
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import time
import unittest

import yaml

from all_policy.performance import prepared_storage, runner
from all_policy.performance.contracts import Binding


class RefreshWorkflowTests(unittest.TestCase):
    def test_frozen_campaign_worker_uses_the_installed_resource_inspector(self):
        workflow = Path(__file__).resolve().parents[1] / ".github/workflows/storage-profile-refresh.yml"
        steps = yaml.safe_load(workflow.read_text())["jobs"]["storage"]["steps"]
        checkout = next(step["with"] for step in steps if step.get("with", {}).get("path") == "campaign")
        adapter = '''import hashlib,json
from pathlib import Path
from all_policy.performance import prepared_storage

def prepare(subject, work):
    source = Path(prepared_storage.__file__)
    (Path(work) / "inspector.json").write_text(json.dumps({
        "path": str(source), "sha256": hashlib.sha256(source.read_bytes()).hexdigest()}))

def close(context):
    pass
'''
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            origin, campaign = root / "origin", root / "campaign"
            origin.mkdir()
            relative = "experiments/66/adapter.py"
            (origin / relative).parent.mkdir(parents=True)
            (origin / relative).write_text(adapter)
            historical = origin / "all_policy/performance"
            historical.mkdir(parents=True)
            (origin / "all_policy/__init__.py").write_text("")
            (historical / "__init__.py").write_text("")
            (historical / "prepared_storage.py").write_text("IMAGE_BYTES = 256 * 1024 * 1024\n")

            def git(where, *args):
                return subprocess.check_output(["git", "-C", str(where), *args],
                                               stderr=subprocess.PIPE, text=True).strip()

            git(origin, "init", "--quiet")
            git(origin, "add", ".")
            git(origin, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                "commit", "--quiet", "-m", "Frozen workload and historical runtime")
            revision = git(origin, "rev-parse", "HEAD")
            subprocess.run(["git", "clone", "--quiet", "--no-hardlinks", str(origin), str(campaign)],
                           check=True, capture_output=True)

            def inspect_worker(name):
                work = root / name
                work.mkdir()
                binding = Binding("request", "inspector identity", "ready then closed", (), adapter=relative)
                worker = runner._Worker(binding, campaign, work, time.monotonic() + 15)
                try:
                    worker.receive("ready")
                    identity = json.loads((work / "inspector.json").read_text())
                    worker.send("close")
                    worker.receive("closed")
                    return identity
                finally:
                    worker.close()

            # A full historical checkout reproduces the real worker import collision.
            shadowed = inspect_worker("full-checkout")
            self.assertEqual(Path(shadowed["path"]), campaign / "all_policy/performance/prepared_storage.py")
            before = (campaign / relative).read_bytes()
            patterns = checkout.get("sparse-checkout", "").splitlines()
            if patterns:
                cone = checkout.get("sparse-checkout-cone-mode", True)
                git(campaign, "sparse-checkout", "set", "--cone" if cone else "--no-cone", *patterns)
            actual = inspect_worker("workflow-checkout")
            self.assertEqual(actual["sha256"], hashlib.sha256(Path(prepared_storage.__file__).read_bytes()).hexdigest())
            self.assertFalse(Path(actual["path"]).is_relative_to(campaign))
            self.assertEqual((campaign / relative).read_bytes(), before)
            self.assertEqual(git(campaign, "rev-parse", "HEAD"), revision)
            self.assertEqual(git(campaign, "status", "--porcelain"), "")


if __name__ == "__main__":
    unittest.main()
