"""
SleepBrain v1.5.0: Concurrent Multi-Process SQLite WAL Skill Store & Zero-Leakage BM25 Retriever.

Key properties:
  - True Multi-Process SQLite WAL-mode concurrency (`store.db`): `RLock` + `busy_timeout=15000`
    + `BEGIN IMMEDIATE` transaction helpers + jittered busy retries + OS `fcntl.flock` Sleep
    coordination (`WorkspaceSleepLock`).
  - Atomic telemetry-preserving version promotions (`promote_skill_version`), atomic
    quarantine + cascade + DriftEvent commits (`quarantine_skill_atomic`), atomic trace/chain
    claiming (`claim_pending_traces`, `claim_chain_traces`) with crash recovery, and catalog
    version tracking (`get_catalog_version`) for live MCP cross-process reload alerts.
  - Strict numeric & SHA-256 metadata sanitization preventing SQLite dynamic-type comment
    injection into `compiled_skills.py`, plus `HardenedASTGate` checks on module export.
  - Pure BM25/TF-IDF `SkillRetriever`: retrieves relevant skills using ONLY task description and
    input schema keys — ZERO hardcoded skill names, ZERO oracle leakage!
"""

import __future__
import ast
import builtins
from dataclasses import dataclass, field
import datetime
try:
    import fcntl
except ImportError:  # pragma: no cover (non-POSIX fallback)
    fcntl = None  # type: ignore
import hashlib
import json
import keyword
import math
import os
import random
import re
import sqlite3
import stat
import tempfile
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Set, Tuple, TypeVar

from sleepbrain.sandbox import HardenedASTGate

_T = TypeVar("_T")


_RESERVED_SKILL_NAMES: Set[str] = (
    set(dir(builtins))
    | set(keyword.kwlist)
    | {
        "solve",
        "fix_repo",
        "re",
        "math",
        "datetime",
        "copy",
        "json",
        "collections",
        "itertools",
        "statistics",
        "ast",
        "typing",
        "sys",
        "os",
        "subprocess",
        "importlib",
        "ctypes",
        "types",
        "inspect",
        "builtins",
        "eval",
        "exec",
        "compile",
        "open",
        "getattr",
        "setattr",
        "delattr",
        "hasattr",
        "globals",
        "locals",
        "vars",
        "dir",
        "synthesized_repo_skills",
    }
)


def validate_skill_name(name: str) -> str:
    """Validate that a skill name is a safe, non-colliding Python identifier."""
    if not isinstance(name, str) or not re.match(r"^[a-zA-Z][a-zA-Z0-9_]{0,127}$", name):
        raise ValueError(
            f"Invalid skill_name {name!r}: must match ^[a-zA-Z][a-zA-Z0-9_]{{0,127}}$"
        )
    if (
        name.startswith("_")
        or name.startswith("sleepbrain_")
        or name in _RESERVED_SKILL_NAMES
    ):
        raise ValueError(f"Reserved or unsafe skill_name: {name!r}")
    return name


def _utc_now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def _strict_int(val: Any, field_name: str, min_val: Optional[int] = None) -> int:
    if isinstance(val, bool):
        raise ValueError(f"`{field_name}` must be int, not bool")
    if isinstance(val, int):
        iv = val
    elif isinstance(val, str) and re.match(r"^-?\d+$", val.strip()):
        iv = int(val.strip())
    else:
        raise ValueError(f"`{field_name}` must be integer, got {val!r}")
    if iv < -(1 << 62) or iv > (1 << 62):
        raise ValueError(f"`{field_name}` out of 64-bit SQLite integer bounds")
    if min_val is not None and iv < min_val:
        raise ValueError(f"`{field_name}` must be >= {min_val}")
    return iv


def _strict_float(val: Any, field_name: str, min_val: Optional[float] = None) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        if isinstance(val, str):
            fv = float(val.strip())
        else:
            raise ValueError(f"`{field_name}` must be finite number, got {val!r}")
    else:
        fv = float(val)
    if not math.isfinite(fv):
        raise ValueError(f"`{field_name}` must be finite, got {val!r}")
    if min_val is not None and fv < min_val:
        raise ValueError(f"`{field_name}` must be >= {min_val}")
    return fv


def _clean_sha256_hex(raw: str, source_code: str) -> str:
    if isinstance(raw, str) and re.match(r"^[0-9a-f]{16,64}$", raw):
        return raw
    return hashlib.sha256(source_code.encode("utf-8")).hexdigest()[:16]


class WorkspaceSleepLock:
    """
    Cross-process advisory OS file lock (`fcntl.flock`) coordinating Sleep/Watch
    consolidation without blocking Wake skill reads/executions.
    """

    def __init__(self, workspace_dir: Optional[str], lock_name: str = ".sleep.lock", timeout_s: float = 15.0):
        self.workspace_dir = workspace_dir
        self.lock_name = lock_name
        self.timeout_s = float(timeout_s)
        self._fd: Optional[int] = None
        self.acquired: bool = False

    def acquire(self) -> bool:
        if not self.workspace_dir or self.workspace_dir == ":memory:" or fcntl is None:
            self.acquired = True
            return True
        if (
            not self.lock_name
            or os.path.basename(self.lock_name) != self.lock_name
            or self.lock_name in (".", "..")
        ):
            raise ValueError(f"Invalid lock filename: {self.lock_name!r}")
        os.makedirs(self.workspace_dir, exist_ok=True)
        if os.path.islink(self.workspace_dir):
            raise ValueError(f"Refusing lock inside symlink workspace directory: {self.workspace_dir!r}")
        lock_path = os.path.join(self.workspace_dir, self.lock_name)
        flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
        try:
            fd = os.open(lock_path, flags, 0o600)
        except OSError as e:
            raise ValueError(f"Refusing unsafe or symlink lock path `{lock_path}`: {e}") from e
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode):
                raise ValueError(f"Lock target `{lock_path}` is not a regular file")
            deadline = time.monotonic() + max(0.0, self.timeout_s)
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    self._fd = fd
                    self.acquired = True
                    return True
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        os.close(fd)
                        self.acquired = False
                        return False
                    time.sleep(min(0.025, max(0.002, deadline - time.monotonic())))
        except Exception:
            try:
                os.close(fd)
            except OSError:
                pass
            raise

    def release(self):
        fd = self._fd
        self._fd = None
        self.acquired = False
        if fd is not None:
            try:
                if fcntl is not None:
                    fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
            try:
                os.close(fd)
            except OSError:
                pass

    def __enter__(self) -> "WorkspaceSleepLock":
        if not self.acquire():
            raise TimeoutError(f"Could not acquire Sleep lock `{self.lock_name}` within {self.timeout_s}s")
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.release()


@dataclass
class EvidenceCase:
    input_args: List[Any]
    input_kwargs: Dict[str, Any]
    expected_output: Any
    source: str = "wake"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "input_args": self.input_args,
            "input_kwargs": self.input_kwargs,
            "expected_output": self.expected_output,
            "source": self.source,
        }

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "EvidenceCase":
        return cls(
            input_args=d["input_args"],
            input_kwargs=d.get("input_kwargs", {}),
            expected_output=d["expected_output"],
            source=d.get("source", "wake"),
        )


@dataclass
class SkillRecord:
    name: str
    signature: str
    docstring: str
    source_code: str
    input_schema_keys: List[str] = field(default_factory=list)
    evidence: List[EvidenceCase] = field(default_factory=list)
    output_contract: List[Dict[str, Any]] = field(default_factory=list)
    version: int = 1
    status: str = "active"  # active | quarantined | pruned
    sha256: str = ""
    uses: int = 0
    wins: int = 0
    failures: int = 0
    tokens_saved: int = 0
    ms_saved: float = 0.0
    created_day: int = 1
    last_used_day: int = 1
    is_repo: bool = False
    last_win_tokens: int = 0
    last_win_ms: float = 0.0
    depth: int = 1
    dependencies: List[str] = field(default_factory=list)
    composite_steps: List[Dict[str, Any]] = field(default_factory=list)

    def __post_init__(self):
        if not self.sha256:
            self.sha256 = hashlib.sha256(self.source_code.encode("utf-8")).hexdigest()[:16]


@dataclass
class PendingTraceRecord:
    task_description: str
    wake_code: str
    sample_input: Any
    golden_output: Any
    skill_name: Optional[str] = None
    output_contract: List[Dict[str, Any]] = field(default_factory=list)
    trace_id: Optional[int] = None
    status: str = "pending"


@dataclass
class DriftEventRecord:
    skill_name: str
    day: int
    reason: str
    input_args: List[Any]
    input_kwargs: Dict[str, Any]
    healed_wake_code: Optional[str] = None
    expected_output: Any = None
    has_expected_output: bool = False
    status: str = "pending"
    event_id: Optional[int] = None


@dataclass
class ChainTraceRecord:
    task_description: str
    steps: List[Dict[str, Any]]
    sample_input: Any
    golden_output: Any
    composite_name: Optional[str] = None
    output_contract: List[Dict[str, Any]] = field(default_factory=list)
    day: int = 1
    chain_id: Optional[int] = None
    status: str = "pending"


class SkillStore:
    """Thread-safe & multi-process SQLite (WAL) persistent store for verified Sleep-compiled Python skills."""

    def __init__(self, db_path: str = ":memory:"):
        self.db_path = db_path
        self._lock = threading.RLock()
        if db_path != ":memory:":
            parent = os.path.dirname(os.path.abspath(db_path))
            if parent:
                os.makedirs(parent, exist_ok=True)
        self.conn = sqlite3.connect(db_path, timeout=30.0, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        with self._lock:
            self.conn.execute("PRAGMA busy_timeout=15000;")
            if db_path != ":memory:":
                self._exec_retry("PRAGMA journal_mode=WAL;")
                self._exec_retry("PRAGMA synchronous=NORMAL;")
            self._run_tx(self._init_schema, immediate=True)

    def _exec_retry(self, sql: str, params: Tuple[Any, ...] = ()):
        for attempt in range(12):
            try:
                return self.conn.execute(sql, params)
            except sqlite3.OperationalError as e:
                msg = str(e).lower()
                if ("locked" in msg or "busy" in msg) and attempt < 11:
                    time.sleep(0.005 * (1.4 ** attempt) + random.uniform(0.0, 0.01))
                    continue
                raise

    def _run_tx(self, fn: Callable[[], _T], immediate: bool = True) -> _T:
        with self._lock:
            for attempt in range(14):
                started_tx = False
                try:
                    if not self.conn.in_transaction:
                        self.conn.execute("BEGIN IMMEDIATE" if immediate else "BEGIN")
                        started_tx = True
                    res = fn()
                    self.conn.commit()
                    return res
                except sqlite3.OperationalError as e:
                    if self.conn.in_transaction or started_tx:
                        try:
                            self.conn.rollback()
                        except sqlite3.Error:
                            pass
                    msg = str(e).lower()
                    if ("locked" in msg or "busy" in msg) and attempt < 13:
                        time.sleep(0.005 * (1.4 ** attempt) + random.uniform(0.0, 0.015))
                        continue
                    raise
                except Exception:
                    if self.conn.in_transaction or started_tx:
                        try:
                            self.conn.rollback()
                        except sqlite3.Error:
                            pass
                    raise
            raise RuntimeError("Transaction retry budget exhausted")  # pragma: no cover

    def _bump_catalog_version_in_tx(self) -> int:
        row = self.conn.execute(
            "SELECT value FROM engine_state WHERE key = 'catalog_version'"
        ).fetchone()
        cur = 0
        if row is not None:
            try:
                cur = int(row["value"])
            except (TypeError, ValueError):
                cur = 0
        nxt = cur + 1
        self.conn.execute(
            """
            INSERT INTO engine_state (key, value) VALUES ('catalog_version', ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (str(nxt),),
        )
        return nxt

    def _init_schema(self):
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS skills (
                name TEXT PRIMARY KEY,
                version INTEGER NOT NULL,
                sha256 TEXT NOT NULL,
                signature TEXT NOT NULL,
                docstring TEXT NOT NULL,
                source_code TEXT NOT NULL,
                input_schema_keys TEXT NOT NULL,
                evidence TEXT NOT NULL,
                output_contract TEXT NOT NULL DEFAULT '[]',
                status TEXT NOT NULL,
                uses INTEGER NOT NULL DEFAULT 0,
                wins INTEGER NOT NULL DEFAULT 0,
                failures INTEGER NOT NULL DEFAULT 0,
                tokens_saved INTEGER NOT NULL DEFAULT 0,
                ms_saved REAL NOT NULL DEFAULT 0.0,
                created_day INTEGER NOT NULL DEFAULT 1,
                last_used_day INTEGER NOT NULL DEFAULT 1,
                is_repo INTEGER NOT NULL DEFAULT 0,
                last_win_tokens INTEGER NOT NULL DEFAULT 0,
                last_win_ms REAL NOT NULL DEFAULT 0.0,
                depth INTEGER NOT NULL DEFAULT 1,
                dependencies TEXT NOT NULL DEFAULT '[]',
                composite_steps TEXT NOT NULL DEFAULT '[]'
            )
            """
        )
        cols = {
            r["name"]
            for r in self.conn.execute("PRAGMA table_info(skills)").fetchall()
        }
        if "output_contract" not in cols:
            self.conn.execute(
                "ALTER TABLE skills ADD COLUMN output_contract TEXT NOT NULL DEFAULT '[]'"
            )
        if "is_repo" not in cols:
            self.conn.execute(
                "ALTER TABLE skills ADD COLUMN is_repo INTEGER NOT NULL DEFAULT 0"
            )
        if "last_win_tokens" not in cols:
            self.conn.execute(
                "ALTER TABLE skills ADD COLUMN last_win_tokens INTEGER NOT NULL DEFAULT 0"
            )
        if "last_win_ms" not in cols:
            self.conn.execute(
                "ALTER TABLE skills ADD COLUMN last_win_ms REAL NOT NULL DEFAULT 0.0"
            )
        if "depth" not in cols:
            self.conn.execute(
                "ALTER TABLE skills ADD COLUMN depth INTEGER NOT NULL DEFAULT 1"
            )
        if "dependencies" not in cols:
            self.conn.execute(
                "ALTER TABLE skills ADD COLUMN dependencies TEXT NOT NULL DEFAULT '[]'"
            )
        if "composite_steps" not in cols:
            self.conn.execute(
                "ALTER TABLE skills ADD COLUMN composite_steps TEXT NOT NULL DEFAULT '[]'"
            )

        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS pending_traces (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_description TEXT NOT NULL,
                wake_code TEXT NOT NULL,
                sample_input TEXT NOT NULL,
                golden_output TEXT NOT NULL,
                skill_name TEXT,
                output_contract TEXT NOT NULL DEFAULT '[]',
                status TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT NOT NULL
            )
            """
        )
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS drift_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                skill_name TEXT NOT NULL,
                day INTEGER NOT NULL,
                reason TEXT NOT NULL,
                input_args TEXT NOT NULL,
                input_kwargs TEXT NOT NULL,
                healed_wake_code TEXT,
                expected_output TEXT,
                has_expected_output INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT NOT NULL
            )
            """
        )
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS execution_chains (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_description TEXT NOT NULL,
                steps_json TEXT NOT NULL,
                sample_input TEXT NOT NULL,
                golden_output TEXT NOT NULL,
                composite_name TEXT,
                output_contract TEXT NOT NULL DEFAULT '[]',
                day INTEGER NOT NULL DEFAULT 1,
                status TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT NOT NULL
            )
            """
        )
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS morning_diffs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                day INTEGER NOT NULL,
                diff_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS engine_state (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
            """
        )

    def close(self):
        with self._lock:
            self.conn.close()

    def get_engine_state(self, key: str, default: Optional[str] = None) -> Optional[str]:
        def _op():
            row = self.conn.execute(
                "SELECT value FROM engine_state WHERE key = ?",
                (key,),
            ).fetchone()
            return row["value"] if row is not None else default

        return self._run_tx(_op, immediate=False)

    def set_engine_state(self, key: str, value: str):
        def _op():
            self.conn.execute(
                """
                INSERT INTO engine_state (key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (str(key), str(value)),
            )

        self._run_tx(_op, immediate=True)

    def get_catalog_version(self) -> int:
        raw = self.get_engine_state("catalog_version", "0")
        try:
            return max(0, int(raw or "0"))
        except (TypeError, ValueError):
            return 0

    def get_current_day(self, default: int = 1) -> int:
        def _op():
            row = self.conn.execute(
                "SELECT value FROM engine_state WHERE key = 'current_day'"
            ).fetchone()
            if row is None:
                return default
            try:
                return max(1, int(row["value"]))
            except (TypeError, ValueError):
                return default

        return self._run_tx(_op, immediate=False)

    def set_current_day(self, day: int, monotonic: bool = False):
        eff = max(1, _strict_int(day, "day"))

        def _op():
            if monotonic:
                row = self.conn.execute(
                    "SELECT value FROM engine_state WHERE key = 'current_day'"
                ).fetchone()
                if row is not None:
                    try:
                        prev = max(1, int(row["value"]))
                        if eff < prev:
                            return
                    except (TypeError, ValueError):
                        pass
            self.conn.execute(
                """
                INSERT INTO engine_state (key, value) VALUES ('current_day', ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (str(eff),),
            )

        self._run_tx(_op, immediate=True)

    @staticmethod
    def _sanitize_skill_fields(skill: SkillRecord) -> Tuple[Any, ...]:
        validate_skill_name(skill.name)
        version = _strict_int(skill.version, "version", min_val=1)
        uses = _strict_int(skill.uses, "uses", min_val=0)
        wins = _strict_int(skill.wins, "wins", min_val=0)
        failures = _strict_int(skill.failures, "failures", min_val=0)
        tokens_saved = _strict_int(skill.tokens_saved, "tokens_saved", min_val=0)
        ms_saved = _strict_float(skill.ms_saved, "ms_saved", min_val=0.0)
        created_day = _strict_int(skill.created_day, "created_day", min_val=1)
        last_used_day = _strict_int(skill.last_used_day, "last_used_day", min_val=1)
        last_win_tokens = _strict_int(skill.last_win_tokens, "last_win_tokens", min_val=0)
        last_win_ms = _strict_float(skill.last_win_ms, "last_win_ms", min_val=0.0)
        depth = _strict_int(skill.depth, "depth", min_val=1)
        if skill.status not in ("active", "quarantined", "pruned"):
            raise ValueError(f"Invalid skill status: {skill.status!r}")
        deps: List[str] = []
        for d in (skill.dependencies or []):
            if not isinstance(d, str):
                raise ValueError("Dependency name must be string")
            validate_skill_name(d)
            deps.append(d)
        sha = hashlib.sha256(skill.source_code.encode("utf-8")).hexdigest()[:16]
        skill.sha256 = sha
        return (
            skill.name,
            version,
            sha,
            str(skill.signature),
            str(skill.docstring),
            str(skill.source_code),
            json.dumps(list(skill.input_schema_keys)),
            json.dumps([e.to_dict() for e in skill.evidence]),
            json.dumps(list(skill.output_contract or [])),
            skill.status,
            uses,
            wins,
            failures,
            tokens_saved,
            ms_saved,
            created_day,
            last_used_day,
            1 if skill.is_repo else 0,
            last_win_tokens,
            last_win_ms,
            depth,
            json.dumps(deps),
            json.dumps(list(skill.composite_steps or [])),
        )

    def upsert(self, skill: SkillRecord):
        params = self._sanitize_skill_fields(skill)

        def _op():
            self.conn.execute(
                """
                INSERT INTO skills (
                    name, version, sha256, signature, docstring, source_code,
                    input_schema_keys, evidence, output_contract, status,
                    uses, wins, failures, tokens_saved, ms_saved,
                    created_day, last_used_day, is_repo, last_win_tokens, last_win_ms,
                    depth, dependencies, composite_steps
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(name) DO UPDATE SET
                    version=excluded.version,
                    sha256=excluded.sha256,
                    signature=excluded.signature,
                    docstring=excluded.docstring,
                    source_code=excluded.source_code,
                    input_schema_keys=excluded.input_schema_keys,
                    evidence=excluded.evidence,
                    output_contract=excluded.output_contract,
                    status=excluded.status,
                    uses=excluded.uses,
                    wins=excluded.wins,
                    failures=excluded.failures,
                    tokens_saved=excluded.tokens_saved,
                    ms_saved=excluded.ms_saved,
                    last_used_day=MAX(skills.last_used_day, excluded.last_used_day),
                    is_repo=excluded.is_repo,
                    last_win_tokens=excluded.last_win_tokens,
                    last_win_ms=excluded.last_win_ms,
                    depth=excluded.depth,
                    dependencies=excluded.dependencies,
                    composite_steps=excluded.composite_steps
                """,
                params,
            )
            self._bump_catalog_version_in_tx()

        self._run_tx(_op, immediate=True)

    def promote_skill_version(
        self,
        skill: SkillRecord,
        expected_old_version: Optional[int] = None,
        forbid_if_quarantined: bool = False,
        expected_active_deps: Optional[Dict[str, int]] = None,
    ) -> Tuple[bool, str]:
        """
        Atomically promote an updated/healed skill while preserving concurrent Wake
        telemetry (`uses`, `wins`, `failures`, `tokens_saved`, `ms_saved`, `last_used_day`)
        and guarding against stale version, dependency quarantine, or concurrent mutation.
        """
        self._sanitize_skill_fields(skill)

        def _op() -> Tuple[bool, str]:
            if expected_active_deps:
                for dep_name, exp_ver in expected_active_deps.items():
                    drow = self.conn.execute(
                        "SELECT status, version FROM skills WHERE name = ?",
                        (dep_name,),
                    ).fetchone()
                    if (
                        drow is None
                        or drow["status"] != "active"
                        or _strict_int(drow["version"], "version", min_val=1) != exp_ver
                    ):
                        return (
                            False,
                            f"Dependency `{dep_name}` changed or was quarantined concurrently",
                        )
            row = self.conn.execute(
                "SELECT * FROM skills WHERE name = ?",
                (skill.name,),
            ).fetchone()
            if row is not None:
                cur_status = row["status"]
                cur_ver = _strict_int(row["version"], "version", min_val=1)
                if forbid_if_quarantined and cur_status == "quarantined":
                    return False, f"Skill `{skill.name}` was quarantined concurrently"
                if expected_old_version is not None and cur_ver != expected_old_version:
                    return False, f"Skill `{skill.name}` version changed concurrently ({cur_ver} != {expected_old_version})"
                skill.uses = max(_strict_int(row["uses"], "uses", 0), _strict_int(skill.uses, "uses", 0))
                skill.wins = max(_strict_int(row["wins"], "wins", 0), _strict_int(skill.wins, "wins", 0))
                skill.failures = max(_strict_int(row["failures"], "failures", 0), _strict_int(skill.failures, "failures", 0))
                skill.tokens_saved = max(_strict_int(row["tokens_saved"], "tokens_saved", 0), _strict_int(skill.tokens_saved, "tokens_saved", 0))
                skill.ms_saved = max(_strict_float(row["ms_saved"], "ms_saved", 0.0), _strict_float(skill.ms_saved, "ms_saved", 0.0))
                skill.created_day = min(_strict_int(row["created_day"], "created_day", 1), _strict_int(skill.created_day, "created_day", 1))
                skill.last_used_day = max(_strict_int(row["last_used_day"], "last_used_day", 1), _strict_int(skill.last_used_day, "last_used_day", 1))
                skill.version = max(cur_ver + 1, _strict_int(skill.version, "version", 1))

            params = self._sanitize_skill_fields(skill)
            self.conn.execute(
                """
                INSERT INTO skills (
                    name, version, sha256, signature, docstring, source_code,
                    input_schema_keys, evidence, output_contract, status,
                    uses, wins, failures, tokens_saved, ms_saved,
                    created_day, last_used_day, is_repo, last_win_tokens, last_win_ms,
                    depth, dependencies, composite_steps
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(name) DO UPDATE SET
                    version=excluded.version,
                    sha256=excluded.sha256,
                    signature=excluded.signature,
                    docstring=excluded.docstring,
                    source_code=excluded.source_code,
                    input_schema_keys=excluded.input_schema_keys,
                    evidence=excluded.evidence,
                    output_contract=excluded.output_contract,
                    status=excluded.status,
                    uses=excluded.uses,
                    wins=excluded.wins,
                    failures=excluded.failures,
                    tokens_saved=excluded.tokens_saved,
                    ms_saved=excluded.ms_saved,
                    last_used_day=MAX(skills.last_used_day, excluded.last_used_day),
                    is_repo=excluded.is_repo,
                    last_win_tokens=excluded.last_win_tokens,
                    last_win_ms=excluded.last_win_ms,
                    depth=excluded.depth,
                    dependencies=excluded.dependencies,
                    composite_steps=excluded.composite_steps
                """,
                params,
            )
            self._bump_catalog_version_in_tx()
            return True, "promoted"

        return self._run_tx(_op, immediate=True)

    def commit_skill_batch(
        self,
        items: List[Tuple[SkillRecord, Optional[int], bool, str]],
    ) -> Tuple[List[str], List[str]]:
        """
        Atomically commit a whole verified Skill Pack batch inside one `BEGIN IMMEDIATE`
        transaction: validates every concurrent version/quarantine guard before any row
        is mutated, preventing partial commits.
        """
        for rec, _, _, _ in items:
            self._sanitize_skill_fields(rec)

        def _op() -> Tuple[List[str], List[str]]:
            prepared: List[Tuple[tuple, str, str]] = []
            for rec, expected_old_version, forbid_if_quarantined, action in items:
                row = self.conn.execute(
                    "SELECT * FROM skills WHERE name = ?",
                    (rec.name,),
                ).fetchone()
                if row is None:
                    if expected_old_version is not None:
                        raise ValueError(f"Concurrent conflict committing `{rec.name}`: expected v{expected_old_version}, missing")
                else:
                    cur_status = row["status"]
                    cur_ver = _strict_int(row["version"], "version", min_val=1)
                    if expected_old_version is None:
                        raise ValueError(f"Concurrent conflict committing `{rec.name}`: already exists concurrently")
                    if forbid_if_quarantined and cur_status == "quarantined":
                        raise ValueError(f"Concurrent conflict committing `{rec.name}`: quarantined concurrently")
                    if cur_ver != expected_old_version:
                        raise ValueError(
                            f"Concurrent conflict committing `{rec.name}`: version changed ({cur_ver} != {expected_old_version})"
                        )
                    rec.uses = max(_strict_int(row["uses"], "uses", 0), _strict_int(rec.uses, "uses", 0))
                    rec.wins = max(_strict_int(row["wins"], "wins", 0), _strict_int(rec.wins, "wins", 0))
                    rec.failures = max(_strict_int(row["failures"], "failures", 0), _strict_int(rec.failures, "failures", 0))
                    rec.tokens_saved = max(_strict_int(row["tokens_saved"], "tokens_saved", 0), _strict_int(rec.tokens_saved, "tokens_saved", 0))
                    rec.ms_saved = max(_strict_float(row["ms_saved"], "ms_saved", 0.0), _strict_float(rec.ms_saved, "ms_saved", 0.0))
                    rec.created_day = min(_strict_int(row["created_day"], "created_day", 1), _strict_int(rec.created_day, "created_day", 1))
                    rec.last_used_day = max(_strict_int(row["last_used_day"], "last_used_day", 1), _strict_int(rec.last_used_day, "last_used_day", 1))
                    rec.version = max(cur_ver + 1, _strict_int(rec.version, "version", 1))
                prepared.append((self._sanitize_skill_fields(rec), rec.name, action))

            imported_names: List[str] = []
            upgraded_names: List[str] = []
            for params, rname, action in prepared:
                self.conn.execute(
                    """
                    INSERT INTO skills (
                        name, version, sha256, signature, docstring, source_code,
                        input_schema_keys, evidence, output_contract, status,
                        uses, wins, failures, tokens_saved, ms_saved,
                        created_day, last_used_day, is_repo, last_win_tokens, last_win_ms,
                        depth, dependencies, composite_steps
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(name) DO UPDATE SET
                        version=excluded.version,
                        sha256=excluded.sha256,
                        signature=excluded.signature,
                        docstring=excluded.docstring,
                        source_code=excluded.source_code,
                        input_schema_keys=excluded.input_schema_keys,
                        evidence=excluded.evidence,
                        output_contract=excluded.output_contract,
                        status=excluded.status,
                        uses=excluded.uses,
                        wins=excluded.wins,
                        failures=excluded.failures,
                        tokens_saved=excluded.tokens_saved,
                        ms_saved=excluded.ms_saved,
                        last_used_day=MAX(skills.last_used_day, excluded.last_used_day),
                        is_repo=excluded.is_repo,
                        last_win_tokens=excluded.last_win_tokens,
                        last_win_ms=excluded.last_win_ms,
                        depth=excluded.depth,
                        dependencies=excluded.dependencies,
                        composite_steps=excluded.composite_steps
                    """,
                    params,
                )
                if action == "upgraded":
                    upgraded_names.append(rname)
                elif action == "imported":
                    imported_names.append(rname)
            if prepared:
                self._bump_catalog_version_in_tx()
            return imported_names, upgraded_names

        return self._run_tx(_op, immediate=True)

    @staticmethod
    def _row_to_skill(row: sqlite3.Row) -> SkillRecord:
        keys = set(row.keys())
        contract_raw = row["output_contract"] if "output_contract" in keys else "[]"
        deps_raw = row["dependencies"] if "dependencies" in keys else "[]"
        steps_raw = row["composite_steps"] if "composite_steps" in keys else "[]"
        src = str(row["source_code"])
        raw_deps = json.loads(deps_raw or "[]")
        safe_deps = [d for d in raw_deps if isinstance(d, str) and re.match(r"^[a-zA-Z0-9_]+$", d)]
        return SkillRecord(
            name=str(row["name"]),
            version=_strict_int(row["version"], "version", min_val=1),
            sha256=_clean_sha256_hex(str(row["sha256"]), src),
            signature=str(row["signature"]),
            docstring=str(row["docstring"]),
            source_code=src,
            input_schema_keys=json.loads(row["input_schema_keys"]),
            evidence=[EvidenceCase.from_dict(x) for x in json.loads(row["evidence"])],
            output_contract=json.loads(contract_raw or "[]"),
            status=str(row["status"]),
            uses=_strict_int(row["uses"], "uses", min_val=0),
            wins=_strict_int(row["wins"], "wins", min_val=0),
            failures=_strict_int(row["failures"], "failures", min_val=0),
            tokens_saved=_strict_int(row["tokens_saved"], "tokens_saved", min_val=0),
            ms_saved=_strict_float(row["ms_saved"], "ms_saved", min_val=0.0),
            created_day=_strict_int(row["created_day"], "created_day", min_val=1),
            last_used_day=_strict_int(row["last_used_day"], "last_used_day", min_val=1),
            is_repo=bool(row["is_repo"]) if "is_repo" in keys else False,
            last_win_tokens=_strict_int(row["last_win_tokens"], "last_win_tokens", min_val=0) if "last_win_tokens" in keys else 0,
            last_win_ms=_strict_float(row["last_win_ms"], "last_win_ms", min_val=0.0) if "last_win_ms" in keys else 0.0,
            depth=_strict_int(row["depth"], "depth", min_val=1) if "depth" in keys else 1,
            dependencies=safe_deps,
            composite_steps=json.loads(steps_raw or "[]"),
        )

    def get(self, name: str) -> Optional[SkillRecord]:
        def _op():
            row = self.conn.execute("SELECT * FROM skills WHERE name = ?", (name,)).fetchone()
            return self._row_to_skill(row) if row else None

        return self._run_tx(_op, immediate=False)

    def _list_skills_in_tx(self, status: Optional[str] = "active") -> List[SkillRecord]:
        if status is None:
            rows = self.conn.execute("SELECT * FROM skills ORDER BY name").fetchall()
        else:
            rows = self.conn.execute(
                "SELECT * FROM skills WHERE status = ? ORDER BY name", (status,)
            ).fetchall()
        return [self._row_to_skill(r) for r in rows]

    def list_skills(self, status: Optional[str] = "active") -> List[SkillRecord]:
        return self._run_tx(lambda: self._list_skills_in_tx(status=status), immediate=False)

    def set_status(self, name: str, status: str):
        if status not in ("active", "quarantined", "pruned"):
            raise ValueError(f"Invalid skill status: {status!r}")

        def _op():
            cur = self.conn.execute("UPDATE skills SET status = ? WHERE name = ?", (status, name))
            if cur.rowcount:
                self._bump_catalog_version_in_tx()

        self._run_tx(_op, immediate=True)

    def record_outcome(
        self,
        name: str,
        won: bool,
        day: int,
        tokens_saved: int = 0,
        ms_saved: float = 0.0,
        expected_version: Optional[int] = None,
    ) -> bool:
        eff_day = max(1, _strict_int(day, "day"))
        eff_tok = _strict_int(tokens_saved, "tokens_saved", min_val=0)
        eff_ms = _strict_float(ms_saved, "ms_saved", min_val=0.0)

        def _op() -> bool:
            row = self.conn.execute(
                "SELECT version, status FROM skills WHERE name = ?",
                (name,),
            ).fetchone()
            if row is None:
                return False
            if expected_version is not None:
                if _strict_int(row["version"], "version", 1) != expected_version:
                    return False
                if won and row["status"] != "active":
                    return False
            lwt = eff_tok if won else 0
            lwm = eff_ms if won else 0.0
            self.conn.execute(
                """
                UPDATE skills
                SET uses = uses + 1,
                    wins = wins + ?,
                    failures = failures + ?,
                    tokens_saved = tokens_saved + ?,
                    ms_saved = ms_saved + ?,
                    last_used_day = MAX(last_used_day, ?),
                    last_win_tokens = ?,
                    last_win_ms = ?
                WHERE name = ?
                """,
                (1 if won else 0, 0 if won else 1, eff_tok, eff_ms, eff_day, lwt, lwm, name),
            )
            return True

        return self._run_tx(_op, immediate=True)

    def revert_last_win_to_failure(self, name: str, day: int) -> bool:
        eff_day = max(1, _strict_int(day, "day"))

        def _op() -> bool:
            row = self.conn.execute(
                "SELECT wins, last_win_tokens, last_win_ms FROM skills WHERE name = ?",
                (name,),
            ).fetchone()
            if row is None or int(row["wins"]) <= 0 or (
                int(row["last_win_tokens"]) <= 0 and float(row["last_win_ms"]) <= 0.0
            ):
                return False
            lwt = int(row["last_win_tokens"])
            lwm = float(row["last_win_ms"])
            self.conn.execute(
                """
                UPDATE skills
                SET wins = MAX(0, wins - 1),
                    failures = failures + 1,
                    tokens_saved = MAX(0, tokens_saved - ?),
                    ms_saved = MAX(0.0, ms_saved - ?),
                    last_win_tokens = 0,
                    last_win_ms = 0.0,
                    last_used_day = MAX(last_used_day, ?)
                WHERE name = ?
                """,
                (lwt, lwm, eff_day, name),
            )
            return True

        return self._run_tx(_op, immediate=True)

    def _list_dependents_in_tx(
        self,
        skill_name: str,
        status: Optional[str] = "active",
        recursive: bool = True,
    ) -> List[SkillRecord]:
        candidates = self._list_skills_in_tx(status=status)
        if not recursive:
            deps = [sk for sk in candidates if skill_name in (sk.dependencies or [])]
            deps.sort(key=lambda s: (s.depth, s.name))
            return deps
        target_set = {skill_name}
        found: Dict[str, SkillRecord] = {}
        changed = True
        while changed:
            changed = False
            for sk in candidates:
                if sk.name in found:
                    continue
                if any(dep in target_set for dep in (sk.dependencies or [])):
                    found[sk.name] = sk
                    target_set.add(sk.name)
                    changed = True
        out = list(found.values())
        out.sort(key=lambda s: (s.depth, s.name))
        return out

    def list_dependents(
        self,
        skill_name: str,
        status: Optional[str] = "active",
        recursive: bool = True,
    ) -> List[SkillRecord]:
        """Return composite skills that directly or transitively depend on `skill_name`."""
        return self._run_tx(
            lambda: self._list_dependents_in_tx(skill_name, status=status, recursive=recursive),
            immediate=False,
        )

    def quarantine_skill_atomic(
        self,
        skill_name: str,
        day: int,
        reason: str,
        input_args: List[Any],
        input_kwargs: Dict[str, Any],
        healed_wake_code: Optional[str] = None,
        expected_output: Any = None,
        has_expected_output: bool = False,
        record_failure_outcome: bool = True,
        revert_last_win: bool = False,
        attach_to_pending_if_unfixed: bool = False,
        expected_version: Optional[int] = None,
    ) -> Tuple[int, List[str], bool]:
        """
        Atomically quarantine `skill_name`, update failure/reverted-win telemetry,
        persist/update `DriftEvent`, and cascade-quarantine active dependent composites
        in a single `BEGIN IMMEDIATE` transaction.
        Returns `(event_id, cascaded_dependents, did_quarantine)`.
        """
        eff_day = max(1, _strict_int(day, "day"))

        def _op() -> Tuple[int, List[str], bool]:
            row = self.conn.execute(
                "SELECT version, status, wins, last_win_tokens, last_win_ms FROM skills WHERE name = ?",
                (skill_name,),
            ).fetchone()
            if row is None:
                return 0, [], False
            if expected_version is not None and _strict_int(row["version"], "version", 1) != expected_version:
                return 0, [], False

            self.conn.execute("UPDATE skills SET status = 'quarantined' WHERE name = ?", (skill_name,))
            reverted = False
            if revert_last_win and int(row["wins"]) > 0 and (
                int(row["last_win_tokens"]) > 0 or float(row["last_win_ms"]) > 0.0
            ):
                lwt = int(row["last_win_tokens"])
                lwm = float(row["last_win_ms"])
                self.conn.execute(
                    """
                    UPDATE skills
                    SET wins = MAX(0, wins - 1),
                        failures = failures + 1,
                        tokens_saved = MAX(0, tokens_saved - ?),
                        ms_saved = MAX(0.0, ms_saved - ?),
                        last_win_tokens = 0,
                        last_win_ms = 0.0,
                        last_used_day = MAX(last_used_day, ?)
                    WHERE name = ?
                    """,
                    (lwt, lwm, eff_day, skill_name),
                )
                reverted = True
            elif record_failure_outcome:
                self.conn.execute(
                    """
                    UPDATE skills
                    SET uses = uses + 1,
                        failures = failures + 1,
                        last_used_day = MAX(last_used_day, ?),
                        last_win_tokens = 0,
                        last_win_ms = 0.0
                    WHERE name = ?
                    """,
                    (eff_day, skill_name),
                )
            elif not reverted:
                pass

            cascaded: List[str] = []
            for dep in self._list_dependents_in_tx(skill_name, status="active", recursive=True):
                self.conn.execute("UPDATE skills SET status = 'quarantined' WHERE name = ?", (dep.name,))
                cascaded.append(dep.name)

            ev_id = 0
            eff_has_exp = bool(has_expected_output or (expected_output is not None))
            if attach_to_pending_if_unfixed and healed_wake_code is not None and eff_has_exp:
                pend_row = self.conn.execute(
                    """
                    SELECT id FROM drift_events
                    WHERE skill_name = ? AND status = 'pending' AND healed_wake_code IS NULL
                    ORDER BY id DESC LIMIT 1
                    """,
                    (skill_name,),
                ).fetchone()
                if pend_row is not None:
                    self.conn.execute(
                        """
                        UPDATE drift_events
                        SET healed_wake_code = ?, expected_output = ?, has_expected_output = 1
                        WHERE id = ?
                        """,
                        (healed_wake_code, json.dumps(expected_output), pend_row["id"]),
                    )
                    ev_id = int(pend_row["id"])

            if ev_id == 0:
                cur = self.conn.execute(
                    """
                    INSERT INTO drift_events (
                        skill_name, day, reason, input_args, input_kwargs,
                        healed_wake_code, expected_output, has_expected_output,
                        status, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)
                    """,
                    (
                        skill_name,
                        eff_day,
                        reason,
                        json.dumps(input_args),
                        json.dumps(input_kwargs or {}),
                        healed_wake_code,
                        json.dumps(expected_output) if eff_has_exp else None,
                        1 if eff_has_exp else 0,
                        _utc_now_iso(),
                    ),
                )
                ev_id = int(cur.lastrowid)

            self._bump_catalog_version_in_tx()
            return ev_id, cascaded, True

        return self._run_tx(_op, immediate=True)

    def prune_stale(self, current_day: int, expiry_days: int = 3, min_uses: int = 2) -> List[str]:
        cur_day = _strict_int(current_day, "current_day")
        exp_days = _strict_int(expiry_days, "expiry_days", min_val=0)
        m_uses = _strict_int(min_uses, "min_uses", min_val=1)

        def _op() -> List[str]:
            pruned: List[str] = []
            all_skills = self._list_skills_in_tx(status=None)
            by_name = {s.name: s for s in all_skills}
            active_sorted = sorted(
                [s for s in all_skills if s.status == "active"],
                key=lambda s: (-s.depth, s.name),
            )
            protected_deps: Set[str] = set()
            roots: List[SkillRecord] = []
            for sk in all_skills:
                if sk.status == "quarantined":
                    roots.append(sk)
                    protected_deps.add(sk.name)

            for sk in active_sorted:
                is_stale = (cur_day - sk.last_used_day) >= exp_days and sk.uses < m_uses
                if not is_stale:
                    roots.append(sk)
                    protected_deps.add(sk.name)

            queue: List[SkillRecord] = list(roots)
            while queue:
                cur_sk = queue.pop(0)
                for dep_name in cur_sk.dependencies or []:
                    if dep_name not in protected_deps:
                        protected_deps.add(dep_name)
                        dep_sk = by_name.get(dep_name)
                        if dep_sk is not None:
                            queue.append(dep_sk)

            for sk in active_sorted:
                is_stale = (cur_day - sk.last_used_day) >= exp_days and sk.uses < m_uses
                if is_stale and sk.name not in protected_deps:
                    self.conn.execute("UPDATE skills SET status = 'pruned' WHERE name = ?", (sk.name,))
                    pruned.append(sk.name)
            if pruned:
                self._bump_catalog_version_in_tx()
            return pruned

        return self._run_tx(_op, immediate=True)

    # ------------------------------------------------------------------
    # Persistent Pending Trace Queue (survives CLI / MCP / Watch restarts)
    # ------------------------------------------------------------------
    def enqueue_pending_trace(
        self,
        task_description: str,
        wake_code: str,
        sample_input: Any,
        golden_output: Any,
        skill_name: Optional[str] = None,
        output_contract: Optional[List[Dict[str, Any]]] = None,
    ) -> int:
        if skill_name is not None:
            validate_skill_name(skill_name)

        def _op() -> int:
            cur = self.conn.execute(
                """
                INSERT INTO pending_traces (
                    task_description, wake_code, sample_input, golden_output,
                    skill_name, output_contract, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'pending', ?)
                """,
                (
                    task_description,
                    wake_code,
                    json.dumps(sample_input),
                    json.dumps(golden_output),
                    skill_name,
                    json.dumps(output_contract or []),
                    _utc_now_iso(),
                ),
            )
            return int(cur.lastrowid)

        return self._run_tx(_op, immediate=True)

    def list_pending_traces(self, status: str = "pending") -> List[PendingTraceRecord]:
        def _op() -> List[PendingTraceRecord]:
            rows = self.conn.execute(
                "SELECT * FROM pending_traces WHERE status = ? ORDER BY id ASC",
                (status,),
            ).fetchall()
            return [
                PendingTraceRecord(
                    trace_id=r["id"],
                    task_description=r["task_description"],
                    wake_code=r["wake_code"],
                    sample_input=json.loads(r["sample_input"]),
                    golden_output=json.loads(r["golden_output"]),
                    skill_name=r["skill_name"],
                    output_contract=json.loads(r["output_contract"] or "[]"),
                    status=r["status"],
                )
                for r in rows
            ]

        return self._run_tx(_op, immediate=False)

    def claim_pending_traces(self, limit: int = 200) -> List[PendingTraceRecord]:
        """Atomically claim `pending` traces into `processing` so concurrent workers never double-compile."""
        eff_limit = max(1, _strict_int(limit, "limit", min_val=1))

        def _op() -> List[PendingTraceRecord]:
            rows = self.conn.execute(
                "SELECT * FROM pending_traces WHERE status = 'pending' ORDER BY id ASC LIMIT ?",
                (eff_limit,),
            ).fetchall()
            if not rows:
                return []
            ids = [int(r["id"]) for r in rows]
            placeholders = ",".join("?" for _ in ids)
            self.conn.execute(
                f"UPDATE pending_traces SET status = 'processing' WHERE id IN ({placeholders})",
                tuple(ids),
            )
            return [
                PendingTraceRecord(
                    trace_id=r["id"],
                    task_description=r["task_description"],
                    wake_code=r["wake_code"],
                    sample_input=json.loads(r["sample_input"]),
                    golden_output=json.loads(r["golden_output"]),
                    skill_name=r["skill_name"],
                    output_contract=json.loads(r["output_contract"] or "[]"),
                    status="processing",
                )
                for r in rows
            ]

        return self._run_tx(_op, immediate=True)

    def mark_trace_status(self, trace_id: int, status: str):
        tid = _strict_int(trace_id, "trace_id")

        def _op():
            self.conn.execute(
                "UPDATE pending_traces SET status = ? WHERE id = ?",
                (status, tid),
            )

        self._run_tx(_op, immediate=True)

    def clear_pending_traces(self):
        def _op():
            self.conn.execute("UPDATE pending_traces SET status = 'consumed' WHERE status = 'pending'")

        self._run_tx(_op, immediate=True)

    def recover_orphaned_claims(self) -> Dict[str, int]:
        """Reset any `processing` trace/chain rows left by a crashed Sleep/Watch worker back to `pending`."""

        def _op() -> Dict[str, int]:
            c1 = self.conn.execute(
                "UPDATE pending_traces SET status = 'pending' WHERE status = 'processing'"
            ).rowcount
            c2 = self.conn.execute(
                "UPDATE execution_chains SET status = 'pending' WHERE status = 'processing'"
            ).rowcount
            return {"traces": int(c1 or 0), "chains": int(c2 or 0)}

        return self._run_tx(_op, immediate=True)

    # ------------------------------------------------------------------
    # Persistent Drift Event Queue (survives CLI / MCP / Watch restarts)
    # ------------------------------------------------------------------
    def enqueue_drift_event(
        self,
        skill_name: str,
        day: int,
        reason: str,
        input_args: List[Any],
        input_kwargs: Dict[str, Any],
        healed_wake_code: Optional[str] = None,
        expected_output: Any = None,
        has_expected_output: bool = False,
    ) -> int:
        eff_day = max(1, _strict_int(day, "day"))

        def _op() -> int:
            cur = self.conn.execute(
                """
                INSERT INTO drift_events (
                    skill_name, day, reason, input_args, input_kwargs,
                    healed_wake_code, expected_output, has_expected_output,
                    status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)
                """,
                (
                    skill_name,
                    eff_day,
                    reason,
                    json.dumps(input_args),
                    json.dumps(input_kwargs or {}),
                    healed_wake_code,
                    json.dumps(expected_output) if has_expected_output else None,
                    1 if has_expected_output else 0,
                    _utc_now_iso(),
                ),
            )
            return int(cur.lastrowid)

        return self._run_tx(_op, immediate=True)

    def attach_drift_fix(
        self,
        skill_name: str,
        fixed_code: str,
        expected_output: Any,
    ) -> bool:
        def _op() -> bool:
            row = self.conn.execute(
                """
                SELECT id FROM drift_events
                WHERE skill_name = ? AND status = 'pending' AND healed_wake_code IS NULL
                ORDER BY id DESC LIMIT 1
                """,
                (skill_name,),
            ).fetchone()
            if row is None:
                row = self.conn.execute(
                    """
                    SELECT id FROM drift_events
                    WHERE skill_name = ? AND status = 'pending'
                    ORDER BY id DESC LIMIT 1
                    """,
                    (skill_name,),
                ).fetchone()
            if row is None:
                return False
            self.conn.execute(
                """
                UPDATE drift_events
                SET healed_wake_code = ?, expected_output = ?, has_expected_output = 1
                WHERE id = ?
                """,
                (fixed_code, json.dumps(expected_output), row["id"]),
            )
            return True

        return self._run_tx(_op, immediate=True)

    def resolve_skill_pending_drift_events(self, skill_name: str, status: str = "resolved"):
        def _op():
            self.conn.execute(
                "UPDATE drift_events SET status = ? WHERE skill_name = ? AND status = 'pending'",
                (status, skill_name),
            )

        self._run_tx(_op, immediate=True)

    def resolve_drift_events_by_ids(self, event_ids: List[int], status: str = "resolved"):
        ids = [_strict_int(eid, "event_id") for eid in event_ids if eid is not None]
        if not ids:
            return

        def _op():
            placeholders = ",".join("?" for _ in ids)
            self.conn.execute(
                f"UPDATE drift_events SET status = ? WHERE id IN ({placeholders}) AND status = 'pending'",
                tuple([status] + ids),
            )

        self._run_tx(_op, immediate=True)

    def list_drift_events(self, status: Optional[str] = "pending") -> List[DriftEventRecord]:
        def _op() -> List[DriftEventRecord]:
            if status is None:
                rows = self.conn.execute("SELECT * FROM drift_events ORDER BY id ASC").fetchall()
            else:
                rows = self.conn.execute(
                    "SELECT * FROM drift_events WHERE status = ? ORDER BY id ASC",
                    (status,),
                ).fetchall()
            out: List[DriftEventRecord] = []
            for r in rows:
                has_exp = bool(r["has_expected_output"])
                exp_val = json.loads(r["expected_output"]) if (has_exp and r["expected_output"] is not None) else None
                out.append(
                    DriftEventRecord(
                        event_id=r["id"],
                        skill_name=r["skill_name"],
                        day=_strict_int(r["day"], "day", 1),
                        reason=r["reason"],
                        input_args=json.loads(r["input_args"]),
                        input_kwargs=json.loads(r["input_kwargs"] or "{}"),
                        healed_wake_code=r["healed_wake_code"],
                        expected_output=exp_val,
                        has_expected_output=has_exp,
                        status=r["status"],
                    )
                )
            return out

        return self._run_tx(_op, immediate=False)

    def resolve_drift_event(self, event_id: int, status: str = "resolved"):
        eid = _strict_int(event_id, "event_id")

        def _op():
            self.conn.execute(
                "UPDATE drift_events SET status = ? WHERE id = ?",
                (status, eid),
            )

        self._run_tx(_op, immediate=True)

    # ------------------------------------------------------------------
    # Persistent Multi-Step Execution Chain Queue (v1.3 Composite Fusion)
    # ------------------------------------------------------------------
    def enqueue_chain_trace(
        self,
        task_description: str,
        steps: List[Dict[str, Any]],
        sample_input: Any,
        golden_output: Any,
        composite_name: Optional[str] = None,
        output_contract: Optional[List[Dict[str, Any]]] = None,
        day: int = 1,
    ) -> int:
        if not isinstance(steps, list) or len(steps) < 2:
            raise ValueError("Chain trace requires at least 2 steps")
        norm_steps: List[Dict[str, Any]] = []
        for idx, st in enumerate(steps):
            if not isinstance(st, dict) or not isinstance(st.get("skill_name"), str):
                raise ValueError(f"Chain step #{idx} must include string `skill_name`")
            validate_skill_name(st["skill_name"])
            raw_kw = st.get("kwargs")
            if raw_kw is not None and not isinstance(raw_kw, dict):
                raise ValueError(f"Chain step #{idx} `kwargs` must be a dict")
            kw = dict(raw_kw or {})
            norm_steps.append({"skill_name": st["skill_name"], "kwargs": kw})
        if composite_name is not None:
            validate_skill_name(composite_name)
        eff_day = max(1, _strict_int(day, "day"))

        def _op() -> int:
            cur = self.conn.execute(
                """
                INSERT INTO execution_chains (
                    task_description, steps_json, sample_input, golden_output,
                    composite_name, output_contract, day, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?)
                """,
                (
                    task_description,
                    json.dumps(norm_steps),
                    json.dumps(sample_input),
                    json.dumps(golden_output),
                    composite_name,
                    json.dumps(output_contract or []),
                    eff_day,
                    _utc_now_iso(),
                ),
            )
            return int(cur.lastrowid)

        return self._run_tx(_op, immediate=True)

    def list_chain_traces(self, status: Optional[str] = "pending") -> List[ChainTraceRecord]:
        def _op() -> List[ChainTraceRecord]:
            if status is None:
                rows = self.conn.execute("SELECT * FROM execution_chains ORDER BY id ASC").fetchall()
            else:
                rows = self.conn.execute(
                    "SELECT * FROM execution_chains WHERE status = ? ORDER BY id ASC",
                    (status,),
                ).fetchall()
            return [
                ChainTraceRecord(
                    chain_id=r["id"],
                    task_description=r["task_description"],
                    steps=json.loads(r["steps_json"]),
                    sample_input=json.loads(r["sample_input"]),
                    golden_output=json.loads(r["golden_output"]),
                    composite_name=r["composite_name"],
                    output_contract=json.loads(r["output_contract"] or "[]"),
                    day=_strict_int(r["day"], "day", 1),
                    status=r["status"],
                )
                for r in rows
            ]

        return self._run_tx(_op, immediate=False)

    def claim_chain_traces(self, limit: int = 200) -> List[ChainTraceRecord]:
        """Atomically claim `pending` execution chains into `processing`."""
        eff_limit = max(1, _strict_int(limit, "limit", min_val=1))

        def _op() -> List[ChainTraceRecord]:
            rows = self.conn.execute(
                "SELECT * FROM execution_chains WHERE status = 'pending' ORDER BY id ASC LIMIT ?",
                (eff_limit,),
            ).fetchall()
            if not rows:
                return []
            ids = [int(r["id"]) for r in rows]
            placeholders = ",".join("?" for _ in ids)
            self.conn.execute(
                f"UPDATE execution_chains SET status = 'processing' WHERE id IN ({placeholders})",
                tuple(ids),
            )
            return [
                ChainTraceRecord(
                    chain_id=r["id"],
                    task_description=r["task_description"],
                    steps=json.loads(r["steps_json"]),
                    sample_input=json.loads(r["sample_input"]),
                    golden_output=json.loads(r["golden_output"]),
                    composite_name=r["composite_name"],
                    output_contract=json.loads(r["output_contract"] or "[]"),
                    day=_strict_int(r["day"], "day", 1),
                    status="processing",
                )
                for r in rows
            ]

        return self._run_tx(_op, immediate=True)

    def mark_chain_status(self, chain_id: int, status: str):
        cid = _strict_int(chain_id, "chain_id")

        def _op():
            self.conn.execute(
                "UPDATE execution_chains SET status = ? WHERE id = ?",
                (status, cid),
            )

        self._run_tx(_op, immediate=True)

    # ------------------------------------------------------------------
    # Persistent Morning Diffs & Atomic Cross-Table Snapshots
    # ------------------------------------------------------------------
    def save_morning_diff(self, day: int, diff_dict: Dict[str, Any]):
        eff_day = _strict_int(day, "day")

        def _op():
            self.conn.execute(
                "INSERT INTO morning_diffs (day, diff_json, created_at) VALUES (?, ?, ?)",
                (eff_day, json.dumps(diff_dict), _utc_now_iso()),
            )

        self._run_tx(_op, immediate=True)

    def get_latest_morning_diff(self) -> Optional[Dict[str, Any]]:
        def _op() -> Optional[Dict[str, Any]]:
            row = self.conn.execute(
                "SELECT diff_json FROM morning_diffs ORDER BY id DESC LIMIT 1"
            ).fetchone()
            return json.loads(row["diff_json"]) if row else None

        return self._run_tx(_op, immediate=False)

    def get_work_summary(self) -> Dict[str, int]:
        """Single consistent read-transaction count of queued Wake/Drift/crashed work for Watch daemon polling."""

        def _op() -> Dict[str, int]:
            p_tr = self.conn.execute(
                "SELECT COUNT(*) AS c FROM pending_traces WHERE status = 'pending'"
            ).fetchone()["c"]
            proc_tr = self.conn.execute(
                "SELECT COUNT(*) AS c FROM pending_traces WHERE status = 'processing'"
            ).fetchone()["c"]
            p_ch = self.conn.execute(
                "SELECT COUNT(*) AS c FROM execution_chains WHERE status = 'pending'"
            ).fetchone()["c"]
            proc_ch = self.conn.execute(
                "SELECT COUNT(*) AS c FROM execution_chains WHERE status = 'processing'"
            ).fetchone()["c"]
            p_dr = self.conn.execute(
                "SELECT COUNT(*) AS c FROM drift_events WHERE status = 'pending'"
            ).fetchone()["c"]
            r_dr = self.conn.execute(
                """
                SELECT COUNT(*) AS c FROM drift_events
                WHERE status = 'pending' AND healed_wake_code IS NOT NULL AND has_expected_output = 1
                """
            ).fetchone()["c"]
            cat_row = self.conn.execute(
                "SELECT value FROM engine_state WHERE key = 'catalog_version'"
            ).fetchone()
            cat_v = int(cat_row["value"]) if cat_row and str(cat_row["value"]).isdigit() else 0
            return {
                "pending_traces": int(p_tr),
                "processing_traces": int(proc_tr),
                "pending_chains": int(p_ch),
                "processing_chains": int(proc_ch),
                "pending_drift_events": int(p_dr),
                "ready_drift_fixes": int(r_dr),
                "catalog_version": cat_v,
            }

        return self._run_tx(_op, immediate=False)

    def read_mcp_snapshot(self) -> Dict[str, Any]:
        """Consistent cross-table snapshot for MCP stats, morning_diff, and Watch observability."""

        def _op() -> Dict[str, Any]:
            all_skills = self._list_skills_in_tx(status=None)
            day_row = self.conn.execute(
                "SELECT value FROM engine_state WHERE key = 'current_day'"
            ).fetchone()
            cur_day = max(1, int(day_row["value"])) if day_row and str(day_row["value"]).isdigit() else 1
            cat_row = self.conn.execute(
                "SELECT value FROM engine_state WHERE key = 'catalog_version'"
            ).fetchone()
            cat_v = int(cat_row["value"]) if cat_row and str(cat_row["value"]).isdigit() else 0
            p_tr = self.conn.execute(
                "SELECT COUNT(*) AS c FROM pending_traces WHERE status = 'pending'"
            ).fetchone()["c"]
            p_ch = self.conn.execute(
                "SELECT COUNT(*) AS c FROM execution_chains WHERE status = 'pending'"
            ).fetchone()["c"]
            p_dr = self.conn.execute(
                "SELECT COUNT(*) AS c FROM drift_events WHERE status = 'pending'"
            ).fetchone()["c"]
            diff_row = self.conn.execute(
                "SELECT diff_json FROM morning_diffs ORDER BY id DESC LIMIT 1"
            ).fetchone()
            last_diff = json.loads(diff_row["diff_json"]) if diff_row else None
            return {
                "current_day": cur_day,
                "catalog_version": cat_v,
                "pending_traces": int(p_tr),
                "pending_chains": int(p_ch),
                "pending_drift_events": int(p_dr),
                "last_diff": last_diff,
                "skills": all_skills,
            }

        return self._run_tx(_op, immediate=False)

    def combined_source(self, status: str = "active") -> str:
        parts = [sk.source_code.rstrip() for sk in self.list_skills(status=status)]
        return "\n\n".join(parts)

    def export_python_module(self, path: str, status: str = "active"):
        parent = os.path.dirname(os.path.abspath(path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        lock_ctx = (
            WorkspaceSleepLock(parent, lock_name=".compiled_skills.lock", timeout_s=10.0)
            if self.db_path != ":memory:" and parent
            else WorkspaceSleepLock(None)
        )
        with lock_ctx:
            skills = sorted(
                self.list_skills(status=status),
                key=lambda s: (s.depth, s.name),
            )
            future_lines: List[str] = []
            seen_future: Set[str] = set()
            skill_blocks: List[str] = []

            for sk in skills:
                extra = {"ast", "typing", "synthesized_repo_skills"} if sk.is_repo else None
                ok_ast, reason_ast = HardenedASTGate.check(sk.source_code, extra_allowed_imports=extra)
                safe_name = re.sub(r"[^a-zA-Z0-9_]", "_", str(sk.name))
                if not ok_ast:
                    skill_blocks.append(f"# Skipped unsafe skill {safe_name}: {re.sub(r'[\r\n]+', ' ', reason_ast)}")
                    skill_blocks.append("")
                    continue

                try:
                    sk_tree = ast.parse(sk.source_code)
                except SyntaxError as se:
                    skill_blocks.append(f"# Skipped unparseable skill {safe_name}: {re.sub(r'[\r\n]+', ' ', str(se))}")
                    skill_blocks.append("")
                    continue

                future_nodes: List[ast.ImportFrom] = []
                non_future_nodes: List[ast.stmt] = []
                future_line_spans: Set[int] = set()
                bad_future = False
                for node in sk_tree.body:
                    if isinstance(node, ast.ImportFrom) and node.module == "__future__":
                        if not all(al.name in __future__.all_feature_names for al in node.names):
                            bad_future = True
                            break
                        future_nodes.append(node)
                        start_l = getattr(node, "lineno", 0)
                        end_l = getattr(node, "end_lineno", start_l) or start_l
                        future_line_spans.update(range(start_l, end_l + 1))
                    else:
                        non_future_nodes.append(node)

                if bad_future:
                    skill_blocks.append(f"# Skipped skill {safe_name}: invalid __future__ feature")
                    skill_blocks.append("")
                    continue

                for fnode in future_nodes:
                    f_stmt = ast.unparse(fnode).strip()
                    if f_stmt not in seen_future:
                        seen_future.add(f_stmt)
                        future_lines.append(f_stmt)

                shared_future_line = any(
                    not future_line_spans.isdisjoint(
                        range(getattr(n, "lineno", 0), (getattr(n, "end_lineno", getattr(n, "lineno", 0)) or 0) + 1)
                    )
                    for n in non_future_nodes
                )
                if shared_future_line:
                    body_text = ast.unparse(ast.Module(body=non_future_nodes, type_ignores=[]))
                else:
                    raw_lines = sk.source_code.rstrip().splitlines()
                    body_lines = [ln for idx, ln in enumerate(raw_lines, start=1) if idx not in future_line_spans]
                    body_text = "\n".join(body_lines)

                dep_list = [re.sub(r"[^a-zA-Z0-9_]", "_", str(d)) for d in (sk.dependencies or [])]
                dep_tag = f", deps={dep_list}" if dep_list else ""
                sha_clean = _clean_sha256_hex(sk.sha256, sk.source_code)
                ver_i = _strict_int(sk.version, "version", 1)
                dep_i = _strict_int(sk.depth, "depth", 1)
                use_i = _strict_int(sk.uses, "uses", 0)
                win_i = _strict_int(sk.wins, "wins", 0)

                skill_blocks.append(
                    f"# Skill: {safe_name} v{ver_i} (depth={dep_i}{dep_tag}, sha256={sha_clean}, uses={use_i}, wins={win_i})"
                )
                skill_blocks.append(body_text)
                skill_blocks.append("")

            lines = [
                '"""Auto-compiled & verified Python skills exported by SleepBrain v1.5 SkillStore."""',
                "",
            ]
            if future_lines:
                lines.extend(future_lines)
                lines.append("")
            lines.extend([
                "import ast",
                "import collections",
                "import copy",
                "import datetime",
                "import itertools",
                "import json",
                "import math",
                "import re",
                "import statistics",
                "import typing",
                "",
            ])
            lines.extend(skill_blocks)

            fd, tmp_path = tempfile.mkstemp(prefix=".compiled_skills_", suffix=".py", dir=parent or ".")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    f.write("\n".join(lines))
                os.replace(tmp_path, path)
            except Exception:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
                raise


def _tokenize(text: str) -> List[str]:
    """Split identifiers (snake_case / camelCase / punctuation) into lowercase lexical tokens."""
    expanded = re.sub(r"([a-z])([A-Z])", r"\1 \2", text)
    raw_tokens = re.findall(r"[a-z0-9]+", expanded.lower())
    out = []
    for tok in raw_tokens:
        if len(tok) > 3 and tok.endswith("s") and not tok.endswith("ss"):
            out.append(tok[:-1])
        else:
            out.append(tok)
    return out


class SkillRetriever:
    """
    Pure BM25 retriever over active skills in SkillStore.
    Uses ONLY task description + input schema keys — ZERO hardcoded skill names,
    ZERO access to ground-truth outputs.
    """

    @staticmethod
    def _doc_tokens(skill: SkillRecord) -> List[str]:
        dep_txt = " ".join(skill.dependencies or [])
        blob = f"{skill.name} {skill.name} {skill.signature} {skill.docstring} {' '.join(skill.input_schema_keys)} {dep_txt}"
        return _tokenize(blob)

    @classmethod
    def retrieve(
        cls,
        store: SkillStore,
        task_description: str,
        input_schema_keys: Optional[List[str]] = None,
        top_k: int = 3,
        k1: float = 1.5,
        b: float = 0.75,
    ) -> List[Tuple[SkillRecord, float]]:
        if top_k <= 0:
            return []
        skills = store.list_skills(status="active")
        if not skills:
            return []

        query_blob = task_description + " " + " ".join(input_schema_keys or [])
        q_tokens = _tokenize(query_blob)
        if not q_tokens:
            return [(s, 0.0) for s in skills[:top_k]]

        docs = [cls._doc_tokens(s) for s in skills]
        n_docs = len(docs)
        avgdl = sum(len(d) for d in docs) / max(1, n_docs)

        df: Dict[str, int] = {}
        for d in docs:
            for term in set(d):
                df[term] = df.get(term, 0) + 1

        scored: List[Tuple[SkillRecord, float]] = []
        for skill, doc in zip(skills, docs):
            dl = len(doc)
            tf: Dict[str, int] = {}
            for t in doc:
                tf[t] = tf.get(t, 0) + 1
            score = 0.0
            for qt in set(q_tokens):
                if qt not in tf:
                    continue
                n_q = df.get(qt, 0)
                idf = math.log(1.0 + (n_docs - n_q + 0.5) / (n_q + 0.5))
                f = tf[qt]
                score += idf * ((f * (k1 + 1.0)) / (f + k1 * (1.0 - b + b * dl / max(1.0, avgdl))))
            if score > 0.0:
                scored.append((skill, round(score, 4)))

        scored.sort(key=lambda pair: (-pair[1], -pair[0].wins, pair[0].name))
        return scored[:top_k]
