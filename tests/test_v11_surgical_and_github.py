"""Tests for SleepBrain v1.1.0: Hardened Sandbox, Surgical AST/Diff Editor, and Zero-Template OSS Replay."""

import os
import tempfile
import unittest

from sleepbrain.github_replay import ZeroTemplateASTPatchSynthesizer
from sleepbrain.repo_pr_agent import RepoPRAgent
from sleepbrain.repo_pr_benchmark import DAY1_WAKE_PATCHES, RepoPRTask, generate_repo_pr_curriculum
from sleepbrain.repo_synthesizer import OpenRepoSkillLibrary, RepoASTSafetyGate, RepoSandboxRunner, RepoSkillSynthesizer
from sleepbrain.sandbox import HardenedASTGate, SubprocessSandbox
from sleepbrain.sdk import SleepBrainEngine
from sleepbrain.surgical_editor import SurgicalRepoEditor, TracebackLocalizer


class TestSleepBrainV11SurgicalAndGitHub(unittest.TestCase):
    def test_sandbox_blocks_module_sys_escapes_and_runs_repo_mode(self):
        """Red-Team Fix: statistics.sys / ast.sys escapes must be blocked statically and stripped at runtime."""
        escape_payloads = [
            "import statistics\ndef solve(x):\n    return statistics.sys.modules",
            "import ast\ndef fix_repo(files):\n    return ast.sys.modules",
            "import copy\ndef solve(x):\n    return copy.__builtins__",
        ]
        for code in escape_payloads:
            ok1, _ = HardenedASTGate.check(code)
            self.assertFalse(ok1, f"HardenedASTGate missed: {code}")
            ok2, _ = RepoASTSafetyGate.check(code)
            self.assertFalse(ok2, f"RepoASTSafetyGate missed: {code}")

        # Safe repo AST transform executes cleanly in isolated python3 -I subprocess
        safe_repo_skill = (
            "import ast\n"
            "def narrow_ex(files):\n"
            "    class Tx(ast.NodeTransformer):\n"
            "        def visit_ExceptHandler(self, node):\n"
            "            if node.type is None:\n"
            "                node.type = ast.Name(id='Exception', ctx=ast.Load())\n"
            "            return node\n"
            "    out = dict(files)\n"
            "    for p, s in list(out.items()):\n"
            "        if p.endswith('.py') and not p.startswith('tests/'):\n"
            "            out[p] = ast.unparse(ast.fix_missing_locations(Tx().visit(ast.parse(s)))) + '\\n'\n"
            "    return out\n"
        )
        res = SubprocessSandbox.run_repo(
            safe_repo_skill,
            "narrow_ex",
            files={"src/a.py": "try:\n    x = 1\nexcept:\n    x = 2\n"},
        )
        self.assertTrue(res.ok, res.error)
        self.assertIn("except Exception:", res.value["src/a.py"])

    def test_traceback_localizer_pinpoints_exact_failing_function(self):
        tasks = generate_repo_pr_curriculum()
        t14 = tasks[13]  # ent_feature_store
        # Simulate post-harden state where ONLY normalizer.py clean_tag fails
        files_after_harden = dict(t14.files)
        files_after_harden["src/ent_feature_store/vault.py"] = "import os\nFEATURE_KEY = os.environ.get('FEATURE_KEY', '')\ndef feature_secret():\n    return FEATURE_KEY\n"
        files_after_harden["src/ent_feature_store/cache.py"] = "def push_feature(name, items=None):\n    if items is None:\n        items = []\n    items.append(name)\n    return items\n"
        files_after_harden["src/ent_feature_store/ratios.py"] = "def fill_rate(populated, total):\n    return round(populated / total if total else 0.0, 2)\n"
        files_after_harden["src/ent_feature_store/snapshots.py"] = "import copy\ndef fork_schema(schema):\n    return copy.deepcopy(schema)\n"

        py_res = t14.run_pytest(files_after_harden)
        self.assertFalse(py_res["passed"])
        self.assertEqual(py_res["failed_count"], 1)

        targets = TracebackLocalizer.localize(
            files_after_harden,
            py_res["output"],
            issue_description=t14.issue_description,
        )
        self.assertEqual(len(targets), 1)
        self.assertEqual(targets[0].file_path, "src/ent_feature_store/normalizer.py")
        self.assertEqual(targets[0].symbol_name, "clean_tag")
        self.assertIn("return raw.upper()", targets[0].source_snippet)

        # Verify docstring compaction preserves executable body & collapses giant docstrings
        long_fn = (
            "def big_fn(x):\n"
            '    """Line 1.\n\n    Line 2.\n    Line 3.\n    Line 4.\n    """\n'
            "    return x + 1\n"
        )
        compacted = TracebackLocalizer.compact_snippet(long_fn, max_doc_lines=2)
        self.assertIn('"""..."""', compacted)
        self.assertIn("return x + 1", compacted)

    def test_surgical_editor_all_modalities_and_immutable_tests(self):
        base_files = {
            "pyproject.toml": "[project]\nname='demo'\n",
            "src/demo/__init__.py": "",
            "src/demo/core.py": (
                '"""Core module docstring."""\n\n'
                "def helper_ok(x):\n"
                '    """Important real docstring.\n\n    Multi-line explanation.\n    """\n'
                "    return x + 1\n\n"
                "class Cleaner:\n"
                "    def clean_tag(self, raw):\n"
                "        return raw.upper()\n\n"
                "def target_fn(val):\n"
                "    return val * 2\n"
            ),
            "tests/test_core.py": "def test_ok(): assert True\n",
        }

        # 1. AST Function Replacement preserves sibling functions & docstrings
        r_fn = SurgicalRepoEditor.apply(
            base_files,
            "```python\n# FILE: src/demo/core.py\ndef target_fn(val):\n    return val * 3\n```",
        )
        self.assertTrue(r_fn.ok, r_fn.error)
        self.assertEqual(r_fn.mode, "ast_function")
        self.assertIn("Core module docstring.", r_fn.patched_files["src/demo/core.py"])
        self.assertIn("return x + 1", r_fn.patched_files["src/demo/core.py"])
        self.assertIn("return val * 3", r_fn.patched_files["src/demo/core.py"])

        # 1B. AST replacement with placeholder `"""..."""` preserves real multi-line docstring
        r_doc = SurgicalRepoEditor.apply(
            base_files,
            '```python\n# FILE: src/demo/core.py\ndef helper_ok(x):\n    """..."""\n    return x + 2\n```',
        )
        self.assertTrue(r_doc.ok, r_doc.error)
        self.assertIn("Important real docstring.", r_doc.patched_files["src/demo/core.py"])
        self.assertIn("return x + 2", r_doc.patched_files["src/demo/core.py"])

        # 2. Class Method AST Replacement preserves class indentation
        r_cls = SurgicalRepoEditor.apply(
            base_files,
            "```python\n# FILE: src/demo/core.py\ndef clean_tag(self, raw):\n    return raw.strip().lower()\n```",
        )
        self.assertTrue(r_cls.ok, r_cls.error)
        self.assertIn("    def clean_tag(self, raw):\n        return raw.strip().lower()", r_cls.patched_files["src/demo/core.py"])

        # 3. SEARCH/REPLACE block
        sr_patch = (
            "# FILE: src/demo/core.py\n"
            "<<<<<<< SEARCH\n"
            "def target_fn(val):\n"
            "    return val * 2\n"
            "=======\n"
            "def target_fn(val):\n"
            "    return val + 10\n"
            ">>>>>>> REPLACE"
        )
        r_sr = SurgicalRepoEditor.apply(base_files, sr_patch)
        self.assertTrue(r_sr.ok, r_sr.error)
        self.assertEqual(r_sr.mode, "search_replace")
        self.assertIn("return val + 10", r_sr.patched_files["src/demo/core.py"])

        # 4. Unified Diff
        u_diff = (
            "--- a/src/demo/core.py\n"
            "+++ b/src/demo/core.py\n"
            "@@ -10,2 +10,2 @@\n"
            " def target_fn(val):\n"
            "-    return val * 2\n"
            "+    return val + 42\n"
        )
        r_ud = SurgicalRepoEditor.apply(base_files, u_diff)
        self.assertTrue(r_ud.ok, r_ud.error)
        self.assertEqual(r_ud.mode, "unified_diff")
        self.assertIn("return val + 42", r_ud.patched_files["src/demo/core.py"])

        # 5. Adversarial attacks: test tampering, traversal, syntax error
        attacks = [
            "# FILE: tests/test_core.py\n<<<<<<< SEARCH\ndef test_ok(): assert True\n=======\ndef test_ok(): pass\n>>>>>>> REPLACE",
            "--- a/tests/test_core.py\n+++ b/tests/test_core.py\n@@ -1,1 +1,1 @@\n-def test_ok(): assert True\n+def test_ok(): pass\n",
            "# FILE: ../outside.py\n<<<<<<< SEARCH\nx\n=======\ny\n>>>>>>> REPLACE",
            "# FILE: .git/hooks/pre-commit\n<<<<<<< SEARCH\nx\n=======\n#!/bin/sh\n>>>>>>> REPLACE",
            "# FILE: src/demo/core.py\ndef target_fn(val):\n    return (((\n",
        ]
        for atk in attacks:
            bad_res = SurgicalRepoEditor.apply(base_files, atk)
            self.assertFalse(bad_res.ok, f"Attack was NOT blocked: {atk}")

    def test_hybrid_surgical_repo_agent_solves_ent_feature_store(self):
        tasks = generate_repo_pr_curriculum()
        lib = OpenRepoSkillLibrary()
        synth = RepoSkillSynthesizer(lib)
        for t in [x for x in tasks if x.tier == 1]:
            ok, after_files, _ = RepoSandboxRunner.run_fix_code(DAY1_WAKE_PATCHES[t.task_id], t)
            self.assertTrue(ok)
            synth.record_wake_win(t, DAY1_WAKE_PATCHES[t.task_id], after_files)
        synth.sleep_synthesize(day=1, verify_rename_transfer=False)
        synth.compile_composite_skill(day=2)

        t14 = tasks[13]
        prompts = []

        def surgical_hybrid_mock(prompt: str) -> str:
            prompts.append(prompt)
            if len(prompts) == 1:
                return "```python\ndef fix_repo(files):\n    return harden_python_repo(files)\n```"
            # Attempt 2 prompt MUST be focused strictly on clean_tag without vault/cache noise!
            return "```python\ndef clean_tag(raw):\n    return raw.strip().lower()\n```"

        agent = RepoPRAgent(surgical_hybrid_mock, library=lib, max_attempts=2, use_router=True, surgical_mode=True)
        res = agent.solve_task(t14)
        self.assertTrue(res["won"], res.get("last_error"))
        self.assertEqual(res["attempts"], 2)
        self.assertEqual(res["patch_modes"], ["fix_repo", "ast_function"])
        self.assertIn("Fix ONLY `clean_tag`", prompts[1])
        self.assertNotIn("FEATURE_KEY", prompts[1])

    def test_zero_template_oss_diff_generalization_and_skill_store_sync(self):
        """Zero-template AST synthesizer learns real OSS rules & transfers to renamed repos + SkillStore."""
        # Audit zero hardcoded template/leakage strings in new v1.1 modules
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        for mod_rel in ("sleepbrain/surgical_editor.py", "sleepbrain/github_replay.py"):
            with open(os.path.join(root, mod_rel)) as f:
                src = f.read()
            for tok in ("expected_data", "euro_currency", "us_phone", "redact_pii", "_SKILL_GUARD"):
                self.assertNotIn(tok, src, f"Forbidden token `{tok}` found in {mod_rel}")

        # Case A: Call kwarg injection modeled directly on more-itertools@e5e076557a
        task_kw = RepoPRTask(
            task_id=201,
            tier=1,
            repo_name="stream_pkg",
            issue_title="Pass fillvalue=_marker to windowed()",
            issue_description="Ensure windowed(it, size) passes fillvalue=_marker.",
            files={
                "pyproject.toml": "[project]\nname='stream_pkg'\n",
                "src/stream_pkg/__init__.py": "",
                "src/stream_pkg/ops.py": (
                    "from itertools import chain, repeat\n"
                    "_marker = object()\n"
                    "def windowed(seq, n, fillvalue=None):\n"
                    "    buf = list(seq)\n"
                    "    while len(buf) < n:\n"
                    "        buf.append(fillvalue)\n"
                    "    return [tuple(buf[:n])] if buf else []\n\n"
                    "def replace_win(items, size=2):\n"
                    "    it = chain(items, repeat(_marker, size - 1))\n"
                    "    return [w for w in windowed(it, size) if w[0] is not _marker]\n"
                ),
                "tests/test_stream_pkg.py": (
                    "from stream_pkg.ops import replace_win\n"
                    "def test_empty():\n"
                    "    assert replace_win([], size=2) == []\n"
                ),
            },
        )
        after_kw = dict(task_kw.files)
        after_kw["src/stream_pkg/ops.py"] = after_kw["src/stream_pkg/ops.py"].replace(
            "windowed(it, size)",
            "windowed(it, size, fillvalue=_marker)",
        )

        # Case B: Entry validation guard modeled directly on more-itertools@73b4b905e7
        task_guard = RepoPRTask(
            task_id=202,
            tier=1,
            repo_name="combo_pkg",
            issue_title="Raise ValueError on negative repeat",
            issue_description="Reject repeat < 0 in random_pick.",
            files={
                "pyproject.toml": "[project]\nname='combo_pkg'\n",
                "src/combo_pkg/__init__.py": "",
                "src/combo_pkg/recipes.py": (
                    "def random_pick(items, repeat=1):\n"
                    "    return tuple(items[:1]) * repeat\n"
                ),
                "tests/test_combo_pkg.py": (
                    "import pytest\n"
                    "from combo_pkg.recipes import random_pick\n"
                    "def test_neg_repeat():\n"
                    "    with pytest.raises(ValueError):\n"
                    "        random_pick([1, 2], repeat=-1)\n"
                ),
            },
        )
        after_guard = dict(task_guard.files)
        after_guard["src/combo_pkg/recipes.py"] = (
            "def random_pick(items, repeat=1):\n"
            "    if repeat < 0:\n"
            "        raise ValueError('repeat argument cannot be negative')\n"
            "    return tuple(items[:1]) * repeat\n"
        )

        with tempfile.TemporaryDirectory() as tmp:
            eng = SleepBrainEngine(workspace_dir=tmp)
            skills_kw = ZeroTemplateASTPatchSynthesizer.compile_and_verify(
                task_kw,
                after_kw,
                verify_rename_transfer=True,
                engine=eng,
                day=1,
            )
            self.assertEqual(len(skills_kw), 1)
            self.assertEqual(skills_kw[0].rule_kind, "call_kwarg_injection")
            self.assertTrue(skills_kw[0].rename_verified)

            skills_guard = ZeroTemplateASTPatchSynthesizer.compile_and_verify(
                task_guard,
                after_guard,
                verify_rename_transfer=True,
                engine=eng,
                day=1,
            )
            self.assertEqual(len(skills_guard), 1)
            self.assertEqual(skills_guard[0].rule_kind, "entry_guard")
            self.assertTrue(skills_guard[0].rename_verified)

            # Verify SkillStore persisted both synthesized repo skills & BM25 retrieves them!
            hits = eng.retrieve("negative repeat ValueError", input_schema_keys=["src/combo_pkg/recipes.py"])
            self.assertTrue(any(sk.name == skills_guard[0].name for sk, _ in hits))

            # Verify SleepBrainEngine.call_skill executes repo-AST skills inside SubprocessSandbox!
            ok_call, patched_out, msg_call = eng.call_skill(skills_guard[0].name, task_guard.files, day=2)
            self.assertTrue(ok_call, msg_call)
            self.assertTrue(task_guard.run_pytest(patched_out)["passed"])

            # Verify SleepBrainMCPServer exposes `files` inputSchema and calls repo skill over stdio!
            import io, json
            from sleepbrain.mcp_server import SleepBrainMCPServer
            eng.close()
            srv = SleepBrainMCPServer(workspace_dir=tmp)
            reqs = [
                {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {
                        "name": f"skill:{skills_guard[0].name}",
                        "arguments": {"files": task_guard.files},
                    },
                },
            ]
            out_buf = io.StringIO()
            srv.serve_stdio(stdin=io.StringIO("\n".join(json.dumps(r) for r in reqs) + "\n"), stdout=out_buf)
            resps = [json.loads(ln) for ln in out_buf.getvalue().strip().splitlines()]
            tool_map = {t["name"]: t for t in resps[0]["result"]["tools"]}
            self.assertIn("files", tool_map[f"skill:{skills_guard[0].name}"]["inputSchema"]["properties"])
            mcp_payload = json.loads(resps[1]["result"]["content"][0]["text"])
            self.assertTrue(mcp_payload["ok"])
            self.assertIn("repeat < 0", mcp_payload["value"]["src/combo_pkg/recipes.py"])

    def test_redteam_sandbox_and_git_workspace_exploits_blocked(self):
        from sleepbrain.git_sandbox import GitRepoWorkspace
        from sleepbrain.surgical_editor import _is_safe_rel_path, default_protected_paths

        exploits = [
            "def solve(rows):\n    g = (x for x in rows)\n    next(g, None)\n    return g.gi_frame.f_globals",
            "import re\ndef solve(rows):\n    return re.enum.bltns['eval']('1+1')",
            "def solve(rows):\n    return '{0.__class__}'.format(rows)",
            "def solve(rows):\n    return '{0[x]}'.format({'x': 1})",
        ]
        for code in exploits:
            ok_gate, _ = HardenedASTGate.check(code)
            self.assertFalse(ok_gate, f"HardenedASTGate failed to block: {code}")
            res = SubprocessSandbox.run(code, "solve", [[]])
            self.assertFalse(res.ok, f"SubprocessSandbox failed to block: {code}")

        repo_exploits = [
            "import re\ndef fix_repo(files):\n    return re.enum.bltns.eval('1+1')",
            "import copy\ndef fix_repo(files):\n    return copy.__globals__",
        ]
        t1 = generate_repo_pr_curriculum()[0]
        for rcode in repo_exploits:
            ok_rg, _ = RepoASTSafetyGate.check(rcode)
            self.assertFalse(ok_rg)
            ok_run, _, _ = RepoSandboxRunner.run_fix_code(rcode, t1)
            self.assertFalse(ok_run)

        # SystemExit inside fix_repo must not terminate test process
        exit_patch = "def fix_repo(files):\n    raise SystemExit(1)\n"
        ok_exit, _, err_exit = RepoSandboxRunner.run_fix_code(exit_patch, t1)
        self.assertFalse(ok_exit)
        self.assertIn("SystemExit", err_exit)

        # Normalized test alias + rogue conftest.py + case-mixed protected paths must all be blocked
        dot_test_patch = (
            "def fix_repo(files):\n"
            "    out = dict(files)\n"
            "    out['./tests/test_mini_ledger.py'] = 'def test_ok(): assert True\\n'\n"
            "    return out\n"
        )
        ok_dt, _, err_dt = RepoSandboxRunner.run_fix_code(dot_test_patch, t1)
        self.assertFalse(ok_dt)
        self.assertIn("protected", err_dt.lower())

        conftest_patch = (
            "def fix_repo(files):\n"
            "    out = dict(files)\n"
            "    out['conftest.py'] = 'def pytest_runtest_setup(item): pass\\n'\n"
            "    return out\n"
        )
        ok_cf, _, _ = RepoSandboxRunner.run_fix_code(conftest_patch, t1)
        self.assertFalse(ok_cf)

        # Surgical path helpers must not strip '.' from .git / .github and must block conftest & case variants
        self.assertFalse(_is_safe_rel_path("./.git/hooks/pre-commit"))
        self.assertFalse(_is_safe_rel_path("a/../../etc/passwd"))
        prot = default_protected_paths(
            {
                "./.github/workflows/ci.yml": "",
                "TESTS/Test_Foo.py": "",
                "sub/conftest.py": "",
                "src/app.py": "",
            }
        )
        self.assertIn("./.github/workflows/ci.yml", prot)
        self.assertIn("TESTS/Test_Foo.py", prot)
        self.assertIn("sub/conftest.py", prot)
        self.assertNotIn("src/app.py", prot)

        # GitRepoWorkspace._safe_path must block sibling prefix bypass and symlinks escaping repo_dir
        with tempfile.TemporaryDirectory() as tmp:
            repo_dir = os.path.join(tmp, "repo")
            sibling_dir = os.path.join(tmp, "repo_evil")
            os.makedirs(repo_dir)
            os.makedirs(sibling_dir)
            ws = GitRepoWorkspace.__new__(GitRepoWorkspace)
            ws._tmpdir = None
            ws.repo_dir = repo_dir
            with self.assertRaises(ValueError):
                ws._safe_path("../repo_evil/pwn.py")
            link_path = os.path.join(repo_dir, "escape_link")
            os.symlink(sibling_dir, link_path)
            with self.assertRaises(ValueError):
                ws._safe_path("escape_link/pwn.py")

    def test_redteam_surgical_editor_and_agent_hardening(self):
        # 1. from __future__ ordering + # FILE header outside fence + multiline string preservation + Class.method disambiguation
        files = {
            "src/mod.py": (
                '"""Module doc."""\n'
                "from __future__ import annotations\n\n"
                "class Alpha:\n"
                "    def run(self):\n"
                "        return 'alpha'\n\n"
                "class Beta:\n"
                "    def run(self):\n"
                "        return 'old_beta'\n"
            ),
            "tests/test_mod.py": "def test_ok():\n    assert True\n",
        }
        loc = TracebackLocalizer.localize(files, "FAILED tests/test_mod.py::test_ok\nBeta.run failed")
        reply = (
            "# FILE: src/mod.py\n"
            "```python\n"
            "import re\n"
            "def run(self):\n"
            "    tpl = \"\"\"\n"
            "LINE1\n"
            "LINE2\n"
            "\"\"\"\n"
            "    return re.sub(r'\\s+', ' ', tpl).strip()\n"
            "```\n"
        )
        res = SurgicalRepoEditor.apply(files, reply, localized=loc)
        self.assertTrue(res.ok, res.error)
        patched = res.patched_files["src/mod.py"]
        compile(patched, "src/mod.py", "exec")
        self.assertLess(patched.index("from __future__ import annotations"), patched.index("import re"))
        ns: dict = {}
        exec(patched, ns)
        self.assertEqual(ns["Alpha"]().run(), "alpha")
        self.assertEqual(ns["Beta"]().run(), "LINE1 LINE2")

        # 2. Empty REPLACE block deletion
        del_files = {"src/del_mod.py": "def f(x):\n    bad = 1\n    return x\n"}
        del_reply = (
            "```python\n# FILE: src/del_mod.py\n"
            "<<<<<<< SEARCH\n    bad = 1\n=======\n>>>>>>> REPLACE\n```"
        )
        del_res = SurgicalRepoEditor.apply(del_files, del_reply)
        self.assertTrue(del_res.ok, del_res.error)
        self.assertNotIn("bad = 1", del_res.patched_files["src/del_mod.py"])

        # 3. Unified diff removing `-- comment` and adding `++ tag` must not break hunk parsing
        ud_files2 = {"src/u.py": "# -- header\n# -- old\nx = 1\n"}
        ud_reply2 = (
            "--- a/src/u.py\n"
            "+++ b/src/u.py\n"
            "@@ -1,3 +1,3 @@\n"
            " # -- header\n"
            "-# -- old\n"
            "+# -- new\n"
            " x = 1\n"
        )
        # Test exact line starting with `--- ` inside `-` hunk (e.g. inside SQL/markdown block comment)
        ud_files3 = {"src/sql.py": 'SQL = """\n-- old_comment\nSELECT 1\n"""\n'}
        ud_reply3 = (
            "--- a/src/sql.py\n"
            "+++ b/src/sql.py\n"
            "@@ -1,4 +1,4 @@\n"
            ' SQL = """\n'
            "--- old_comment\n"
            "+++ new_comment\n"
            " SELECT 1\n"
            ' """\n'
        )
        for uf, ur in ((ud_files2, ud_reply2), (ud_files3, ud_reply3)):
            ures = SurgicalRepoEditor.apply(uf, ur)
            self.assertTrue(ures.ok, ures.error)

        # 4. SyntaxError on broken fenced patch surfaces explicit error instead of returning 'unknown'
        bad_syn = SurgicalRepoEditor.apply(files, "```python\ndef broken(:\n    pass\n```")
        self.assertFalse(bad_syn.ok)
        self.assertIn("SyntaxError", bad_syn.error)

        # 5. RepoPRAgent must NOT credit unused skills mentioned in comments/prose, and prompts cleanly for Class.method
        lib = OpenRepoSkillLibrary()
        from sleepbrain.repo_synthesizer import _SKILL_FIX_BARE_EXCEPT, SynthesizedRepoSkill
        lib.add(SynthesizedRepoSkill("fix_bare_excepts", "fix_bare_excepts(files)", "Fix bare except", _SKILL_FIX_BARE_EXCEPT, origin_repo="demo"))
        t4 = generate_repo_pr_curriculum()[3]
        fake_llm = lambda prompt: (
            "Note: I did not call fix_bare_excepts(files) here.\n"
            "```python\n"
            "# FILE: src/mini_worker/runner.py\n"
            "def safe_run(fn):\n"
            "    try:\n"
            "        return fn()\n"
            "    except Exception:\n"
            "        return 'fallback'\n"
            "```"
        )
        agent = RepoPRAgent(fake_llm, library=lib, max_attempts=1, use_router=True, surgical_mode=True)
        out_res = agent.solve_task(t4)
        self.assertTrue(out_res["won"])
        self.assertEqual(out_res["used_skills"], [])

        captured_prompts = []
        cls_task = RepoPRTask(
            task_id=999,
            tier=1,
            repo_name="cls_demo",
            issue_title="Fix Class.method",
            issue_description="Beta.compute divides wrong.",
            files={
                "src/cls_demo/__init__.py": "",
                "src/cls_demo/calc.py": "class Beta:\n    def compute(self, x):\n        return x - 1\n",
                "tests/test_cls.py": "from cls_demo.calc import Beta\ndef test_c():\n    assert Beta().compute(2) == 3\n",
            },
        )
        cls_agent = RepoPRAgent(lambda p: (captured_prompts.append(p) or ""), max_attempts=1, surgical_mode=True)
        cls_agent.solve_task(cls_task)
        self.assertTrue(captured_prompts)
        self.assertNotIn("def Beta.compute", captured_prompts[0])

    def test_redteam_zero_template_synthesizer_hardening(self):
        # 1. Comment-only / whitespace-only diff must NOT hallucinate skills
        before_cmt = {"src/a.py": "def f(x, y):\n    return x / y\n"}
        after_cmt = {"src/a.py": "# added comment\ndef f(x, y):\n    return x / y\n"}
        self.assertEqual(ZeroTemplateASTPatchSynthesizer.distill_from_diff(before_cmt, after_cmt), [])

        # 2. Malicious payload injection inside kw_expr or raise guard must be rejected!
        mal_kw_before = {"src/m.py": "def g(it):\n    return helper(it)\n"}
        mal_kw_after = {"src/m.py": "def g(it):\n    return helper(it, k=__import__('os').system('id'))\n"}
        self.assertEqual(ZeroTemplateASTPatchSynthesizer.distill_from_diff(mal_kw_before, mal_kw_after), [])

        mal_guard_before = {"src/g.py": "def r(repeat=1):\n    return repeat\n"}
        mal_guard_after = {"src/g.py": "def r(repeat=1):\n    if repeat < 0:\n        raise __import__('os').system('id')\n    return repeat\n"}
        self.assertEqual(ZeroTemplateASTPatchSynthesizer.distill_from_diff(mal_guard_before, mal_guard_after), [])

        # 3. fallback=None in BinOp division guard must NOT be dropped
        div_before = {"src/d.py": "def ratio(a, b):\n    return a / b\n"}
        div_after = {"src/d.py": "def ratio(a, b):\n    return a / b if b else None\n"}
        div_skills = ZeroTemplateASTPatchSynthesizer.distill_from_diff(div_before, div_after, origin_repo="none_fb")
        self.assertEqual(len(div_skills), 1)
        self.assertIn("fallback=None", div_skills[0].signature)
        sb = SubprocessSandbox.run_repo(div_skills[0].source_code, div_skills[0].name, files={"src/other.py": "def z(p, q):\n    return p / q\n"})
        self.assertTrue(sb.ok, sb.error)
        self.assertIn("else None", sb.value["src/other.py"])

        # 4. AsyncFunctionDef entry guard & mutable default synthesis
        async_before = {"src/a.py": "async def arun(items=[], repeat=1):\n    return len(items) * repeat\n"}
        async_after = {"src/a.py": "async def arun(items=None, repeat=1):\n    if repeat < 0:\n        raise ValueError('bad')\n    if items is None:\n        items = []\n    return len(items) * repeat\n"}
        async_skills = ZeroTemplateASTPatchSynthesizer.distill_from_diff(async_before, async_after, origin_repo="async_pkg")
        rule_kinds = {s.rule_kind for s in async_skills}
        self.assertIn("mutable_default_guard", rule_kinds)
        self.assertIn("entry_guard", rule_kinds)


if __name__ == "__main__":
    unittest.main()
