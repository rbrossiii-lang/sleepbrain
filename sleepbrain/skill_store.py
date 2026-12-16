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
try:
    import fcntl
except ImportError:  # pragma: no cover - non-POSIX fallback
    fcntl = None  # type: ignore[assignment]
import hashlib
import json
import keyword
import math
import os
import random
import re
import sqlite3
import tempfile
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Set, Tuple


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


def _is_sqlite_busy(exc: BaseException) -> bool:
    msg = str(exc).lower()
    return "locked" in msg or "busy" in msg


class SkillStore:
    """Thread- & multi-process-safe SQLite (WAL) persistent store for verified Sleep-compiled Python skills."""

    def __init__(self, db_path: str = ":memory:"):
        self.db_path = db_path
        self._is_memory = db_path == ":memory:"
        self._lock = threading.RLock()
        self._tx_depth = 0
        if not self._is_memory:
            parent = os.path.dirname(os.path.abspath(db_path))
            if parent:
                os.makedirs(parent, exist_ok=True)
        self.conn = sqlite3.connect(
            db_path,
            timeout=15.0,
            check_same_thread=False,
            isolation_level=None,
        )
        self.conn.row_factory = sqlite3.Row
        self._configure_pragmas()
        self._run_write_tx(self._init_schema)

    def _configure_pragmas(self, max_wait_s: float = 15.0):
        deadline = time.monotonic() + max_wait_s
        attempt = 0
        while True:
            with self._lock:
                try:
                    self.conn.execute("PRAGMA busy_timeout=15000;")
                    if not self._is_memory:
                        self.conn.execute("PRAGMA journal_mode=WAL;")
                        self.conn.execute("PRAGMA synchronous=NORMAL;")
                    return
                except sqlite3.OperationalError as exc:
                    if not _is_sqlite_busy(exc) or time.monotonic() >= deadline:
                        raise
            time.sleep(min(0.15, 0.005 * (1.5 ** min(attempt, 10))) + random.uniform(0.0, 0.01))
            attempt += 1

    def _run_write_tx(self, fn: Callable[[], Any], max_wait_s: float = 15.0) -> Any:
        deadline = time.monotonic() + max_wait_s
        attempt = 0
        while True:
            with self._lock:
                if self._tx_depth > 0:
                    return fn()
                try:
                    self.conn.execute("BEGIN IMMEDIATE")
                except sqlite3.OperationalError as exc:
                    if not _is_sqlite_busy(exc) or time.monotonic() >= deadline:
                        raise
                else:
                    self._tx_depth += 1
                    try:
                        res = fn()
                        self.conn.execute("COMMIT")
                        return res
                    except sqlite3.OperationalError as exc:
                        try:
                            self.conn.execute("ROLLBACK")
                        except sqlite3.Error:
                            pass
                        if not _is_sqlite_busy(exc) or time.monotonic() >= deadline:
                            raise
                    except BaseException:
                        try:
                            self.conn.execute("ROLLBACK")
                        except sqlite3.Error:
                            pass
                        raise
                    finally:
                        self._tx_depth -= 1
            time.sleep(min(0.15, 0.005 * (1.5 ** min(attempt, 10))) + random.uniform(0.0, 0.01))
            attempt += 1

    def _run_read(self, fn: Callable[[], Any], max_wait_s: float = 10.0) -> Any:
        deadline = time.monotonic() + max_wait_s
        attempt = 0
        while True:
            with self._lock:
                try:
                    return fn()
                except sqlite3.OperationalError as exc:
                    if not _is_sqlite_busy(exc) or time.monotonic() >= deadline:
                        raise
            time.sleep(min(0.1, 0.004 * (1.5 ** min(attempt, 8))) + random.uniform(0.0, 0.008))
            attempt += 1

    def _safe_add_col(self, table: str, col_name: str, col_ddl: str):
        cols = {
            r["name"]
            for r in self.conn.execute(f"PRAGMA table_info({table})").fetchall()
        }
        if col_name not in cols:
            try:
                self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {col_name} {col_ddl}")
            except sqlite3.OperationalError as exc:
                if "duplicate column name" not in str(exc).lower():
                    raise

    def _bump_mutation_seq_unlocked(self):
        self.conn.execute(
            """
            INSERT INTO engine_state (key, value) VALUES ('mutation_seq', '1')
            ON CONFLICT(key) DO UPDATE SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT)
            """
        )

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
        # Safe forward migration for existing v1.0/v1.1/v1.2/v1.3 SQLite DBs
        self._safe_add_col("skills", "output_contract", "TEXT NOT NULL DEFAULT '[]'")
        self._safe_add_col("skills", "is_repo", "INTEGER NOT NULL DEFAULT 0")
        self._safe_add_col("skills", "last_win_tokens", "INTEGER NOT NULL DEFAULT 0")
        self._safe_add_col("skills", "last_win_ms", "REAL NOT NULL DEFAULT 0.0")
        self._safe_add_col("skills", "depth", "INTEGER NOT NULL DEFAULT 1")
        self._safe_add_col("skills", "dependencies", "TEXT NOT NULL DEFAULT '[]'")
        self._safe_add_col("skills", "composite_steps", "TEXT NOT NULL DEFAULT '[]'")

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
                created_at TEXT NOT NULL,
                claim_owner TEXT,
                claimed_at REAL
            )
            """
        )
        self._safe_add_col("pending_traces", "claim_owner", "TEXT")
        self._safe_add_col("pending_traces", "claimed_at", "REAL")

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
                created_at TEXT NOT NULL,
                claim_owner TEXT,
                claimed_at REAL
            )
            """
        )
        self._safe_add_col("drift_events", "claim_owner", "TEXT")
        self._safe_add_col("drift_events", "claimed_at", "REAL")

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
                created_at TEXT NOT NULL,
                claim_owner TEXT,
                claimed_at REAL
            )
            """
        )
        self._safe_add_col("execution_chains", "claim_owner", "TEXT")
        self._safe_add_col("execution_chains", "claimed_at", "REAL")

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
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS consolidation_leases (
                lease_name TEXT PRIMARY KEY,
                owner_id TEXT NOT NULL,
                pid INTEGER NOT NULL,
                acquired_at REAL NOT NULL,
                heartbeat_at REAL NOT NULL,
                expires_at REAL NOT NULL
            )
            """
        )

    def close(self):
        with self._lock:
            self.conn.close()

    def wal_checkpoint(self, mode: str = "PASSIVE") -> bool:
        if self._is_memory:
            return True
        safe_mode = mode.upper() if mode.upper() in ("PASSIVE", "FULL", "RESTART", "TRUNCATE") else "PASSIVE"
        def _op():
            self.conn.execute(f"PRAGMA wal_checkpoint({safe_mode});")
            return True
        return bool(self._run_read(_op))

    def get_mutation_seq(self) -> int:
        def _op():
            row = self.conn.execute(
                "SELECT value FROM engine_state WHERE key = 'mutation_seq'"
            ).fetchone()
            if row is None:
                return 0
            try:
                return int(row["value"])
            except (TypeError, ValueError):
                return 0
        return int(self._run_read(_op))

    def get_active_catalog_digest(self) -> str:
        def _op():
            rows = self.conn.execute(
                "SELECT name, version, status, sha256 FROM skills ORDER BY name ASC"
            ).fetchall()
            sig = [(r["name"], int(r["version"]), r["status"], r["sha256"]) for r in rows]
            return hashlib.sha256(json.dumps(sig).encode("utf-8")).hexdigest()[:16]
        return str(self._run_read(_op))

    def get_pending_counts(self) -> Dict[str, int]:
        def _op():
            pt = self.conn.execute(
                "SELECT COUNT(*) AS c FROM pending_traces WHERE status = 'pending'"
            ).fetchone()["c"]
            pc = self.conn.execute(
                "SELECT COUNT(*) AS c FROM execution_chains WHERE status = 'pending'"
            ).fetchone()["c"]
            pd_all = self.conn.execute(
                "SELECT COUNT(*) AS c FROM drift_events WHERE status = 'pending'"
            ).fetchone()["c"]
            pd_ready = self.conn.execute(
                "SELECT COUNT(*) AS c FROM drift_events WHERE status = 'pending' AND healed_wake_code IS NOT NULL AND has_expected_output = 1"
            ).fetchone()["c"]
            proc_t = self.conn.execute(
                "SELECT COUNT(*) AS c FROM pending_traces WHERE status = 'processing'"
            ).fetchone()["c"]
            proc_c = self.conn.execute(
                "SELECT COUNT(*) AS c FROM execution_chains WHERE status = 'processing'"
            ).fetchone()["c"]
            proc_d = self.conn.execute(
                "SELECT COUNT(*) AS c FROM drift_events WHERE status = 'processing'"
            ).fetchone()["c"]
            q_comp = self.conn.execute(
                "SELECT COUNT(*) AS c FROM skills WHERE status = 'quarantined' AND depth >= 2"
            ).fetchone()["c"]
            return {
                "pending_traces": int(pt),
                "pending_chains": int(pc),
                "pending_drifts": int(pd_all),
                "pending_healable_drifts": int(pd_ready),
                "quarantined_composites": int(q_comp),
                "processing_claims": int(proc_t + proc_c + proc_d),
            }
        return self._run_read(_op)

    def get_watch_snapshot(self) -> Dict[str, Any]:
        """
        Return pending counts, actionable quarantined composite count, mutation_seq,
        current_day, and catalog_digest from ONE atomic SQLite WAL MVCC snapshot.
        Eliminates pre/post-mutation snapshot skew across concurrent Wake & Watch workers.
        """
        def _op() -> Dict[str, Any]:
            self.conn.execute("BEGIN")
            try:
                pt = self.conn.execute(
                    "SELECT COUNT(*) AS c FROM pending_traces WHERE status = 'pending'"
                ).fetchone()["c"]
                pc = self.conn.execute(
                    "SELECT COUNT(*) AS c FROM execution_chains WHERE status = 'pending'"
                ).fetchone()["c"]
                pd_all = self.conn.execute(
                    "SELECT COUNT(*) AS c FROM drift_events WHERE status = 'pending'"
                ).fetchone()["c"]
                pd_ready = self.conn.execute(
                    "SELECT COUNT(*) AS c FROM drift_events WHERE status = 'pending' AND healed_wake_code IS NOT NULL AND has_expected_output = 1"
                ).fetchone()["c"]
                proc_t = self.conn.execute(
                    "SELECT COUNT(*) AS c FROM pending_traces WHERE status = 'processing'"
                ).fetchone()["c"]
                proc_c = self.conn.execute(
                    "SELECT COUNT(*) AS c FROM execution_chains WHERE status = 'processing'"
                ).fetchone()["c"]
                proc_d = self.conn.execute(
                    "SELECT COUNT(*) AS c FROM drift_events WHERE status = 'processing'"
                ).fetchone()["c"]
                seq_row = self.conn.execute(
                    "SELECT value FROM engine_state WHERE key = 'mutation_seq'"
                ).fetchone()
                try:
                    seq = int(seq_row["value"]) if seq_row is not None else 0
                except (TypeError, ValueError):
                    seq = 0
                day_row = self.conn.execute(
                    "SELECT value FROM engine_state WHERE key = 'current_day'"
                ).fetchone()
                try:
                    cur_day = max(1, int(day_row["value"])) if day_row is not None else 1
                except (TypeError, ValueError):
                    cur_day = 1
                rows = self.conn.execute(
                    "SELECT name, version, status, sha256, depth, composite_steps FROM skills ORDER BY name ASC"
                ).fetchall()
                sig = [(r["name"], int(r["version"]), r["status"], r["sha256"]) for r in rows]
                digest = hashlib.sha256(json.dumps(sig).encode("utf-8")).hexdigest()[:16]

                by_name = {r["name"]: r for r in rows}
                q_comp_total = 0
                q_comp_ready = 0
                for r in rows:
                    if int(r["depth"]) >= 2 and r["status"] == "quarantined":
                        q_comp_total += 1
                        try:
                            steps = json.loads(r["composite_steps"] or "[]")
                        except Exception:
                            steps = []
                        if steps and all(isinstance(sm, dict) for sm in steps):
                            all_deps_ok = True
                            dep_changed = False
                            for sm in steps:
                                drec = by_name.get(sm.get("skill", ""))
                                if drec is None or drec["status"] != "active":
                                    all_deps_ok = False
                                    break
                                if int(drec["version"]) != sm.get("version"):
                                    dep_changed = True
                            if all_deps_ok and dep_changed:
                                q_comp_ready += 1

                self.conn.execute("COMMIT")
                return {
                    "pending": {
                        "pending_traces": int(pt),
                        "pending_chains": int(pc),
                        "pending_drifts": int(pd_all),
                        "pending_healable_drifts": int(pd_ready),
                        "quarantined_composites": int(q_comp_total),
                        "quarantined_ready_composites": int(q_comp_ready),
                        "processing_claims": int(proc_t + proc_c + proc_d),
                    },
                    "mutation_seq": seq,
                    "current_day": cur_day,
                    "catalog_digest": digest,
                }
            except BaseException:
                try:
                    self.conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                raise

        return self._run_read(_op)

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
        return int(self._run_read(_op))

    def set_current_day(self, day: int):
        def _op():
            self.conn.execute(
                """
                INSERT INTO engine_state (key, value) VALUES ('current_day', ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (str(max(1, int(day))),),
            )
            self._bump_mutation_seq_unlocked()
        self._run_write_tx(_op)

    def set_watch_state(self, state: Dict[str, Any]):
        payload = json.dumps(state)
        def _op():
            self.conn.execute(
                """
                INSERT INTO engine_state (key, value) VALUES ('watch_state', ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (payload,),
            )
        self._run_write_tx(_op)

    def get_watch_state(self) -> Optional[Dict[str, Any]]:
        def _op():
            row = self.conn.execute(
                "SELECT value FROM engine_state WHERE key = 'watch_state'"
            ).fetchone()
            if row is None:
                return None
            try:
                return json.loads(row["value"])
            except Exception:
                return None
        return self._run_read(_op)

    # ------------------------------------------------------------------
    # Cross-Process Consolidation Leases
    # ------------------------------------------------------------------
    def acquire_lease(self, lease_name: str, owner_id: str, ttl_s: float = 60.0) -> bool:
        ttl = max(1.0, float(ttl_s))
        pid = os.getpid()
        def _op():
            now = time.time()
            row = self.conn.execute(
                "SELECT owner_id, expires_at FROM consolidation_leases WHERE lease_name = ?",
                (lease_name,),
            ).fetchone()
            if row is not None and row["owner_id"] != owner_id and float(row["expires_at"]) > now:
                return False
            self.conn.execute(
                """
                INSERT INTO consolidation_leases (
                    lease_name, owner_id, pid, acquired_at, heartbeat_at, expires_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(lease_name) DO UPDATE SET
                    owner_id=excluded.owner_id,
                    pid=excluded.pid,
                    acquired_at=CASE
                        WHEN consolidation_leases.owner_id = excluded.owner_id THEN consolidation_leases.acquired_at
                        ELSE excluded.acquired_at
                    END,
                    heartbeat_at=excluded.heartbeat_at,
                    expires_at=excluded.expires_at
                """,
                (lease_name, owner_id, pid, now, now, now + ttl),
            )
            return True
        return bool(self._run_write_tx(_op))

    def renew_lease(self, lease_name: str, owner_id: str, ttl_s: float = 60.0) -> bool:
        ttl = max(1.0, float(ttl_s))
        def _op():
            now = time.time()
            cur = self.conn.execute(
                """
                UPDATE consolidation_leases
                SET heartbeat_at = ?, expires_at = ?
                WHERE lease_name = ? AND owner_id = ?
                """,
                (now, now + ttl, lease_name, owner_id),
            )
            return cur.rowcount > 0
        return bool(self._run_write_tx(_op))

    def release_lease(self, lease_name: str, owner_id: str):
        def _op():
            self.conn.execute(
                "DELETE FROM consolidation_leases WHERE lease_name = ? AND owner_id = ?",
                (lease_name, owner_id),
            )
        self._run_write_tx(_op)

    def get_lease(self, lease_name: str) -> Optional[Dict[str, Any]]:
        def _op():
            row = self.conn.execute(
                "SELECT * FROM consolidation_leases WHERE lease_name = ?",
                (lease_name,),
            ).fetchone()
            if row is None:
                return None
            return {
                "lease_name": row["lease_name"],
                "owner_id": row["owner_id"],
                "pid": int(row["pid"]),
                "acquired_at": float(row["acquired_at"]),
                "heartbeat_at": float(row["heartbeat_at"]),
                "expires_at": float(row["expires_at"]),
                "expired": float(row["expires_at"]) <= time.time(),
            }
        return self._run_read(_op)

    def upsert(self, skill: SkillRecord, preserve_live_telemetry: bool = False):
        validate_skill_name(skill.name)
        skill.sha256 = hashlib.sha256(skill.source_code.encode("utf-8")).hexdigest()[:16]
        def _op():
            uses_val = skill.uses
            wins_val = skill.wins
            fail_val = skill.failures
            tok_val = int(skill.tokens_saved)
            ms_val = float(skill.ms_saved)
            lwt_val = int(skill.last_win_tokens)
            lwm_val = float(skill.last_win_ms)
            if preserve_live_telemetry:
                live = self.conn.execute(
                    "SELECT uses, wins, failures, tokens_saved, ms_saved, last_win_tokens, last_win_ms FROM skills WHERE name = ?",
                    (skill.name,),
                ).fetchone()
                if live is not None:
                    uses_val = max(int(live["uses"]), uses_val)
                    wins_val = max(int(live["wins"]), wins_val)
                    fail_val = max(int(live["failures"]), fail_val)
                    tok_val = max(int(live["tokens_saved"]), tok_val)
                    ms_val = max(float(live["ms_saved"]), ms_val)
                    lwt_val = int(live["last_win_tokens"])
                    lwm_val = float(live["last_win_ms"])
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
                    uses_val,
                    wins_val,
                    fail_val,
                    tok_val,
                    ms_val,
                    skill.created_day,
                    skill.last_used_day,
                    1 if skill.is_repo else 0,
                    lwt_val,
                    lwm_val,
                    max(1, int(skill.depth)),
                    json.dumps(list(skill.dependencies or [])),
                    json.dumps(list(skill.composite_steps or [])),
                ),
            )
            self._bump_mutation_seq_unlocked()
        self._run_write_tx(_op)

    def promote_healed_skill(
        self,
        skill: SkillRecord,
        expected_version: int,
        expected_dep_versions: Optional[Dict[str, int]] = None,
        resolved_event_ids: Optional[List[int]] = None,
        claim_owner: Optional[str] = None,
    ) -> Tuple[bool, str]:
        """
        Atomically promote a healed or re-fused skill inside BEGIN IMMEDIATE:
          - Rejects promotion if the skill's version changed concurrently (CAS).
          - Rejects promotion if any dependency ceased to be `active` or upgraded mid-verification.
          - Rejects promotion if a newer unresolved `pending` drift event arrived for this skill.
          - Preserves live concurrent telemetry counters (`uses`, `wins`, `failures`, `tokens_saved`, `ms_saved`).
          - Resolves ONLY the specified claimed `resolved_event_ids`.
        """
        validate_skill_name(skill.name)
        skill.sha256 = hashlib.sha256(skill.source_code.encode("utf-8")).hexdigest()[:16]
        ev_ids = [int(eid) for eid in (resolved_event_ids or []) if eid is not None]

        def _op() -> Tuple[bool, str]:
            cur = self.conn.execute("SELECT * FROM skills WHERE name = ?", (skill.name,)).fetchone()
            if cur is None:
                return False, "skill_missing"
            if int(cur["version"]) != int(expected_version):
                return False, f"version_conflict:{cur['version']}!={expected_version}"

            if expected_dep_versions:
                for dep_name, dep_ver in expected_dep_versions.items():
                    drow = self.conn.execute(
                        "SELECT status, version FROM skills WHERE name = ?",
                        (dep_name,),
                    ).fetchone()
                    if drow is None or drow["status"] != "active" or int(drow["version"]) != int(dep_ver):
                        return False, f"dependency_stale:{dep_name}"

            # Verify claimed drift events are still actively held by this claim_owner
            unique_ev_ids = sorted(set(ev_ids))
            if unique_ev_ids and claim_owner:
                placeholders = ",".join("?" for _ in unique_ev_ids)
                held = self.conn.execute(
                    f"SELECT COUNT(*) AS c FROM drift_events WHERE id IN ({placeholders}) AND status = 'processing' AND claim_owner = ?",
                    (*unique_ev_ids, claim_owner),
                ).fetchone()["c"]
                if int(held) != len(unique_ev_ids):
                    return False, "claim_lost"

            # Check if a newer un-claimed pending drift event arrived after our claim
            max_eid = max(unique_ev_ids) if unique_ev_ids else None
            if max_eid is not None:
                newer = self.conn.execute(
                    "SELECT id FROM drift_events WHERE skill_name = ? AND status = 'pending' AND id > ? LIMIT 1",
                    (skill.name, max_eid),
                ).fetchone()
            else:
                newer = self.conn.execute(
                    "SELECT id FROM drift_events WHERE skill_name = ? AND status = 'pending' LIMIT 1",
                    (skill.name,),
                ).fetchone()
            if newer is not None:
                return False, "concurrent_drift_arrived"

            self.conn.execute(
                """
                UPDATE skills
                SET version = ?,
                    sha256 = ?,
                    signature = ?,
                    docstring = ?,
                    source_code = ?,
                    input_schema_keys = ?,
                    evidence = ?,
                    output_contract = ?,
                    status = ?,
                    last_used_day = MAX(last_used_day, ?),
                    is_repo = ?,
                    depth = ?,
                    dependencies = ?,
                    composite_steps = ?,
                    last_win_tokens = 0,
                    last_win_ms = 0.0
                WHERE name = ? AND version = ?
                """,
                (
                    skill.version,
                    skill.sha256,
                    skill.signature,
                    skill.docstring,
                    skill.source_code,
                    json.dumps(skill.input_schema_keys),
                    json.dumps([e.to_dict() for e in skill.evidence]),
                    json.dumps(skill.output_contract or []),
                    skill.status,
                    skill.last_used_day,
                    1 if skill.is_repo else 0,
                    max(1, int(skill.depth)),
                    json.dumps(list(skill.dependencies or [])),
                    json.dumps(list(skill.composite_steps or [])),
                    skill.name,
                    int(expected_version),
                ),
            )
            if unique_ev_ids:
                placeholders = ",".join("?" for _ in unique_ev_ids)
                if claim_owner:
                    self.conn.execute(
                        f"UPDATE drift_events SET status = 'resolved', claim_owner = NULL, claimed_at = NULL WHERE id IN ({placeholders}) AND status = 'processing' AND claim_owner = ?",
                        (*unique_ev_ids, claim_owner),
                    )
                else:
                    self.conn.execute(
                        f"UPDATE drift_events SET status = 'resolved', claim_owner = NULL, claimed_at = NULL WHERE id IN ({placeholders})",
                        (*unique_ev_ids,),
                    )
                # Also resolve older unfixed drift markers superseded by this heal (never newer events!)
                self.conn.execute(
                    "UPDATE drift_events SET status = 'resolved', claim_owner = NULL, claimed_at = NULL WHERE skill_name = ? AND status = 'pending' AND healed_wake_code IS NULL AND id < ?",
                    (skill.name, max_eid),
                )
            self._bump_mutation_seq_unlocked()
            return True, "promoted"

        return self._run_write_tx(_op)

    def upsert_compiled_skill(
        self,
        skill: SkillRecord,
        expected_version: Optional[int] = None,
    ) -> Tuple[bool, str]:
        """
        Atomically persist a newly compiled or updated active skill:
          - Refuses to resurrect a skill that was concurrently quarantined or pruned.
          - Optional `expected_version` CAS prevents overwriting concurrent upgrades.
          - Refuses to activate a composite if any declared dependency is not active.
          - Preserves live concurrent telemetry if updating an existing active skill.
        """
        validate_skill_name(skill.name)
        skill.sha256 = hashlib.sha256(skill.source_code.encode("utf-8")).hexdigest()[:16]

        def _op() -> Tuple[bool, str]:
            live = self.conn.execute(
                "SELECT * FROM skills WHERE name = ?",
                (skill.name,),
            ).fetchone()
            if live is not None:
                if live["status"] == "quarantined":
                    return False, "skill_quarantined_concurrently"
                if live["status"] == "pruned":
                    return False, "skill_pruned_concurrently"
                if expected_version is not None and int(live["version"]) != int(expected_version):
                    return False, f"version_conflict:{live['version']}!={expected_version}"
            for dep_name in skill.dependencies or []:
                drow = self.conn.execute(
                    "SELECT status FROM skills WHERE name = ?",
                    (dep_name,),
                ).fetchone()
                if drow is None or drow["status"] != "active":
                    return False, f"dependency_not_active:{dep_name}"

            uses_val = skill.uses
            wins_val = skill.wins
            fail_val = skill.failures
            tok_val = int(skill.tokens_saved)
            ms_val = float(skill.ms_saved)
            lwt_val = int(skill.last_win_tokens)
            lwm_val = float(skill.last_win_ms)
            if live is not None:
                uses_val = max(int(live["uses"]), uses_val)
                wins_val = max(int(live["wins"]), wins_val)
                fail_val = max(int(live["failures"]), fail_val)
                tok_val = max(int(live["tokens_saved"]), tok_val)
                ms_val = max(float(live["ms_saved"]), ms_val)
                lwt_val = int(live["last_win_tokens"])
                lwm_val = float(live["last_win_ms"])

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
                    uses_val,
                    wins_val,
                    fail_val,
                    tok_val,
                    ms_val,
                    skill.created_day,
                    skill.last_used_day,
                    1 if skill.is_repo else 0,
                    lwt_val,
                    lwm_val,
                    max(1, int(skill.depth)),
                    json.dumps(list(skill.dependencies or [])),
                    json.dumps(list(skill.composite_steps or [])),
                ),
            )
            self._bump_mutation_seq_unlocked()
            return True, "admitted"

        return self._run_write_tx(_op)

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
        def _op():
            row = self.conn.execute("SELECT * FROM skills WHERE name = ?", (name,)).fetchone()
            return self._row_to_skill(row) if row else None
        return self._run_read(_op)

    def list_skills(self, status: Optional[str] = "active") -> List[SkillRecord]:
        def _op():
            if status is None:
                rows = self.conn.execute("SELECT * FROM skills ORDER BY name").fetchall()
            else:
                rows = self.conn.execute(
                    "SELECT * FROM skills WHERE status = ? ORDER BY name", (status,)
                ).fetchall()
            return [self._row_to_skill(r) for r in rows]
        return self._run_read(_op)

    def run_in_write_tx(self, fn: Callable[[], Any], max_wait_s: float = 15.0) -> Any:
        """Execute `fn` inside a single atomic BEGIN IMMEDIATE transaction."""
        return self._run_write_tx(fn, max_wait_s=max_wait_s)

    def set_status(self, name: str, status: str):
        def _op():
            cur = self.conn.execute(
                "SELECT status FROM skills WHERE name = ?", (name,)
            ).fetchone()
            if cur is None or cur["status"] == status:
                return
            self.conn.execute("UPDATE skills SET status = ? WHERE name = ?", (status, name))
            self._bump_mutation_seq_unlocked()
        self._run_write_tx(_op)

    def record_outcome(
        self,
        name: str,
        won: bool,
        day: int,
        tokens_saved: int = 0,
        ms_saved: float = 0.0,
    ):
        def _op():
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
        self._run_write_tx(_op)

    def revert_last_win_to_failure(self, name: str, day: int) -> bool:
        def _op():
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
                (lwt, lwm, day, name),
            )
            return True
        return bool(self._run_write_tx(_op))

    def _list_dependents_unlocked(
        self,
        skill_name: str,
        status: Optional[str] = "active",
        recursive: bool = True,
    ) -> List[SkillRecord]:
        if status is None:
            rows = self.conn.execute("SELECT * FROM skills ORDER BY name").fetchall()
        else:
            rows = self.conn.execute(
                "SELECT * FROM skills WHERE status = ? ORDER BY name", (status,)
            ).fetchall()
        candidates = [self._row_to_skill(r) for r in rows]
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
        return self._run_read(lambda: self._list_dependents_unlocked(skill_name, status=status, recursive=recursive))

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
        revert_recent_win: bool = False,
        update_latest_unfixed: bool = False,
    ) -> Tuple[int, List[str], bool]:
        """
        Atomically quarantine `skill_name`, update failure/reverted-win telemetry,
        record (or update pending unfixed) `DriftEvent`, and cascade quarantine
        to active dependents.
        Returns `(event_id, cascaded_dependent_names, did_revert)`.
        """
        def _op() -> Tuple[int, List[str], bool]:
            reverted = False
            self.conn.execute(
                "UPDATE skills SET status = 'quarantined' WHERE name = ?",
                (skill_name,),
            )
            if revert_recent_win:
                row = self.conn.execute(
                    "SELECT wins, last_win_tokens, last_win_ms FROM skills WHERE name = ?",
                    (skill_name,),
                ).fetchone()
                if row is not None and int(row["wins"]) > 0 and (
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
                        (lwt, lwm, day, skill_name),
                    )
                    reverted = True
            if record_failure_outcome and not reverted:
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
                    (day, skill_name),
                )

            ev_id: Optional[int] = None
            if update_latest_unfixed and healed_wake_code is not None and has_expected_output:
                unfixed = self.conn.execute(
                    """
                    SELECT id FROM drift_events
                    WHERE skill_name = ? AND status = 'pending' AND healed_wake_code IS NULL
                    ORDER BY id DESC LIMIT 1
                    """,
                    (skill_name,),
                ).fetchone()
                if unfixed is not None:
                    self.conn.execute(
                        """
                        UPDATE drift_events
                        SET healed_wake_code = ?, expected_output = ?, has_expected_output = 1,
                            status = 'pending', claim_owner = NULL, claimed_at = NULL
                        WHERE id = ?
                        """,
                        (healed_wake_code, json.dumps(expected_output), unfixed["id"]),
                    )
                    ev_id = int(unfixed["id"])

            if ev_id is None:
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
                ev_id = int(cur.lastrowid)

            cascaded: List[str] = []
            for dep in self._list_dependents_unlocked(skill_name, status="active", recursive=True):
                self.conn.execute(
                    "UPDATE skills SET status = 'quarantined' WHERE name = ?",
                    (dep.name,),
                )
                cascaded.append(dep.name)
            self._bump_mutation_seq_unlocked()
            return ev_id, cascaded, reverted

        return self._run_write_tx(_op)

    def prune_stale(self, current_day: int, expiry_days: int = 3, min_uses: int = 2) -> List[str]:
        def _op() -> List[str]:
            pruned: List[str] = []
            # Prune highest-depth composites first inside BEGIN IMMEDIATE so concurrent Wake wins cannot be clobbered
            rows = self.conn.execute("SELECT * FROM skills ORDER BY name").fetchall()
            all_skills = [self._row_to_skill(r) for r in rows]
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

            cutoff_day = int(current_day) - int(expiry_days)
            for sk in active_sorted:
                is_stale = sk.last_used_day <= cutoff_day and sk.uses < min_uses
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
                is_stale = sk.last_used_day <= cutoff_day and sk.uses < min_uses
                if is_stale and sk.name not in protected_deps:
                    cur = self.conn.execute(
                        "UPDATE skills SET status = 'pruned' WHERE name = ? AND status = 'active' AND last_used_day <= ? AND uses < ?",
                        (sk.name, cutoff_day, int(min_uses)),
                    )
                    if cur.rowcount > 0:
                        pruned.append(sk.name)
            if pruned:
                self._bump_mutation_seq_unlocked()
            return pruned

        return list(self._run_write_tx(_op))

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
            self._bump_mutation_seq_unlocked()
            return int(cur.lastrowid)
        return int(self._run_write_tx(_op))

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
        return list(self._run_read(_op))

    def claim_pending_traces(self, owner_id: str, stale_after_s: float = 300.0) -> List[PendingTraceRecord]:
        cutoff = time.time() - max(1.0, float(stale_after_s))
        def _op() -> List[PendingTraceRecord]:
            now = time.time()
            self.conn.execute(
                """
                UPDATE pending_traces
                SET status = 'pending', claim_owner = NULL, claimed_at = NULL
                WHERE status = 'processing' AND claimed_at IS NOT NULL AND claimed_at < ?
                """,
                (cutoff,),
            )
            self.conn.execute(
                """
                UPDATE pending_traces
                SET status = 'processing', claim_owner = ?, claimed_at = ?
                WHERE status = 'pending'
                """,
                (owner_id, now),
            )
            rows = self.conn.execute(
                "SELECT * FROM pending_traces WHERE status = 'processing' AND claim_owner = ? ORDER BY id ASC",
                (owner_id,),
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
        return list(self._run_write_tx(_op))

    def release_claimed_traces(self, owner_id: str) -> int:
        def _op() -> int:
            cur = self.conn.execute(
                """
                UPDATE pending_traces
                SET status = 'pending', claim_owner = NULL, claimed_at = NULL
                WHERE status = 'processing' AND claim_owner = ?
                """,
                (owner_id,),
            )
            if cur.rowcount > 0:
                self._bump_mutation_seq_unlocked()
            return int(cur.rowcount)
        return int(self._run_write_tx(_op))

    def mark_trace_status(self, trace_id: int, status: str):
        def _op():
            self.conn.execute(
                "UPDATE pending_traces SET status = ?, claim_owner = NULL, claimed_at = NULL WHERE id = ?",
                (status, trace_id),
            )
            self._bump_mutation_seq_unlocked()
        self._run_write_tx(_op)

    def clear_pending_traces(self):
        def _op():
            self.conn.execute(
                "UPDATE pending_traces SET status = 'consumed', claim_owner = NULL, claimed_at = NULL WHERE status = 'pending'"
            )
            self._bump_mutation_seq_unlocked()
        self._run_write_tx(_op)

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
            self._bump_mutation_seq_unlocked()
            return int(cur.lastrowid)
        return int(self._run_write_tx(_op))

    def attach_drift_fix(
        self,
        skill_name: str,
        fixed_code: str,
        expected_output: Any,
    ) -> bool:
        def _op() -> bool:
            # First prefer updating a truly unclaimed unfixed pending row
            row = self.conn.execute(
                """
                SELECT * FROM drift_events
                WHERE skill_name = ? AND status = 'pending' AND healed_wake_code IS NULL
                ORDER BY id DESC LIMIT 1
                """,
                (skill_name,),
            ).fetchone()
            if row is None:
                row = self.conn.execute(
                    """
                    SELECT * FROM drift_events
                    WHERE skill_name = ? AND status IN ('pending', 'failed')
                    ORDER BY id DESC LIMIT 1
                    """,
                    (skill_name,),
                ).fetchone()
            if row is not None:
                self.conn.execute(
                    """
                    UPDATE drift_events
                    SET healed_wake_code = ?, expected_output = ?, has_expected_output = 1,
                        status = 'pending', claim_owner = NULL, claimed_at = NULL
                    WHERE id = ?
                    """,
                    (fixed_code, json.dumps(expected_output), row["id"]),
                )
                self._bump_mutation_seq_unlocked()
                return True

            # If a worker currently holds status='processing', insert a new pending row (id > processing.id)
            proc = self.conn.execute(
                """
                SELECT * FROM drift_events
                WHERE skill_name = ? AND status = 'processing'
                ORDER BY id DESC LIMIT 1
                """,
                (skill_name,),
            ).fetchone()
            if proc is None:
                return False
            self.conn.execute(
                """
                INSERT INTO drift_events (
                    skill_name, day, reason, input_args, input_kwargs,
                    healed_wake_code, expected_output, has_expected_output,
                    status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 1, 'pending', ?)
                """,
                (
                    skill_name,
                    int(proc["day"]),
                    str(proc["reason"]),
                    proc["input_args"],
                    proc["input_kwargs"] or "{}",
                    fixed_code,
                    json.dumps(expected_output),
                    _utc_now_iso(),
                ),
            )
            self._bump_mutation_seq_unlocked()
            return True
        return bool(self._run_write_tx(_op))

    def resolve_skill_pending_drift_events(self, skill_name: str, status: str = "resolved"):
        def _op():
            self.conn.execute(
                "UPDATE drift_events SET status = ?, claim_owner = NULL, claimed_at = NULL WHERE skill_name = ? AND status = 'pending'",
                (status, skill_name),
            )
            self._bump_mutation_seq_unlocked()
        self._run_write_tx(_op)

    @staticmethod
    def _row_to_drift(r: sqlite3.Row) -> DriftEventRecord:
        has_exp = bool(r["has_expected_output"])
        exp_val = json.loads(r["expected_output"]) if (has_exp and r["expected_output"] is not None) else None
        return DriftEventRecord(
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

    def list_drift_events(self, status: Optional[str] = "pending") -> List[DriftEventRecord]:
        def _op() -> List[DriftEventRecord]:
            if status is None:
                rows = self.conn.execute("SELECT * FROM drift_events ORDER BY id ASC").fetchall()
            else:
                rows = self.conn.execute(
                    "SELECT * FROM drift_events WHERE status = ? ORDER BY id ASC",
                    (status,),
                ).fetchall()
            return [self._row_to_drift(r) for r in rows]
        return list(self._run_read(_op))

    def claim_drift_events(self, owner_id: str, stale_after_s: float = 300.0) -> List[DriftEventRecord]:
        """Claim healable drift events and composite probe events atomically for `owner_id`."""
        cutoff = time.time() - max(1.0, float(stale_after_s))
        def _op() -> List[DriftEventRecord]:
            now = time.time()
            self.conn.execute(
                """
                UPDATE drift_events
                SET status = 'pending', claim_owner = NULL, claimed_at = NULL
                WHERE status = 'processing' AND claimed_at IS NOT NULL AND claimed_at < ?
                """,
                (cutoff,),
            )
            self.conn.execute(
                """
                UPDATE drift_events
                SET status = 'processing', claim_owner = ?, claimed_at = ?
                WHERE status = 'pending'
                  AND (
                    (healed_wake_code IS NOT NULL AND has_expected_output = 1)
                    OR skill_name IN (SELECT name FROM skills WHERE depth >= 2)
                  )
                """,
                (owner_id, now),
            )
            rows = self.conn.execute(
                "SELECT * FROM drift_events WHERE status = 'processing' AND claim_owner = ? ORDER BY id ASC",
                (owner_id,),
            ).fetchall()
            return [self._row_to_drift(r) for r in rows]
        return list(self._run_write_tx(_op))

    def release_drift_event_claim(self, event_id: int, owner_id: Optional[str] = None):
        def _op():
            if owner_id is not None:
                self.conn.execute(
                    "UPDATE drift_events SET status = 'pending', claim_owner = NULL, claimed_at = NULL WHERE id = ? AND status = 'processing' AND claim_owner = ?",
                    (event_id, owner_id),
                )
            else:
                self.conn.execute(
                    "UPDATE drift_events SET status = 'pending', claim_owner = NULL, claimed_at = NULL WHERE id = ? AND status = 'processing'",
                    (event_id,),
                )
        self._run_write_tx(_op)

    def release_claimed_drift_events(self, owner_id: str) -> int:
        def _op() -> int:
            cur = self.conn.execute(
                """
                UPDATE drift_events
                SET status = 'pending', claim_owner = NULL, claimed_at = NULL
                WHERE status = 'processing' AND claim_owner = ?
                """,
                (owner_id,),
            )
            return int(cur.rowcount)
        return int(self._run_write_tx(_op))

    def resolve_drift_event(self, event_id: int, status: str = "resolved"):
        def _op():
            self.conn.execute(
                "UPDATE drift_events SET status = ?, claim_owner = NULL, claimed_at = NULL WHERE id = ?",
                (status, event_id),
            )
            self._bump_mutation_seq_unlocked()
        self._run_write_tx(_op)

    def resolve_drift_events(self, event_ids: List[int], status: str = "resolved"):
        clean_ids = [int(eid) for eid in event_ids if eid is not None]
        if not clean_ids:
            return
        def _op():
            placeholders = ",".join("?" for _ in clean_ids)
            self.conn.execute(
                f"UPDATE drift_events SET status = ?, claim_owner = NULL, claimed_at = NULL WHERE id IN ({placeholders})",
                (status, *clean_ids),
            )
            self._bump_mutation_seq_unlocked()
        self._run_write_tx(_op)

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
                    int(day),
                    _utc_now_iso(),
                ),
            )
            self._bump_mutation_seq_unlocked()
            return int(cur.lastrowid)
        return int(self._run_write_tx(_op))

    @staticmethod
    def _row_to_chain(r: sqlite3.Row) -> ChainTraceRecord:
        return ChainTraceRecord(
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

    def list_chain_traces(self, status: Optional[str] = "pending") -> List[ChainTraceRecord]:
        def _op() -> List[ChainTraceRecord]:
            if status is None:
                rows = self.conn.execute("SELECT * FROM execution_chains ORDER BY id ASC").fetchall()
            else:
                rows = self.conn.execute(
                    "SELECT * FROM execution_chains WHERE status = ? ORDER BY id ASC",
                    (status,),
                ).fetchall()
            return [self._row_to_chain(r) for r in rows]
        return list(self._run_read(_op))

    def claim_chain_traces(self, owner_id: str, stale_after_s: float = 300.0) -> List[ChainTraceRecord]:
        cutoff = time.time() - max(1.0, float(stale_after_s))
        def _op() -> List[ChainTraceRecord]:
            now = time.time()
            self.conn.execute(
                """
                UPDATE execution_chains
                SET status = 'pending', claim_owner = NULL, claimed_at = NULL
                WHERE status = 'processing' AND claimed_at IS NOT NULL AND claimed_at < ?
                """,
                (cutoff,),
            )
            self.conn.execute(
                """
                UPDATE execution_chains
                SET status = 'processing', claim_owner = ?, claimed_at = ?
                WHERE status = 'pending'
                """,
                (owner_id, now),
            )
            rows = self.conn.execute(
                "SELECT * FROM execution_chains WHERE status = 'processing' AND claim_owner = ? ORDER BY id ASC",
                (owner_id,),
            ).fetchall()
            return [self._row_to_chain(r) for r in rows]
        return list(self._run_write_tx(_op))

    def release_chain_trace_claim(self, chain_id: int, owner_id: Optional[str] = None):
        def _op():
            if owner_id is not None:
                self.conn.execute(
                    "UPDATE execution_chains SET status = 'pending', claim_owner = NULL, claimed_at = NULL WHERE id = ? AND status = 'processing' AND claim_owner = ?",
                    (chain_id, owner_id),
                )
            else:
                self.conn.execute(
                    "UPDATE execution_chains SET status = 'pending', claim_owner = NULL, claimed_at = NULL WHERE id = ? AND status = 'processing'",
                    (chain_id,),
                )
        self._run_write_tx(_op)

    def release_claimed_chains(self, owner_id: str) -> int:
        def _op() -> int:
            cur = self.conn.execute(
                """
                UPDATE execution_chains
                SET status = 'pending', claim_owner = NULL, claimed_at = NULL
                WHERE status = 'processing' AND claim_owner = ?
                """,
                (owner_id,),
            )
            return int(cur.rowcount)
        return int(self._run_write_tx(_op))

    def mark_chain_status(self, chain_id: int, status: str):
        def _op():
            self.conn.execute(
                "UPDATE execution_chains SET status = ?, claim_owner = NULL, claimed_at = NULL WHERE id = ?",
                (status, chain_id),
            )
            self._bump_mutation_seq_unlocked()
        self._run_write_tx(_op)

    def reclaim_stale_claims(self, stale_after_s: float = 300.0) -> Dict[str, int]:
        cutoff = time.time() - max(1.0, float(stale_after_s))
        def _op() -> Dict[str, int]:
            c_t = self.conn.execute(
                "UPDATE pending_traces SET status = 'pending', claim_owner = NULL, claimed_at = NULL WHERE status = 'processing' AND claimed_at IS NOT NULL AND claimed_at < ?",
                (cutoff,),
            ).rowcount
            c_d = self.conn.execute(
                "UPDATE drift_events SET status = 'pending', claim_owner = NULL, claimed_at = NULL WHERE status = 'processing' AND claimed_at IS NOT NULL AND claimed_at < ?",
                (cutoff,),
            ).rowcount
            c_c = self.conn.execute(
                "UPDATE execution_chains SET status = 'pending', claim_owner = NULL, claimed_at = NULL WHERE status = 'processing' AND claimed_at IS NOT NULL AND claimed_at < ?",
                (cutoff,),
            ).rowcount
            total = int(c_t + c_d + c_c)
            if total > 0:
                self._bump_mutation_seq_unlocked()
            return {"traces": int(c_t), "drifts": int(c_d), "chains": int(c_c)}
        return dict(self._run_write_tx(_op))

    # ------------------------------------------------------------------
    # Persistent Morning Diffs
    # ------------------------------------------------------------------
    def save_morning_diff(self, day: int, diff_dict: Dict[str, Any]):
        def _op():
            self.conn.execute(
                "INSERT INTO morning_diffs (day, diff_json, created_at) VALUES (?, ?, ?)",
                (day, json.dumps(diff_dict), _utc_now_iso()),
            )
            self._bump_mutation_seq_unlocked()
        self._run_write_tx(_op)

    def get_latest_morning_diff(self) -> Optional[Dict[str, Any]]:
        def _op() -> Optional[Dict[str, Any]]:
            row = self.conn.execute(
                "SELECT diff_json FROM morning_diffs ORDER BY id DESC LIMIT 1"
            ).fetchone()
            return json.loads(row["diff_json"]) if row else None
        return self._run_read(_op)

    def combined_source(self, status: str = "active") -> str:
        parts = [sk.source_code.rstrip() for sk in self.list_skills(status=status)]
        return "\n\n".join(parts)

    def export_python_module(self, path: str, status: str = "active"):
        abs_path = os.path.abspath(path)
        parent = os.path.dirname(abs_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        lock_path = abs_path + ".lock"
        lock_fp = None
        try:
            if fcntl is not None:
                lock_fp = open(lock_path, "a+", encoding="utf-8")
                fcntl.flock(lock_fp.fileno(), fcntl.LOCK_EX)

            skills = sorted(
                self.list_skills(status=status),
                key=lambda s: (s.depth, s.name),
            )
            future_lines: List[str] = []
            seen_futures: Set[str] = set()
            skill_blocks: List[Tuple[SkillRecord, str]] = []
            for sk in skills:
                kept_lines: List[str] = []
                for ln in sk.source_code.rstrip().splitlines():
                    stripped = ln.strip()
                    if stripped.startswith("from __future__ import "):
                        if stripped not in seen_futures:
                            seen_futures.add(stripped)
                            future_lines.append(stripped)
                    else:
                        kept_lines.append(ln)
                skill_blocks.append((sk, "\n".join(kept_lines).rstrip()))

            lines = [
                '"""Auto-compiled & verified Python skills exported by SleepBrain v1.5 SkillStore."""',
                "",
            ]
            if future_lines:
                lines.extend(future_lines)
                lines.append("")
            lines.extend(
                [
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
            )
            for sk, body_src in skill_blocks:
                dep_tag = f", deps={sk.dependencies}" if sk.dependencies else ""
                lines.append(
                    f"# Skill: {sk.name} v{sk.version} (depth={sk.depth}{dep_tag}, sha256={sk.sha256}, uses={sk.uses}, wins={sk.wins})"
                )
                lines.append(body_src)
                lines.append("")

            fd, tmp_path = tempfile.mkstemp(prefix=".compiled_skills_", suffix=".py", dir=parent or ".")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    f.write("\n".join(lines))
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(tmp_path, abs_path)
            except Exception:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
                raise
        finally:
            if lock_fp is not None:
                try:
                    if fcntl is not None:
                        fcntl.flock(lock_fp.fileno(), fcntl.LOCK_UN)
                finally:
                    lock_fp.close()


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
