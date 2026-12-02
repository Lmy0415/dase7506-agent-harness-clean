import importlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.upstream_cell import ROOT, UPSTREAM, checked_task, install_upstream, replay_audit, select_item


@unittest.skipUnless((UPSTREAM / "scripts/score_add_assertions.py").is_file(), "requires pinned upstream clone")
class ReleasedScoringTests(unittest.TestCase):
    def test_selected_instance_uses_published_ids_and_scorer(self):
        _, task = checked_task(ROOT / "protocol/upstream_pilot.json", 589)
        worker, assertions, metrics = install_upstream()
        with tempfile.TemporaryDirectory() as directory, patch.object(worker, "TASK_IDS"), patch.object(worker, "INTERVENTIONS"):
            run_dir = Path(directory)
            self.assertEqual(select_item(worker, task, "A", run_dir), task["base_task_id"])
            for condition in ("B", "A_to_B"):
                row = select_item(worker, task, condition, run_dir)
                self.assertEqual((row["_condition"], worker.item_key(row)),
                                 (condition, (task["base_task_id"], 589)))
        legacy = importlib.import_module("eval_appworld")
        self.assertIs(legacy._extend_ignore_lists, assertions._extend_ignore_lists)
        self.assertIs(legacy._strip_answer_match_if_no_gt_answer, assertions._strip_answer_assertions)
        self.assertFalse(metrics.type_aware_pass("VerbAdd", 1, 1, domain="appworld", appworld_add_pass=False))
        self.assertTrue(metrics.type_aware_pass("VerbAdd", 0, 0, domain="appworld", appworld_add_pass=True))
        self.assertTrue(metrics.type_aware_pass("BothSwap", 0, 1, domain="appworld"))
        self.assertFalse(metrics.type_aware_pass("BothSwap", 1, 1, domain="appworld"))

    def test_wrong_action_or_observation_is_detected(self):
        a = {"steps": [{"role": "assistant", "content": str(i), "metadata": {"step": i + 1}}
                       for i in range(6)]}
        a["steps"].append({"role": "observation", "content": "receipt", "metadata": {"step": 2}})
        replay = [{"role": s["role"], "content": s["content"],
                   "metadata": {"step": s["metadata"]["step"], "replay": True}}
                  for s in [a["steps"][0], a["steps"][-1], a["steps"][1]]]
        ab = {"metadata": {"inject_step": 3}, "steps": replay}
        audit = replay_audit(a, ab)
        self.assertTrue(audit["exact_action_prefix"] and audit["intervention_at_expected_step"])
        self.assertEqual(audit["mismatched_replay_observations"], 0)
        replay[0]["content"] = "different action"
        replay[1]["content"] = "different receipt"
        audit = replay_audit(a, ab)
        self.assertFalse(audit["exact_action_prefix"])
        self.assertEqual(audit["mismatched_replay_observations"], 1)
