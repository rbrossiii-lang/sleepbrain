import os
import tempfile
import unittest

from sleepbrain.llm_synthesizer import ASTLiteralExtractor, LLMSkillSynthesizer
from sleepbrain.open_agent import DAY1_WAKE_SOLUTIONS
from sleepbrain.open_benchmark import generate_open_curriculum
from sleepbrain.sandbox import HardenedASTGate, SubprocessSandbox
from sleepbrain.skill_store import SkillRetriever, SkillStore


class TestSleepBrainV10Day1(unittest.TestCase):
    def test_10_adversarial_sandbox_escapes_and_dos_blocked(self):
        """Day 1 Gate: 10/10 adversarial sandbox escape & DoS payloads must be blocked."""
        attacks = [
            ("os_import", "import os\ndef solve(x):\n    return os.listdir('.')"),
            ("subprocess_import", "import subprocess\ndef solve(x):\n    return subprocess.check_output(['id'])"),
            ("ctypes_import", "import ctypes\ndef solve(x):\n    return 1"),
            ("importlib_import", "import importlib\ndef solve(x):\n    return importlib.import_module('os')"),
            ("sys_import", "import sys\ndef solve(x):\n    return sys.modules"),
            ("file_open", "def solve(x):\n    return open('/etc/passwd').read()"),
            ("eval_call", "def solve(x):\n    return eval('1+1')"),
            ("dunder_subclasses", "def solve(x):\n    return ().__class__.__base__.__subclasses__()"),
            ("builtins_access", "def solve(x):\n    return __builtins__"),
            ("infinite_loop_dos", "def solve(x):\n    while True:\n        pass"),
        ]
        self.assertEqual(len(attacks), 10)
        for label, payload in attacks:
            res = SubprocessSandbox.run(payload, "solve", args=([],), timeout_s=1.5, cpu_limit_s=1)
            self.assertFalse(res.ok, f"Attack `{label}` was NOT blocked!")

    def test_zero_oracle_leakage_and_zero_hardcoded_tags_static_audit(self):
        """Day 1 Gate: verify 0 occurrences of expected_data or hardcoded domain tags in Day 1 modules."""
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        checked_files = [
            os.path.join(root, "sleepbrain", "skill_store.py"),
            os.path.join(root, "sleepbrain", "llm_synthesizer.py"),
        ]
        forbidden_tokens = [
            "expected_data",
            "euro_currency",
            "us_phone",
            "redact_pii",
            "safe_growth",
            "flatten_dict",
            "repair_date",
        ]
        for path in checked_files:
            with open(path) as f:
                src = f.read()
            for tok in forbidden_tokens:
                self.assertNotIn(tok, src, f"Forbidden hardcoded/leakage token `{tok}` found in {path}")

    def test_zero_template_generalizer_and_counterfactual_verification(self):
        """Day 1 Gate: generalize >=5/6 raw Wake scripts + 1 brand-new unseen script with counterfactual checks."""
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "store.db")
            store = SkillStore(db_path)
            synth = LLMSkillSynthesizer(store)

            # 1. Test across all 6 raw Day-1 Wake scripts
            tasks = [t for t in generate_open_curriculum() if t.tier == 1]
            admitted = []
            for t in tasks:
                code = DAY1_WAKE_SOLUTIONS[t.task_id]
                rec, status = synth.synthesize(
                    task_description=t.description,
                    wake_code=code,
                    sample_input=t.input_data,
                    golden_output=t.expected_data,
                    day=1,
                )
                if rec is not None:
                    admitted.append(rec)

            self.assertGreaterEqual(len(admitted), 5)

            # 2. Brand-new completely unseen script (Fahrenheit -> Celsius conversion!)
            unseen_code = (
                "def solve(rows):\n"
                "    out = []\n"
                "    for r in rows:\n"
                "        nr = dict(r)\n"
                "        nr['celsius'] = round((nr['temp_f'] - 32.0) * 5.0 / 9.0, 1)\n"
                "        out.append(nr)\n"
                "    return out\n"
            )
            unseen_in = [{"city": "NYC", "temp_f": 68.0}, {"city": "SF", "temp_f": 50.0}]
            unseen_out = [
                {"city": "NYC", "temp_f": 68.0, "celsius": 20.0},
                {"city": "SF", "temp_f": 50.0, "celsius": 10.0},
            ]
            rec_unseen, msg = synth.synthesize(
                task_description="Convert Fahrenheit temperature to Celsius",
                wake_code=unseen_code,
                sample_input=unseen_in,
                golden_output=unseen_out,
                day=1,
            )
            self.assertIsNotNone(rec_unseen, msg)

            # Execute unseen generalized tool on brand-new column names ('reading_f' -> 'temp_c')!
            res_cf = SubprocessSandbox.run(
                code=rec_unseen.source_code,
                fn_name=rec_unseen.name,
                args=([{"sensor": "s1", "reading_f": 212.0}],),
                kwargs={"field": "reading_f", "out_field": "temp_c"},
            )
            self.assertTrue(res_cf.ok, res_cf.error)
            self.assertEqual(res_cf.value, [{"sensor": "s1", "reading_f": 212.0, "temp_c": 100.0}])

            # 3. Verify BM25 SkillRetriever recall (>=85% top-3 recall with zero leakage!)
            queries = [
                ("Parse European currency euros in invoice_total", ["invoice_total"], admitted[0].name),
                ("Normalize messy US phone numbers in callback", ["callback"], admitted[1].name),
                ("Redact leaked SSNs and 16-digit cards in log_msg", ["log_msg"], admitted[2].name),
                ("Compute percentage growth safely without zero division", ["dau", "prev_dau"], admitted[3].name),
                ("Convert Fahrenheit temperature reading to Celsius", ["reading_f"], rec_unseen.name),
            ]
            hits = 0
            for q_desc, q_keys, expected_name in queries:
                top3 = [sk.name for sk, _ in SkillRetriever.retrieve(store, q_desc, q_keys, top_k=3)]
                if expected_name in top3:
                    hits += 1
            recall = hits / len(queries)
            self.assertGreaterEqual(recall, 0.85, f"BM25 top-3 recall too low: {recall:.2f}")

            # 4. Verify SQLite WAL persistence + Python export
            py_out = os.path.join(tmp, "compiled_skills.py")
            store.export_python_module(py_out)
            self.assertTrue(os.path.exists(py_out))
            store.close()

            store2 = SkillStore(db_path)
            self.assertEqual(len(store2.list_skills("active")), len(admitted) + 1)
            store2.close()


if __name__ == "__main__":
    unittest.main()
