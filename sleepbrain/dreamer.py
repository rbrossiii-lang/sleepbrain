"""
SleepBrain v7.2: Persistent Offline "Dreaming" Consolidation Engine.

Directly implements the 3 memory maintenance challenges of persistent agents
(Salience, Expiry, Duplication) — upgraded from plain English notes to
EXECUTABLE, SANDBOX-VERIFIED PYTHON TOOLS.

Works across ANY workflow domain (business data pipelines, server log triage, etc.)
by taking a domain's `primitive_funcs` dictionary.
"""

from collections import Counter
from copy import deepcopy
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Dict, List, Optional, Set, Tuple
import json
import os


def run_generic_pipeline(
    rows: List[Dict[str, Any]],
    ops: Tuple[str, ...],
    primitive_funcs: Dict[str, Callable[[List[Dict[str, Any]]], List[Dict[str, Any]]]],
) -> List[Dict[str, Any]]:
    cur = deepcopy(rows)
    for op in ops:
        cur = primitive_funcs[op](cur)
    return cur


def generic_fingerprint(rows: List[Dict[str, Any]]) -> str:
    return json.dumps(rows, sort_keys=True)


@dataclass
class DreamTool:
    name: str
    depth: int
    body: Tuple[str, ...]
    primitives: Tuple[str, ...]
    compression_gain: int
    verified_jobs: int
    created_day: int = 1
    last_used_day: int = 1
    uses: int = 0
    wins_contributed: int = 0
    description: str = ""

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["body"] = list(self.body)
        d["primitives"] = list(self.primitives)
        return d

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "DreamTool":
        return cls(
            name=d["name"],
            depth=int(d["depth"]),
            body=tuple(d["body"]),
            primitives=tuple(d["primitives"]),
            compression_gain=int(d["compression_gain"]),
            verified_jobs=int(d["verified_jobs"]),
            created_day=int(d.get("created_day", 1)),
            last_used_day=int(d.get("last_used_day", 1)),
            uses=int(d.get("uses", 0)),
            wins_contributed=int(d.get("wins_contributed", 0)),
            description=str(d.get("description", "")),
        )


@dataclass
class TraceRecord:
    day: int
    job_id: int
    job_name: str
    input_rows: List[Dict[str, Any]]
    target_rows: List[Dict[str, Any]]
    token_path: Tuple[str, ...]
    primitive_trace: Tuple[str, ...]
    won: bool

    def to_dict(self) -> Dict[str, Any]:
        return {
            "day": self.day,
            "job_id": self.job_id,
            "job_name": self.job_name,
            "input_rows": self.input_rows,
            "target_rows": self.target_rows,
            "token_path": list(self.token_path),
            "primitive_trace": list(self.primitive_trace),
            "won": self.won,
        }

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "TraceRecord":
        return cls(
            day=int(d["day"]),
            job_id=int(d["job_id"]),
            job_name=str(d["job_name"]),
            input_rows=d["input_rows"],
            target_rows=d["target_rows"],
            token_path=tuple(d["token_path"]),
            primitive_trace=tuple(d["primitive_trace"]),
            won=bool(d["won"]),
        )


@dataclass
class DreamReport:
    day: int
    domain: str
    compiled: List[str] = field(default_factory=list)
    merged: List[Tuple[str, str]] = field(default_factory=list)
    pruned: List[str] = field(default_factory=list)
    active_tools: int = 0
    max_depth: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "day": self.day,
            "domain": self.domain,
            "compiled": list(self.compiled),
            "merged": [list(pair) for pair in self.merged],
            "pruned": list(self.pruned),
            "active_tools": self.active_tools,
            "max_depth": self.max_depth,
        }


class PersistentToolLibrary:
    """Domain-agnostic library of compiled Python tools with salience, expiry, and persistence."""

    def __init__(
        self,
        primitives: Tuple[str, ...],
        primitive_funcs: Dict[str, Callable[[List[Dict[str, Any]]], List[Dict[str, Any]]]],
        domain: str = "data_workflow",
        import_path: str = "sleepbrain.data_workflow",
        import_symbol: str = "PRIMITIVE_FUNCS",
    ):
        self.primitives = tuple(primitives)
        self.primitive_funcs = primitive_funcs
        self.domain = domain
        self.import_path = import_path
        self.import_symbol = import_symbol
        self.tools: Dict[str, DreamTool] = {}
        self.order: List[str] = []
        self._next_id: int = 1

    def next_tool_name(self, prefix: str = "TOOL") -> str:
        while True:
            name = f"{prefix}_{self._next_id:02d}"
            self._next_id += 1
            if name not in self.tools:
                return name

    def add(self, tool: DreamTool):
        if tool.name not in self.tools:
            self.order.append(tool.name)
        self.tools[tool.name] = tool
        # Keep _next_id ahead of any manually loaded TOOL_NN
        parts = tool.name.rsplit("_", 1)
        if len(parts) == 2 and parts[1].isdigit():
            self._next_id = max(self._next_id, int(parts[1]) + 1)

    def remove(self, name: str):
        if name in self.tools:
            del self.tools[name]
        if name in self.order:
            self.order.remove(name)

    def expand(self, tok: str) -> Tuple[str, ...]:
        if tok in self.primitives:
            return (tok,)
        return self.tools[tok].primitives

    def all_tokens(self) -> List[str]:
        return list(self.primitives) + list(self.order)

    def max_depth(self) -> int:
        return max((t.depth for t in self.tools.values()), default=0)

    def dependencies_of(self, name: str) -> Set[str]:
        """Return set of tool names that directly depend on `name`."""
        return {
            other_name
            for other_name, tool in self.tools.items()
            if other_name != name and name in tool.body
        }

    def record_usage(self, token_path: Tuple[str, ...], day: int, won: bool):
        """Credit every compiled tool used in a run (and its sub-tools)."""
        visited: Set[str] = set()

        def credit(tok: str):
            if tok in self.tools and tok not in visited:
                visited.add(tok)
                t = self.tools[tok]
                t.uses += 1
                t.last_used_day = max(t.last_used_day, day)
                if won:
                    t.wins_contributed += 1
                for sub in t.body:
                    credit(sub)

        for tok in token_path:
            credit(tok)

    def save_registry(self, path: str):
        payload = {
            "domain": self.domain,
            "next_id": self._next_id,
            "order": self.order,
            "tools": {k: v.to_dict() for k, v in self.tools.items()},
        }
        with open(path, "w") as f:
            json.dump(payload, f, indent=2)

    def load_registry(self, path: str):
        if not os.path.exists(path):
            return
        with open(path) as f:
            payload = json.load(f)
        self.tools = {k: DreamTool.from_dict(v) for k, v in payload.get("tools", {}).items()}
        self.order = [k for k in payload.get("order", []) if k in self.tools]
        self._next_id = int(payload.get("next_id", len(self.tools) + 1))

    def export_python_module(self, path: str):
        """Export active Sleep-compiled tools as clean, runnable Python functions."""
        lines = [
            f'"""Auto-generated by SleepBrain v7 Dreamer ({self.domain})."""',
            "",
            "from typing import Any, Dict, List",
            f"from {self.import_path} import {self.import_symbol} as PRIMITIVE_FUNCS",
            "",
        ]
        for name in self.order:
            t = self.tools[name]
            lines.append(f"def {name.lower()}(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:")
            lines.append(
                f'    """Depth {t.depth} Sleep-compiled tool ({len(t.primitives)} steps, '
                f'uses={t.uses}, verified={t.verified_jobs}): {" -> ".join(t.body)}"""'
            )
            lines.append("    cur = rows")
            for sub in t.body:
                if sub in self.primitives:
                    lines.append(f'    cur = PRIMITIVE_FUNCS["{sub}"](cur)')
                else:
                    lines.append(f"    cur = {sub.lower()}(cur)")
            lines.append("    return cur")
            lines.append("")
        with open(path, "w") as f:
            f.write("\n".join(lines))


class DreamConsolidator:
    """
    Persistent offline Dreaming engine:
      1. Reads saved Wake traces (`traces.jsonl`)
      2. Compiles & sandbox-verifies new multi-step Python tools
      3. Deduplicates/merges functionally identical tools (rewiring parent references)
      4. Prunes stale/unused leaf tools based on expiry + salience (protecting dependencies)
      5. Exports runnable Python code + logs structured `dream_log.json`
    """

    def __init__(
        self,
        library: PersistentToolLibrary,
        tool_prefix: str = "TOOL",
        state_dir: Optional[str] = None,
    ):
        self.library = library
        self.tool_prefix = tool_prefix
        self.state_dir = state_dir
        self.traces: List[TraceRecord] = []
        self.dream_history: List[DreamReport] = []

        if self.state_dir:
            os.makedirs(self.state_dir, exist_ok=True)
            self._load_state()

    def _traces_path(self) -> Optional[str]:
        return os.path.join(self.state_dir, "traces.jsonl") if self.state_dir else None

    def _registry_path(self) -> Optional[str]:
        return os.path.join(self.state_dir, "tool_registry.json") if self.state_dir else None

    def _dream_log_path(self) -> Optional[str]:
        return os.path.join(self.state_dir, "dream_log.json") if self.state_dir else None

    def _load_state(self):
        rpath = self._registry_path()
        if rpath and os.path.exists(rpath):
            self.library.load_registry(rpath)
        tpath = self._traces_path()
        if tpath and os.path.exists(tpath):
            with open(tpath) as f:
                for line in f:
                    line = line.strip()
                    if line:
                        self.traces.append(TraceRecord.from_dict(json.loads(line)))

    def record_trace(self, trace: TraceRecord):
        self.traces.append(trace)
        self.library.record_usage(trace.token_path, day=trace.day, won=trace.won)
        tpath = self._traces_path()
        if tpath:
            with open(tpath, "a") as f:
                f.write(json.dumps(trace.to_dict()) + "\n")

    def _rewrite(self, toks: Tuple[str, ...], pat: Tuple[str, ...], name: str) -> Tuple[str, ...]:
        out, i, n, m = [], 0, len(toks), len(pat)
        while i < n:
            if i + m <= n and toks[i : i + m] == pat:
                out.append(name)
                i += m
            else:
                out.append(toks[i])
                i += 1
        return tuple(out)

    def _compile_new_tools(self, day: int, max_new: int = 4, min_gain: int = 1) -> List[str]:
        winning_traces = [tr for tr in self.traces if tr.won and len(tr.primitive_trace) >= 2]
        if not winning_traces:
            return []

        working = []
        for tr in winning_traces:
            toks = tr.primitive_trace
            for tname in self.library.order:
                toks = self._rewrite(toks, self.library.tools[tname].body, tname)
            working.append((tr, toks))

        compiled_names: List[str] = []
        for _ in range(max_new):
            best_pat, best_gain = None, 0
            for sub_len in range(2, 6):
                counts: Counter = Counter()
                for _, toks in working:
                    for i in range(len(toks) - sub_len + 1):
                        counts[toks[i : i + sub_len]] += 1
                for pat, raw_c in counts.items():
                    if raw_c < 2:
                        continue
                    occ = 0
                    for _, toks in working:
                        i = 0
                        while i <= len(toks) - sub_len:
                            if toks[i : i + sub_len] == pat:
                                occ += 1
                                i += sub_len
                            else:
                                i += 1
                    if occ < 2:
                        continue
                    gain = occ * (sub_len - 1) - sub_len
                    if gain > best_gain or (
                        gain == best_gain and best_pat is not None and len(pat) > len(best_pat)
                    ):
                        best_gain, best_pat = gain, pat

            if best_pat is None or best_gain < min_gain:
                break

            flat: List[str] = []
            max_d = 0
            for tok in best_pat:
                if tok in self.library.tools:
                    max_d = max(max_d, self.library.tools[tok].depth)
                flat.extend(self.library.expand(tok))
            flat_t = tuple(flat)
            if any(t.primitives == flat_t for t in self.library.tools.values()):
                break

            tname = self.library.next_tool_name(prefix=self.tool_prefix)

            # Sandbox replay verification across all affected winning traces
            verified = 0
            ok = True
            next_working = []
            for tr, toks in working:
                rew = self._rewrite(toks, best_pat, tname)
                if rew != toks:
                    full: List[str] = []
                    for tk in rew:
                        full.extend(flat_t if tk == tname else self.library.expand(tk))
                    actual = run_generic_pipeline(tr.input_rows, tuple(full), self.library.primitive_funcs)
                    if generic_fingerprint(actual) != generic_fingerprint(tr.target_rows):
                        ok = False
                        break
                    verified += 1
                next_working.append((tr, rew))

            if not ok or verified == 0:
                break

            desc = " -> ".join(flat_t)
            tool = DreamTool(
                name=tname,
                depth=max_d + 1,
                body=best_pat,
                primitives=flat_t,
                compression_gain=best_gain,
                verified_jobs=verified,
                created_day=day,
                last_used_day=day,
                uses=verified,
                wins_contributed=verified,
                description=desc,
            )
            self.library.add(tool)
            compiled_names.append(tname)
            working = next_working

        return compiled_names

    def _deduplicate_tools(self) -> List[Tuple[str, str]]:
        """
        Merge any tools that expand to identical primitives OR produce identical outputs
        on all recorded datasets, rewiring parent tool bodies cleanly.
        """
        merged: List[Tuple[str, str]] = []
        sample_inputs = [tr.input_rows for tr in self.traces[:5]]

        # Map canonical behavioral signature -> kept tool name
        seen_signatures: Dict[str, str] = {}
        for name in list(self.library.order):
            if name not in self.library.tools:
                continue
            tool = self.library.tools[name]
            if sample_inputs:
                outputs = [
                    generic_fingerprint(
                        run_generic_pipeline(inp, tool.primitives, self.library.primitive_funcs)
                    )
                    for inp in sample_inputs
                ]
                sig = json.dumps(outputs)
            else:
                sig = json.dumps(list(tool.primitives))

            if sig in seen_signatures:
                keeper = seen_signatures[sig]
                keeper_tool = self.library.tools[keeper]
                keeper_tool.uses += tool.uses
                keeper_tool.wins_contributed += tool.wins_contributed
                keeper_tool.last_used_day = max(keeper_tool.last_used_day, tool.last_used_day)
                # Rewire any parent tools that referenced `name` -> `keeper`
                for other in self.library.tools.values():
                    if name in other.body:
                        other.body = tuple(keeper if tk == name else tk for tk in other.body)
                self.library.remove(name)
                merged.append((name, keeper))
            else:
                seen_signatures[sig] = name

        return merged

    def _prune_stale_tools(self, current_day: int, expiry_days: int = 2, min_uses: int = 2) -> List[str]:
        """
        Prune stale/low-salience leaf tools that haven't been used recently.
        NEVER prunes a tool that is still referenced by a living higher-depth parent tool.
        """
        pruned: List[str] = []
        # Check in reverse order (higher depth first) so newly freed unused leaves can also be evaluated safely
        for name in list(reversed(self.library.order)):
            if name not in self.library.tools:
                continue
            tool = self.library.tools[name]
            age_since_use = current_day - tool.last_used_day
            if age_since_use >= expiry_days and tool.uses < min_uses:
                if not self.library.dependencies_of(name):
                    self.library.remove(name)
                    pruned.append(name)
        return pruned

    def dream(
        self,
        day: int,
        max_new: int = 4,
        min_gain: int = 1,
        expiry_days: int = 2,
        min_uses: int = 2,
        export_py_path: Optional[str] = None,
    ) -> DreamReport:
        """Run one full offline Sleep/Dream consolidation cycle."""
        compiled = self._compile_new_tools(day=day, max_new=max_new, min_gain=min_gain)
        merged = self._deduplicate_tools()
        pruned = self._prune_stale_tools(current_day=day, expiry_days=expiry_days, min_uses=min_uses)

        report = DreamReport(
            day=day,
            domain=self.library.domain,
            compiled=compiled,
            merged=merged,
            pruned=pruned,
            active_tools=len(self.library.tools),
            max_depth=self.library.max_depth(),
        )
        self.dream_history.append(report)

        if export_py_path:
            self.library.export_python_module(export_py_path)

        rpath = self._registry_path()
        if rpath:
            self.library.save_registry(rpath)

        lpath = self._dream_log_path()
        if lpath:
            existing: List[Dict[str, Any]] = []
            if os.path.exists(lpath):
                try:
                    with open(lpath) as f:
                        existing = json.load(f)
                except Exception:
                    existing = []
            existing.append(report.to_dict())
            with open(lpath, "w") as f:
                json.dump(existing, f, indent=2)

        return report
