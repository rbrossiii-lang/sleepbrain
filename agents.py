"""
Three Head-to-Head World-Model Learning Agents:
1. EagerAgent (Unconstrained Baseline): commits causal rules after 1 co-occurrence
   (models epistemic over-commitment seen in Direct LLMs / Schema on ARC-AGI-3).
2. EpistemicAgent (Wake-Only Epistemic Gate): separates uncommitted exploration
   buffer from falsification-gated world model; filters out autonomous distractors.
3. WakeSleepAgent (Full Continual Learner): adds an offline Sleep Consolidation
   phase that compresses verified traces into surface-invariant relational schemas
   in a permanent Cognitive Library, transferring them to brand-new unfamiliar worlds.
"""

from collections import deque
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple
from env_worlds import UnfamiliarWorld, DIRS


@dataclass
class RunMetrics:
    world_id: int
    n_mechanisms: int
    won: bool
    steps: int
    false_rules_committed: int  # wm_wrong_conclusion count
    true_rules_discovered: int
    total_true_rules: int
    library_size: int = 0


def bfs_path(obs: dict, target: Tuple[int, int], avoid_closed: bool = True,
             avoid_cells: Optional[Set[Tuple[int, int]]] = None) -> Optional[List[str]]:
    """Shortest path of movement actions from obs['pos'] to target."""
    start = obs["pos"]
    if start == target:
        return []
    size = obs["size"]
    walls = obs["walls"]
    closed_positions = set()
    if avoid_closed:
        for sym, pos in obs["objects"].items():
            if obs["states"].get(sym) in ("closed", "present"):
                closed_positions.add(pos)
    extra_avoid = avoid_cells or set()

    q = deque([(start, [])])
    seen = {start}
    while q:
        (r, c), path = q.popleft()
        for act, (dr, dc) in DIRS.items():
            nr, nc = r + dr, c + dc
            if not (0 <= nr < size and 0 <= nc < size):
                continue
            if (nr, nc) in seen or (nr, nc) in walls:
                continue
            if (nr, nc) != target and ((nr, nc) in closed_positions or (nr, nc) in extra_avoid):
                continue
            npath = path + [act]
            if (nr, nc) == target:
                return npath
            seen.add((nr, nc))
            q.append(((nr, nc), npath))
    return None


def bfs_adjacent(obs: dict, obj_pos: Tuple[int, int],
                 avoid_cells: Optional[Set[Tuple[int, int]]] = None) -> Optional[List[str]]:
    """Shortest path to any cell adjacent to (or equal to) obj_pos."""
    r0, c0 = obj_pos
    cands = [(r0, c0)] + [(r0 + dr, c0 + dc) for dr, dc in DIRS.values()]
    best = None
    for cell in cands:
        if not (0 <= cell[0] < obs["size"] and 0 <= cell[1] < obs["size"]):
            continue
        if cell in obs["walls"]:
            continue
        # Don't stand on a closed blocker or movable object
        is_blocked = any(
            obs["objects"].get(s) == cell and obs["states"].get(s) in ("closed", "present")
            for s in obs["objects"]
        )
        if is_blocked:
            continue
        p = bfs_path(obs, cell, avoid_closed=True, avoid_cells=avoid_cells)
        if p is not None and (best is None or len(p) < len(best)):
            best = p
    return best


class BaseWorldAgent:
    """Shared execution shell; subclasses differ strictly in learning & memory."""

    def __init__(self, max_steps: int = 160):
        self.max_steps = max_steps

    def solve_world(self, env: UnfamiliarWorld) -> RunMetrics:
        raise NotImplementedError


class EagerAgent(BaseWorldAgent):
    """
    Baseline modeling Epistemic Over-Commitment:
    - Commits ANY state change co-occurring with an action as a causal rule.
    - Gets fooled by autonomous distractors (committing false rules and wasting
      steps repeatedly interacting with distractors).
    - No cross-world sleep consolidation.
    """

    def solve_world(self, env: UnfamiliarWorld) -> RunMetrics:
        obs = env.reset()
        committed_rules: Set[Tuple[str, str, str]] = set()
        false_commits = 0
        probed_interact: Set[str] = set()
        probed_push: Set[str] = set()
        distractor_chase_count = 0

        def take(act: str):
            nonlocal obs, false_commits
            prev = obs
            obs, won = env.step(act)
            # EAGER RULE COMMITMENT: any object whose state changed is blamed on the
            # nearest object we just acted near — zero falsification check!
            changed = [
                s for s in obs["states"]
                if prev["states"].get(s) != obs["states"].get(s)
            ]
            # Find object adjacent to previous pos
            pr, pc = prev["pos"]
            adj = {(pr, pc)} | {(pr + dr, pc + dc) for dr, dc in DIRS.values()}
            near_syms = [s for s, p in prev["objects"].items() if p in adj]

            if act == "INTERACT" and near_syms:
                src = near_syms[0]
                for tgt in changed:
                    if tgt != src:
                        rule = (src, "toggles", tgt)
                        if rule not in committed_rules:
                            committed_rules.add(rule)
                            if rule not in env.spec.true_relations:
                                false_commits += 1
                    else:
                        # Spurious self-toggle (e.g. distractor flipped on this step!)
                        # Eager agent assumes this object controls ANY closed blocker
                        closed_b = [b for b, st in obs["states"].items() if st == "closed"]
                        if closed_b:
                            rule = (src, "toggles", closed_b[0])
                            if rule not in committed_rules:
                                committed_rules.add(rule)
                                if rule not in env.spec.true_relations:
                                    false_commits += 1
            if len(obs["inventory"]) > len(prev["inventory"]):
                new_item = (set(obs["inventory"]) - set(prev["inventory"])).pop()
                for b, st in obs["states"].items():
                    if st == "closed":
                        rule = (new_item, "unlocks", b)
                        if rule not in committed_rules:
                            committed_rules.add(rule)
                            if rule not in env.spec.true_relations:
                                false_commits += 1
            return won

        while not obs["won"] and obs["steps"] < self.max_steps:
            # 1. If goal is directly reachable, walk to it!
            gpath = bfs_path(obs, obs["goal"])
            if gpath is not None:
                for a in gpath:
                    if take(a) or obs["steps"] >= self.max_steps:
                        break
                continue

            # 2. If we committed a false rule about a distractor, eager agent wastes
            #    steps re-poking it trying to get the blocker to open!
            spurious = [
                (s, t) for (s, rel, t) in committed_rules
                if rel == "toggles" and obs["states"].get(t) == "closed"
                and s in obs["objects"] and s in probed_interact
                and distractor_chase_count < 3
            ]
            if spurious:
                s, _ = spurious[0]
                p = bfs_adjacent(obs, obs["objects"][s])
                if p is not None:
                    distractor_chase_count += 1
                    for a in p:
                        if take(a) or obs["steps"] >= self.max_steps:
                            break
                    if obs["steps"] < self.max_steps:
                        take("INTERACT")
                    continue

            # 3. Try interacting with any reachable unprobed object (arbitrary order)
            acted = False
            for sym, pos in list(obs["objects"].items()):
                if sym in probed_interact:
                    continue
                if obs["states"].get(sym) == "closed" and not obs["inventory"]:
                    continue
                p = bfs_adjacent(obs, pos)
                if p is not None:
                    for a in p:
                        if take(a) or obs["steps"] >= self.max_steps:
                            break
                    if obs["steps"] < self.max_steps:
                        probed_interact.add(sym)
                        take("INTERACT")
                    acted = True
                    break
            if acted:
                continue

            # 4. If carrying an inventory item, try interacting with reachable closed blockers
            if obs["inventory"]:
                for sym, pos in list(obs["objects"].items()):
                    if obs["states"].get(sym) == "closed":
                        p = bfs_adjacent(obs, pos)
                        if p is not None:
                            for a in p:
                                if take(a) or obs["steps"] >= self.max_steps:
                                    break
                            if obs["steps"] < self.max_steps:
                                take("INTERACT")
                            acted = True
                            break
            if acted:
                continue

            # 5. Try pushing any reachable present object toward any other reachable object
            acted = self._try_push_probe(obs, take, probed_push)
            if not acted:
                # Reset probed sets if stuck
                if probed_interact:
                    probed_interact.clear()
                else:
                    break

        true_found = len(committed_rules & env.spec.true_relations)
        return RunMetrics(
            world_id=env.spec.world_id,
            n_mechanisms=len([m for m in env.spec.mechanisms if m != "distractor"]),
            won=obs["won"],
            steps=obs["steps"],
            false_rules_committed=false_commits,
            true_rules_discovered=true_found,
            total_true_rules=len(env.spec.true_relations),
            library_size=0,
        )

    def _try_push_probe(self, obs, take, probed_push: Set[str]) -> bool:
        present = [s for s, st in obs["states"].items() if st == "present"]
        targets = [s for s, st in obs["states"].items() if st in ("idle", "present")]
        for bsym in present:
            if bsym in probed_push or bsym not in obs["objects"]:
                continue
            bpos = obs["objects"][bsym]
            for tsym in targets:
                if tsym == bsym or tsym not in obs["objects"]:
                    continue
                tpos = obs["objects"][tsym]
                dr = tpos[0] - bpos[0]
                dc = tpos[1] - bpos[1]
                if abs(dr) + abs(dc) == 1:
                    push_from = (bpos[0] - dr, bpos[1] - dc)
                    act_name = next(k for k, v in DIRS.items() if v == (dr, dc))
                    p = bfs_path(obs, push_from, avoid_cells={bpos})
                    if p is not None:
                        probed_push.add(bsym)
                        for a in p:
                            if take(a) or obs["steps"] >= self.max_steps:
                                return True
                        if obs["steps"] < self.max_steps:
                            take(act_name)
                        return True
        return False


class EpistemicAgent(BaseWorldAgent):
    """
    Wake-Only Epistemically-Gated Learner (our ARC-AGI-3 insight):
    - Maintains an Uncommitted Buffer of transitions.
    - Tracks autonomous state changes (objects that change when NOT adjacent to agent)
      and immediately falsifies causal hypotheses involving autonomous distractors!
    - Only commits a causal rule after observing an intervention-locked state change
      where the source was actively acted upon and the target was NOT autonomous.
    - Starts fresh on each world (no Sleep Consolidation).
    """

    def __init__(self, max_steps: int = 160):
        super().__init__(max_steps=max_steps)

    def _execute_world(self, env: UnfamiliarWorld, cognitive_library: Optional[dict] = None) -> Tuple[RunMetrics, List[dict]]:
        obs = env.reset()
        autonomous_objs: Set[str] = set()
        committed_rules: Set[Tuple[str, str, str]] = set()
        verified_traces: List[dict] = []
        false_commits = 0

        probed_interact: Set[str] = set()
        probed_unlock: Set[Tuple[str, str]] = set()
        probed_push: Set[str] = set()

        def take(act: str):
            nonlocal obs, false_commits
            prev = obs
            obs, won = env.step(act)

            pr, pc = prev["pos"]
            adj = {(pr, pc)} | {(pr + dr, pc + dc) for dr, dc in DIRS.values()}
            near_syms = [s for s, p in prev["objects"].items() if p in adj]

            # 1) EPISTEMIC FALSIFICATION CHECK:
            #    Any object whose state changed while we did NOT interact with it
            #    and did NOT move any block onto it is an AUTONOMOUS process (distractor),
            #    not a causal effect of our intervention!
            for s, new_st in obs["states"].items():
                old_st = prev["states"].get(s)
                if old_st is not None and new_st != old_st:
                    if act != "INTERACT" and new_st.startswith("phase_"):
                        autonomous_objs.add(s)
                    elif act != "INTERACT" and s not in near_syms and old_st not in ("closed", "open", "idle", "pressed"):
                        autonomous_objs.add(s)

            # 2) COMMIT ONLY INTERVENTION-VERIFIED CAUSAL DELTAS
            # Case A: INTERACT toggled a remote closed/open blocker
            if act == "INTERACT" and near_syms:
                for src in near_syms:
                    if src in autonomous_objs:
                        continue
                    for tgt, new_st in obs["states"].items():
                        old_st = prev["states"].get(tgt)
                        if tgt != src and tgt not in autonomous_objs and old_st == "closed" and new_st == "open":
                            # Distinguish switch->barrier vs key->door
                            if prev["states"].get(src) == "idle" and obs["states"].get(src) == "active":
                                rule = (src, "toggles", tgt)
                                if rule not in committed_rules:
                                    committed_rules.add(rule)
                                    verified_traces.append({
                                        "schema": "TOGGLE_OPENS_BLOCKER",
                                        "src_init_state": "idle",
                                        "tgt_init_state": "closed",
                                        "action": "INTERACT",
                                    })
                                    if rule not in env.spec.true_relations:
                                        false_commits += 1
                            elif prev["inventory"]:
                                key_sym = prev["inventory"][0]
                                rule = (key_sym, "unlocks", tgt)
                                if rule not in committed_rules:
                                    committed_rules.add(rule)
                                    verified_traces.append({
                                        "schema": "COLLECT_UNLOCKS_BLOCKER",
                                        "src_init_state": "present",
                                        "tgt_init_state": "closed",
                                        "action": "COLLECT_THEN_INTERACT",
                                    })
                                    if rule not in env.spec.true_relations:
                                        false_commits += 1

            # Case B: PUSH moved a block onto a plate and opened a remote gate
            if act in DIRS:
                moved_objs = [
                    s for s in obs["objects"]
                    if s in prev["objects"] and obs["objects"][s] != prev["objects"][s]
                ]
                if moved_objs:
                    bsym = moved_objs[0]
                    for tgt, new_st in obs["states"].items():
                        if prev["states"].get(tgt) == "closed" and new_st == "open":
                            rule = (bsym, "presses_to_open", tgt)
                            if rule not in committed_rules:
                                committed_rules.add(rule)
                                verified_traces.append({
                                    "schema": "PUSH_ONTO_PLATE_OPENS_BLOCKER",
                                    "src_init_state": "present",
                                    "tgt_init_state": "closed",
                                    "action": "PUSH_TO_IDLE",
                                })
                                if rule not in env.spec.true_relations:
                                    false_commits += 1

            # Record autonomous distractors for sleep consolidation
            for a_sym in autonomous_objs:
                verified_traces.append({
                    "schema": "AUTONOMOUS_DISTRACTOR",
                    "src_init_state": "phase",
                    "action": "IGNORE",
                })

            return won

        # WAKE PHASE 1: Brief Uncommitted Novel Exploration (2 steps)
        # Just taking 2 cheap exploratory moves reveals any autonomous/flashing
        # distractors BEFORE we ever commit to walking across the room to poke them!
        lib = cognitive_library or {}
        use_lib = len(lib) > 0

        if not use_lib:
            # Without a sleep library, do 2 uncommitted exploratory steps to detect autonomous distractors
            for _ in range(2):
                if obs["won"] or obs["steps"] >= self.max_steps:
                    break
                moved = False
                for a, (dr, dc) in DIRS.items():
                    nr, nc = obs["pos"][0] + dr, obs["pos"][1] + dc
                    if 0 <= nr < obs["size"] and 0 <= nc < obs["size"] and (nr, nc) not in obs["walls"]:
                        if all(obs["objects"].get(s) != (nr, nc) for s in obs["objects"]):
                            take(a)
                            moved = True
                            break
                if not moved:
                    break

        # WAKE PHASE 2: Goal-directed planning + schema-guided / falsification-gated probing
        while not obs["won"] and obs["steps"] < self.max_steps:
            # 1. If goal is reachable, go straight to goal
            gpath = bfs_path(obs, obs["goal"])
            if gpath is not None:
                for a in gpath:
                    if take(a) or obs["steps"] >= self.max_steps:
                        break
                continue

            # If using Sleep Library, immediately mark any phase_* object as autonomous
            # based on consolidated SCHEMA: AUTONOMOUS_DISTRACTOR!
            if use_lib and "AUTONOMOUS_DISTRACTOR" in lib:
                for s, st in obs["states"].items():
                    if st.startswith("phase_"):
                        autonomous_objs.add(s)

            # 2. If carrying an inventory item, unlock any reachable closed blocker first!
            acted = False
            if obs["inventory"]:
                key_sym = obs["inventory"][0]
                for sym, pos in list(obs["objects"].items()):
                    if obs["states"].get(sym) == "closed" and (key_sym, sym) not in probed_unlock:
                        p = bfs_adjacent(obs, pos)
                        if p is not None:
                            probed_unlock.add((key_sym, sym))
                            for a in p:
                                if take(a) or obs["steps"] >= self.max_steps:
                                    break
                            if obs["steps"] < self.max_steps:
                                take("INTERACT")
                            acted = True
                            break
            if acted:
                continue

            # 3. Prioritize candidate interactions!
            #    - EpistemicAgent (no library): probes reachable non-autonomous objects in arbitrary order.
            #    - WakeSleepAgent (with library): uses consolidated schemas to immediately bind
            #      high-value roles (switches='idle' not adjacent to a pushable block, keys='present'
            #      not adjacent to an idle plate, push-pairs='present'+'idle' adjacent!) and skips
            #      wasted INTERACT probes on pushable blocks & pressure plates!
            if use_lib and "PUSH_ONTO_PLATE_OPENS_BLOCKER" in lib:
                # Immediately recognize & execute pushable-block -> adjacent idle plate pairs!
                acted = self._try_push_probe(obs, take, probed_push, autonomous_objs)
                if acted:
                    continue

            # Build candidate INTERACT list
            candidates = []
            for sym, pos in list(obs["objects"].items()):
                if sym in probed_interact or sym in autonomous_objs:
                    continue
                st = obs["states"].get(sym)
                if st in ("closed", "open", "active", "pressed"):
                    continue
                # If Sleep Library knows PUSH_ONTO_PLATE, skip wasting INTERACT on
                # a block/plate pair that sits right next to each other!
                if use_lib and "PUSH_ONTO_PLATE_OPENS_BLOCKER" in lib:
                    is_plate_pair = False
                    for osym, opos in obs["objects"].items():
                        if osym != sym and abs(pos[0] - opos[0]) + abs(pos[1] - opos[1]) == 1:
                            if {st, obs["states"].get(osym)} == {"present", "idle"}:
                                is_plate_pair = True
                                break
                    if is_plate_pair:
                        continue
                p = bfs_adjacent(obs, pos)
                if p is not None:
                    # With library, sort by distance (nearest high-value causal object first)
                    priority = len(p) if use_lib else 0
                    candidates.append((priority, sym, p))

            if candidates:
                if use_lib:
                    candidates.sort(key=lambda x: x[0])
                _, sym, p = candidates[0]
                probed_interact.add(sym)
                for a in p:
                    if take(a) or obs["steps"] >= self.max_steps:
                        break
                if obs["steps"] < self.max_steps:
                    take("INTERACT")
                continue

            # 4. Fallback: try push probes (for EpistemicAgent without library)
            acted = self._try_push_probe(obs, take, probed_push, autonomous_objs)
            if not acted:
                break

        true_found = len(committed_rules & env.spec.true_relations)
        metrics = RunMetrics(
            world_id=env.spec.world_id,
            n_mechanisms=len([m for m in env.spec.mechanisms if m != "distractor"]),
            won=obs["won"],
            steps=obs["steps"],
            false_rules_committed=false_commits,
            true_rules_discovered=true_found,
            total_true_rules=len(env.spec.true_relations),
            library_size=len(lib),
        )
        return metrics, verified_traces

    def _try_push_probe(self, obs, take, probed_push: Set[str], autonomous_objs: Set[str]) -> bool:
        present = [s for s, st in obs["states"].items() if st == "present" and s not in autonomous_objs]
        plates = [s for s, st in obs["states"].items() if st == "idle" and s not in autonomous_objs]
        for bsym in present:
            if bsym in probed_push or bsym not in obs["objects"]:
                continue
            bpos = obs["objects"][bsym]
            for tsym in plates:
                if tsym not in obs["objects"]:
                    continue
                tpos = obs["objects"][tsym]
                dr = tpos[0] - bpos[0]
                dc = tpos[1] - bpos[1]
                if abs(dr) + abs(dc) == 1:
                    push_from = (bpos[0] - dr, bpos[1] - dc)
                    if not (0 <= push_from[0] < obs["size"] and 0 <= push_from[1] < obs["size"]):
                        continue
                    act_name = next(k for k, v in DIRS.items() if v == (dr, dc))
                    p = bfs_path(obs, push_from, avoid_cells={bpos})
                    if p is not None:
                        probed_push.add(bsym)
                        for a in p:
                            if take(a) or obs["steps"] >= self.max_steps:
                                return True
                        if obs["steps"] < self.max_steps:
                            take(act_name)
                        return True
        return False

    def solve_world(self, env: UnfamiliarWorld) -> RunMetrics:
        metrics, _ = self._execute_world(env, cognitive_library=None)
        return metrics


class WakeSleepAgent(EpistemicAgent):
    """
    Full Test-Time Continual Learner:
    - Runs Wake Phase with Epistemic Gate.
    - Runs Offline Sleep Consolidation after each world to compress verified
      causal traces into permanent, surface-invariant relational schemas.
    """

    def __init__(self, max_steps: int = 160):
        super().__init__(max_steps=max_steps)
        self.cognitive_library: Dict[str, int] = {}  # schema_name -> consolidation count

    def sleep_consolidate(self, verified_traces: List[dict]):
        """Offline compression: promote verified surface-invariant schemas."""
        seen_in_world = set()
        for tr in verified_traces:
            schema = tr["schema"]
            if schema not in seen_in_world:
                seen_in_world.add(schema)
                self.cognitive_library[schema] = self.cognitive_library.get(schema, 0) + 1

    def solve_world(self, env: UnfamiliarWorld) -> RunMetrics:
        metrics, traces = self._execute_world(env, cognitive_library=self.cognitive_library)
        self.sleep_consolidate(traces)
        metrics.library_size = len(self.cognitive_library)
        return metrics
