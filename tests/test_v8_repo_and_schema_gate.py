import importlib.util
import os
import tempfile
import unittest

from sleepbrain.data_workflow import DATA_PRIMITIVES, PRIMITIVE_FUNCS, generate_data_curriculum
from sleepbrain.dreamer import DreamConsolidator, DreamTool, PersistentToolLibrary, TraceRecord
from sleepbrain.ops_workflow import GenericWorkflowSolver
from sleepbrain.persistent_agent import PersistentToolAgent
from sleepbrain.repo_workflow import (
    generate_repo_curriculum,
    make_repo_library,
    materialize_and_compile_repo,
)


class TestSleepBrainV8(unittest.TestCase):
    def test_v8_schema_safe_gate_blocks_destructive_shortcuts(self):
        """Verify-First v8 gate must block GROUP_SUM / TOOL_08 when target still requires row columns."""
        lib = PersistentToolLibrary(
            primitives=DATA_PRIMITIVES,
            primitive_funcs=PRIMITIVE_FUNCS,
            domain="data_workflow",
        )
        # Add a destructive 6-step rollup tool that collapses columns to {group, total}
        lib.add(
            DreamTool(
                name="TOOL_ROLLUP",
                depth=2,
                body=("TRIM_SPACES", "PARSE_CURRENCY", "FILTER_VALID", "COMPUTE_TAX", "GROUP_SUM"),
                primitives=("TRIM_SPACES", "PARSE_CURRENCY", "FILTER_VALID", "COMPUTE_TAX", "GROUP_SUM"),
                compression_gain=3,
                verified_jobs=3,
            )
        )
        agent = PersistentToolAgent(lib, lambda p, v: (v[0], v[0]), max_decisions=5)
        job1 = generate_data_curriculum()[0]  # Clean Spaces & Dedup (must keep id, email, date!)
        safe_tokens, _ = agent._preview_candidates(job1.input_rows, job1.target_rows, set())
        self.assertNotIn("TOOL_ROLLUP", safe_tokens)
        self.assertNotIn("GROUP_SUM", safe_tokens)
        self.assertIn("TRIM_SPACES", safe_tokens)
        self.assertIn("DEDUP_ROWS", safe_tokens)

    def test_v8_repo_maintenance_compiles_and_verifies_on_disk(self):
        jobs = generate_repo_curriculum()
        self.assertEqual(len(jobs), 30)

        lib = make_repo_library()
        dreamer = DreamConsolidator(lib, tool_prefix="REPO_TOOL")
        t3_wins = 0

        for day, tier in [(1, 1), (2, 2), (3, 3)]:
            solver = GenericWorkflowSolver(lib, max_decisions=5)
            for j in [x for x in jobs if x.tier == tier]:
                r = solver.solve(j.job_id, j.tier, j.name, j.input_files, j.target_files)
                if tier == 3 and r["won"]:
                    t3_wins += 1
                dreamer.record_trace(
                    TraceRecord(
                        day=day,
                        job_id=j.job_id,
                        job_name=j.name,
                        input_rows=j.input_files,
                        target_rows=j.target_files,
                        token_path=r["token_path"],
                        primitive_trace=r["primitive_trace"],
                        won=r["won"],
                    )
                )
            dreamer.dream(day=day, max_new=4, min_gain=1, expiry_days=3, min_uses=1)

        self.assertEqual(t3_wins, 10)
        self.assertGreaterEqual(lib.max_depth(), 2)

        with tempfile.TemporaryDirectory() as tmp:
            # Verify exported Python repo tool actually executes & produces valid compilable Python on disk!
            mod_path = os.path.join(tmp, "compiled_repo_test.py")
            lib.export_python_module(mod_path)
            spec = importlib.util.spec_from_file_location("compiled_repo_test", mod_path)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            fn = getattr(mod, lib.order[0].lower())
            patched_files = fn(jobs[0].input_files)
            repo_dir = os.path.join(tmp, "hardened_repo")
            self.assertTrue(materialize_and_compile_repo(patched_files, repo_dir))


if __name__ == "__main__":
    unittest.main()
