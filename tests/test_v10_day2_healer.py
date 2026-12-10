import os
import tempfile
import unittest

from sleepbrain.git_sandbox import GitRepoWorkspace
from sleepbrain.healer import DriftGuard, SelfHealingSleep
from sleepbrain.llm_synthesizer import LLMSkillSynthesizer
from sleepbrain.skill_store import SkillStore


class TestSleepBrainV10Day2(unittest.TestCase):
    def test_real_git_repo_workspace_fail_patch_pass_and_diff(self):
        ws = GitRepoWorkspace(
            files={
                "metrics.py": (
                    "def safe_ratio(num, den):\n"
                    "    return num / den\n"
                ),
                "test_metrics.py": (
                    "import unittest\n"
                    "from metrics import safe_ratio\n"
                    "class T(unittest.TestCase):\n"
                    "    def test_zero(self):\n"
                    "        self.assertEqual(safe_ratio(10, 0), 0.0)\n"
                    "    def test_normal(self):\n"
                    "        self.assertEqual(safe_ratio(10, 2), 5.0)\n"
                ),
            }
        )
        try:
            # 1. Baseline repo MUST fail real unittest!
            r0 = ws.run_pytest()
            self.assertFalse(r0.ok)

            # 2. Apply real file patch & verify real unittest passes + git diff recorded!
            patched = ws.apply_replace("metrics.py", "return num / den", "return (num / den) if den else 0.0")
            self.assertTrue(patched)
            r1 = ws.run_pytest()
            self.assertTrue(r1.ok, r1.output)
            self.assertEqual(r1.passed, 2)
            self.assertIn("if den else 0.0", ws.git_diff())
        finally:
            ws.cleanup()

    def test_execution_shift_drift_quarantine_and_overnight_self_healing(self):
        """Day 2 Gate: Execution Shift triggers 100% quarantine + overnight self-heal with 0 regressions."""
        with tempfile.TemporaryDirectory() as tmp:
            store = SkillStore(os.path.join(tmp, "store.db"))
            synth = LLMSkillSynthesizer(store)
            guard = DriftGuard(store)
            healer = SelfHealingSleep(store, guard, synth)

            # Day 1: Compile a skill that parses USD "$1,200.50" strings
            day1_code = (
                "def solve(rows):\n"
                "    out = []\n"
                "    for r in rows:\n"
                "        nr = dict(r)\n"
                "        nr['amount'] = float(str(nr['amount']).replace('$', '').replace(',', '').strip())\n"
                "        out.append(nr)\n"
                "    return out\n"
            )
            day1_in = [{"id": 1, "amount": "$1,200.50"}]
            day1_out = [{"id": 1, "amount": 1200.5}]
            rec, msg = synth.synthesize(
                task_description="Parse currency amount strings into float",
                wake_code=day1_code,
                sample_input=day1_in,
                golden_output=day1_out,
                skill_name="parse_amount",
                day=1,
            )
            self.assertIsNotNone(rec, msg)

            # Day 1 Wake hit works cleanly in <50ms!
            ok1, val1, _ = guard.call_skill("parse_amount", args=(day1_in,), day=1)
            self.assertTrue(ok1)
            self.assertEqual(val1, day1_out)

            # Day 2 EXECUTION SHIFT: Upstream API switches to European "1.200,50 €" format!
            drifted_in = [{"id": 2, "amount": "1.200,50 €"}]
            drifted_out = [{"id": 2, "amount": 1200.5}]
            ok_drift, _, reason = guard.call_skill("parse_amount", args=(drifted_in,), day=2)
            self.assertFalse(ok_drift)
            self.assertIn("QUARANTINED", reason)
            self.assertEqual(store.get("parse_amount").status, "quarantined")

            # Fallback AI provides a unified fix handling BOTH USD and EUR formats
            healed_code = (
                "def solve(rows):\n"
                "    out = []\n"
                "    for r in rows:\n"
                "        nr = dict(r)\n"
                "        s = str(nr['amount']).replace('$', '').replace('€', '').strip()\n"
                "        if ',' in s and '.' in s and s.rfind(',') > s.rfind('.'):\n"
                "            s = s.replace('.', '').replace(',', '.')\n"
                "        else:\n"
                "            s = s.replace(',', '')\n"
                "        nr['amount'] = float(s)\n"
                "        out.append(nr)\n"
                "    return out\n"
            )
            guard.attach_fallback_fix("parse_amount", healed_code, drifted_out)

            # Night 2: SelfHealingSleep re-compiles, regression-checks Day 1 + Day 2, re-promotes v2!
            morning = healer.run_sleep(day=2)
            self.assertIn("parse_amount", morning.healed)
            v2 = store.get("parse_amount")
            self.assertEqual(v2.status, "active")
            self.assertEqual(v2.version, 2)

            # Day 3: Healed v2 passes BOTH Day 1 USD AND Day 2 EUR seamlessly!
            ok_usd, val_usd, _ = guard.call_skill("parse_amount", args=(day1_in,), day=3)
            ok_eur, val_eur, _ = guard.call_skill("parse_amount", args=(drifted_in,), day=3)
            self.assertTrue(ok_usd and val_usd == day1_out)
            self.assertTrue(ok_eur and val_eur == drifted_out)
            store.close()


if __name__ == "__main__":
    unittest.main()
