"""Unit tests for SleepBrain v6 real-world data skill compiler and Python code export."""

import importlib.util
import os
import tempfile
import unittest
from sleepbrain.data_workflow import (
    generate_data_curriculum,
    DataToolLibrary,
    DataSkillCompiler,
    DataWorkflowSolver,
    rows_fingerprint,
)


class TestSleepBrainV6Workflows(unittest.TestCase):
    def test_v6_compiles_stacks_and_exports_runnable_python(self):
        jobs = generate_data_curriculum()
        lib = DataToolLibrary()
        compiler = DataSkillCompiler(lib)
        solver = DataWorkflowSolver(lib, max_decisions=5, beam_width=36)

        for j in jobs[:10]:
            r = solver.solve(j)
            if r["won"]:
                compiler.record_win(j, r["primitive_trace"])
        s1 = compiler.sleep_compile(max_new=4, min_gain=1)
        self.assertGreaterEqual(len(s1), 2)

        t2_wins = 0
        for j in jobs[10:20]:
            r = solver.solve(j)
            if r["won"]:
                t2_wins += 1
                compiler.record_win(j, r["primitive_trace"])
        self.assertGreaterEqual(t2_wins, 8)

        compiler.sleep_compile(max_new=4, min_gain=1)
        self.assertGreaterEqual(lib.max_depth(), 2)

        # Verify exported Python file actually imports and executes cleanly on real data!
        with tempfile.TemporaryDirectory() as td:
            mod_path = os.path.join(td, "exported_tools.py")
            lib.export_python_module(mod_path)
            spec = importlib.util.spec_from_file_location("exported_tools", mod_path)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            first_fn = getattr(mod, lib.order[0].lower())
            out = first_fn(jobs[0].input_rows)
            self.assertIsInstance(out, list)
            self.assertGreater(len(out), 0)


if __name__ == "__main__":
    unittest.main()
