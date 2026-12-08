"""Unit tests for SleepBrain v5 Executable Sleep Skill Compilation."""

import os
import tempfile
import unittest
from sleepbrain.procedural_world import generate_procedural_curriculum
from sleepbrain.compiler import SkillLibrary, SleepSkillCompiler, ProceduralSolver


class TestSleepCompilerV5(unittest.TestCase):
    def test_sleep_compiler_discovers_and_stacks_hierarchical_skills(self):
        levels = generate_procedural_curriculum()
        lib = SkillLibrary()
        compiler = SleepSkillCompiler(lib)
        solver = ProceduralSolver(lib, max_decisions=15, beam_width=24)

        # Solve Tier 1 (Levels 1..10) with primitives only
        tier1_wins = 0
        for lvl in levels[:10]:
            res = solver.solve(lvl)
            if res["won"]:
                tier1_wins += 1
                compiler.record_win(lvl, res["primitive_trace"])
        self.assertGreaterEqual(tier1_wins, 8)

        # Sleep #1: compile Level-1 executable skills
        s1 = compiler.sleep_compile(max_new_skills=4, min_gain=4)
        self.assertGreaterEqual(len(s1), 2)
        self.assertTrue(all(sk.verified_replays >= 1 for sk in s1))

        # Solve Tier 2 (Levels 11..20) with Level-1 skills, then Sleep #2 to stack Level-2 skills!
        tier2_wins = 0
        for lvl in levels[10:20]:
            res = solver.solve(lvl)
            if res["won"]:
                tier2_wins += 1
                compiler.record_win(lvl, res["primitive_trace"])
        self.assertGreaterEqual(tier2_wins, 7)

        compiler.sleep_compile(max_new_skills=4, min_gain=4)
        # Verify genuine hierarchical stacking (a Level-2+ skill built on top of an earlier skill!)
        self.assertGreaterEqual(lib.max_depth(), 2)

    def test_compiled_skill_library_save_and_load(self):
        levels = generate_procedural_curriculum()
        lib = SkillLibrary()
        compiler = SleepSkillCompiler(lib)
        solver = ProceduralSolver(lib, max_decisions=15)
        for lvl in levels[:6]:
            res = solver.solve(lvl)
            if res["won"]:
                compiler.record_win(lvl, res["primitive_trace"])
        compiler.sleep_compile(max_new_skills=3, min_gain=3)
        self.assertGreater(len(lib.skills), 0)

        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "skills.json")
            lib.save(p)
            loaded = SkillLibrary.load(p)
            self.assertEqual(len(loaded.skills), len(lib.skills))
            for name, sk in lib.skills.items():
                self.assertEqual(loaded.skills[name].primitives, sk.primitives)


if __name__ == "__main__":
    unittest.main()
