import importlib.util
import os
import tempfile
import unittest

from sleepbrain.open_agent import DAY1_WAKE_SOLUTIONS, OpenCodeAgent
from sleepbrain.open_benchmark import generate_open_curriculum
from sleepbrain.synthesizer import (
    ASTSafetyGate,
    OpenSkillLibrary,
    OpenSkillSynthesizer,
    SafeSandboxRunner,
)


class TestSleepBrainV9Synthesis(unittest.TestCase):
    def test_ast_safety_gate_blocks_unsafe_code(self):
        unsafe_samples = [
            "import os\ndef solve(rows):\n    os.system('ls')\n    return rows",
            "import subprocess\ndef solve(rows):\n    return rows",
            "def solve(rows):\n    return eval('rows')",
            "def solve(rows):\n    open('/etc/passwd')\n    return rows",
            "def solve(rows):\n    return rows.__class__",
        ]
        for bad in unsafe_samples:
            safe, _ = ASTSafetyGate.check(bad)
            self.assertFalse(safe, f"ASTSafetyGate failed to block: {bad}")

        good = "import re\ndef solve(rows):\n    return [dict(r) for r in rows]"
        safe, reason = ASTSafetyGate.check(good)
        self.assertTrue(safe, reason)

    def test_open_skill_synthesizer_generalizes_and_exports_runnable_library(self):
        tasks = generate_open_curriculum()
        lib = OpenSkillLibrary()
        synth = OpenSkillSynthesizer(lib)

        for t in [x for x in tasks if x.tier == 1]:
            code = DAY1_WAKE_SOLUTIONS[t.task_id]
            ok, out, err = SafeSandboxRunner.run_solve_code(code, t.input_data)
            self.assertTrue(ok, err)
            passed, vmsg = t.verify(out)
            self.assertTrue(passed, vmsg)
            synth.record_wake_win(t, code)

        with tempfile.TemporaryDirectory() as tmp:
            py_path = os.path.join(tmp, "synthesized_skills.py")
            new_skills = synth.sleep_synthesize(day=1, export_py_path=py_path)
            self.assertEqual(len(new_skills), 6)
            self.assertTrue(os.path.exists(py_path))

            # Dynamically import the exported module and verify it solves UNSEEN Tier 2 & Tier 3 tasks!
            spec = importlib.util.spec_from_file_location("synthesized_skills", py_path)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)

            # Tier 2 unseen field name: 'invoice_total'
            t7 = tasks[6]
            out7 = mod.parse_euro_currency(t7.input_data, field="invoice_total")
            self.assertTrue(t7.verify(out7)[0])

            # Tier 3 multi-part enterprise pipeline (Task 13: 4 synthesized skills chained!)
            t13 = tasks[12]
            cur = mod.flatten_nested_dicts(t13.input_data, sep=".")
            cur = mod.parse_euro_currency(cur, field="billing.amount")
            cur = mod.redact_pii(cur, field="billing.memo")
            cur = mod.repair_iso_dates(cur, field="billing.date")
            self.assertTrue(t13.verify(cur)[0])

    def test_open_code_agent_composes_synthesized_skills(self):
        tasks = generate_open_curriculum()
        lib = OpenSkillLibrary()
        synth = OpenSkillSynthesizer(lib)
        for t in [x for x in tasks if x.tier == 1]:
            synth.record_wake_win(t, DAY1_WAKE_SOLUTIONS[t.task_id])
        synth.sleep_synthesize(day=1)

        # Mock LLM returning a 4-line composition calling the Sleep-synthesized skills
        t13 = tasks[12]
        composed = (
            "```python\n"
            "def solve(rows):\n"
            "    cur = flatten_nested_dicts(rows, sep='.')\n"
            "    cur = parse_euro_currency(cur, field='billing.amount')\n"
            "    cur = redact_pii(cur, field='billing.memo')\n"
            "    return repair_iso_dates(cur, field='billing.date')\n"
            "```"
        )
        agent = OpenCodeAgent(lambda prompt: composed, library=lib, max_attempts=2)
        res = agent.solve_task(t13)
        self.assertTrue(res["won"])
        self.assertEqual(res["attempts"], 1)
        self.assertEqual(len(res["used_skills"]), 4)

    def test_skill_router_progressive_disclosure(self):
        from sleepbrain.synthesizer import SkillRouter
        tasks = generate_open_curriculum()
        lib = OpenSkillLibrary()
        synth = OpenSkillSynthesizer(lib)
        for t in [x for x in tasks if x.tier == 1]:
            synth.record_wake_win(t, DAY1_WAKE_SOLUTIONS[t.task_id])
        synth.sleep_synthesize(day=1)

        # Task 7 (Euro Invoices) should route ONLY parse_euro_currency!
        routed_7 = [s.name for s in SkillRouter.route(lib, tasks[6])]
        self.assertEqual(routed_7, ["parse_euro_currency"])

        # Task 13 (Enterprise EU Billing) should route flatten FIRST, then euro, pii, dates!
        routed_13 = [s.name for s in SkillRouter.route(lib, tasks[12])]
        self.assertEqual(
            routed_13,
            ["flatten_nested_dicts", "parse_euro_currency", "redact_pii", "repair_iso_dates"],
        )


if __name__ == "__main__":
    unittest.main()
