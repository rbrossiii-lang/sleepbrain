"""
SleepBrain v1.0 (Day 1): Persistent SQLite Skill Store & Zero-Leakage BM25 Retriever.

Key properties:
  - SQLite WAL-mode persistence (`store.db`) for safe concurrent Wake reads + atomic Sleep writes.
  - Replayable Evidence: every compiled skill carries its golden input/output assertions
    and SHA-256 content hash for regression-gating and drift detection.
  - Lifecycle management: `active | quarantined | pruned`.
  - Pure BM25/TF-IDF `SkillRetriever`: retrieves relevant skills using ONLY task description
    and input schema keys — ZERO hardcoded skill names, ZERO oracle leakage!
"""

from dataclasses import dataclass, field
import hashlib
import json
import math
import os
import re
import sqlite3
from typing import Any, Dict, List, Optional, Tuple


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

    def __post_init__(self):
        if not self.sha256:
            self.sha256 = hashlib.sha256(self.source_code.encode("utf-8")).hexdigest()[:16]


class SkillStore:
    """SQLite (WAL) persistent store for verified Sleep-compiled Python skills."""

    def __init__(self, db_path: str = ":memory:"):
        self.db_path = db_path
        if db_path != ":memory:":
            parent = os.path.dirname(os.path.abspath(db_path))
            if parent:
                os.makedirs(parent, exist_ok=True)
        self.conn = sqlite3.connect(db_path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        if db_path != ":memory:":
            self.conn.execute("PRAGMA journal_mode=WAL;")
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
                status TEXT NOT NULL,
                uses INTEGER NOT NULL DEFAULT 0,
                wins INTEGER NOT NULL DEFAULT 0,
                failures INTEGER NOT NULL DEFAULT 0,
                tokens_saved INTEGER NOT NULL DEFAULT 0,
                ms_saved REAL NOT NULL DEFAULT 0.0,
                created_day INTEGER NOT NULL DEFAULT 1,
                last_used_day INTEGER NOT NULL DEFAULT 1
            )
            """
        )
        self.conn.commit()

    def close(self):
        self.conn.close()

    def upsert(self, skill: SkillRecord):
        skill.sha256 = hashlib.sha256(skill.source_code.encode("utf-8")).hexdigest()[:16]
        self.conn.execute(
            """
            INSERT INTO skills (
                name, version, sha256, signature, docstring, source_code,
                input_schema_keys, evidence, status, uses, wins, failures,
                tokens_saved, ms_saved, created_day, last_used_day
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(name) DO UPDATE SET
                version=excluded.version,
                sha256=excluded.sha256,
                signature=excluded.signature,
                docstring=excluded.docstring,
                source_code=excluded.source_code,
                input_schema_keys=excluded.input_schema_keys,
                evidence=excluded.evidence,
                status=excluded.status,
                uses=excluded.uses,
                wins=excluded.wins,
                failures=excluded.failures,
                tokens_saved=excluded.tokens_saved,
                ms_saved=excluded.ms_saved,
                last_used_day=excluded.last_used_day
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
                skill.status,
                skill.uses,
                skill.wins,
                skill.failures,
                skill.tokens_saved,
                skill.ms_saved,
                skill.created_day,
                skill.last_used_day,
            ),
        )
        self.conn.commit()

    @staticmethod
    def _row_to_skill(row: sqlite3.Row) -> SkillRecord:
        return SkillRecord(
            name=row["name"],
            version=row["version"],
            sha256=row["sha256"],
            signature=row["signature"],
            docstring=row["docstring"],
            source_code=row["source_code"],
            input_schema_keys=json.loads(row["input_schema_keys"]),
            evidence=[EvidenceCase.from_dict(x) for x in json.loads(row["evidence"])],
            status=row["status"],
            uses=row["uses"],
            wins=row["wins"],
            failures=row["failures"],
            tokens_saved=row["tokens_saved"],
            ms_saved=row["ms_saved"],
            created_day=row["created_day"],
            last_used_day=row["last_used_day"],
        )

    def get(self, name: str) -> Optional[SkillRecord]:
        row = self.conn.execute("SELECT * FROM skills WHERE name = ?", (name,)).fetchone()
        return self._row_to_skill(row) if row else None

    def list_skills(self, status: Optional[str] = "active") -> List[SkillRecord]:
        if status is None:
            rows = self.conn.execute("SELECT * FROM skills ORDER BY name").fetchall()
        else:
            rows = self.conn.execute(
                "SELECT * FROM skills WHERE status = ? ORDER BY name", (status,)
            ).fetchall()
        return [self._row_to_skill(r) for r in rows]

    def set_status(self, name: str, status: str):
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
        self.conn.execute(
            """
            UPDATE skills
            SET uses = uses + 1,
                wins = wins + ?,
                failures = failures + ?,
                tokens_saved = tokens_saved + ?,
                ms_saved = ms_saved + ?,
                last_used_day = MAX(last_used_day, ?)
            WHERE name = ?
            """,
            (1 if won else 0, 0 if won else 1, tokens_saved, ms_saved, day, name),
        )
        self.conn.commit()

    def prune_stale(self, current_day: int, expiry_days: int = 3, min_uses: int = 2) -> List[str]:
        pruned = []
        for sk in self.list_skills(status="active"):
            if (current_day - sk.last_used_day) >= expiry_days and sk.uses < min_uses:
                self.set_status(sk.name, "pruned")
                pruned.append(sk.name)
        return pruned

    def combined_source(self, status: str = "active") -> str:
        parts = [sk.source_code.rstrip() for sk in self.list_skills(status=status)]
        return "\n\n".join(parts)

    def export_python_module(self, path: str, status: str = "active"):
        lines = [
            '"""Auto-compiled & verified Python skills exported by SleepBrain v1.0 SkillStore."""',
            "",
            "import collections",
            "import copy",
            "import datetime",
            "import itertools",
            "import json",
            "import math",
            "import re",
            "import statistics",
            "",
        ]
        for sk in self.list_skills(status=status):
            lines.append(f"# Skill: {sk.name} v{sk.version} (sha256={sk.sha256}, uses={sk.uses}, wins={sk.wins})")
            lines.append(sk.source_code.rstrip())
            lines.append("")
        with open(path, "w") as f:
            f.write("\n".join(lines))


def _tokenize(text: str) -> List[str]:
    """Split identifiers (snake_case / camelCase / punctuation) into lowercase lexical tokens."""
    expanded = re.sub(r"([a-z])([A-Z])", r"\1 \2", text)
    raw_tokens = re.findall(r"[a-z0-9]+", expanded.lower())
    # Simple lightweight suffix stripping so 'invoices' matches 'invoice', 'dates' matches 'date'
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
        # Repeat name & docstring slightly for stronger lexical signal
        blob = f"{skill.name} {skill.name} {skill.signature} {skill.docstring} {' '.join(skill.input_schema_keys)}"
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

        # Document frequency per term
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
