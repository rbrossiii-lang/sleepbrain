"""
SleepBrain v1.2.0: Persistent SQLite Skill Store, Cross-Process Queues & Zero-Leakage BM25 Retriever.

Key properties:
  - SQLite WAL-mode persistence (`store.db`) with `RLock` + `busy_timeout=5000` for
    safe concurrent Wake reads, atomic Sleep writes, and cross-process restarts.
  - Persistent Queues: `pending_traces`, `drift_events`, `morning_diffs`, and
    `engine_state` (`current_day`) survive MCP / CLI process restarts cleanly.
  - Replayable Evidence & Declarative Contracts: every compiled skill carries
    golden assertions, SHA-256 hash, cumulative usage telemetry, and optional
    JSON-serializable `output_contract` postconditions.
  - Lifecycle management: `active | quarantined | pruned`.
  - Pure BM25/TF-IDF `SkillRetriever`: retrieves relevant skills using ONLY task
    description and input schema keys — ZERO hardcoded skill names, ZERO oracle leakage!
"""

import builtins
from dataclasses import dataclass, field
import datetime
import hashlib
import json
import keyword
import math
import os
import re
import sqlite3
import tempfile
import threading
from typing import Any, Dict, List, Optional, Set, Tuple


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
    """Thread-safe SQLite (WAL) persistent store for verified Sleep-compiled Python skills."""

    def __init__(self, db_path: str = ":memory:"):
        self.db_path = db_path
        self._lock = threading.RLock()
        if db_path != ":memory:":
            parent = os.path.dirname(os.path.abspath(db_path))
            if parent:
                os.makedirs(parent, exist_ok=True)
        self.conn = sqlite3.connect(db_path, timeout=10.0, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        with self._lock:
            self.conn.execute("PRAGMA busy_timeout=5000;")
            if db_path != ":memory:":
                self.conn.execute("PRAGMA journal_mode=WAL;")
                self.conn.execute("PRAGMA synchronous=NORMAL;")
            self._init_schema()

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
        # Safe forward migration for existing v1.0/v1.1/v1.2 SQLite DBs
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
        self.conn.commit()

    def close(self):
        with self._lock:
            self.conn.close()

    def get_current_day(self, default: int = 1) -> int:
        with self._lock:
            row = self.conn.execute(
                "SELECT value FROM engine_state WHERE key = 'current_day'"
            ).fetchone()
            if row is None:
                return default
            try:
                return max(1, int(row["value"]))
            except (TypeError, ValueError):
                return default

    def set_current_day(self, day: int):
        with self._lock:
            self.conn.execute(
                """
                INSERT INTO engine_state (key, value) VALUES ('current_day', ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (str(max(1, int(day))),),
            )
            self.conn.commit()

    def upsert(self, skill: SkillRecord):
        validate_skill_name(skill.name)
        skill.sha256 = hashlib.sha256(skill.source_code.encode("utf-8")).hexdigest()[:16]
        with self._lock:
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
                (
                    skill.name,
                    skill.version,
                    skill.sha256,
                    skill.signature,
                    skill.docstring,
                    skill.source_code,
                    json.dumps(skill.input_schema_keys),
                    json.dumps([e.to_dict() for e in skill.evidence]),
                    json.dumps(skill.output_contract or []),
                    skill.status,
                    skill.uses,
                    skill.wins,
                    skill.failures,
                    skill.tokens_saved,
                    skill.ms_saved,
                    skill.created_day,
                    skill.last_used_day,
                    1 if skill.is_repo else 0,
                    int(skill.last_win_tokens),
                    float(skill.last_win_ms),
                    max(1, int(skill.depth)),
                    json.dumps(list(skill.dependencies or [])),
                    json.dumps(list(skill.composite_steps or [])),
                ),
            )
            self.conn.commit()

    @staticmethod
    def _row_to_skill(row: sqlite3.Row) -> SkillRecord:
        keys = set(row.keys())
        contract_raw = row["output_contract"] if "output_contract" in keys else "[]"
        deps_raw = row["dependencies"] if "dependencies" in keys else "[]"
        steps_raw = row["composite_steps"] if "composite_steps" in keys else "[]"
        return SkillRecord(
            name=row["name"],
            version=row["version"],
            sha256=row["sha256"],
            signature=row["signature"],
            docstring=row["docstring"],
            source_code=row["source_code"],
            input_schema_keys=json.loads(row["input_schema_keys"]),
            evidence=[EvidenceCase.from_dict(x) for x in json.loads(row["evidence"])],
            output_contract=json.loads(contract_raw or "[]"),
            status=row["status"],
            uses=row["uses"],
            wins=row["wins"],
            failures=row["failures"],
            tokens_saved=row["tokens_saved"],
            ms_saved=row["ms_saved"],
            created_day=row["created_day"],
            last_used_day=row["last_used_day"],
            is_repo=bool(row["is_repo"]) if "is_repo" in keys else False,
            last_win_tokens=int(row["last_win_tokens"]) if "last_win_tokens" in keys else 0,
            last_win_ms=float(row["last_win_ms"]) if "last_win_ms" in keys else 0.0,
            depth=int(row["depth"]) if "depth" in keys else 1,
            dependencies=json.loads(deps_raw or "[]"),
            composite_steps=json.loads(steps_raw or "[]"),
        )

    def get(self, name: str) -> Optional[SkillRecord]:
        with self._lock:
            row = self.conn.execute("SELECT * FROM skills WHERE name = ?", (name,)).fetchone()
            return self._row_to_skill(row) if row else None

    def list_skills(self, status: Optional[str] = "active") -> List[SkillRecord]:
        with self._lock:
            if status is None:
                rows = self.conn.execute("SELECT * FROM skills ORDER BY name").fetchall()
            else:
                rows = self.conn.execute(
                    "SELECT * FROM skills WHERE status = ? ORDER BY name", (status,)
                ).fetchall()
            return [self._row_to_skill(r) for r in rows]

    def set_status(self, name: str, status: str):
        with self._lock:
            self.conn.execute("UPDATE skills SET status = ? WHERE name = ?", (status, name))
            self.conn.commit()

    def record_outcome(
        self,
        name: str,
        won: bool,
        day: int,
        tokens_saved: int = 0,
        ms_saved: float = 0.0,
    ):
        with self._lock:
            lwt = int(tokens_saved) if won else 0
            lwm = float(ms_saved) if won else 0.0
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
                (1 if won else 0, 0 if won else 1, tokens_saved, ms_saved, day, lwt, lwm, name),
            )
            self.conn.commit()

    def revert_last_win_to_failure(self, name: str, day: int) -> bool:
        with self._lock:
            if not self.conn.in_transaction:
                self.conn.execute("BEGIN IMMEDIATE")
            try:
                row = self.conn.execute(
                    "SELECT wins, last_win_tokens, last_win_ms FROM skills WHERE name = ?",
                    (name,),
                ).fetchone()
                if row is None or int(row["wins"]) <= 0 or (
                    int(row["last_win_tokens"]) <= 0 and float(row["last_win_ms"]) <= 0.0
                ):
                    self.conn.commit()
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
                    (lwt, lwm, day, name),
                )
                self.conn.commit()
                return True
            except Exception:
                self.conn.rollback()
                raise

    def list_dependents(
        self,
        skill_name: str,
        status: Optional[str] = "active",
        recursive: bool = True,
    ) -> List[SkillRecord]:
        """Return composite skills that directly or transitively depend on `skill_name`."""
        with self._lock:
            candidates = self.list_skills(status=status)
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

    def prune_stale(self, current_day: int, expiry_days: int = 3, min_uses: int = 2) -> List[str]:
        with self._lock:
            pruned: List[str] = []
            # Prune highest-depth composites first so active/surviving composites protect transitive dependencies
            all_skills = self.list_skills(status=None)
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
                is_stale = (current_day - sk.last_used_day) >= expiry_days and sk.uses < min_uses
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
                is_stale = (current_day - sk.last_used_day) >= expiry_days and sk.uses < min_uses
                if is_stale and sk.name not in protected_deps:
                    self.conn.execute("UPDATE skills SET status = 'pruned' WHERE name = ?", (sk.name,))
                    pruned.append(sk.name)
            if pruned:
                self.conn.commit()
            return pruned

    # ------------------------------------------------------------------
    # Persistent Pending Trace Queue (survives CLI / MCP restarts)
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
        with self._lock:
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
            self.conn.commit()
            return int(cur.lastrowid)

    def list_pending_traces(self, status: str = "pending") -> List[PendingTraceRecord]:
        with self._lock:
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

    def mark_trace_status(self, trace_id: int, status: str):
        with self._lock:
            self.conn.execute(
                "UPDATE pending_traces SET status = ? WHERE id = ?",
                (status, trace_id),
            )
            self.conn.commit()

    def clear_pending_traces(self):
        with self._lock:
            self.conn.execute("UPDATE pending_traces SET status = 'consumed' WHERE status = 'pending'")
            self.conn.commit()

    # ------------------------------------------------------------------
    # Persistent Drift Event Queue (survives CLI / MCP restarts)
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
        with self._lock:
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
                    day,
                    reason,
                    json.dumps(input_args),
                    json.dumps(input_kwargs or {}),
                    healed_wake_code,
                    json.dumps(expected_output) if has_expected_output else None,
                    1 if has_expected_output else 0,
                    _utc_now_iso(),
                ),
            )
            self.conn.commit()
            return int(cur.lastrowid)

    def attach_drift_fix(
        self,
        skill_name: str,
        fixed_code: str,
        expected_output: Any,
    ) -> bool:
        with self._lock:
            if not self.conn.in_transaction:
                self.conn.execute("BEGIN IMMEDIATE")
            try:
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
                    self.conn.commit()
                    return False
                self.conn.execute(
                    """
                    UPDATE drift_events
                    SET healed_wake_code = ?, expected_output = ?, has_expected_output = 1
                    WHERE id = ?
                    """,
                    (fixed_code, json.dumps(expected_output), row["id"]),
                )
                self.conn.commit()
                return True
            except Exception:
                self.conn.rollback()
                raise

    def resolve_skill_pending_drift_events(self, skill_name: str, status: str = "resolved"):
        with self._lock:
            self.conn.execute(
                "UPDATE drift_events SET status = ? WHERE skill_name = ? AND status = 'pending'",
                (status, skill_name),
            )
            self.conn.commit()

    def list_drift_events(self, status: Optional[str] = "pending") -> List[DriftEventRecord]:
        with self._lock:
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
                        day=r["day"],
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

    def resolve_drift_event(self, event_id: int, status: str = "resolved"):
        with self._lock:
            self.conn.execute(
                "UPDATE drift_events SET status = ? WHERE id = ?",
                (status, event_id),
            )
            self.conn.commit()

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
        with self._lock:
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
                    int(day),
                    _utc_now_iso(),
                ),
            )
            self.conn.commit()
            return int(cur.lastrowid)

    def list_chain_traces(self, status: Optional[str] = "pending") -> List[ChainTraceRecord]:
        with self._lock:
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
                    day=r["day"],
                    status=r["status"],
                )
                for r in rows
            ]

    def mark_chain_status(self, chain_id: int, status: str):
        with self._lock:
            self.conn.execute(
                "UPDATE execution_chains SET status = ? WHERE id = ?",
                (status, chain_id),
            )
            self.conn.commit()

    # ------------------------------------------------------------------
    # Persistent Morning Diffs
    # ------------------------------------------------------------------
    def save_morning_diff(self, day: int, diff_dict: Dict[str, Any]):
        with self._lock:
            self.conn.execute(
                "INSERT INTO morning_diffs (day, diff_json, created_at) VALUES (?, ?, ?)",
                (day, json.dumps(diff_dict), _utc_now_iso()),
            )
            self.conn.commit()

    def get_latest_morning_diff(self) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self.conn.execute(
                "SELECT diff_json FROM morning_diffs ORDER BY id DESC LIMIT 1"
            ).fetchone()
            return json.loads(row["diff_json"]) if row else None

    def combined_source(self, status: str = "active") -> str:
        parts = [sk.source_code.rstrip() for sk in self.list_skills(status=status)]
        return "\n\n".join(parts)

    def export_python_module(self, path: str, status: str = "active"):
        skills = sorted(
            self.list_skills(status=status),
            key=lambda s: (s.depth, s.name),
        )
        lines = [
            '"""Auto-compiled & verified Python skills exported by SleepBrain v1.3 SkillStore."""',
            "",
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
        ]
        for sk in skills:
            dep_tag = f", deps={sk.dependencies}" if sk.dependencies else ""
            lines.append(
                f"# Skill: {sk.name} v{sk.version} (depth={sk.depth}{dep_tag}, sha256={sk.sha256}, uses={sk.uses}, wins={sk.wins})"
            )
            lines.append(sk.source_code.rstrip())
            lines.append("")

        parent = os.path.dirname(os.path.abspath(path))
        if parent:
            os.makedirs(parent, exist_ok=True)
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
