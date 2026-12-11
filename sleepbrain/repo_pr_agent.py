"""
SleepBrain v1.1.0: Surgical AST/Line-Diff Repo PR Agent.

Upgrades v10.0's whole-file string-overwrite `RepoPRAgent` with:
  1. `TracebackLocalizer`: pinpoints exact failing `src/` files & functions from
     live `pytest` output (zero oracle leakage!) instead of drowning small models
     in whole-file boilerplate.
  2. `SurgicalRepoEditor`: seamlessly applies `def fix_repo(files):` (for Sleep-
     compiled AST skills), surgical AST function replacements (`def target_fn`),
     `<<<<<<< SEARCH ... ======= ... >>>>>>> REPLACE` blocks, and unified diffs.
  3. Token telemetry tracking (`last_usage`) so real local Qwen2.5-1.5B runs
     report 100% honest measured tokens & wall-clock milliseconds.
"""

import ast
import re
from typing import Any, Callable, Dict, List, Optional, Set

from sleepbrain.repo_pr_benchmark import RepoPRTask
from sleepbrain.repo_synthesizer import (
    OpenRepoSkillLibrary,
    RepoSkillRouter,
)
from sleepbrain.surgical_editor import LocalizedTarget, SurgicalRepoEditor, TracebackLocalizer


def _ast_called_names(code: str) -> Set[str]:
    """Return function/name identifiers actually invoked via AST Call nodes."""
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return set()
    called: Set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                called.add(node.func.id)
            elif isinstance(node.func, ast.Attribute):
                called.add(node.func.attr)
    return called


def extract_fix_repo_code(reply: str) -> str:
    """Extract `def fix_repo(files):` or first Python code block from an LLM reply."""
    matches = re.findall(r"```(?:python)?\s*\n(.*?)```", reply, flags=re.DOTALL | re.IGNORECASE)
    for block in matches:
        if "def fix_repo" in block:
            return block.strip()
    if matches:
        return matches[0].strip()
    idx = reply.find("def fix_repo(")
    if idx != -1:
        return reply[idx:].strip()
    return reply.strip()


class LocalRepoPRLLMAdapter:
    """Real local Qwen2.5-1.5B code-repair adapter supporting surgical patches & skill calls."""

    def __init__(self, model_path: str, n_ctx: int = 2048, n_threads: int = 2, max_tokens: int = 260):
        from llama_cpp import Llama
        self.max_tokens = max_tokens
        self.llm = Llama(
            model_path=model_path,
            n_ctx=n_ctx,
            n_threads=n_threads,
            verbose=False,
        )
        self.last_usage: Dict[str, int] = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}

    def __call__(self, prompt: str) -> str:
        out = self.llm.create_chat_completion(
            messages=[
                {
                    "role": "system",
                    "content": (
                        "You are an expert Python engineer fixing failing pytest suites. "
                        "Follow the requested patch format in the prompt exactly: "
                        "either a repaired Python function (`def ...`), a `# FILE:` + SEARCH/REPLACE block, "
                        "or `def fix_repo(files):` calling pre-loaded helper functions inside a single "
                        "```python``` block. NEVER modify tests/ or pyproject.toml."
                    ),
                },
                {"role": "user", "content": prompt},
            ],
            max_tokens=self.max_tokens,
            temperature=0.05,
        )
        usage = out.get("usage") or {}
        pt = int(usage.get("prompt_tokens", 0))
        ct = int(usage.get("completion_tokens", 0))
        self.last_usage = {"prompt_tokens": pt, "completion_tokens": ct, "total_tokens": pt + ct}
        return out["choices"][0]["message"]["content"].strip()


class RepoPRAgent:
    """Runs an LLM repo-patching policy against RepoPRTasks with real `pytest` CI feedback."""

    def __init__(
        self,
        llm_fn: Callable[[str], str],
        library: Optional[OpenRepoSkillLibrary] = None,
        english_notes: str = "",
        max_attempts: int = 2,
        use_router: bool = True,
        surgical_mode: bool = True,
    ):
        self.llm_fn = llm_fn
        self.library = library
        self.english_notes = english_notes
        self.max_attempts = max_attempts
        self.use_router = use_router
        self.surgical_mode = surgical_mode

    @staticmethod
    def _format_repo_sources(files: Dict[str, str], source_paths: List[str]) -> str:
        chunks = []
        for p in source_paths:
            if "__init__.py" in p and not files[p].strip():
                continue
            chunks.append(f"--- {p} ---\n{files[p].rstrip()}")
        return "\n\n".join(chunks)

    def _build_prompt(
        self,
        task: RepoPRTask,
        current_files: Dict[str, str],
        pytest_summary: str,
        last_error: str = "",
        routed_names: Optional[List[str]] = None,
        localized: Optional[List[LocalizedTarget]] = None,
    ) -> str:
        if self.library and self.library.order:
            if self.use_router:
                skills = RepoSkillRouter.route(
                    self.library,
                    task,
                    pytest_summary=pytest_summary,
                    files_override=current_files,
                )
            else:
                skills = [self.library.skills[n] for n in self.library.order]
        else:
            skills = []

        # Focused Surgical Function Mode when no Sleep-compiled skill applies
        # and TracebackLocalizer pinpoints a single failing function!
        if (
            self.surgical_mode
            and not skills
            and localized
            and len(localized) == 1
            and localized[0].symbol_name
        ):
            tgt = localized[0]
            parts = [
                f"Repository: {task.repo_name}",
                f"Issue: {task.issue_title}",
                f"Details: {task.issue_description}",
                f"\nFailing pytest output:\n{pytest_summary}",
                (
                    f"\nLocalized failing target (`{tgt.file_path}` lines "
                    f"{tgt.start_line}-{tgt.end_line}, symbol `{tgt.symbol_name}`):\n"
                    f"```python\n# FILE: {tgt.file_path}\n{tgt.source_snippet}\n```"
                ),
            ]
            if self.english_notes:
                parts.append(f"\nEnglish Playbook Notes:\n{self.english_notes}")
            if last_error:
                parts.append(f"\nPrevious attempt failed:\n{last_error}\nFix ONLY `{tgt.symbol_name}` cleanly.")
            if tgt.source_snippet.lstrip().startswith("class "):
                target_desc = f"the repaired `class {tgt.symbol_name}:` definition"
            elif "." in tgt.symbol_name:
                meth = tgt.symbol_name.split(".")[-1]
                target_desc = f"the repaired `def {meth}(...):` method (for `{tgt.symbol_name}`)"
            else:
                target_desc = f"the repaired `def {tgt.symbol_name}(...):` function"
            parts.append(
                f"\nFix ONLY `{tgt.symbol_name}` in `{tgt.file_path}`. "
                f"Return ONLY a ```python``` block containing {target_desc}:"
            )
            return "\n".join(parts)

        parts = [
            f"Repository: {task.repo_name}",
            f"Issue: {task.issue_title}",
            f"Details: {task.issue_description}",
            f"\nFailing pytest output:\n{pytest_summary}",
        ]

        if self.surgical_mode and not skills and localized:
            loc_chunks = [
                f"--- {t.file_path} (lines {t.start_line}-{t.end_line}, {t.reason}) ---\n{t.source_snippet}"
                for t in localized
            ]
            # Include short unlocalized files if total size is compact so multi-file bugs are still visible
            loc_paths = {t.file_path for t in localized}
            extra_chunks = []
            for p in task.source_paths():
                if p in loc_paths or ("__init__.py" in p and not current_files[p].strip()):
                    continue
                if len(current_files[p]) <= 800:
                    extra_chunks.append(f"--- {p} ---\n{current_files[p].rstrip()}")
            parts.append("\nLocalized failing source targets:\n" + "\n\n".join(loc_chunks + extra_chunks))
        else:
            parts.append(f"\nSource files (`src/`):\n{self._format_repo_sources(current_files, task.source_paths())}")

        if self.english_notes:
            parts.append(f"\nEnglish Playbook Notes:\n{self.english_notes}")

        if skills:
            menu = "\n".join(f"- {s.signature}: {s.docstring}" for s in skills)
            template_lines = "\n".join(f"    files = {s.name}(files)" for s in skills)
            parts.append(
                "\nPre-loaded verified Python repo-repair skills "
                "(ALREADY DEFINED — DO NOT redefine them, JUST CALL THEM!):\n"
                + menu
                + "\nCall them directly (plus edit any specific `src/...` file if a novel test still fails):\n"
                + f"```python\ndef fix_repo(files):\n{template_lines}\n    return files\n```"
            )
        elif self.surgical_mode:
            parts.append(
                "\nReturn surgical Python fixes using `# FILE: src/...` + the repaired `def ...` function(s) "
                "(OR `# FILE: src/...` + `<<<<<<< SEARCH ... ======= ... >>>>>>> REPLACE` blocks):"
            )
        else:
            parts.append(
                "\nEdit only the needed `src/...` `.py` file strings using this exact pattern:\n"
                "```python\n"
                "def fix_repo(files):\n"
                "    out = dict(files)\n"
                '    # out["src/..."] = ...\n'
                "    return out\n"
                "```"
            )

        if last_error:
            nudge = ""
            if routed_names:
                nudge = f"\nIMPORTANT: Call the pre-loaded helpers {routed_names} directly first!"
            parts.append(f"\nPrevious attempt failed:\n{last_error}{nudge}\nFix all remaining issues now.")
        if skills:
            parts.append("\nReturn ONLY ```python``` with `def fix_repo(files):`:")
        elif self.surgical_mode:
            parts.append("\nReturn ONLY the surgical ```python``` fix:")
        else:
            parts.append("\nReturn ONLY ```python``` with `def fix_repo(files):`:")
        return "\n".join(parts)

    def solve_task(self, task: RepoPRTask) -> Dict[str, Any]:
        init_res = task.run_pytest(task.files)
        extra = self.library.runtime_namespace() if self.library else None

        last_error = ""
        last_code = ""
        cur_pytest_summary = init_res["summary"]
        cur_pytest_full = init_res.get("output") or init_res["summary"]
        cur_files = dict(task.files)
        best_failed = init_res["failed_count"]
        cumulative_skills: List[str] = []
        patch_modes: List[str] = []
        total_prompt_tokens = 0
        total_completion_tokens = 0

        for attempt in range(1, self.max_attempts + 1):
            routed = (
                RepoSkillRouter.route(
                    self.library,
                    task,
                    pytest_summary=cur_pytest_summary,
                    files_override=cur_files,
                )
                if (self.library and self.use_router)
                else []
            )
            routed_names = [s.name for s in routed]
            localized = (
                TracebackLocalizer.localize(
                    cur_files,
                    cur_pytest_full,
                    issue_description=task.issue_description,
                )
                if self.surgical_mode
                else []
            )

            prompt = self._build_prompt(
                task,
                current_files=cur_files,
                pytest_summary=cur_pytest_summary,
                last_error=last_error,
                routed_names=routed_names if (attempt > 1 and routed_names) else None,
                localized=localized,
            )
            raw = self.llm_fn(prompt)
            usage = getattr(self.llm_fn, "last_usage", None)
            if isinstance(usage, dict):
                total_prompt_tokens += int(usage.get("prompt_tokens", 0))
                total_completion_tokens += int(usage.get("completion_tokens", 0))

            code = extract_fix_repo_code(raw)
            last_code = code

            if self.surgical_mode:
                patch_res = SurgicalRepoEditor.apply(
                    cur_files,
                    raw,
                    task=task,
                    localized=localized,
                    extra_globals=extra,
                )
                ok = patch_res.ok
                patched_files = patch_res.patched_files
                err = patch_res.error
                used_mode = patch_res.mode
                patch_modes.append(used_mode)
            else:
                from sleepbrain.repo_synthesizer import RepoSandboxRunner
                ok, patched_files, err = RepoSandboxRunner.run_fix_code(
                    code,
                    task,
                    extra_globals=extra,
                    files_override=cur_files,
                )
                used_mode = "fix_repo"
                patch_modes.append(used_mode)

            if not ok or patched_files is None:
                last_error = err
                continue

            if self.library and used_mode == "fix_repo":
                called_names = _ast_called_names(code)
                for name in self.library.order:
                    if name in called_names and name not in cumulative_skills:
                        cumulative_skills.append(name)

            py_res = task.run_pytest(patched_files)
            if py_res["passed"]:
                if self.library:
                    for name in cumulative_skills:
                        self.library.skills[name].uses += 1
                return {
                    "task_id": task.task_id,
                    "tier": task.tier,
                    "repo_name": task.repo_name,
                    "won": True,
                    "attempts": attempt,
                    "code_lines": len([ln for ln in code.splitlines() if ln.strip()]),
                    "used_skills": cumulative_skills,
                    "patch_modes": patch_modes,
                    "prompt_tokens": total_prompt_tokens,
                    "completion_tokens": total_completion_tokens,
                    "total_tokens": total_prompt_tokens + total_completion_tokens,
                    "initial_failed": init_res["failed_count"],
                    "tests_passed": py_res["passed_count"],
                    "tests_failed": 0,
                    "code": code,
                    "patched_files": patched_files,
                }

            # Commit verified partial progress incrementally for next CI attempt
            if py_res["failed_count"] < best_failed:
                best_failed = py_res["failed_count"]
                cur_files = patched_files
                last_error = (
                    f"Partial progress saved: failures reduced from {init_res['failed_count']} "
                    f"to {py_res['failed_count']}.\nRemaining pytest failure:\n{py_res['summary']}"
                )
            else:
                last_error = f"pytest still failed ({py_res['failed_count']} failed):\n{py_res['summary']}"
            cur_pytest_summary = py_res["summary"]
            cur_pytest_full = py_res.get("output") or py_res["summary"]

        return {
            "task_id": task.task_id,
            "tier": task.tier,
            "repo_name": task.repo_name,
            "won": False,
            "attempts": self.max_attempts,
            "code_lines": len([ln for ln in last_code.splitlines() if ln.strip()]),
            "used_skills": cumulative_skills,
            "patch_modes": patch_modes,
            "prompt_tokens": total_prompt_tokens,
            "completion_tokens": total_completion_tokens,
            "total_tokens": total_prompt_tokens + total_completion_tokens,
            "initial_failed": init_res["failed_count"],
            "tests_passed": 0,
            "tests_failed": best_failed,
            "last_error": last_error,
            "code": last_code,
        }
