import os
import tempfile
import unittest

from sleepbrain.demo import run_demo
from sleepbrain.healer import DriftGuard, SelfHealingSleep
from sleepbrain.llm_synthesizer import LLMSkillSynthesizer
from sleepbrain.skill_store import SkillStore
from sleepbrain.telemetry import CallRecord, CompoundingMetrics


class TestSleepBrainV10Day4Finale(unittest.TestCase):
    def test_cross_schema_self_healing_with_zero_regressions(self):
        """Red-Team Fix Gate: healing on renamed drifted column ('price' -> 'amount_due') must pass E1 + E3."""
        with tempfile.TemporaryDirectory() as tmp:
            store = SkillStore(os.path.join(tmp, "store.db"))
            synth = LLMSkillSynthesizer(store)
            guard = DriftGuard(store)
            healer = SelfHealingSleep(store, guard, synth)

            # Day 1: compiles on column 'price'
            d1_code = (
                "def solve(rows):\n"
                "    out = []\n"
                "    for r in rows:\n"
                "        nr = dict(r)\n"
                "        nr['price'] = float(str(nr['price']).replace('$', '').strip())\n"
                "        out.append(nr)\n"
                "    return out\n"
            )
            d1_in = [{"id": 1, "price": "$50.00"}]
            d1_out = [{"id": 1, "price": 50.0}]
            rec, _ = synth.synthesize("Parse currency", d1_code, d1_in, d1_out, skill_name="parse_curr", day=1)
            self.assertIsNotNone(rec)

            # Day 3 Drift on RENAMED column 'amount_due' with Euro format!
            d3_in = [{"id": 2, "amount_due": "75,50 €"}]
            d3_out = [{"id": 2, "amount_due": 75.5}]
            ok, _, msg = guard.call_skill("parse_curr", args=(d3_in,), kwargs={"field": "amount_due"}, day=3)
            self.assertFalse(ok)
            self.assertIn("QUARANTINED", msg)

            # Fallback fix uses 'amount_due' -> SelfHealingSleep must bind 'price' when replaying Day 1 evidence!
            healed_code = (
                "def solve(rows):\n"
                "    out = []\n"
                "    for r in rows:\n"
                "        nr = dict(r)\n"
                "        s = str(nr['amount_due']).replace('$', '').replace('€', '').strip().replace(',', '.')\n"
                "        nr['amount_due'] = float(s)\n"
                "        out.append(nr)\n"
                "    return out\n"
            )
            guard.attach_fallback_fix("parse_curr", healed_code, d3_out)
            diff = healer.run_sleep(day=3)
            self.assertIn("parse_curr", diff.healed)
            v2 = store.get("parse_curr")
            self.assertEqual(v2.status, "active")
            self.assertEqual(v2.version, 2)
            store.close()

    def test_compounding_metrics_and_modeled_cloud_table(self):
        m = CompoundingMetrics()
        m.record_call(CallRecord("epoch1", "raw_qwen", "t1", "llm_wake", 200, 100, 5000.0, True))
        m.record_task("raw_qwen", "epoch1", {"task_id": "t1", "passed": True})
        m.record_call(CallRecord("epoch2", "raw_qwen", "t2", "llm_wake", 200, 100, 5000.0, False))
        m.record_task("raw_qwen", "epoch2", {"task_id": "t2", "passed": False})

        m.record_call(CallRecord("epoch1", "sleepbrain_v1", "t1", "llm_wake", 200, 100, 5000.0, True))
        m.record_task("sleepbrain_v1", "epoch1", {"task_id": "t1", "passed": True})
        m.record_call(CallRecord("epoch2", "sleepbrain_v1", "t2", "skill_hit", 0, 0, 25.0, True, "s1"))
        m.record_task("sleepbrain_v1", "epoch2", {"task_id": "t2", "passed": True})

        raw_s = m.summarize_baseline("raw_qwen", ["epoch1", "epoch2"])
        sb_s = m.summarize_baseline("sleepbrain_v1", ["epoch1", "epoch2"])
        vs = CompoundingMetrics.compute_vs_raw(sb_s, raw_s)
        self.assertEqual(vs["pass_rate_delta_pp"], 50.0)
        self.assertEqual(vs["token_reduction_pct"], 50.0)
        mc = CompoundingMetrics.modeled_cloud_api_table({"raw_qwen": raw_s, "sleepbrain_v1": sb_s})
        self.assertIn("MODELED PROJECTION ONLY", mc["disclaimer"])

    def test_sleepbrain_demo_deterministic_replay(self):
        res = run_demo(live=False)
        self.assertTrue(res["day2_hit_ok"])
        self.assertTrue(res["drift_quarantined"])
        self.assertEqual(res["healed_version"], 2)
        self.assertTrue(res["healed_replay_ok"])


if __name__ == "__main__":
    unittest.main()
