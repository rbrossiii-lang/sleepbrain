"""
SleepBrain v5: Executable Sleep Skill Compiler ("Code-as-Memory").

Instead of writing English bullet-point notes, SleepSkillCompiler replays raw
winning traces offline during Sleep, compresses recurring multi-step patterns
into verified executable skills, rewrites traces hierarchically, and stacks
Level-2 composite skills directly on top of Level-1 skills!
"""

from collections import Counter
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple
import json
import os
from sleepbrain.procedural_world import (
    BlueprintLevel,
    ProceduralBuilderWorld,
    PRIMITIVES,
)


@dataclass
class CompiledSkill:
    name: str
    depth: int                        # 1 = built from primitives, 2+ = built on earlier skills!
    body: Tuple[str, ...]             # sequence of primitive/skill tokens
    primitives: Tuple[str, ...]       # flattened executable primitive moves
    compression_gain: int             # total tokens saved across training traces
    verified_replays: int = 0

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "depth": self.depth,
            "body": list(self.body),
            "primitive_len": len(self.primitives),
            "compression_gain": self.compression_gain,
            "verified_replays": self.verified_replays,
        }


class SkillLibrary:
    """Permanent executable skill library compiled & verified during Sleep."""

    def __init__(self):
        self.skills: Dict[str, CompiledSkill] = {}
        self.order: List[str] = []

    def add(self, skill: CompiledSkill):
        if skill.name not in self.skills:
            self.order.append(skill.name)
        self.skills[skill.name] = skill

    def expand(self, token: str) -> Tuple[str, ...]:
        if token in PRIMITIVES:
            return (token,)
        return self.skills[token].primitives

    def all_tokens(self) -> List[str]:
        return list(PRIMITIVES) + list(self.order)

    def max_depth(self) -> int:
        return max((s.depth for s in self.skills.values()), default=0)

    def save(self, path: str = "compiled_skills.json"):
        with open(path, "w") as f:
            json.dump({
                "skill_count": len(self.skills),
                "max_hierarchy_depth": self.max_depth(),
                "skills": [self.skills[k].to_dict() for k in self.order],
            }, f, indent=2)

    @classmethod
    def load(cls, path: str = "compiled_skills.json") -> "SkillLibrary":
        lib = cls()
        if not os.path.exists(path):
            return lib
        with open(path) as f:
            data = json.load(f)
        for item in data.get("skills", []):
            body = tuple(item["body"])
            prims: List[str] = []
            for tok in body:
                prims.extend(lib.expand(tok))
            lib.add(CompiledSkill(
                name=item["name"],
                depth=int(item["depth"]),
                body=body,
                primitives=tuple(prims),
                compression_gain=int(item["compression_gain"]),
                verified_replays=int(item.get("verified_replays", 0)),
            ))
        return lib


class SleepSkillCompiler:
    """
    Offline Sleep Consolidation Engine:
      1. Rewrites saved traces using existing skills.
      2. Mines the highest-compression recurring subsequence (MDL objective).
      3. Verifies the candidate skill by replaying it in a sandbox on real past levels
         to confirm 100% deterministic reproduction (zero hallucinations!).
      4. Promotes the verified skill and repeats to discover hierarchical Level-2+ skills!
    """

    def __init__(self, library: Optional[SkillLibrary] = None):
        self.library = library if library is not None else SkillLibrary()
        self.recorded_traces: List[Tuple[BlueprintLevel, Tuple[str, ...]]] = []

    def record_win(self, level: BlueprintLevel, primitive_trace: Tuple[str, ...]):
        self.recorded_traces.append((level, primitive_trace))

    def _rewrite_trace(self, tokens: Tuple[str, ...], pattern: Tuple[str, ...], skill_name: str) -> Tuple[str, ...]:
        out: List[str] = []
        i = 0
        plen = len(pattern)
        n = len(tokens)
        while i < n:
            if i + plen <= n and tokens[i : i + plen] == pattern:
                out.append(skill_name)
                i += plen
            else:
                out.append(tokens[i])
                i += 1
        return tuple(out)

    def _verify_in_sandbox(self, level: BlueprintLevel, rewritten_tokens: Tuple[str, ...],
                           candidate_name: str, candidate_prims: Tuple[str, ...]) -> bool:
        """Execute the rewritten trace with the candidate skill in a fresh sandbox world."""
        w = ProceduralBuilderWorld(level)
        for tok in rewritten_tokens:
            prims = candidate_prims if tok == candidate_name else self.library.expand(tok)
            w.step_primitives(prims)
        return w.won

    def sleep_compile(self, max_new_skills: int = 4, min_gain: int = 4) -> List[CompiledSkill]:
        """Run offline Sleep compression & sandbox verification across all recorded traces."""
        if not self.recorded_traces:
            return []

        # Start from current traces rewritten with already-known skills
        working: List[Tuple[BlueprintLevel, Tuple[str, ...]]] = []
        for lvl, prim_trace in self.recorded_traces:
            toks = prim_trace
            for sname in self.library.order:
                sk = self.library.skills[sname]
                toks = self._rewrite_trace(toks, sk.body, sname)
            working.append((lvl, toks))

        newly_compiled: List[CompiledSkill] = []
        for _ in range(max_new_skills):
            # Count all non-overlapping occurrences of candidate subsequences len 2..12
            best_pat: Optional[Tuple[str, ...]] = None
            best_gain = 0
            best_occ = 0

            for sub_len in range(2, 13):
                counts: Counter = Counter()
                for _, toks in working:
                    i = 0
                    n = len(toks)
                    while i + sub_len <= n:
                        pat = toks[i : i + sub_len]
                        counts[pat] += 1
                        i += 1
                for pat, raw_cnt in counts.items():
                    if raw_cnt < 2:
                        continue
                    # Compute exact non-overlapping count across all traces
                    non_overlap = 0
                    for _, toks in working:
                        i = 0
                        n = len(toks)
                        while i + sub_len <= n:
                            if toks[i : i + sub_len] == pat:
                                non_overlap += 1
                                i += sub_len
                            else:
                                i += 1
                    if non_overlap < 2:
                        continue
                    # Minimum Description Length compression gain:
                    # Replacing `non_overlap` copies of length `sub_len` with 1 token each saves
                    # `non_overlap * (sub_len - 1)` tokens, minus `sub_len` to store the definition!
                    gain = non_overlap * (sub_len - 1) - sub_len
                    if gain > best_gain or (gain == best_gain and best_pat is not None and len(pat) > len(best_pat)):
                        best_gain = gain
                        best_pat = pat
                        best_occ = non_overlap

            if best_pat is None or best_gain < min_gain:
                break

            # Expand candidate pattern to flat primitives & compute hierarchy depth
            flat_prims: List[str] = []
            max_child_depth = 0
            for tok in best_pat:
                if tok in self.library.skills:
                    max_child_depth = max(max_child_depth, self.library.skills[tok].depth)
                flat_prims.extend(self.library.expand(tok))
            flat_prims_t = tuple(flat_prims)

            # Skip if an identical flat primitive skill already exists
            if any(sk.primitives == flat_prims_t for sk in self.library.skills.values()):
                break

            skill_name = f"SKILL_{len(self.library.skills) + 1:02d}"
            # Sandbox replay verification across EVERY affected recorded level!
            verified_cnt = 0
            all_ok = True
            next_working: List[Tuple[BlueprintLevel, Tuple[str, ...]]] = []
            for lvl, toks in working:
                rew = self._rewrite_trace(toks, best_pat, skill_name)
                if rew != toks:
                    if not self._verify_in_sandbox(lvl, rew, skill_name, flat_prims_t):
                        all_ok = False
                        break
                    verified_cnt += 1
                next_working.append((lvl, rew))

            if not all_ok or verified_cnt == 0:
                break

            skill = CompiledSkill(
                name=skill_name,
                depth=max_child_depth + 1,
                body=best_pat,
                primitives=flat_prims_t,
                compression_gain=best_gain,
                verified_replays=verified_cnt,
            )
            self.library.add(skill)
            newly_compiled.append(skill)
            working = next_working

        return newly_compiled


class ProceduralSolver:
    """
    Beam-search Wake Solver strictly capped at `max_decisions` per level.
    All agents use the EXACT same solver and decision budget — the ONLY difference
    is whether their action toolkit contains Sleep-compiled executable skills!
    """

    def __init__(self, library: Optional[SkillLibrary] = None, max_decisions: int = 15, beam_width: int = 24):
        self.library = library if library is not None else SkillLibrary()
        self.max_decisions = max_decisions
        self.beam_width = beam_width

    def solve(self, level: BlueprintLevel) -> dict:
        target = level.target_cells
        tokens = self.library.all_tokens()
        expanded = {tok: self.library.expand(tok) for tok in tokens}

        # State in beam: (x, y, dir, painted_frozenset)
        start_state = (level.start_pos[0], level.start_pos[1], level.start_dir, frozenset())

        def heuristic(st) -> Tuple[int, int, int]:
            x, y, _, painted = st
            wrong = len(painted - target)
            if wrong > 0:
                return (-1000 - wrong, 0, 0)  # never allow painting outside blueprint!
            correct = len(painted)
            # Distance to nearest unpainted target cell
            rem = target - painted
            if not rem:
                return (10000, 0, 0)
            min_d = min(abs(x - tx) + abs(y - ty) for tx, ty in rem)
            return (correct * 10 - min_d, correct, -min_d)

        beam: List[Tuple[Tuple, Tuple[str, ...]]] = [(start_state, ())]
        visited: Set[Tuple] = {start_state}

        for step_idx in range(1, self.max_decisions + 1):
            next_cands: List[Tuple[Tuple[int, int, int], Tuple, Tuple[str, ...]]] = []
            for st, path in beam:
                w = ProceduralBuilderWorld(level)
                for tok in tokens:
                    w.restore(st)
                    won = w.step_primitives(expanded[tok])
                    ns = w.snapshot()
                    if won:
                        # Reconstruct full primitive trace for Sleep Compiler!
                        full_prims: List[str] = []
                        for t in path + (tok,):
                            full_prims.extend(expanded[t])
                        return {
                            "level_id": level.level_id,
                            "tier": level.tier,
                            "name": level.name,
                            "won": True,
                            "decisions": step_idx,
                            "primitive_steps": len(full_prims),
                            "token_path": path + (tok,),
                            "primitive_trace": tuple(full_prims),
                        }
                    # Prune any branch that paints outside the target blueprint
                    if len(ns[3] - target) > 0:
                        continue
                    if ns not in visited:
                        visited.add(ns)
                        next_cands.append((heuristic(ns), ns, path + (tok,)))

            if not next_cands:
                break
            next_cands.sort(key=lambda item: item[0], reverse=True)
            beam = [(ns, p) for _, ns, p in next_cands[: self.beam_width]]

        best_correct = max((len(st[3] & target) for st, _ in beam), default=0)
        return {
            "level_id": level.level_id,
            "tier": level.tier,
            "name": level.name,
            "won": False,
            "decisions": self.max_decisions,
            "primitive_steps": self.max_decisions,
            "token_path": (),
            "primitive_trace": (),
            "coverage": best_correct / max(1, len(target)),
        }
