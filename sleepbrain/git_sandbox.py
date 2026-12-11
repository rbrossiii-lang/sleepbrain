"""
SleepBrain v1.0 (Day 2): Isolated Real Multi-File Git Repository Workspace & Pytest Verifier.

Provides a clean, deterministic harness for real multi-file Python repos on disk:
  - Copies/initializes a real git repo in an isolated temp directory
  - Supports reading files, applying safe relative-path patches, viewing `git diff`
  - Runs real `pytest` (or `unittest` fallback) with strict timeout caps
"""

from dataclasses import dataclass
import os
import shutil
import subprocess
import sys
import tempfile
from typing import Dict, List, Optional


@dataclass
class PytestReport:
    ok: bool
    passed: int
    failed: int
    returncode: int
    output: str


class GitRepoWorkspace:
    """Manages an isolated real Git repository on disk for Wake/Sleep verification."""

    def __init__(self, source_dir: Optional[str] = None, files: Optional[Dict[str, str]] = None):
        self._tmpdir = tempfile.mkdtemp(prefix="sleepbrain_repo_")
        self.repo_dir = os.path.join(self._tmpdir, "repo")
        if source_dir is not None:
            shutil.copytree(source_dir, self.repo_dir)
        else:
            os.makedirs(self.repo_dir, exist_ok=True)
            if files:
                for rel_path, content in files.items():
                    self.write_file(rel_path, content)
        self._init_git_if_needed()

    def _init_git_if_needed(self):
        if not os.path.exists(os.path.join(self.repo_dir, ".git")):
            subprocess.run(["git", "init", "-q"], cwd=self.repo_dir, check=True)
            subprocess.run(["git", "config", "user.email", "sleepbrain@local"], cwd=self.repo_dir, check=True)
            subprocess.run(["git", "config", "user.name", "SleepBrain"], cwd=self.repo_dir, check=True)
            subprocess.run(["git", "add", "-A"], cwd=self.repo_dir, check=True)
            subprocess.run(["git", "commit", "-q", "-m", "initial"], cwd=self.repo_dir, check=True)

    def _safe_path(self, rel_path: str) -> str:
        if not rel_path or "\x00" in rel_path or os.path.isabs(rel_path):
            raise ValueError(f"Path traversal blocked: {rel_path}")
        root_real = os.path.realpath(self.repo_dir)
        joined = os.path.abspath(os.path.join(root_real, rel_path))
        if os.path.commonpath([root_real, joined]) != root_real:
            raise ValueError(f"Path traversal blocked: {rel_path}")
        # Also verify resolved realpath of parent/target does not escape via symlinks
        target_real = os.path.realpath(joined)
        if os.path.commonpath([root_real, target_real]) != root_real:
            raise ValueError(f"Symlink path escape blocked: {rel_path}")
        return joined

    def list_files(self) -> List[str]:
        out = []
        for root, dirs, files in os.walk(self.repo_dir):
            dirs[:] = [d for d in dirs if d not in (".git", "__pycache__", ".pytest_cache")]
            for fn in files:
                rel = os.path.relpath(os.path.join(root, fn), self.repo_dir)
                out.append(rel.replace("\\", "/"))
        return sorted(out)

    def read_file(self, rel_path: str) -> str:
        with open(self._safe_path(rel_path)) as f:
            return f.read()

    def write_file(self, rel_path: str, content: str):
        full = self._safe_path(rel_path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w") as f:
            f.write(content)

    def apply_replace(self, rel_path: str, old_text: str, new_text: str) -> bool:
        cur = self.read_file(rel_path)
        if old_text not in cur:
            return False
        self.write_file(rel_path, cur.replace(old_text, new_text, 1))
        return True

    def git_diff(self) -> str:
        proc = subprocess.run(
            ["git", "diff"],
            cwd=self.repo_dir,
            capture_output=True,
            text=True,
        )
        return proc.stdout

    def reset(self):
        subprocess.run(["git", "checkout", "--", "."], cwd=self.repo_dir, check=True)
        subprocess.run(["git", "clean", "-fdq"], cwd=self.repo_dir, check=True)

    def run_pytest(self, timeout_s: float = 10.0) -> PytestReport:
        """Run real unittest/pytest verification inside the isolated repo."""
        cmd = [sys.executable, "-m", "unittest", "discover", "-s", ".", "-v"]
        try:
            proc = subprocess.run(
                cmd,
                cwd=self.repo_dir,
                capture_output=True,
                text=True,
                timeout=timeout_s,
            )
        except subprocess.TimeoutExpired:
            return PytestReport(ok=False, passed=0, failed=1, returncode=-1, output="TimeoutExpired")

        combined = (proc.stdout + "\n" + proc.stderr).strip()
        passed = combined.count(" ... ok")
        failed = combined.count(" ... FAIL") + combined.count(" ... ERROR")
        return PytestReport(
            ok=(proc.returncode == 0 and passed > 0 and failed == 0),
            passed=passed,
            failed=failed,
            returncode=proc.returncode,
            output=combined,
        )

    def cleanup(self):
        shutil.rmtree(self._tmpdir, ignore_errors=True)
