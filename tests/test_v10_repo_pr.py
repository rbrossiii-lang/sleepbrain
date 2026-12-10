"""Unit tests for SleepBrain v10.0: Cross-Repo Real pytest Bug-Fix & Tag-Free AST Skill Synthesis."""

import importlib.util
import os
import tempfile
import unittest

from sleepbrain.repo_pr_agent import RepoPRAgent
from sleepbrain.repo_pr_benchmark import DAY1_WAKE_PATCHES, generate_repo_pr_curriculum
from sleepbrain.repo_synthesizer import (
    OpenRepoSkillLibrary,
    RepoASTSafetyGate,
    RepoSandboxRunner,
    RepoSkillRouter,
    RepoSkillSynthesizer,
)


class TestSleepBrainV10RepoPR(unittest.TestCase):
    def test_curriculum_starts_with_real_failing_pytest(self):
        tasks = generate_repo_pr_curriculum()
        self.assertEqual(len(tasks), 14)
        for task in tasks:
            res = task.run_pytest(task.files)
            self.assertFalse(res["passed"], f"{task.repo_name} unexpectedly passed before fixing!")
            self.assertGreater(res["failed_count"], 0)

    def test_repo_ast_safety_gate_and_immutable_tests_guard(self):
        unsafe = [
            "import os\ndef fix_repo(files):\n    os.system('rm -rf /')\n    return files",
            "import subprocess\ndef fix_repo(files):\n    return files",
            "def fix_repo(files):\n    eval('1+1')\n    return files",
            "def fix_repo(files):\n    open('/etc/passwd')\n    return files",
            "def fix_repo(files):\n    return files.__class__",
        ]
        for bad in unsafe:
            safe, _ = RepoASTSafetyGate.check(bad)
            self.assertFalse(safe, f"RepoASTSafetyGate failed to block: {bad}")

        # Must block tampering with tests/ files!
        t1 = generate_repo_pr_curriculum()[0]
        tamper = (
            "def fix_repo(files):\n"
            "    out = dict(files)\n"
            "    out['tests/test_mini_ledger.py'] = 'def test_ok(): assert True\\n'\n"
            "    return out\n"
        )
        ok, _, err = RepoSandboxRunner.run_fix_code(tamper, t1)
        self.assertFalse(ok)
        self.assertIn("protected file", err)

    def test_tag_free_ast_synthesis_rename_transfer_and_depth2_pytest(self):
        tasks = generate_repo_pr_curriculum()
        lib = OpenRepoSkillLibrary()
        synth = RepoSkillSynthesizer(lib)

        # Day 1: Run intentionally repo-specific Wake patches
        for t in [x for x in tasks if x.tier == 1]:
            code = DAY1_WAKE_PATCHES[t.task_id]
            ok, after_files, err = RepoSandboxRunner.run_fix_code(code, t)
            self.assertTrue(ok, err)
            self.assertTrue(t.run_pytest(after_files)["passed"])
            # Prove raw Day-1 patch fails on unseen Day-2 repo
            ok_t2, _, _ = RepoSandboxRunner.run_fix_code(code, tasks[5])
            self.assertFalse(ok_t2)
            synth.record_wake_win(t, code, after_files)

        with tempfile.TemporaryDirectory() as tmp:
            py_path = os.path.join(tmp, "synthesized_repo_skills.py")
            new_skills = synth.sleep_synthesize(day=1, export_py_path=py_path, verify_rename_transfer=True)
            self.assertEqual(len(new_skills), 5)
            self.assertTrue(all(s.rename_verified for s in new_skills))
            self.assertTrue(os.path.exists(py_path))

            # Verify Router surfaces exact AST-matched skills for unseen Tier 2 Repo 6 (shop_analytics)
            t6 = tasks[5]
            routed6 = [s.name for s in RepoSkillRouter.route(lib, t6)]
            self.assertEqual(routed6, ["fix_mutable_defaults", "guard_zero_divisions"])

            # Solve all 5 unseen Tier 2 repos via Sleep-synthesized skills & record wins
            ns = lib.runtime_namespace()
            for t in [x for x in tasks if x.tier == 2]:
                routed = RepoSkillRouter.route(lib, t)
                cur = dict(t.files)
                for sk in routed:
                    cur = ns[sk.name](cur)
                py_res = t.run_pytest(cur)
                self.assertTrue(py_res["passed"], f"Tier 2 {t.repo_name} failed: {py_res}")
                synth.record_multi_skill_win(t, [sk.name for sk in routed])

            # Night 2 Sleep: compile Depth-2 harden_python_repo and verify against all 10 repos!
            comp = synth.compile_composite_skill(day=2, export_py_path=py_path)
            self.assertIsNotNone(comp)
            self.assertEqual(comp.depth, 2)
            self.assertEqual(comp.verified_repos, 10)

            # Import exported module directly from disk and run Depth-2 on unseen Tier 3 Repo 13!
            spec = importlib.util.spec_from_file_location("synthesized_repo_skills", py_path)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)

            t13 = tasks[12]  # ent_compliance (5 bugs across 5 modules)
            patched13 = mod.harden_python_repo(t13.files)
            self.assertTrue(t13.run_pytest(patched13)["passed"])

            # Repo 14 (ent_feature_store): Depth-2 fixes 4/5 bugs, RepoPRAgent fixes final novel bug!
            t14 = tasks[13]
            routed14 = [s.name for s in RepoSkillRouter.route(lib, t14)]
            self.assertEqual(routed14, ["harden_python_repo"])

            hybrid_reply = (
                "```python\n"
                "def fix_repo(files):\n"
                "    files = harden_python_repo(files)\n"
                "    files['src/ent_feature_store/normalizer.py'] = 'def clean_tag(raw):\\n    return raw.strip().lower()\\n'\n"
                "    return files\n"
                "```"
            )
            agent = RepoPRAgent(lambda prompt: hybrid_reply, library=lib, max_attempts=2)
            res14 = agent.solve_task(t14)
            self.assertTrue(res14["won"])
            self.assertEqual(res14["attempts"], 1)
            self.assertIn("harden_python_repo", res14["used_skills"])

    def test_incremental_ci_progress_and_router_clears_after_fix(self):
        from sleepbrain.repo_pr_benchmark import run_multi_repo_pytest

        tasks = generate_repo_pr_curriculum()
        lib = OpenRepoSkillLibrary()
        synth = RepoSkillSynthesizer(lib)
        for t in [x for x in tasks if x.tier == 1]:
            ok, after_files, _ = RepoSandboxRunner.run_fix_code(DAY1_WAKE_PATCHES[t.task_id], t)
            self.assertTrue(ok)
            synth.record_wake_win(t, DAY1_WAKE_PATCHES[t.task_id], after_files)
        synth.sleep_synthesize(day=1, verify_rename_transfer=False)
        synth.compile_composite_skill(day=2)

        t14 = tasks[13]  # Hybrid repo: 4 AST bugs + 1 novel bug in normalizer.py
        # Verify Router clears to [] once harden_python_repo has cleaned AST defects!
        after_d2 = lib.runtime_namespace()["harden_python_repo"](t14.files)
        self.assertEqual(RepoSkillRouter.route(lib, t14, files_override=after_d2), [])

        # Attempt 1 runs Depth-2 only (5 fails -> 1 fail); Attempt 2 gets clean files and fixes normalizer.py!
        calls = []

        def two_step_mock(prompt: str) -> str:
            calls.append(prompt)
            if len(calls) == 1:
                return "```python\ndef fix_repo(files):\n    return harden_python_repo(files)\n```"
            return (
                "```python\n"
                "def fix_repo(files):\n"
                "    out = dict(files)\n"
                "    out['src/ent_feature_store/normalizer.py'] = 'def clean_tag(raw):\\n    return raw.strip().lower()\\n'\n"
                "    return out\n"
                "```"
            )

        agent = RepoPRAgent(two_step_mock, library=lib, max_attempts=2, use_router=True)
        res = agent.solve_task(t14)
        self.assertTrue(res["won"])
        self.assertEqual(res["attempts"], 2)
        self.assertIn("harden_python_repo", res["used_skills"])
        self.assertIn("Partial progress saved: failures reduced from 5 to 1", calls[1])
        self.assertNotIn("harden_python_repo(files)", calls[1])

        # Verify run_multi_repo_pytest detects failures in a batch
        self.assertFalse(run_multi_repo_pytest([tasks[0].files, tasks[1].files])["passed"])


if __name__ == "__main__":
    unittest.main()
