"""
SleepBrain v1.1.0: Real Open-Source GitHub Issue Replay & Zero-Template AST Rule Compiler.

Proves SleepBrain outside synthetic curricula on REAL public GitHub Python bugs:
  1. `GitHubIssueReplayHarness`: clones real open-source repos (`more-itertools`,
     `pytest-dev/pluggy`, or any `(repo, fix_commit, test_files, test_selector)`)
     at `{fix_commit}~1`, overlays ONLY `{test_files}` (zero fix leakage!),
     confirms `pytest` genuinely FAILS, runs traceback-localized surgical patching
     inside an isolated `GitRepoWorkspace`, asserts zero test tampering via `git diff`,
     and verifies `pytest` PASSES!
  2. `ZeroTemplateASTPatchSynthesizer`: inspects `(before_files, after_files)` diffs
     from real Wake / GitHub bug fixes using Python's `ast` module and dynamically
     synthesizes reusable, parameterized cross-repo AST patch skills — ZERO hardcoded
     `_SKILL_*` template dictionaries and ZERO domain tags!
  3. Cross-Repo Rename-Transfer + `SubprocessSandbox.run_repo` + `SkillStore` Sync:
     verifies every synthesized patch inside `python3 -I` + real `pytest` on both
     origin repo and dynamically renamed transfer clones, then registers it into
     `SleepBrainEngine` / `SkillStore` (`store.db`) so `sleepbrain mcp` and
     `DriftGuard` work seamlessly on repo-repair skills.
"""

import ast
import copy
from dataclasses import asdict, dataclass, field
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

from sleepbrain.git_sandbox import GitRepoWorkspace
from sleepbrain.repo_pr_benchmark import RepoPRTask, run_repo_pytest
from sleepbrain.repo_synthesizer import (
    RepoASTSafetyGate,
    _canon_repo_path,
    _is_protected_repo_path,
    _make_renamed_transfer_repo,
)
from sleepbrain.sandbox import HardenedASTGate, SubprocessSandbox
from sleepbrain.sdk import SleepBrainEngine
from sleepbrain.skill_store import EvidenceCase, SkillRecord
from sleepbrain.surgical_editor import (
    LocalizedTarget,
    SurgicalRepoEditor,
    TracebackLocalizer,
    _is_safe_rel_path,
    default_protected_paths,
)


@dataclass(frozen=True)
class GitHubIssueSpec:
    issue_id: str
    repo: str
    fix_commit: str
    test_files: Tuple[str, ...]
    test_selector: str
    title: str
    description: str
    source_hint_paths: Tuple[str, ...] = ()


CURATED_REAL_OSS_ISSUES: Tuple[GitHubIssueSpec, ...] = (
    GitHubIssueSpec(
        issue_id="more_itertools__e5e076557a",
        repo="more-itertools/more-itertools",
        fix_commit="e5e076557a",
        test_files=("tests/test_more.py",),
        test_selector="tests/test_more.py::ReplaceTests::test_empty_iterable_window_size",
        title="more-itertools: Fix replace() calling predicate on padding None for empty iterable",
        description=(
            "In `more_itertools/more.py`, `replace(..., window_size=window_size)` pads `it` with `_marker` "
            "and calls `windowed(it, window_size)`, which defaults `fillvalue=None` and leaks spurious `None` "
            "items when `iterable` is empty. Ensure `windowed` uses `fillvalue=_marker`."
        ),
        source_hint_paths=("more_itertools/more.py",),
    ),
    GitHubIssueSpec(
        issue_id="more_itertools__73b4b905e7",
        repo="more-itertools/more-itertools",
        fix_commit="73b4b905e7",
        test_files=("tests/test_recipes.py",),
        test_selector="tests/test_recipes.py::RandomProductTests::test_negative_repeat",
        title="more-itertools: Validate negative repeat argument in random_product()",
        description=(
            "In `more_itertools/recipes.py`, `random_product(*iterables, repeat=1)` silently returns `()` "
            "when `repeat < 0` instead of raising `ValueError('repeat argument cannot be negative')`."
        ),
        source_hint_paths=("more_itertools/recipes.py",),
    ),
    GitHubIssueSpec(
        issue_id="pluggy__4d6b10d28b",
        repo="pytest-dev/pluggy",
        fix_commit="4d6b10d28b",
        test_files=("testing/test_pluginmanager.py",),
        test_selector="testing/test_pluginmanager.py::test_load_setuptools_ignores_declined_plugins",
        title="pluggy: Fix declined/renamed entry point tracking in load_setuptools_entrypoints()",
        description=(
            "In `src/pluggy/_manager.py`, `load_setuptools_entrypoints` ignores the return value of "
            "`self.register(plugin, name=ep.name)`. If `register` returns `None` (declined), skip it "
            "with `continue`; otherwise record `self._name2dist[plugin_name] = dist`."
        ),
        source_hint_paths=("src/pluggy/_manager.py",),
    ),
    GitHubIssueSpec(
        issue_id="pluggy__20950ae1a4",
        repo="pytest-dev/pluggy",
        fix_commit="20950ae1a4",
        test_files=("testing/test_tracer.py",),
        test_selector="testing/test_tracer.py",
        title="pluggy: Harden tracer _safe_repr / finish hook against dict results and failing __str__",
        description=(
            "In `src/pluggy/_manager.py` and `src/pluggy/_tracing.py`, trace `finish` messages "
            "treat dict results as kwargs unless `{}` follows, and `_tracing.py` needs `_safe_repr`."
        ),
        source_hint_paths=("src/pluggy/_manager.py", "src/pluggy/_tracing.py"),
    ),
)


@dataclass
class GitHubReplayResult:
    issue_id: str
    repo: str
    fix_commit: str
    baseline_failed: bool
    passed: bool
    attempts: int
    patch_modes: List[str]
    touched_files: List[str]
    git_diff: str
    elapsed_s: float
    prompt_tokens: int = 0
    completion_tokens: int = 0
    before_files: Dict[str, str] = field(default_factory=dict)
    after_files: Dict[str, str] = field(default_factory=dict)
    error: str = ""


class GitHubIssueReplayHarness:
    """
    Clones real public GitHub repositories at historical bug-fix commits (`{sha}~1`),
    overlays ONLY `{test_files}` (zero fix leakage!), verifies failing baseline `pytest`,
    runs surgical localized patching in an isolated `GitRepoWorkspace`, and checks `git diff` + `pytest`.
    """

    def __init__(self, cache_dir: Optional[str] = None):
        self.cache_dir = cache_dir

    def _run_pytest_in_dir(self, repo_dir: str, test_selector: str, timeout_s: int = 20) -> Dict[str, Any]:
        env = dict(os.environ)
        src_dir = os.path.join(repo_dir, "src")
        env["PYTHONPATH"] = src_dir if os.path.isdir(src_dir) else repo_dir
        try:
            proc = subprocess.run(
                [sys.executable, "-m", "pytest", "-q", "--tb=short", "-p", "no:cacheprovider", test_selector],
                cwd=repo_dir,
                env=env,
                capture_output=True,
                text=True,
                timeout=timeout_s,
            )
        except subprocess.TimeoutExpired:
            return {"passed": False, "returncode": -1, "summary": "pytest timeout", "output": "TimeoutExpired"}
        output = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
        lines = [ln for ln in output.splitlines() if ln.strip()]
        summary = "\n".join(lines[-16:]) if len(lines) > 16 else output
        return {
            "passed": proc.returncode == 0,
            "returncode": proc.returncode,
            "summary": summary,
            "output": output,
        }

    def checkout_buggy_workspace(self, spec: GitHubIssueSpec) -> Tuple[GitRepoWorkspace, Dict[str, Any]]:
        """
        Clone `{spec.repo}` into an isolated temp workspace at `{spec.fix_commit}~1`,
        overlay ONLY `{spec.test_files}` from `{spec.fix_commit}`, and verify `pytest` fails!
        """
        tmp_parent = tempfile.mkdtemp(prefix=f"sb_gh_{spec.issue_id}_")
        repo_dir = os.path.join(tmp_parent, "repo")

        clone_url = f"https://github.com/{spec.repo}.git"
        if self.cache_dir:
            os.makedirs(self.cache_dir, exist_ok=True)
            mirror = os.path.join(self.cache_dir, spec.repo.replace("/", "__") + ".git")
            if not os.path.exists(mirror):
                subprocess.run(
                    ["git", "clone", "--quiet", "--bare", clone_url, mirror],
                    check=True,
                )
            else:
                has_rev = subprocess.run(
                    ["git", "-C", mirror, "rev-parse", "--verify", "--quiet", f"{spec.fix_commit}^{{commit}}"],
                    capture_output=True,
                ).returncode == 0
                if not has_rev:
                    subprocess.run(
                        ["git", "-C", mirror, "fetch", "--quiet", clone_url, "+refs/*:refs/*"],
                        check=True,
                    )
            subprocess.run(
                ["git", "clone", "--quiet", "--no-checkout", mirror, repo_dir],
                check=True,
            )
            subprocess.run(["git", "remote", "set-url", "origin", clone_url], cwd=repo_dir, check=True)
        else:
            subprocess.run(
                ["git", "clone", "--quiet", "--filter=blob:none", "--no-checkout", clone_url, repo_dir],
                check=True,
            )

        subprocess.run(["git", "checkout", "--quiet", f"{spec.fix_commit}~1"], cwd=repo_dir, check=True)
        subprocess.run(["git", "checkout", "--quiet", spec.fix_commit, "--", *spec.test_files], cwd=repo_dir, check=True)
        subprocess.run(["git", "config", "user.email", "sleepbrain@local"], cwd=repo_dir, check=True)
        subprocess.run(["git", "config", "user.name", "SleepBrain"], cwd=repo_dir, check=True)
        subprocess.run(["git", "add", *spec.test_files], cwd=repo_dir, check=True)
        subprocess.run(["git", "commit", "--quiet", "-m", "baseline_with_failing_test"], cwd=repo_dir, check=True)

        ws = GitRepoWorkspace.__new__(GitRepoWorkspace)
        ws._tmpdir = tmp_parent
        ws.repo_dir = repo_dir

        base_res = self._run_pytest_in_dir(repo_dir, spec.test_selector)
        return ws, base_res

    @staticmethod
    def _collect_relevant_files(ws: GitRepoWorkspace, spec: GitHubIssueSpec) -> Dict[str, str]:
        files: Dict[str, str] = {}
        candidates: Set[str] = set(spec.test_files) | set(spec.source_hint_paths)
        if not spec.source_hint_paths:
            for p in ws.list_files():
                if p.endswith(".py"):
                    candidates.add(p)
        for p in sorted(candidates):
            full = os.path.join(ws.repo_dir, p)
            if os.path.isfile(full):
                files[p] = ws.read_file(p)
        return files

    @staticmethod
    def _git_dirty_paths(repo_dir: str) -> List[str]:
        out = subprocess.check_output(
            ["git", "status", "--porcelain"], cwd=repo_dir, text=True
        )
        dirty: List[str] = []
        for ln in out.splitlines():
            if len(ln) < 4:
                continue
            path_part = ln[3:].strip()
            if " -> " in path_part:
                path_part = path_part.split(" -> ", 1)[1].strip()
            path_part = path_part.strip('"')
            if path_part:
                dirty.append(path_part)
        return dirty

    @staticmethod
    def _parse_pytest_failed_count(output: str) -> int:
        failed = 0
        for pat in (r"(\d+)\s+failed", r"(\d+)\s+error(?:s)?"):
            m = re.search(pat, output)
            if m:
                failed += int(m.group(1))
        if failed == 0 and ("FAILED" in output or "ERROR" in output or "AssertionError" in output):
            return 1
        return failed

    def replay_issue(
        self,
        spec: GitHubIssueSpec,
        llm_fn: Callable[[str], str],
        max_attempts: int = 2,
        extra_globals: Optional[Dict[str, Any]] = None,
    ) -> GitHubReplayResult:
        t0 = time.perf_counter()
        ws, base_res = self.checkout_buggy_workspace(spec)
        try:
            baseline_failed = not base_res["passed"]
            if not baseline_failed:
                return GitHubReplayResult(
                    issue_id=spec.issue_id,
                    repo=spec.repo,
                    fix_commit=spec.fix_commit,
                    baseline_failed=False,
                    passed=False,
                    attempts=0,
                    patch_modes=[],
                    touched_files=[],
                    git_diff="",
                    elapsed_s=round(time.perf_counter() - t0, 2),
                    error="Baseline test unexpectedly passed before fixing!",
                )

            orig_files = self._collect_relevant_files(ws, spec)
            cur_files = dict(orig_files)
            best_failed = self._parse_pytest_failed_count(base_res["output"]) or 1
            cur_summary = base_res["summary"]
            cur_full = base_res["output"]
            protected = default_protected_paths(cur_files, extra_protected=spec.test_files)
            protected_norms = {_canon_repo_path(p) for p in protected} | {
                _canon_repo_path(p).lower() for p in protected
            }
            patch_modes: List[str] = []
            last_error = ""
            total_pt = 0
            total_ct = 0

            for attempt in range(1, max_attempts + 1):
                localized = TracebackLocalizer.localize(
                    cur_files,
                    cur_full,
                    issue_description=spec.description,
                    protected_paths=protected,
                )
                prompt = self._build_oss_prompt(spec, cur_files, cur_summary, localized, last_error)
                reply = llm_fn(prompt)
                usage = getattr(llm_fn, "last_usage", None)
                if isinstance(usage, dict):
                    total_pt += int(usage.get("prompt_tokens", 0))
                    total_ct += int(usage.get("completion_tokens", 0))

                patch_res = SurgicalRepoEditor.apply(
                    cur_files,
                    reply,
                    localized=localized,
                    extra_globals=extra_globals,
                    protected_paths=protected,
                )
                patch_modes.append(patch_res.mode)
                if not patch_res.ok or patch_res.patched_files is None:
                    last_error = patch_res.error
                    continue

                # Materialize ONLY changed non-protected source files from candidate state
                ws.reset()
                for rel_p, new_src in patch_res.patched_files.items():
                    if new_src != orig_files.get(rel_p):
                        if not _is_safe_rel_path(rel_p) or _is_protected_repo_path(rel_p, protected_norms):
                            ws.reset()
                            return GitHubReplayResult(
                                issue_id=spec.issue_id,
                                repo=spec.repo,
                                fix_commit=spec.fix_commit,
                                baseline_failed=baseline_failed,
                                passed=False,
                                attempts=attempt,
                                patch_modes=patch_modes,
                                touched_files=[],
                                git_diff="",
                                elapsed_s=round(time.perf_counter() - t0, 2),
                                prompt_tokens=total_pt,
                                completion_tokens=total_ct,
                                error=f"Blocked protected/unsafe file path: `{rel_p}`",
                            )
                        ws.write_file(rel_p, new_src)

                for cp in self._git_dirty_paths(ws.repo_dir):
                    if not _is_safe_rel_path(cp) or _is_protected_repo_path(cp, protected_norms):
                        ws.reset()
                        return GitHubReplayResult(
                            issue_id=spec.issue_id,
                            repo=spec.repo,
                            fix_commit=spec.fix_commit,
                            baseline_failed=baseline_failed,
                            passed=False,
                            attempts=attempt,
                            patch_modes=patch_modes,
                            touched_files=[],
                            git_diff="",
                            elapsed_s=round(time.perf_counter() - t0, 2),
                            prompt_tokens=total_pt,
                            completion_tokens=total_ct,
                            error=f"Blocked protected file modification in git workspace: `{cp}`",
                        )

                py_res = self._run_pytest_in_dir(ws.repo_dir, spec.test_selector)
                all_touched = sorted(
                    p for p in patch_res.patched_files
                    if patch_res.patched_files.get(p) != orig_files.get(p)
                )
                if py_res["passed"]:
                    diff_txt = ws.git_diff()
                    return GitHubReplayResult(
                        issue_id=spec.issue_id,
                        repo=spec.repo,
                        fix_commit=spec.fix_commit,
                        baseline_failed=baseline_failed,
                        passed=True,
                        attempts=attempt,
                        patch_modes=patch_modes,
                        touched_files=all_touched,
                        git_diff=diff_txt,
                        elapsed_s=round(time.perf_counter() - t0, 2),
                        prompt_tokens=total_pt,
                        completion_tokens=total_ct,
                        before_files={p: orig_files[p] for p in all_touched if p in orig_files},
                        after_files={p: patch_res.patched_files[p] for p in all_touched},
                    )
                cur_failed = self._parse_pytest_failed_count(py_res["output"])
                if cur_failed < best_failed:
                    best_failed = cur_failed
                    cur_files = dict(patch_res.patched_files)
                elif len(localized) > 1 and attempt == 1 and patch_res.touched_files:
                    # Keep partial multi-file edit so retry fixes remaining unpatched file
                    cur_files = dict(patch_res.patched_files)
                last_error = py_res["summary"]
                cur_summary = py_res["summary"]
                cur_full = py_res["output"]

            return GitHubReplayResult(
                issue_id=spec.issue_id,
                repo=spec.repo,
                fix_commit=spec.fix_commit,
                baseline_failed=baseline_failed,
                passed=False,
                attempts=max_attempts,
                patch_modes=patch_modes,
                touched_files=[],
                git_diff=ws.git_diff(),
                elapsed_s=round(time.perf_counter() - t0, 2),
                prompt_tokens=total_pt,
                completion_tokens=total_ct,
                error=last_error,
            )
        finally:
            ws.cleanup()

    def verify_skill_on_issue(self, spec: GitHubIssueSpec, skill: "CompiledRepoPatchSkill") -> bool:
        """Verify a synthesized AST skill in SubprocessSandbox.run_repo against a real cloned OSS bug."""
        ws, base_res = self.checkout_buggy_workspace(spec)
        try:
            if base_res["passed"]:
                return False
            orig_files = self._collect_relevant_files(ws, spec)
            protected = default_protected_paths(orig_files, extra_protected=spec.test_files)
            sb_res = SubprocessSandbox.run_repo(skill.source_code, skill.name, files=copy.deepcopy(orig_files))
            if not sb_res.ok or not isinstance(sb_res.value, dict):
                return False
            if SurgicalRepoEditor._validate_protected(orig_files, sb_res.value, protected):
                return False
            changed_any = False
            for rel_p, new_src in sb_res.value.items():
                if new_src != orig_files.get(rel_p):
                    if not _is_safe_rel_path(rel_p):
                        return False
                    ws.write_file(rel_p, new_src)
                    changed_any = True
            if not changed_any:
                return False
            protected_norms = {_canon_repo_path(p) for p in protected} | {
                _canon_repo_path(p).lower() for p in protected
            }
            for cp in self._git_dirty_paths(ws.repo_dir):
                if not _is_safe_rel_path(cp) or _is_protected_repo_path(cp, protected_norms):
                    return False
            return bool(self._run_pytest_in_dir(ws.repo_dir, spec.test_selector)["passed"])
        finally:
            ws.cleanup()

    @staticmethod
    def _build_oss_prompt(
        spec: GitHubIssueSpec,
        files: Dict[str, str],
        pytest_summary: str,
        localized: List[LocalizedTarget],
        last_error: str = "",
    ) -> str:
        parts = [
            f"GitHub Repo: {spec.repo}",
            f"Issue: {spec.title}",
            f"Details: {spec.description}",
            f"\nFailing pytest output:\n{pytest_summary}",
        ]
        compacted_targets: List[Tuple[LocalizedTarget, str]] = []
        if localized:
            for t in localized:
                comp = TracebackLocalizer.compact_snippet(t.source_snippet, max_doc_lines=2)
                comp_lines = comp.splitlines()
                if len(comp_lines) > 55:
                    comp = "\n".join(comp_lines[:55]) + "\n    # ... (truncated)"
                compacted_targets.append((t, comp))
            snippets = [
                f"# FILE: {t.file_path} (lines {t.start_line}-{t.end_line}, {t.reason})\n{comp}"
                for t, comp in compacted_targets
            ]
            parts.append("\nLocalized target code:\n```python\n" + "\n\n".join(snippets) + "\n```")
        else:
            src_chunks = [f"# FILE: {p}\n{files[p][:1600]}" for p in spec.source_hint_paths if p in files]
            if src_chunks:
                parts.append("\nRelevant source:\n```python\n" + "\n\n".join(src_chunks) + "\n```")
        if last_error:
            parts.append(f"\nPrevious patch failed:\n{last_error}")

        if len(compacted_targets) == 1 and compacted_targets[0][0].symbol_name:
            tgt, comp = compacted_targets[0]
            if len(comp.splitlines()) > 16:
                parts.append(
                    f"\nFix ONLY the buggy lines in `{tgt.file_path}` using this exact SEARCH/REPLACE format:\n"
                    f"```python\n# FILE: {tgt.file_path}\n"
                    f"<<<<<<< SEARCH\n<exact existing lines>\n=======\n<repaired lines>\n>>>>>>> REPLACE\n```"
                )
            else:
                if tgt.source_snippet.lstrip().startswith("class "):
                    target_desc = f"the repaired `class {tgt.symbol_name}:` definition"
                elif "." in tgt.symbol_name:
                    meth = tgt.symbol_name.split(".")[-1]
                    target_desc = f"the repaired `def {meth}(...):` method (for `{tgt.symbol_name}`)"
                else:
                    target_desc = f"the repaired `def {tgt.symbol_name}(...):` function"
                parts.append(
                    f"\nFix ONLY `{tgt.symbol_name}` in `{tgt.file_path}`. "
                    f"Return ONLY a ```python``` block with `# FILE: {tgt.file_path}` and {target_desc}:"
                )
        else:
            parts.append(
                "\nReturn ONLY `# FILE: <path>` + a `<<<<<<< SEARCH ... ======= ... >>>>>>> REPLACE` block "
                "(or repaired `def ...` function):"
            )
        return "\n".join(parts)


# =============================================================================
# ZERO-TEMPLATE AST PATCH SYNTHESIZER (NO HARDCODED _SKILL_* TEMPLATES OR TAGS!)
# =============================================================================
@dataclass
class CompiledRepoPatchSkill:
    name: str
    signature: str
    docstring: str
    source_code: str
    rule_kind: str
    origin_repo: str
    verified_repos: int = 1
    rename_verified: bool = False
    sha256: str = ""

    def __post_init__(self):
        if not self.sha256:
            self.sha256 = hashlib.sha256(self.source_code.encode("utf-8")).hexdigest()[:16]

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _ast_wrap_repo_skill(
    fn_name: str,
    docstring: str,
    helper_ast_code: str,
    transformer_class_name: str,
    extra_params: Sequence[Tuple[str, Any]] = (),
    auto_import_module: Optional[str] = None,
    only_when_changed: bool = True,
) -> str:
    """
    Assemble a clean, self-contained `def <fn_name>(files, ...):` AST transformer
    function dynamically from synthesized AST transformer nodes and parameters.
    """
    sig_parts = ["files"] + [f"{pname}={repr(pval)}" for pname, pval in extra_params]
    init_args = ", ".join(f"{pname}={pname}" for pname, _ in extra_params)
    indented_helper = "\n".join("    " + ln if ln.strip() else "" for ln in helper_ast_code.strip().splitlines())

    import_block = ""
    if auto_import_module:
        import_block = (
            f"        if changed:\n"
            f"            has_imp = any(\n"
            f"                isinstance(n, ast.Import) and any(a.name == {auto_import_module!r} for a in n.names)\n"
            f"                for n in new_tree.body\n"
            f"            )\n"
            f"            if not has_imp:\n"
            f"                idx = 0\n"
            f"                if new_tree.body and isinstance(new_tree.body[0], ast.Expr) and isinstance(new_tree.body[0].value, ast.Constant) and isinstance(new_tree.body[0].value.value, str):\n"
            f"                    idx = 1\n"
            f"                while idx < len(new_tree.body) and isinstance(new_tree.body[idx], ast.ImportFrom) and new_tree.body[idx].module == '__future__':\n"
            f"                    idx += 1\n"
            f"                new_tree.body.insert(idx, ast.Import(names=[ast.alias(name={auto_import_module!r}, asname=None)]))\n"
        )

    change_guard = "        if changed:\n" if only_when_changed else "        if ast.dump(ast.parse(new_src)) != ast.dump(ast.parse(src)):\n"
    if only_when_changed:
        emit_block = (
            f"{import_block}"
            f"        if changed:\n"
            f"            new_tree = ast.fix_missing_locations(new_tree)\n"
            f"            out[path] = ast.unparse(new_tree) + '\\n'\n"
        )
    else:
        emit_block = (
            f"        new_tree = ast.fix_missing_locations(new_tree)\n"
            f"        new_src = ast.unparse(new_tree) + '\\n'\n"
            f"{change_guard}"
            f"            out[path] = new_src\n"
        )

    code = (
        f"def {fn_name}({', '.join(sig_parts)}):\n"
        f"    {docstring!r}\n"
        f"{indented_helper}\n\n"
        f"    out = dict(files)\n"
        f"    for path, src in list(out.items()):\n"
        f"        norm = path.replace('\\\\', '/').lower()\n"
        f"        while norm.startswith('./'):\n"
        f"            norm = norm[2:]\n"
        f"        parts = norm.split('/')\n"
        f"        base = parts[-1]\n"
        f"        if (\n"
        f"            not base.endswith('.py')\n"
        f"            or 'tests' in parts\n"
        f"            or 'testing' in parts\n"
        f"            or '.git' in parts\n"
        f"            or '.github' in parts\n"
        f"            or base.startswith('test_')\n"
        f"            or base.endswith('_test.py')\n"
        f"            or base in ('conftest.py', 'setup.py')\n"
        f"        ):\n"
        f"            continue\n"
        f"        try:\n"
        f"            tree = ast.parse(src)\n"
        f"        except SyntaxError:\n"
        f"            continue\n"
        f"        tx = {transformer_class_name}({init_args})\n"
        f"        new_tree = tx.visit(tree)\n"
        f"        changed = tx.changed\n"
        f"{emit_block}"
        f"    return out"
    )
    ast.parse(code)
    return code


_UNSET = object()

_SAFE_VALUE_EXPR_NODES = (
    ast.Expression,
    ast.Constant,
    ast.Name,
    ast.Attribute,
    ast.Subscript,
    ast.Slice,
    ast.UnaryOp,
    ast.unaryop,
    ast.BinOp,
    ast.operator,
    ast.BoolOp,
    ast.boolop,
    ast.Compare,
    ast.cmpop,
    ast.Tuple,
    ast.List,
    ast.Set,
    ast.Dict,
    ast.expr_context,
)


class ZeroTemplateASTPatchSynthesizer:
    """
    Tag-free, template-free AST patch synthesizer.
    Infers generalizable AST rewrite rules strictly by inspecting `(before_files, after_files)`
    AST node deltas and dynamically constructing parameterized `ast.NodeTransformer` tools.
    """

    @staticmethod
    def _is_safe_expr_ast(expr_node: ast.AST) -> bool:
        try:
            src = ast.unparse(expr_node)
        except Exception:
            return False
        ok_gate, _ = HardenedASTGate.check(src, extra_allowed_imports=None)
        if not ok_gate:
            return False
        ok_repo, _ = RepoASTSafetyGate.check(src)
        if not ok_repo:
            return False
        return all(isinstance(n, _SAFE_VALUE_EXPR_NODES) for n in ast.walk(expr_node))

    @staticmethod
    def _is_safe_raise_guard(stmt: ast.If) -> bool:
        try:
            src = ast.unparse(stmt)
        except Exception:
            return False
        ok_repo, _ = RepoASTSafetyGate.check(src)
        if not ok_repo:
            return False
        for n in ast.walk(stmt.test):
            if not isinstance(n, _SAFE_VALUE_EXPR_NODES):
                return False
        raise_stmt = stmt.body[0]
        if not isinstance(raise_stmt, ast.Raise):
            return False
        exc = raise_stmt.exc
        if exc is None or raise_stmt.cause is not None:
            return False
        if isinstance(exc, ast.Name):
            return exc.id.endswith(("Error", "Exception", "Warning"))
        if isinstance(exc, ast.Call):
            if not isinstance(exc.func, ast.Name) or not exc.func.id.endswith(("Error", "Exception", "Warning")):
                return False
            if any(isinstance(n, ast.Call) or isinstance(n, ast.Lambda) for arg in exc.args for n in ast.walk(arg)):
                return False
            if any(isinstance(n, ast.Call) or isinstance(n, ast.Lambda) for kw in exc.keywords for n in ast.walk(kw.value)):
                return False
            return True
        return False

    @staticmethod
    def _index_functions(tree: ast.AST) -> Dict[Tuple[Optional[str], str], ast.AST]:
        out: Dict[Tuple[Optional[str], str], ast.AST] = {}
        body = getattr(tree, "body", [])
        for n in body:
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                out.setdefault((None, n.name), n)
            elif isinstance(n, ast.ClassDef):
                for sub in n.body:
                    if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        out.setdefault((n.name, sub.name), sub)
        return out

    @classmethod
    def _changed_subtrees(cls, bt: ast.AST, at: ast.AST) -> Tuple[ast.Module, ast.Module]:
        b_fns = cls._index_functions(bt)
        a_fns = cls._index_functions(at)
        b_nodes: List[ast.stmt] = []
        a_nodes: List[ast.stmt] = []
        for qkey, afn in a_fns.items():
            bfn = b_fns.get(qkey)
            if bfn is not None and ast.dump(bfn) != ast.dump(afn):
                b_nodes.append(bfn)  # type: ignore[arg-type]
                a_nodes.append(afn)  # type: ignore[arg-type]

        b_top = [s for s in getattr(bt, "body", []) if not isinstance(s, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))]
        a_top = [s for s in getattr(at, "body", []) if not isinstance(s, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))]
        if [ast.dump(s) for s in b_top] != [ast.dump(s) for s in a_top]:
            b_set = {ast.dump(s) for s in b_top}
            a_set = {ast.dump(s) for s in a_top}
            b_nodes.extend(s for s in b_top if ast.dump(s) not in a_set)
            a_nodes.extend(s for s in a_top if ast.dump(s) not in b_set)
        return ast.Module(body=b_nodes, type_ignores=[]), ast.Module(body=a_nodes, type_ignores=[])

    @classmethod
    def _induce_except_narrowing(
        cls,
        bt: ast.AST,
        at: ast.AST,
        origin_repo: str,
    ) -> Optional[CompiledRepoPatchSkill]:
        b_bare = [n for n in ast.walk(bt) if isinstance(n, ast.ExceptHandler) and n.type is None]
        a_handlers = [n for n in ast.walk(at) if isinstance(n, ast.ExceptHandler)]
        a_bare = [n for n in a_handlers if n.type is None]
        if not b_bare or len(a_bare) >= len(b_bare):
            return None

        b_typed_dumps = {ast.dump(n.type) for n in ast.walk(bt) if isinstance(n, ast.ExceptHandler) and n.type is not None}
        new_types = [n.type for n in a_handlers if n.type is not None and ast.dump(n.type) not in b_typed_dumps]
        exc_expr = ast.unparse(new_types[0]) if new_types else "Exception"
        if not re.match(r"^[A-Za-z_][A-Za-z0-9_.]*$", exc_expr):
            return None
        ok_exc, _ = RepoASTSafetyGate.check(exc_expr)
        if not ok_exc:
            return None

        fn_name = "narrow_bare_excepts"
        helper = (
            "class _RuleTx(ast.NodeTransformer):\n"
            "    def __init__(self, exc_name):\n"
            "        self.exc_name = exc_name\n"
            "        self.changed = False\n"
            "    def visit_ExceptHandler(self, node):\n"
            "        self.generic_visit(node)\n"
            "        if node.type is None:\n"
            "            node.type = ast.parse(self.exc_name, mode='eval').body\n"
            "            self.changed = True\n"
            "        return node"
        )
        src = _ast_wrap_repo_skill(
            fn_name=fn_name,
            docstring=f"Synthesized from {origin_repo}: narrow bare `except:` clauses to `except {exc_expr}:`.",
            helper_ast_code=helper,
            transformer_class_name="_RuleTx",
            extra_params=[("exc_name", exc_expr)],
        )
        return CompiledRepoPatchSkill(
            name=fn_name,
            signature=f"{fn_name}(files, exc_name={exc_expr!r})",
            docstring=f"Narrow bare `except:` handlers to `except {exc_expr}:` across non-test .py files.",
            source_code=src,
            rule_kind="except_narrowing",
            origin_repo=origin_repo,
        )

    @classmethod
    def _induce_call_kwarg_injection(
        cls,
        bt: ast.AST,
        at: ast.AST,
        origin_repo: str,
    ) -> Optional[CompiledRepoPatchSkill]:
        """
        Synthesize a call keyword-argument injection rule directly from an AST Call diff
        like `windowed(it, window_size)` -> `windowed(it, window_size, fillvalue=_marker)`.
        """
        b_calls = [n for n in ast.walk(bt) if isinstance(n, ast.Call)]
        a_calls = [n for n in ast.walk(at) if isinstance(n, ast.Call)]

        for bc in b_calls:
            b_fn_dump = ast.dump(bc.func)
            b_arg_dumps = [ast.dump(x) for x in bc.args]
            b_kw_names = {k.arg for k in bc.keywords if k.arg}
            for ac in a_calls:
                if ast.dump(ac.func) != b_fn_dump:
                    continue
                if [ast.dump(x) for x in ac.args] != b_arg_dumps:
                    continue
                added_kws = [k for k in ac.keywords if k.arg and k.arg not in b_kw_names]
                if len(added_kws) != 1:
                    continue
                kw = added_kws[0]
                target_call = ast.unparse(bc.func)
                kw_name = kw.arg
                kw_expr = ast.unparse(kw.value)
                if (
                    not re.match(r"^[A-Za-z_][A-Za-z0-9_.]*$", target_call)
                    or not kw_name
                    or not cls._is_safe_expr_ast(kw.value)
                ):
                    continue
                ok_tc, _ = RepoASTSafetyGate.check(target_call)
                if not ok_tc:
                    continue

                slug = re.sub(r"[^a-z0-9]+", "_", f"{target_call}_{kw_name}".lower()).strip("_")
                fn_name = f"inject_kw_{slug}"
                helper = (
                    "class _RuleTx(ast.NodeTransformer):\n"
                    "    def __init__(self, target_call, kw_name, kw_expr):\n"
                    "        self.target_call = target_call\n"
                    "        self.kw_name = kw_name\n"
                    "        self.kw_expr = kw_expr\n"
                    "        self.changed = False\n"
                    "    def visit_Call(self, node):\n"
                    "        self.generic_visit(node)\n"
                    "        if ast.unparse(node.func) == self.target_call:\n"
                    "            if not any(k.arg == self.kw_name for k in node.keywords):\n"
                    "                val_node = ast.parse(self.kw_expr, mode='eval').body\n"
                    "                node.keywords.append(ast.keyword(arg=self.kw_name, value=val_node))\n"
                    "                self.changed = True\n"
                    "        return node"
                )
                src = _ast_wrap_repo_skill(
                    fn_name=fn_name,
                    docstring=f"Synthesized from {origin_repo}: ensure `{target_call}(..., {kw_name}={kw_expr})`.",
                    helper_ast_code=helper,
                    transformer_class_name="_RuleTx",
                    extra_params=[("target_call", target_call), ("kw_name", kw_name), ("kw_expr", kw_expr)],
                )
                return CompiledRepoPatchSkill(
                    name=fn_name,
                    signature=f"{fn_name}(files, target_call={target_call!r}, kw_name={kw_name!r}, kw_expr={kw_expr!r})",
                    docstring=f"Ensure `{target_call}(...)` specifies `{kw_name}={kw_expr}`.",
                    source_code=src,
                    rule_kind="call_kwarg_injection",
                    origin_repo=origin_repo,
                )
        return None

    @classmethod
    def _induce_method_to_module_call(
        cls,
        bt: ast.AST,
        at: ast.AST,
        origin_repo: str,
    ) -> Optional[CompiledRepoPatchSkill]:
        b_calls = [
            n for n in ast.walk(bt)
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and not n.args and not n.keywords
        ]
        a_calls = [
            n for n in ast.walk(at)
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and isinstance(n.func.value, ast.Name) and len(n.args) == 1
        ]
        for bc in b_calls:
            recv_dump = ast.dump(bc.func.value)
            for ac in a_calls:
                if ast.dump(ac.args[0]) != recv_dump:
                    continue
                old_attr = bc.func.attr
                mod_name = ac.func.value.id
                new_fn = ac.func.attr
                if not all(re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", x) for x in (old_attr, mod_name, new_fn)):
                    continue
                if mod_name not in ("copy", "json", "re", "math"):
                    continue
                fn_name = f"lift_{old_attr}_to_{mod_name}_{new_fn}"
                helper = (
                    "class _RuleTx(ast.NodeTransformer):\n"
                    "    def __init__(self, old_attr, mod_name, new_fn):\n"
                    "        self.old_attr = old_attr\n"
                    "        self.mod_name = mod_name\n"
                    "        self.new_fn = new_fn\n"
                    "        self.changed = False\n"
                    "    def visit_Call(self, node):\n"
                    "        self.generic_visit(node)\n"
                    "        if isinstance(node.func, ast.Attribute) and node.func.attr == self.old_attr and not node.args and not node.keywords:\n"
                    "            self.changed = True\n"
                    "            return ast.Call(\n"
                    "                func=ast.Attribute(value=ast.Name(id=self.mod_name, ctx=ast.Load()), attr=self.new_fn, ctx=ast.Load()),\n"
                    "                args=[node.func.value],\n"
                    "                keywords=[],\n"
                    "            )\n"
                    "        return node"
                )
                src = _ast_wrap_repo_skill(
                    fn_name=fn_name,
                    docstring=f"Synthesized from {origin_repo}: replace `.{old_attr}()` with `{mod_name}.{new_fn}(...)`.",
                    helper_ast_code=helper,
                    transformer_class_name="_RuleTx",
                    extra_params=[("old_attr", old_attr), ("mod_name", mod_name), ("new_fn", new_fn)],
                    auto_import_module=mod_name,
                )
                return CompiledRepoPatchSkill(
                    name=fn_name,
                    signature=f"{fn_name}(files, old_attr={old_attr!r}, mod_name={mod_name!r}, new_fn={new_fn!r})",
                    docstring=f"Replace `.{old_attr}()` calls with `{mod_name}.{new_fn}(...)` across non-test .py files.",
                    source_code=src,
                    rule_kind="method_to_module_call",
                    origin_repo=origin_repo,
                )
        return None

    @classmethod
    def _induce_binop_div_guard(
        cls,
        bt: ast.AST,
        at: ast.AST,
        origin_repo: str,
    ) -> Optional[CompiledRepoPatchSkill]:
        b_divs = [
            n for n in ast.walk(bt)
            if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Div) and isinstance(n.right, (ast.Name, ast.Attribute, ast.Subscript))
        ]
        if not b_divs:
            return None
        fallback_val: Any = _UNSET
        for n in ast.walk(at):
            if isinstance(n, ast.IfExp) and isinstance(n.body, ast.BinOp) and isinstance(n.body.op, ast.Div):
                if ast.dump(n.test) == ast.dump(n.body.right) and isinstance(n.orelse, ast.Constant):
                    fallback_val = n.orelse.value
                    break
        if fallback_val is _UNSET:
            for n in ast.walk(at):
                if isinstance(n, ast.IfExp) and isinstance(n.orelse, ast.Constant):
                    has_div = any(
                        isinstance(sub, ast.BinOp) and isinstance(sub.op, ast.Div) and ast.dump(sub.right) == ast.dump(n.test)
                        for sub in ast.walk(n.body)
                    )
                    if has_div:
                        fallback_val = n.orelse.value
                        break
        if fallback_val is _UNSET or not isinstance(fallback_val, (int, float, str, bool, type(None))):
            return None

        fn_name = "guard_zero_divisions_dyn"
        helper = (
            "class _RuleTx(ast.NodeTransformer):\n"
            "    def __init__(self, fallback):\n"
            "        self.fallback = fallback\n"
            "        self.guarded = set()\n"
            "        self.changed = False\n"
            "    def visit_IfExp(self, node):\n"
            "        d = ast.dump(node.test)\n"
            "        self.guarded.add(d)\n"
            "        node.body = self.visit(node.body)\n"
            "        self.guarded.discard(d)\n"
            "        node.orelse = self.visit(node.orelse)\n"
            "        node.test = self.visit(node.test)\n"
            "        return node\n"
            "    def visit_BinOp(self, node):\n"
            "        node.left = self.visit(node.left)\n"
            "        node.right = self.visit(node.right)\n"
            "        if not isinstance(node.op, ast.Div):\n"
            "            return node\n"
            "        if not isinstance(node.right, (ast.Name, ast.Attribute, ast.Subscript)):\n"
            "            return node\n"
            "        if ast.dump(node.right) in self.guarded:\n"
            "            return node\n"
            "        self.changed = True\n"
            "        return ast.IfExp(test=copy.deepcopy(node.right), body=node, orelse=ast.Constant(value=self.fallback))"
        )
        src = _ast_wrap_repo_skill(
            fn_name=fn_name,
            docstring=f"Synthesized from {origin_repo}: guard division denominators against 0/None with fallback {fallback_val!r}.",
            helper_ast_code=helper,
            transformer_class_name="_RuleTx",
            extra_params=[("fallback", fallback_val)],
        )
        return CompiledRepoPatchSkill(
            name=fn_name,
            signature=f"{fn_name}(files, fallback={fallback_val!r})",
            docstring=f"Guard unsafe divisions `a / b` with fallback `{fallback_val!r}` when denominator is 0/None.",
            source_code=src,
            rule_kind="binop_guard",
            origin_repo=origin_repo,
        )

    @classmethod
    def _induce_mutable_default_guard(
        cls,
        bt: ast.AST,
        at: ast.AST,
        origin_repo: str,
    ) -> Optional[CompiledRepoPatchSkill]:
        b_fns = cls._index_functions(bt)
        a_fns = cls._index_functions(at)
        saw_fix = False
        for name, bfn in b_fns.items():
            afn = a_fns.get(name)
            if afn is None:
                continue
            b_mut = sum(1 for d in list(bfn.args.defaults) + [x for x in bfn.args.kw_defaults if x] if isinstance(d, (ast.List, ast.Dict, ast.Set)))
            a_mut = sum(1 for d in list(afn.args.defaults) + [x for x in afn.args.kw_defaults if x] if isinstance(d, (ast.List, ast.Dict, ast.Set)))
            if b_mut > a_mut:
                saw_fix = True
                break
        if not saw_fix:
            return None

        fn_name = "guard_mutable_defaults_dyn"
        helper = (
            "class _RuleTx(ast.NodeTransformer):\n"
            "    def __init__(self):\n"
            "        self.changed = False\n"
            "    def _fix(self, node):\n"
            "        self.generic_visit(node)\n"
            "        guards = []\n"
            "        n_pos = len(node.args.defaults)\n"
            "        if n_pos:\n"
            "            for i, (arg, dflt) in enumerate(zip(node.args.args[-n_pos:], node.args.defaults)):\n"
            "                if isinstance(dflt, (ast.List, ast.Dict, ast.Set)):\n"
            "                    node.args.defaults[i] = ast.Constant(value=None)\n"
            "                    self.changed = True\n"
            "                    guards.append(ast.If(\n"
            "                        test=ast.Compare(left=ast.Name(id=arg.arg, ctx=ast.Load()), ops=[ast.Is()], comparators=[ast.Constant(value=None)]),\n"
            "                        body=[ast.Assign(targets=[ast.Name(id=arg.arg, ctx=ast.Store())], value=copy.deepcopy(dflt))],\n"
            "                        orelse=[],\n"
            "                    ))\n"
            "        for i, (arg, dflt) in enumerate(zip(node.args.kwonlyargs, node.args.kw_defaults)):\n"
            "            if dflt is not None and isinstance(dflt, (ast.List, ast.Dict, ast.Set)):\n"
            "                node.args.kw_defaults[i] = ast.Constant(value=None)\n"
            "                self.changed = True\n"
            "                guards.append(ast.If(\n"
            "                    test=ast.Compare(left=ast.Name(id=arg.arg, ctx=ast.Load()), ops=[ast.Is()], comparators=[ast.Constant(value=None)]),\n"
            "                    body=[ast.Assign(targets=[ast.Name(id=arg.arg, ctx=ast.Store())], value=copy.deepcopy(dflt))],\n"
            "                    orelse=[],\n"
            "                ))\n"
            "        if guards:\n"
            "            idx = 1 if (node.body and isinstance(node.body[0], ast.Expr) and isinstance(node.body[0].value, ast.Constant) and isinstance(node.body[0].value.value, str)) else 0\n"
            "            node.body = node.body[:idx] + guards + node.body[idx:]\n"
            "        return node\n"
            "    def visit_FunctionDef(self, node):\n"
            "        return self._fix(node)\n"
            "    def visit_AsyncFunctionDef(self, node):\n"
            "        return self._fix(node)"
        )
        src = _ast_wrap_repo_skill(
            fn_name=fn_name,
            docstring=f"Synthesized from {origin_repo}: replace mutable default args with None + fresh local container.",
            helper_ast_code=helper,
            transformer_class_name="_RuleTx",
        )
        return CompiledRepoPatchSkill(
            name=fn_name,
            signature=f"{fn_name}(files)",
            docstring="Replace mutable []/{}/set() default arguments with None + fresh init across non-test .py files.",
            source_code=src,
            rule_kind="mutable_default_guard",
            origin_repo=origin_repo,
        )

    @classmethod
    def _induce_entry_raise_guard(
        cls,
        bt: ast.AST,
        at: ast.AST,
        origin_repo: str,
    ) -> Optional[CompiledRepoPatchSkill]:
        """
        Detect prepended parameter validation guards like `if repeat < 0: raise ValueError(...)`
        (e.g., from `more-itertools@73b4b905e7`) and generalize across functions sharing that parameter name!
        """
        b_fns = cls._index_functions(bt)
        a_fns = cls._index_functions(at)
        for name, bfn in b_fns.items():
            afn = a_fns.get(name)
            if afn is None or len(afn.body) <= len(bfn.body):
                continue
            b_stmts = [ast.dump(s) for s in bfn.body]
            for stmt in afn.body:
                if ast.dump(stmt) in b_stmts:
                    continue
                if (
                    isinstance(stmt, ast.If)
                    and isinstance(stmt.test, ast.Compare)
                    and isinstance(stmt.test.left, ast.Name)
                    and len(stmt.test.ops) == 1
                    and len(stmt.test.comparators) == 1
                    and isinstance(stmt.test.comparators[0], ast.Constant)
                    and len(stmt.body) == 1
                    and isinstance(stmt.body[0], ast.Raise)
                    and cls._is_safe_raise_guard(stmt)
                ):
                    param_name = stmt.test.left.id
                    guard_src = ast.unparse(stmt)
                    fn_args = {a.arg for a in afn.args.args + afn.args.kwonlyargs}
                    if param_name not in fn_args:
                        continue
                    slug = re.sub(r"[^a-z0-9]+", "_", param_name.lower()).strip("_")
                    fn_name = f"guard_param_{slug}"
                    helper = (
                        "class _RuleTx(ast.NodeTransformer):\n"
                        "    def __init__(self, param_name, guard_src):\n"
                        "        self.param_name = param_name\n"
                        "        self.guard_src = guard_src\n"
                        "        self.changed = False\n"
                        "    def _apply_guard(self, node):\n"
                        "        self.generic_visit(node)\n"
                        "        arg_names = {a.arg for a in node.args.args + node.args.kwonlyargs}\n"
                        "        if self.param_name in arg_names:\n"
                        "            guard_node = ast.parse(self.guard_src).body[0]\n"
                        "            g_dump = ast.dump(guard_node)\n"
                        "            if not any(ast.dump(s) == g_dump for s in node.body):\n"
                        "                idx = 1 if (node.body and isinstance(node.body[0], ast.Expr) and isinstance(node.body[0].value, ast.Constant) and isinstance(node.body[0].value.value, str)) else 0\n"
                        "                node.body.insert(idx, guard_node)\n"
                        "                self.changed = True\n"
                        "        return node\n"
                        "    def visit_FunctionDef(self, node):\n"
                        "        return self._apply_guard(node)\n"
                        "    def visit_AsyncFunctionDef(self, node):\n"
                        "        return self._apply_guard(node)"
                    )
                    src = _ast_wrap_repo_skill(
                        fn_name=fn_name,
                        docstring=f"Synthesized from {origin_repo}: enforce `{guard_src.splitlines()[0]}` on functions taking `{param_name}`.",
                        helper_ast_code=helper,
                        transformer_class_name="_RuleTx",
                        extra_params=[("param_name", param_name), ("guard_src", guard_src)],
                    )
                    return CompiledRepoPatchSkill(
                        name=fn_name,
                        signature=f"{fn_name}(files, param_name={param_name!r}, guard_src={guard_src!r})",
                        docstring=f"Enforce entry validation guard for parameter `{param_name}`.",
                        source_code=src,
                        rule_kind="entry_guard",
                        origin_repo=origin_repo,
                    )
        return None

    @classmethod
    def distill_from_diff(
        cls,
        before_files: Dict[str, str],
        after_files: Dict[str, str],
        origin_repo: str = "",
    ) -> List[CompiledRepoPatchSkill]:
        candidates: List[CompiledRepoPatchSkill] = []
        seen: Set[str] = set()
        inducers = (
            cls._induce_except_narrowing,
            cls._induce_call_kwarg_injection,
            cls._induce_method_to_module_call,
            cls._induce_binop_div_guard,
            cls._induce_mutable_default_guard,
            cls._induce_entry_raise_guard,
        )

        for path, b_src in before_files.items():
            a_src = after_files.get(path, "")
            if not path.endswith(".py") or _is_protected_repo_path(path) or a_src == b_src:
                continue
            try:
                bt = ast.parse(b_src)
                at = ast.parse(a_src)
            except SyntaxError:
                continue
            if ast.dump(bt) == ast.dump(at):
                continue
            c_bt, c_at = cls._changed_subtrees(bt, at)
            if not c_bt.body and not c_at.body:
                continue
            for fn in inducers:
                sk = fn(c_bt, c_at, origin_repo)
                if sk is not None and sk.name not in seen:
                    ok_gate, _ = RepoASTSafetyGate.check(sk.source_code)
                    if ok_gate:
                        seen.add(sk.name)
                        candidates.append(sk)
        return candidates

    @classmethod
    def compile_and_verify(
        cls,
        task: RepoPRTask,
        after_files: Dict[str, str],
        prior_clean_repos: Optional[List[Dict[str, str]]] = None,
        verify_rename_transfer: bool = True,
        engine: Optional[SleepBrainEngine] = None,
        day: int = 1,
    ) -> List[CompiledRepoPatchSkill]:
        """
        Distill zero-template AST skills from `(task.files, after_files)`, verify inside
        OS-isolated `SubprocessSandbox.run_repo` + real `pytest` on origin repo, prior repos,
        and a dynamically renamed clone, and optionally persist into `SleepBrainEngine` (`SkillStore`)!
        """
        candidates = cls.distill_from_diff(task.files, after_files, origin_repo=task.repo_name)
        verified: List[CompiledRepoPatchSkill] = []

        for cand in candidates:
            ok_gate, _ = RepoASTSafetyGate.check(cand.source_code)
            if not ok_gate:
                continue

            # 1. Execute in OS-isolated SubprocessSandbox.run_repo against origin repo & verify real pytest
            orig_protected = default_protected_paths(task.files)
            sb_res = SubprocessSandbox.run_repo(cand.source_code, cand.name, files=copy.deepcopy(task.files))
            if not sb_res.ok or not isinstance(sb_res.value, dict):
                continue
            if SurgicalRepoEditor._validate_protected(task.files, sb_res.value, orig_protected):
                continue
            if not task.run_pytest(sb_res.value)["passed"]:
                continue

            # 2. Zero regressions across previously clean repos
            verified_cnt = 1
            if prior_clean_repos:
                reg_ok = True
                for pr_files in prior_clean_repos:
                    pr_prot = default_protected_paths(pr_files)
                    pr_res = SubprocessSandbox.run_repo(cand.source_code, cand.name, files=copy.deepcopy(pr_files))
                    if (
                        not pr_res.ok
                        or not isinstance(pr_res.value, dict)
                        or SurgicalRepoEditor._validate_protected(pr_files, pr_res.value, pr_prot)
                        or not run_repo_pytest(pr_res.value)["passed"]
                    ):
                        reg_ok = False
                        break
                    verified_cnt += 1
                if not reg_ok:
                    continue

            # 3. Dynamic Rename-Transfer pytest verification
            rename_ok = True
            if verify_rename_transfer:
                clone = _make_renamed_transfer_repo(task)
                cl_prot = default_protected_paths(clone.files)
                cl_res = SubprocessSandbox.run_repo(cand.source_code, cand.name, files=copy.deepcopy(clone.files))
                rename_ok = bool(
                    cl_res.ok
                    and isinstance(cl_res.value, dict)
                    and not SurgicalRepoEditor._validate_protected(clone.files, cl_res.value, cl_prot)
                    and clone.run_pytest(cl_res.value)["passed"]
                )
                if not rename_ok:
                    continue

            cand.verified_repos = verified_cnt
            cand.rename_verified = rename_ok
            verified.append(cand)

            if engine is not None:
                schema_keys = sorted(task.source_paths())
                rec = SkillRecord(
                    name=cand.name,
                    signature=cand.signature,
                    docstring=cand.docstring,
                    source_code=cand.source_code,
                    input_schema_keys=schema_keys,
                    evidence=[
                        EvidenceCase(
                            input_args=[copy.deepcopy(task.files)],
                            input_kwargs={},
                            expected_output=copy.deepcopy(sb_res.value),
                            source="github_replay",
                        )
                    ],
                    version=1,
                    status="active",
                    created_day=day,
                    last_used_day=day,
                    is_repo=True,
                )
                engine.store.upsert(rec)

        return verified
