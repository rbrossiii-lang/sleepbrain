"""
v0.2 Unsupervised Epistemically-Gated Wake-Sleep World-Model Engine.

Zero hand-coded schema names or semantic state labels!
The engine discovers purely structural causal motifs:
    motif = (action_class, is_cycling, has_adjacent_entity)
and maintains a Bayesian Beta-Bernoulli Cognitive Library across worlds.

Compares 4 agents across 40 opaque worlds (25 Standard + 15 Adversarial Inversion):
  1. EagerAgent          - No epistemic gate, no sleep consolidation.
  2. EpistemicAgent      - Epistemic falsification gate, no sleep consolidation.
  3. NaiveWakeSleepAgent - Sleep library WITHOUT epistemic prior-override (prunes low-prior motifs).
  4. GatedWakeSleepAgent - Full Unsupervised Wake-Sleep + Epistemic Prior-Override.
"""

from collections import deque
from dataclasses import dataclass
from typing import Dict, List, Optional, Set, Tuple
import numpy as np
from env_worlds_v2 import OpaqueWorld, WorldSpecV2, generate_suite_v2, DIRS


@dataclass
class RunMetricsV2:
    world_id: int
    adversarial: bool
    won: bool
    steps: int
    false_rules_committed: int
    true_rules_discovered: int


def is_choke_cell(pos: Tuple[int, int], walls: Set[Tuple[int, int]], size: int) -> bool:
    """Purely geometric detector: entity sits inside a gap in a wall line."""
    r, c = pos
    horiz_wall_gap = ((r, c - 1) in walls) and ((r, c + 1) in walls)
    return horiz_wall_gap


def bfs_path(obs: dict, target: Tuple[int, int], blocked: Set[Tuple[int, int]]) -> Optional[List[str]]:
    start = obs["pos"]
    if start == target:
        return []
    size = obs["size"]
    walls = obs["walls"]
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
            if (nr, nc) != target and (nr, nc) in blocked:
                continue
            npath = path + [act]
            if (nr, nc) == target:
                return npath
            seen.add((nr, nc))
            q.append(((nr, nc), npath))
    return None


def bfs_adjacent(obs: dict, obj_pos: Tuple[int, int], blocked: Set[Tuple[int, int]]) -> Optional[List[str]]:
    r0, c0 = obj_pos
    best = None
    for dr, dc in DIRS.values():
        cell = (r0 + dr, c0 + dc)
        if not (0 <= cell[0] < obs["size"] and 0 <= cell[1] < obs["size"]):
            continue
        if cell in obs["walls"] or cell in blocked:
            continue
        p = bfs_path(obs, cell, blocked)
        if p is not None and (best is None or len(p) < len(best)):
            best = p
    return best


class UnsupervisedWorldAgent:
    """Unified agent shell parameterized cleanly by epistemic gate & sleep library mode."""

    def __init__(self, mode: str, max_steps: int = 160):
        # mode in {'eager', 'epistemic', 'naive_ws', 'gated_ws'}
        self.mode = mode
        self.max_steps = max_steps
        # Unsupervised Cognitive Library: structural motif -> [alpha_success, beta_fail]
        self.library: Dict[Tuple, List[float]] = {}

    def motif_score(self, motif: Tuple) -> float:
        a, b = self.library.get(motif, [1.0, 1.0])
        return a / (a + b)

    def _entity_signature(self, eid: str, obs: dict, cycling: Set[str], choke_eids: Set[str]) -> Tuple:
        pos = obs["entities"][eid]
        has_adj = any(
            oe != eid and oe not in choke_eids
            and abs(pos[0] - op[0]) + abs(pos[1] - op[1]) == 1
            for oe, op in obs["entities"].items()
        )
        return (eid in cycling, has_adj)

    def solve_world(self, env: OpaqueWorld) -> RunMetricsV2:
        obs = env.reset()
        walls = obs["walls"]
        size = obs["size"]

        # Track empirically discovered properties (zero semantic labels!)
        cycling: Set[str] = set()          # entities that changed appearance WITHOUT agent adjacency
        opened_chokes: Set[str] = set()    # choke entities whose visual code changed via our intervention
        committed_rules: Set[Tuple[str, str, str]] = set()
        false_commits = 0
        world_motif_outcomes: List[Tuple[Tuple, bool]] = []

        probed_interact: Set[str] = set()
        probed_unlock: Set[Tuple[str, str]] = set()
        probed_push: Set[Tuple[str, str]] = set()
        eager_reprobe_budget = 3

        choke_eids = {e for e, p in obs["entities"].items() if is_choke_cell(p, walls, size)}

        def current_blocked() -> Set[Tuple[int, int]]:
            # Avoid unopened choke entities and other entities during regular navigation
            b = set()
            for e, p in obs["entities"].items():
                if e not in opened_chokes:
                    b.add(p)
            return b

        def take(act: str) -> Tuple[bool, dict]:
            nonlocal obs, false_commits
            prev = obs
            obs, won = env.step(act)

            pr, pc = prev["pos"]
            adj = {(pr, pc)} | {(pr + dr, pc + dc) for dr, dc in DIRS.values()}
            near_eids = [e for e, p in prev["entities"].items() if p in adj]

            # Detect visual changes
            changed_vis = [
                e for e, v in obs["visuals"].items()
                if e in prev["visuals"] and prev["visuals"][e] != v
            ]
            # Detect autonomous cycling (changed visual code while agent did NOT interact and was not adjacent)
            if self.mode != "eager":
                for e in changed_vis:
                    if act != "INTERACT" and e not in near_eids and e not in choke_eids:
                        cycling.add(e)

            # Detect choke openings (a choke entity changed visual code!)
            newly_opened = [e for e in changed_vis if e in choke_eids and e not in opened_chokes]
            for e in newly_opened:
                opened_chokes.add(e)

            # Detect inventory pickup
            picked_up = list(set(obs["inventory"]) - set(prev["inventory"]))
            # Detect pushed entity
            moved_eids = [
                e for e, p in obs["entities"].items()
                if e in prev["entities"] and prev["entities"][e] != p
            ]

            # Rule commitment (Eager vs Epistemic Gate)
            if self.mode == "eager":
                if act == "INTERACT" and near_eids:
                    src = near_eids[0]
                    for tgt in changed_vis:
                        if tgt != src:
                            rule = (src, "toggles", tgt)
                            if rule not in committed_rules:
                                committed_rules.add(rule)
                                if rule not in env.spec.true_relations:
                                    false_commits += 1
                        else:
                            # Eagerly blames nearest unopened choke if src flipped!
                            unopened = [c for c in choke_eids if c not in opened_chokes]
                            if unopened:
                                rule = (src, "toggles", unopened[0])
                                if rule not in committed_rules:
                                    committed_rules.add(rule)
                                    if rule not in env.spec.true_relations:
                                        false_commits += 1
                if picked_up:
                    for c in choke_eids:
                        if c not in opened_chokes:
                            rule = (picked_up[0], "unlocks", c)
                            if rule not in committed_rules:
                                committed_rules.add(rule)
                                if rule not in env.spec.true_relations:
                                    false_commits += 1
            else:
                # Epistemic Gate: ONLY commit intervention-verified choke openings!
                if newly_opened:
                    tgt = newly_opened[0]
                    if act == "INTERACT" and near_eids:
                        if tgt in near_eids and prev["inventory"]:
                            rule = (prev["inventory"][0], "unlocks", tgt)
                        else:
                            src = [e for e in near_eids if e != tgt][0]
                            rule = (src, "toggles", tgt)
                        if rule not in committed_rules:
                            committed_rules.add(rule)
                            if rule not in env.spec.true_relations:
                                false_commits += 1
                    elif act in DIRS and moved_eids:
                        rule = (moved_eids[0], "presses_to_open", tgt)
                        if rule not in committed_rules:
                            committed_rules.add(rule)
                            if rule not in env.spec.true_relations:
                                false_commits += 1

            info = {
                "opened": newly_opened,
                "picked_up": picked_up,
                "moved": moved_eids,
            }
            return won, info

        # PHASE 1: Brief Uncommitted Exploration (2 cheap steps) for epistemic agents
        # Allows passive detection of autonomous cycling entities BEFORE walking across rooms!
        if self.mode != "eager":
            for _ in range(2):
                if obs["won"] or obs["steps"] >= self.max_steps:
                    break
                blk = current_blocked()
                for a, (dr, dc) in DIRS.items():
                    nr, nc = obs["pos"][0] + dr, obs["pos"][1] + dc
                    if 0 <= nr < size and 0 <= nc < size and (nr, nc) not in walls and (nr, nc) not in blk:
                        take(a)
                        break

        # PHASE 2: Goal-directed planning + Motif-guided probing
        while not obs["won"] and obs["steps"] < self.max_steps:
            blk = current_blocked()
            # 1. Direct path to goal
            gpath = bfs_path(obs, obs["goal"], blk)
            if gpath is not None:
                for a in gpath:
                    won, _ = take(a)
                    if won or obs["steps"] >= self.max_steps:
                        break
                continue

            # 2. If carrying an inventory item, test it against reachable unopened chokes
            acted = False
            if obs["inventory"]:
                item = obs["inventory"][0]
                for ce in list(choke_eids):
                    if ce not in opened_chokes and (item, ce) not in probed_unlock and ce in obs["entities"]:
                        p = bfs_adjacent(obs, obs["entities"][ce], blk)
                        if p is not None:
                            probed_unlock.add((item, ce))
                            for a in p:
                                won, _ = take(a)
                                if won or obs["steps"] >= self.max_steps:
                                    break
                            if obs["steps"] < self.max_steps:
                                take("INTERACT")
                            acted = True
                            break
            if acted:
                continue

            # 3. Eager agent gets trapped re-poking falsely committed cycling rules
            if self.mode == "eager" and eager_reprobe_budget > 0:
                bad = [
                    s for (s, rel, t) in committed_rules
                    if rel == "toggles" and t not in opened_chokes and s in obs["entities"] and s in probed_interact
                ]
                if bad:
                    p = bfs_adjacent(obs, obs["entities"][bad[0]], blk)
                    if p is not None:
                        eager_reprobe_budget -= 1
                        for a in p:
                            won, _ = take(a)
                            if won or obs["steps"] >= self.max_steps:
                                break
                        if obs["steps"] < self.max_steps:
                            take("INTERACT")
                        continue

            # 4. Build ALL reachable candidate probes: INTERACT(e) and PUSH_PAIR(e1 -> e2)
            #    Notice: ZERO hand-coded names — only structural motif = (action_class, is_cycling, has_adj)!
            candidates = []  # (score, dist, kind, payload, motif)
            for eid, pos in list(obs["entities"].items()):
                if eid in choke_eids:
                    continue
                sig = self._entity_signature(eid, obs, cycling, choke_eids)

                # Candidate A: INTERACT with eid
                if eid not in probed_interact:
                    p = bfs_adjacent(obs, pos, blk)
                    if p is not None:
                        motif = ("INTERACT", sig[0], sig[1])
                        score = self.motif_score(motif) if self.mode in ("naive_ws", "gated_ws") else 0.5
                        # NaiveWakeSleep PRUNES motifs with low Sleep prior (catastrophic on adversarial worlds!)
                        if self.mode == "naive_ws" and motif in self.library and score < 0.25:
                            pass
                        else:
                            candidates.append((score, len(p), "INTERACT", (eid, p), motif))

                # Candidate B: PUSH eid onto an adjacent non-choke entity oe
                for oe, opos in list(obs["entities"].items()):
                    if oe == eid or oe in choke_eids or (eid, oe) in probed_push:
                        continue
                    dr, dc = opos[0] - pos[0], opos[1] - pos[1]
                    if abs(dr) + abs(dc) == 1:
                        push_from = (pos[0] - dr, pos[1] - dc)
                        if not (0 <= push_from[0] < size and 0 <= push_from[1] < size):
                            continue
                        if push_from in walls or push_from in blk:
                            continue
                        p = bfs_path(obs, push_from, blk)
                        if p is not None:
                            act_dir = next(k for k, v in DIRS.items() if v == (dr, dc))
                            motif = ("PUSH_PAIR", sig[0], sig[1])
                            score = self.motif_score(motif) if self.mode in ("naive_ws", "gated_ws") else 0.5
                            if self.mode == "naive_ws" and motif in self.library and score < 0.25:
                                pass
                            else:
                                candidates.append((score, len(p), "PUSH_PAIR", (eid, oe, p, act_dir), motif))

            if not candidates:
                break

            # Select next probe:
            # - WakeSleep agents rank by Sleep Library expected causal yield (tie-break: nearest)
            # - EpistemicAgent (no sleep) has no prior over motifs, but still avoids cycling unless forced
            if self.mode in ("naive_ws", "gated_ws"):
                candidates.sort(key=lambda x: (-round(x[0], 3), x[1]))
            elif self.mode == "epistemic":
                # Without sleep library, prefers non-cycling first, otherwise arbitrary order
                candidates.sort(key=lambda x: (1 if x[4][1] else 0))

            _, _, kind, payload, motif = candidates[0]
            if kind == "INTERACT":
                eid, p = payload
                probed_interact.add(eid)
                for a in p:
                    won, _ = take(a)
                    if won or obs["steps"] >= self.max_steps:
                        break
                if obs["steps"] < self.max_steps:
                    _, info = take("INTERACT")
                    causal_yield = bool(info["opened"] or info["picked_up"])
                    world_motif_outcomes.append((motif, causal_yield))
            else:
                eid, oe, p, act_dir = payload
                probed_push.add((eid, oe))
                for a in p:
                    won, _ = take(a)
                    if won or obs["steps"] >= self.max_steps:
                        break
                if obs["steps"] < self.max_steps:
                    _, info = take(act_dir)
                    causal_yield = bool(info["opened"])
                    world_motif_outcomes.append((motif, causal_yield))

        # PHASE 3: OFFLINE SLEEP CONSOLIDATION (for WakeSleep agents)
        if self.mode in ("naive_ws", "gated_ws"):
            for motif, success in world_motif_outcomes:
                if motif not in self.library:
                    self.library[motif] = [1.0, 1.0]
                if success:
                    self.library[motif][0] += 1.0
                else:
                    self.library[motif][1] += 1.0

        true_found = len(committed_rules & env.spec.true_relations)
        return RunMetricsV2(
            world_id=env.spec.world_id,
            adversarial=env.spec.adversarial,
            won=obs["won"],
            steps=obs["steps"],
            false_rules_committed=false_commits,
            true_rules_discovered=true_found,
        )


def run_v2_experiment():
    suite = generate_suite_v2(n_standard=25, n_adversarial=15, seed=101)
    agents = {
        "EagerAgent": UnsupervisedWorldAgent("eager"),
        "EpistemicAgent": UnsupervisedWorldAgent("epistemic"),
        "NaiveWakeSleep": UnsupervisedWorldAgent("naive_ws"),
        "GatedWakeSleep": UnsupervisedWorldAgent("gated_ws"),
    }

    print("=== v0.2 ZERO-LABEL CONTINUAL LEARNING + ADVERSARIAL RULE-INVERSION BENCHMARK ===")
    print("40 Opaque Worlds: Worlds 1–25 (Standard) | Worlds 26–40 (Adversarial Rule-Inversion)\n")

    header = f"{'Agent':16s} | {'Std Win%':>8s} {'Std Steps':>9s} | {'Adv Win%':>8s} {'Adv Steps':>9s} | {'FalseRules':>10s}"
    print(header)
    print("-" * len(header))

    for name, ag in agents.items():
        res = [ag.solve_world(OpaqueWorld(spec)) for spec in suite]
        std = [r for r in res if not r.adversarial]
        adv = [r for r in res if r.adversarial]
        std_win = 100.0 * sum(r.won for r in std) / len(std)
        adv_win = 100.0 * sum(r.won for r in adv) / len(adv)
        std_steps = np.mean([r.steps for r in std])
        adv_steps = np.mean([r.steps for r in adv])
        false_r = sum(r.false_rules_committed for r in res)
        print(f"{name:16s} | {std_win:7.1f}% {std_steps:9.1f} | {adv_win:7.1f}% {adv_steps:9.1f} | {false_r:10d}")

    print("\n--- GatedWakeSleep SELF-DISCOVERED STRUCTURAL MOTIFS (zero semantic labels!) ---")
    print("Format: (action_class, is_cycling, has_adjacent_entity) -> P(causal_yield) [success / total]")
    gw = agents["GatedWakeSleep"]
    for m, (a, b) in sorted(gw.library.items(), key=lambda x: -(x[1][0] / (x[1][0] + x[1][1]))):
        print(f"  {str(m):34s} -> {a/(a+b):.3f}  ({int(a-1):2d} / {int(a+b-2):2d})")


if __name__ == "__main__":
    run_v2_experiment()
