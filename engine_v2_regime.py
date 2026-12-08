"""
v0.2b: Regime-Clustered Epistemically-Gated Wake-Sleep Engine.

Adds Dirichlet-Process / Mixture-of-Regimes Wake-Sleep consolidation to solve
both:
  1. Epistemic Over-Commitment (via Uncommitted Exploration + Falsification Gate)
  2. Negative Transfer / Catastrophic Interference across Rule-Inversion Regimes
     (via Online Bayesian Regime Switching + Sleep Regime Clustering)

Compares 5 agents across 40 opaque worlds (25 Standard + 15 Adversarial Inversion):
  1. EagerAgent          - No epistemic gate, no sleep.
  2. EpistemicAgent      - Epistemic gate, no sleep.
  3. NaiveWakeSleep      - Single-regime Sleep WITHOUT prior-override (prunes low-prior).
  4. FlatWakeSleep       - Single-regime Sleep WITH prior-override (blends regimes).
  5. RegimeWakeSleep     - Multi-Regime Bayesian Wake-Sleep + Value-of-Information/Step.
"""

from typing import Dict, List, Set, Tuple
import math
import numpy as np
from env_worlds_v2 import OpaqueWorld, generate_suite_v2, DIRS
from engine_v2 import (
    UnsupervisedWorldAgent, RunMetricsV2, is_choke_cell, bfs_path, bfs_adjacent
)


class RegimeWakeSleepAgent(UnsupervisedWorldAgent):
    """
    Maintains a growing mixture of latent causal Regimes discovered during Sleep.
    During Wake, performs online Bayesian inference over P(Regime | world_outcomes)
    so a single contradiction triggers immediate regime switching (or spawns a new
    regime) without overwriting previously consolidated regimes!
    """

    def __init__(self, max_steps: int = 160):
        super().__init__(mode="regime_ws", max_steps=max_steps)
        # List of regimes; each regime is dict: motif -> [alpha, beta]
        self.regimes: List[Dict[Tuple, List[float]]] = []
        self.regime_world_counts: List[int] = []

    def _regime_motif_prob(self, reg: Dict[Tuple, List[float]], motif: Tuple) -> float:
        a, b = reg.get(motif, [1.0, 1.0])
        return a / (a + b)

    def _compute_regime_posteriors(self, outcomes: List[Tuple[Tuple, bool]]) -> List[float]:
        """Bayesian posterior over existing regimes + a fresh 'novel regime' prior."""
        n_reg = len(self.regimes)
        if n_reg == 0:
            return [1.0]  # only novel regime

        total_w = sum(self.regime_world_counts) + 1e-6
        hazard = 0.25  # constant change-point prior: stay in existing regimes (0.75) vs spawn new (0.25)
        log_weights = []
        for idx, reg in enumerate(self.regimes):
            prior_k = (1.0 - hazard) * (self.regime_world_counts[idx] / total_w)
            lw = math.log(max(1e-6, prior_k))
            for motif, succ in outcomes:
                p = self._regime_motif_prob(reg, motif)
                lw += math.log(max(1e-3, p if succ else (1.0 - p)))
            log_weights.append(lw)

        # Novel-regime slot (constant hazard rate decoupled from total world count!)
        lw_new = math.log(hazard)
        for _, _ in outcomes:
            lw_new += math.log(0.5)
        log_weights.append(lw_new)

        m = max(log_weights)
        ws = [math.exp(lw - m) for lw in log_weights]
        s = sum(ws)
        return [w / s for w in ws]

    def _expected_yield(self, motif: Tuple, posteriors: List[float]) -> float:
        y = 0.0
        for idx, reg in enumerate(self.regimes):
            y += posteriors[idx] * self._regime_motif_prob(reg, motif)
        y += posteriors[-1] * 0.5  # novel regime uninformative prior
        return y

    def solve_world(self, env: OpaqueWorld) -> RunMetricsV2:
        obs = env.reset()
        walls = obs["walls"]
        size = obs["size"]

        cycling: Set[str] = set()
        opened_chokes: Set[str] = set()
        committed_rules: Set[Tuple[str, str, str]] = set()
        false_commits = 0
        world_outcomes: List[Tuple[Tuple, bool]] = []

        probed_interact: Set[str] = set()
        probed_unlock: Set[Tuple[str, str]] = set()
        probed_push: Set[Tuple[str, str]] = set()

        choke_eids = {e for e, p in obs["entities"].items() if is_choke_cell(p, walls, size)}

        def current_blocked() -> Set[Tuple[int, int]]:
            return {p for e, p in obs["entities"].items() if e not in opened_chokes}

        def take(act: str):
            nonlocal obs, false_commits
            prev = obs
            obs, won = env.step(act)

            pr, pc = prev["pos"]
            adj = {(pr, pc)} | {(pr + dr, pc + dc) for dr, dc in DIRS.values()}
            near_eids = [e for e, p in prev["entities"].items() if p in adj]

            changed_vis = [
                e for e, v in obs["visuals"].items()
                if e in prev["visuals"] and prev["visuals"][e] != v
            ]
            for e in changed_vis:
                if act != "INTERACT" and e not in near_eids and e not in choke_eids:
                    cycling.add(e)

            newly_opened = [e for e in changed_vis if e in choke_eids and e not in opened_chokes]
            for e in newly_opened:
                opened_chokes.add(e)

            picked_up = list(set(obs["inventory"]) - set(prev["inventory"]))
            moved_eids = [
                e for e, p in obs["entities"].items()
                if e in prev["entities"] and prev["entities"][e] != p
            ]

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

            return won, {"opened": newly_opened, "picked_up": picked_up, "moved": moved_eids}

        # Brief 2-step uncommitted exploration to spot autonomous cycling
        for _ in range(2):
            if obs["won"] or obs["steps"] >= self.max_steps:
                break
            blk = current_blocked()
            for a, (dr, dc) in DIRS.items():
                nr, nc = obs["pos"][0] + dr, obs["pos"][1] + dc
                if 0 <= nr < size and 0 <= nc < size and (nr, nc) not in walls and (nr, nc) not in blk:
                    take(a)
                    break

        while not obs["won"] and obs["steps"] < self.max_steps:
            blk = current_blocked()
            gpath = bfs_path(obs, obs["goal"], blk)
            if gpath is not None:
                for a in gpath:
                    won, _ = take(a)
                    if won or obs["steps"] >= self.max_steps:
                        break
                continue

            # If carrying inventory item, test on reachable unopened choke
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

            # Compute online Bayesian posterior over Sleep Regimes!
            post = self._compute_regime_posteriors(world_outcomes)

            candidates = []
            for eid, pos in list(obs["entities"].items()):
                if eid in choke_eids:
                    continue
                sig = self._entity_signature(eid, obs, cycling, choke_eids)

                if eid not in probed_interact:
                    p = bfs_adjacent(obs, pos, blk)
                    if p is not None:
                        motif = ("INTERACT", sig[0], sig[1])
                        ey = self._expected_yield(motif, post)
                        # Value of information per step!
                        voi = ey / (1.0 + 0.12 * len(p))
                        candidates.append((voi, len(p), "INTERACT", (eid, p), motif))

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
                            ey = self._expected_yield(motif, post)
                            voi = ey / (1.0 + 0.12 * len(p))
                            candidates.append((voi, len(p), "PUSH_PAIR", (eid, oe, p, act_dir), motif))

            if not candidates:
                break

            candidates.sort(key=lambda x: (-x[0], x[1]))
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
                    world_outcomes.append((motif, bool(info["opened"] or info["picked_up"])))
            else:
                eid, oe, p, act_dir = payload
                probed_push.add((eid, oe))
                for a in p:
                    won, _ = take(a)
                    if won or obs["steps"] >= self.max_steps:
                        break
                if obs["steps"] < self.max_steps:
                    _, info = take(act_dir)
                    world_outcomes.append((motif, bool(info["opened"])))

        # SLEEP CONSOLIDATION: assign this world's verified outcomes to the highest-posterior
        # regime, OR spawn a brand-new regime if the novel-regime slot won!
        if world_outcomes:
            final_post = self._compute_regime_posteriors(world_outcomes)
            best_idx = int(np.argmax(final_post))
            if best_idx == len(self.regimes):
                # Spawn a new latent regime!
                new_reg: Dict[Tuple, List[float]] = {}
                for motif, succ in world_outcomes:
                    if motif not in new_reg:
                        new_reg[motif] = [1.0, 1.0]
                    new_reg[motif][0 if succ else 1] += 1.0
                self.regimes.append(new_reg)
                self.regime_world_counts.append(1)
            else:
                reg = self.regimes[best_idx]
                for motif, succ in world_outcomes:
                    if motif not in reg:
                        reg[motif] = [1.0, 1.0]
                    reg[motif][0 if succ else 1] += 1.0
                self.regime_world_counts[best_idx] += 1

        true_found = len(committed_rules & env.spec.true_relations)
        return RunMetricsV2(
            world_id=env.spec.world_id,
            adversarial=env.spec.adversarial,
            won=obs["won"],
            steps=obs["steps"],
            false_rules_committed=false_commits,
            true_rules_discovered=true_found,
        )


def main():
    suite = generate_suite_v2(n_standard=25, n_adversarial=15, seed=101)
    agents = {
        "EagerAgent": UnsupervisedWorldAgent("eager"),
        "EpistemicAgent": UnsupervisedWorldAgent("epistemic"),
        "NaiveWakeSleep": UnsupervisedWorldAgent("naive_ws"),
        "FlatWakeSleep": UnsupervisedWorldAgent("gated_ws"),
        "RegimeWakeSleep": RegimeWakeSleepAgent(),
    }

    print("=== v0.2b: REGIME-CLUSTERED WAKE-SLEEP vs BASELINES (40 OPAQUE WORLDS) ===")
    print("Worlds 1–25: Standard | Worlds 26–40: Adversarial Rule-Inversion\n")
    header = f"{'Agent':16s} | {'Std Win%':>8s} {'Std Steps':>9s} | {'Adv Win%':>8s} {'Adv Steps':>9s} | {'FalseRules':>10s}"
    print(header)
    print("-" * len(header))

    for name, ag in agents.items():
        res = [ag.solve_world(OpaqueWorld(spec)) for spec in suite]
        std = [r for r in res if not r.adversarial]
        adv = [r for r in res if r.adversarial]
        print(
            f"{name:16s} | {100*sum(r.won for r in std)/len(std):7.1f}% {np.mean([r.steps for r in std]):9.1f} | "
            f"{100*sum(r.won for r in adv)/len(adv):7.1f}% {np.mean([r.steps for r in adv]):9.1f} | "
            f"{sum(r.false_rules_committed for r in res):10d}"
        )

    rw = agents["RegimeWakeSleep"]
    print(f"\n--- RegimeWakeSleep SELF-DISCOVERED LATENT REGIMES: {len(rw.regimes)} regimes ---")
    for idx, (reg, cnt) in enumerate(zip(rw.regimes, rw.regime_world_counts)):
        print(f"  Regime {idx+1} (consolidated across {cnt} worlds):")
        for m, (a, b) in sorted(reg.items(), key=lambda x: -(x[1][0] / (x[1][0] + x[1][1]))):
            print(f"    {str(m):32s} -> {a/(a+b):.3f} ({int(a-1):2d}/{int(a+b-2):2d})")


if __name__ == "__main__":
    main()
