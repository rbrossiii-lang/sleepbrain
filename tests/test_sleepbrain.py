"""Unit tests for SleepBrain v4 core package."""

import os
import tempfile
import unittest
from sleepbrain import (
    ControlPanelWorld,
    AlchemyLabWorld,
    DelayedReactorWorld,
    SleepBrain,
    SleepPlaybook,
    VerifyFirstGate,
)


class TestSleepBrainV4(unittest.TestCase):
    def test_verify_first_gate_detects_noise_and_precondition(self):
        gate = VerifyFirstGate(["L0", "L1", "L2"])
        # L2 flickers during WAIT -> marked noisy
        gate.record({"L0": 0, "L1": 0, "L2": 0}, "WAIT", {"L0": 0, "L1": 0, "L2": 1})
        self.assertIn("L2", gate.noisy_vars)
        self.assertEqual(gate.real_vars(), ["L0", "L1"])

        # B1 fails when L0==0, succeeds when L0==1 -> precondition L0==1 inferred!
        gate.record({"L0": 0, "L1": 0, "L2": 1}, "B1", {"L0": 0, "L1": 0, "L2": 0})
        gate.record({"L0": 1, "L1": 0, "L2": 0}, "B1", {"L0": 1, "L1": 1, "L2": 1})
        rules = gate.build_verified_rules()
        self.assertIn("B1", rules)
        self.assertEqual(rules["B1"].inferred_preconditions(gate.real_vars()), {"L0": 1})

    def test_playbook_save_and_load(self):
        pb = SleepPlaybook(worlds_completed=3)
        pb.record_skill("NOISE_WAIT_CHECK", "Wait first to spot fake lights.")
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "pb.json")
            pb.save(path)
            loaded = SleepPlaybook.load(path)
            self.assertEqual(loaded.worlds_completed, 3)
            self.assertTrue(loaded.has_skill("NOISE_WAIT_CHECK"))
            self.assertEqual(loaded.lessons, ["Wait first to spot fake lights."])

    def test_unified_brain_solves_all_three_domains(self):
        brain = SleepBrain(use_sleep=True)
        r1 = brain.solve(ControlPanelWorld(0, seed=42))
        r2 = brain.solve(AlchemyLabWorld(1, seed=43))
        r3 = brain.solve(DelayedReactorWorld(2, seed=44))
        self.assertTrue(r1.won)
        self.assertTrue(r2.won)
        self.assertTrue(r3.won)
        self.assertGreaterEqual(len(brain.playbook.skills), 3)


if __name__ == "__main__":
    unittest.main()
