import importlib.util
import os
import tempfile
import unittest

from sleepbrain.data_workflow import DATA_PRIMITIVES, PRIMITIVE_FUNCS, generate_data_curriculum
from sleepbrain.dreamer import DreamConsolidator, DreamTool, PersistentToolLibrary, TraceRecord
from sleepbrain.ops_workflow import (
    GenericWorkflowSolver,
    OPS_PRIMITIVE_FUNCS,
    generate_ops_curriculum,
    make_ops_library,
)
from sleepbrain.persistent_agent import PersistentToolAgent, extract_tool_choice


class TestSleepBrainV7Persistent(unittest.TestCase):
    def test_dreamer_compile_dedup_prune_and_persist(self):
        with tempfile.TemporaryDirectory() as tmp:
            lib = PersistentToolLibrary(
                primitives=DATA_PRIMITIVES,
                primitive_funcs=PRIMITIVE_FUNCS,
                domain="data_workflow",
            )
            dreamer = DreamConsolidator(lib, tool_prefix="TOOL", state_dir=tmp)
            jobs = generate_data_curriculum()[:6]

            # Record Day 1 wins
            for j in jobs:
                dreamer.record_trace(
                    TraceRecord(
                        day=1,
                        job_id=j.job_id,
                        job_name=j.name,
                        input_rows=j.input_rows,
                        target_rows=j.target_rows,
                        token_path=j.ground_truth_ops,
                        primitive_trace=j.ground_truth_ops,
                        won=True,
                    )
                )

            py_out = os.path.join(tmp, "exported_tools.py")
            r1 = dreamer.dream(day=1, max_new=3, min_gain=1, export_py_path=py_out)
            self.assertGreaterEqual(len(r1.compiled), 1)
            self.assertTrue(os.path.exists(py_out))
            self.assertTrue(os.path.exists(os.path.join(tmp, "tool_registry.json")))
            self.assertTrue(os.path.exists(os.path.join(tmp, "dream_log.json")))

            # Inject a duplicate tool + a stale unused leaf tool + a protected dependency
            first_tool = lib.tools[lib.order[0]]
            dup = DreamTool(
                name="TOOL_DUP",
                depth=first_tool.depth,
                body=first_tool.body,
                primitives=first_tool.primitives,
                compression_gain=1,
                verified_jobs=1,
                created_day=1,
                last_used_day=1,
                uses=1,
            )
            stale_leaf = DreamTool(
                name="TOOL_STALE",
                depth=1,
                body=("SORT_DESC", "COMPUTE_TAX"),
                primitives=("SORT_DESC", "COMPUTE_TAX"),
                compression_gain=1,
                verified_jobs=1,
                created_day=1,
                last_used_day=1,
                uses=1,
            )
            lib.add(dup)
            lib.add(stale_leaf)

            # Day 4 Dream should merge TOOL_DUP and prune TOOL_STALE
            r4 = dreamer.dream(day=4, max_new=0, expiry_days=2, min_uses=2)
            self.assertTrue(any(pair[0] == "TOOL_DUP" for pair in r4.merged))
            self.assertIn("TOOL_STALE", r4.pruned)
            self.assertNotIn("TOOL_DUP", lib.tools)
            self.assertNotIn("TOOL_STALE", lib.tools)

            # Verify disk reload restores exact library
            lib2 = PersistentToolLibrary(
                primitives=DATA_PRIMITIVES,
                primitive_funcs=PRIMITIVE_FUNCS,
                domain="data_workflow",
            )
            dreamer2 = DreamConsolidator(lib2, tool_prefix="TOOL", state_dir=tmp)
            self.assertEqual(set(lib2.tools.keys()), set(lib.tools.keys()))
            self.assertEqual(len(dreamer2.traces), len(jobs))

    def test_persistent_agent_tool_extraction_and_solve(self):
        self.assertEqual(extract_tool_choice("I choose TOOL_07 now.", ["TOOL_01", "TOOL_07"]), "TOOL_07")
        lib = PersistentToolLibrary(
            primitives=DATA_PRIMITIVES,
            primitive_funcs=PRIMITIVE_FUNCS,
            domain="data_workflow",
        )
        # Add a compiled 2-step tool for Job 1 (TRIM_SPACES -> DEDUP_ROWS)
        lib.add(
            DreamTool(
                name="TOOL_01",
                depth=1,
                body=("TRIM_SPACES", "DEDUP_ROWS"),
                primitives=("TRIM_SPACES", "DEDUP_ROWS"),
                compression_gain=2,
                verified_jobs=2,
            )
        )
        # Deterministic mock LLM that prefers TOOL_01
        mock_llm = lambda prompt, valid: ("TOOL_01", "TOOL_01")
        agent = PersistentToolAgent(lib, mock_llm, max_decisions=5)
        job1 = generate_data_curriculum()[0]
        res = agent.solve_job(job1.job_id, job1.name, job1.input_rows, job1.target_rows, day=1)
        self.assertTrue(res["won"])
        self.assertEqual(res["llm_calls"], 1)
        self.assertEqual(res["primitive_steps"], 2)

    def test_ops_workflow_generalization_and_runnable_export(self):
        jobs = generate_ops_curriculum()
        self.assertEqual(len(jobs), 30)

        lib = make_ops_library()
        dreamer = DreamConsolidator(lib, tool_prefix="OPS_TOOL")

        wins_t3 = 0
        for day, tier in [(1, 1), (2, 2), (3, 3)]:
            solver = GenericWorkflowSolver(lib, max_decisions=5)
            for j in [x for x in jobs if x.tier == tier]:
                r = solver.solve(j.job_id, j.tier, j.name, j.input_rows, j.target_rows)
                if tier == 3 and r["won"]:
                    wins_t3 += 1
                dreamer.record_trace(
                    TraceRecord(
                        day=day,
                        job_id=j.job_id,
                        job_name=j.name,
                        input_rows=j.input_rows,
                        target_rows=j.target_rows,
                        token_path=r["token_path"],
                        primitive_trace=r["primitive_trace"],
                        won=r["won"],
                    )
                )
            dreamer.dream(day=day, max_new=4, min_gain=1, expiry_days=3, min_uses=1)

        self.assertGreaterEqual(wins_t3, 8)
        self.assertGreaterEqual(lib.max_depth(), 2)

        # Export runnable Python ops module and actually import & execute a compiled function!
        with tempfile.TemporaryDirectory() as tmp:
            mod_path = os.path.join(tmp, "compiled_ops_test.py")
            lib.export_python_module(mod_path)
            spec = importlib.util.spec_from_file_location("compiled_ops_test", mod_path)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            fn_name = lib.order[0].lower()
            out = getattr(mod, fn_name)(jobs[0].input_rows)
            self.assertIsInstance(out, list)


if __name__ == "__main__":
    unittest.main()
