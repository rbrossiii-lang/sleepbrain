"""
v0.4 Stress Test: Scrambled-ID Relational Continual Transfer on Official MiniGrid.

Every single episode applies a fresh random bijection to ALL non-empty object
type IDs and color IDs (e.g., Key might be type 37 / color 81 in Ep 1, then
type 14 / color 53 in Ep 2) AND strips the English mission text.

A type-ID lookup table gets 0% transfer here. Only a truly ID-free relational
Wake-Sleep engine — binding objects purely via geometric & color-coincidence
structure (wall-line frequency, choke-point geometry, color-matching to a choke) —
can transfer causal knowledge across scrambled worlds!
"""

from collections import Counter, deque
from dataclasses import dataclass
from typing import Dict, List, Optional, Set, Tuple
import random
import gymnasium as gym
import minigrid  # noqa: F401
import numpy as np

DIR_VEC = [(1, 0), (0, 1), (-1, 0), (0, -1)]
ACT_LEFT, ACT_RIGHT, ACT_FWD, ACT_PICKUP, ACT_DROP, ACT_TOGGLE = 0, 1, 2, 3, 4, 5


@dataclass
class ScrambledResult:
    env_id: str
    seed: int
    won: bool
    steps: int
    waste: int


def view_to_world_coords(ax: int, ay: int, adir: int, vx: int, vy: int) -> Tuple[int, int]:
    fwd = 6 - vy
    right = vx - 3
    fx, fy = DIR_VEC[adir]
    rx, ry = DIR_VEC[(adir + 1) % 4]
    return ax + fx * fwd + rx * right, ay + fy * fwd + ry * right


def turn_actions(cur_dir: int, target_dir: int) -> List[int]:
    diff = (target_dir - cur_dir) % 4
    if diff == 0:
        return []
    if diff == 1:
        return [ACT_RIGHT]
    if diff == 2:
        return [ACT_RIGHT, ACT_RIGHT]
    return [ACT_LEFT]


class ScrambledMiniGridWrapper:
    """Randomly scrambles ALL non-empty object type IDs and color IDs every episode."""

    def __init__(self, env_id: str, seed: int):
        self.env = gym.make(env_id)
        self.rng = random.Random(seed * 997 + 13)
        # Fresh random bijections for types (2..10 -> random 10..99) and colors (0..5 -> random 10..99)
        orig_types = list(range(2, 11))
        orig_colors = list(range(0, 6))
        self.type_perm = dict(zip(orig_types, self.rng.sample(range(10, 99), len(orig_types))))
        self.color_perm = dict(zip(orig_colors, self.rng.sample(range(10, 99), len(orig_colors))))
        self.type_perm[0] = 0  # unseen
        self.type_perm[1] = 1  # empty floor
        self.color_perm[0] = self.color_perm[0]

    def _scramble(self, img: np.ndarray) -> np.ndarray:
        out = np.zeros_like(img, dtype=np.int32)
        for x in range(img.shape[0]):
            for y in range(img.shape[1]):
                t, c, s = int(img[x, y, 0]), int(img[x, y, 1]), int(img[x, y, 2])
                if t in (0, 1):
                    out[x, y] = (t, 0, 0)
                else:
                    out[x, y] = (self.type_perm.get(t, t + 100), self.color_perm.get(c, c + 100), s)
        return out

    def reset(self, seed: int):
        obs, info = self.env.reset(seed=seed)
        return {"image": self._scramble(obs["image"])}, info

    def step(self, action: int):
        obs, reward, terminated, truncated, info = self.env.step(action)
        return {"image": self._scramble(obs["image"])}, reward, terminated, truncated, info

    @property
    def agent_pos(self):
        return tuple(self.env.unwrapped.agent_pos)

    def close(self):
        self.env.close()


class RelationalWakeSleepAgent:
    """
    ID-Free Relational Wake-Sleep Engine.
    Cannot memorize type IDs because they are randomly scrambled every episode!
    Instead, consolidates purely structural relational motifs during Sleep:
      role_sig(cell) = (is_wall_type, is_choke_geom, shares_choke_color)
      pickup_motif   = (is_wall_type, is_choke_geom, shares_choke_color) -> P(pickable)
      toggle_motif   = (is_choke_geom, holding_any, holding_matches_color) -> P(opens_or_changes)
      reward_motif   = (action_kind, is_choke_geom, shares_choke_color) -> P(terminal_reward)
    """

    def __init__(self, use_sleep: bool = True, max_steps: int = 250):
        self.use_sleep = use_sleep
        self.max_steps = max_steps

        # Completely ID-FREE Sleep Library!
        self.rel_pick: Dict[Tuple, List[float]] = {}
        self.rel_toggle: Dict[Tuple, List[float]] = {}
        self.rel_reward: Dict[Tuple, List[float]] = {}

    def _prob(self, key: Tuple, local: dict, sleep: dict, default: float = 0.5) -> float:
        if key in local:
            a, b = local[key]
            return a / (a + b)
        if self.use_sleep and key in sleep:
            a, b = sleep[key]
            return a / (a + b)
        return default

    def solve_episode(self, env_id: str, seed: int) -> ScrambledResult:
        env = ScrambledMiniGridWrapper(env_id, seed=seed)
        obs, _ = env.reset(seed=seed)

        ax, ay, adir = 0, 0, 0
        world_map: Dict[Tuple[int, int], Tuple[int, int, int]] = {}
        carrying: Optional[Tuple[int, int, int]] = None

        # Episode-local type-level passability (discovered within episode, NEVER stored across episodes!)
        local_pass: Dict[Tuple[int, int], List[float]] = {(1, 0): [10.0, 1.0]}
        local_pick: Dict[Tuple, List[float]] = {}
        local_tog: Dict[Tuple, List[float]] = {}
        local_rew: Dict[Tuple, List[float]] = {}

        probed: Set[Tuple[Tuple[int, int], int, int]] = set()
        waste = 0
        steps = 0
        won = False

        def update_map(img):
            nonlocal carrying
            c_cell = tuple(int(v) for v in img[3, 6])
            carrying = c_cell if c_cell[0] not in (0, 1) else None
            for vx in range(7):
                for vy in range(7):
                    t, col, st = int(img[vx, vy, 0]), int(img[vx, vy, 1]), int(img[vx, vy, 2])
                    if t == 0:
                        continue
                    wx, wy = view_to_world_coords(ax, ay, adir, vx, vy)
                    if (vx, vy) == (3, 6):
                        if (wx, wy) not in world_map:
                            world_map[(wx, wy)] = (1, 0, 0)
                    else:
                        world_map[(wx, wy)] = (t, col, st)

        update_map(obs["image"])

        def infer_structural_roles():
            """Purely geometric/statistical role inference — zero ID assumptions!"""
            type_counts = Counter(t for (t, _, _) in world_map.values() if t not in (0, 1))
            # Dominant high-frequency structural type (>= 5 cells) is the wall-like boundary type
            wall_types = {t for t, cnt in type_counts.items() if cnt >= 5}
            choke_positions: Set[Tuple[int, int]] = set()
            choke_colors: Set[int] = set()
            for (x, y), (t, col, st) in world_map.items():
                if t in (0, 1) or t in wall_types:
                    continue
                # Sits between two wall-like cells horizontally (with open/unseen top & bottom)
                # or vertically (with open/unseen left & right) — excludes dead-end corners!
                l_w = world_map.get((x - 1, y), (0, 0, 0))[0] in wall_types
                r_w = world_map.get((x + 1, y), (0, 0, 0))[0] in wall_types
                u_w = world_map.get((x, y - 1), (0, 0, 0))[0] in wall_types
                d_w = world_map.get((x, y + 1), (0, 0, 0))[0] in wall_types
                h_wall = l_w and r_w and not (u_w or d_w)
                v_wall = u_w and d_w and not (l_w or r_w)
                if h_wall or v_wall:
                    choke_positions.add((x, y))
                    choke_colors.add(col)
            return wall_types, choke_positions, choke_colors

        def is_passable(t: int, st: int, wall_types: Set[int]) -> float:
            if t == 1:
                return 1.0
            if t in wall_types:
                return 0.0
            if (t, st) in local_pass:
                a, b = local_pass[(t, st)]
                return a / (a + b)
            return 0.5

        def do_step(act: int) -> bool:
            nonlocal obs, ax, ay, adir, steps, won, waste
            prev_carrying = carrying
            wall_types, choke_pos, choke_cols = infer_structural_roles()
            fx, fy = DIR_VEC[adir]
            fpos = (ax + fx, ay + fy)
            fbefore = world_map.get(fpos, (0, 0, 0))

            t_before = env.agent_pos
            obs, reward, terminated, truncated, _ = env.step(act)
            moved = (env.agent_pos != t_before)
            steps += 1
            if reward > 0:
                won = True

            if act == ACT_LEFT:
                adir = (adir - 1) % 4
            elif act == ACT_RIGHT:
                adir = (adir + 1) % 4
            elif act == ACT_FWD:
                ft, fc, fst = fbefore
                if moved:
                    ax, ay = fpos
                    if ft != 0:
                        local_pass.setdefault((ft, fst), [1.0, 1.0])[0] += 1.0
                        if reward > 0:
                            rkey = ("step_on", fpos in choke_pos, fc in choke_cols)
                            local_rew.setdefault(rkey, [1.0, 1.0])[0] += 1.0
                else:
                    if ft != 0:
                        local_pass.setdefault((ft, fst), [1.0, 1.0])[1] += 1.0

            update_map(obs["image"])
            fafter = world_map.get(fpos, (0, 0, 0))

            if fbefore[0] not in (0, 1):
                ft, fc, fst = fbefore
                is_w = ft in wall_types
                is_ch = fpos in choke_pos
                sh_col = (not is_ch) and (fc in choke_cols)

                if act == ACT_PICKUP:
                    pkey = (is_w, is_ch, sh_col)
                    if carrying != prev_carrying and carrying is not None:
                        local_pick.setdefault(pkey, [1.0, 1.0])[0] += 1.0
                        if reward > 0:
                            rkey = ("pickup", is_ch, sh_col)
                            local_rew.setdefault(rkey, [1.0, 1.0])[0] += 1.0
                    else:
                        local_pick.setdefault(pkey, [1.0, 1.0])[1] += 1.0
                        waste += 1

                if act == ACT_TOGGLE:
                    h_any = prev_carrying is not None
                    h_match = h_any and (prev_carrying[1] == fc)
                    tkey = (is_ch, fst, h_any, h_match)
                    if fafter != fbefore:
                        local_tog.setdefault(tkey, [1.0, 1.0])[0] += 1.0
                        # Opening a choke makes its new state passable!
                        local_pass.setdefault((fafter[0], fafter[2]), [1.0, 1.0])[0] += 2.0
                        if reward > 0:
                            rkey = ("toggle", is_ch, sh_col)
                            local_rew.setdefault(rkey, [1.0, 1.0])[0] += 1.0
                    else:
                        local_tog.setdefault(tkey, [1.0, 1.0])[1] += 1.0
                        waste += 1

            return terminated or truncated or won

        def nav_to(target: Tuple[int, int], stop_adjacent: bool, wall_types: Set[int]) -> Optional[List[int]]:
            if not stop_adjacent and (ax, ay) == target:
                return []
            if stop_adjacent and abs(ax - target[0]) + abs(ay - target[1]) == 1:
                dx, dy = target[0] - ax, target[1] - ay
                return turn_actions(adir, DIR_VEC.index((dx, dy)))
            q = deque([(ax, ay, adir, [])])
            seen = {(ax, ay, adir)}
            while q:
                x, y, d, path = q.popleft()
                if len(path) > 45:
                    continue
                for act in (ACT_FWD, ACT_LEFT, ACT_RIGHT):
                    if act == ACT_LEFT:
                        nd = (d - 1) % 4
                        if (x, y, nd) not in seen:
                            seen.add((x, y, nd))
                            q.append((x, y, nd, path + [act]))
                    elif act == ACT_RIGHT:
                        nd = (d + 1) % 4
                        if (x, y, nd) not in seen:
                            seen.add((x, y, nd))
                            q.append((x, y, nd, path + [act]))
                    else:
                        nx, ny = x + DIR_VEC[d][0], y + DIR_VEC[d][1]
                        if (nx, ny) == target and not stop_adjacent:
                            return path + [act]
                        cell = world_map.get((nx, ny))
                        if cell is None:
                            continue
                        if is_passable(cell[0], cell[2], wall_types) >= 0.45:
                            if stop_adjacent and abs(nx - target[0]) + abs(ny - target[1]) == 1:
                                dx, dy = target[0] - nx, target[1] - ny
                                return path + [act] + turn_actions(d, DIR_VEC.index((dx, dy)))
                            if (nx, ny, d) not in seen:
                                seen.add((nx, ny, d))
                                q.append((nx, ny, d, path + [act]))
            return None

        # Initial 360-degree scan
        done = False
        for _ in range(3):
            if done or steps >= self.max_steps:
                break
            done = do_step(ACT_RIGHT)

        while not done and steps < self.max_steps:
            wall_types, choke_pos, choke_cols = infer_structural_roles()
            ht = carrying[0] if carrying else -1
            hc = carrying[1] if carrying else -1

            obj_cands = []
            for pos, (t, col, st) in list(world_map.items()):
                if t in (0, 1) or t in wall_types:
                    continue
                if (pos, ht, hc) in probed:
                    continue

                is_ch = pos in choke_pos
                sh_col = (not is_ch) and (col in choke_cols)
                h_any = carrying is not None
                h_match = h_any and (hc == col)

                p_tog = self._prob((is_ch, st, h_any, h_match), local_tog, self.rel_toggle, 0.5)
                p_pick = self._prob((False, is_ch, sh_col), local_pick, self.rel_pick, 0.5)
                p_pass = is_passable(t, st, wall_types)

                # Bonus if Sleep Library knows this structural role can yield reward!
                r_step = self._prob(("step_on", is_ch, sh_col), local_rew, self.rel_reward, 0.0)
                r_pick = self._prob(("pickup", is_ch, sh_col), local_rew, self.rel_reward, 0.0)
                r_tog = self._prob(("toggle", is_ch, sh_col), local_rew, self.rel_reward, 0.0)

                best_act, best_val = None, 0.0
                if is_ch:
                    # Only try toggling a choke if passability isn't already open
                    if p_pass < 0.65 and p_tog >= 0.45:
                        best_act = ACT_TOGGLE
                        best_val = p_tog + (0.6 if h_match else 0.0) + 0.3 * r_tog
                else:
                    # Non-choke rare object: could be pickable key/goal OR step-on goal!
                    if p_pick >= 0.50 and (carrying is None or col != hc):
                        best_act = ACT_PICKUP
                        best_val = p_pick + (0.5 if sh_col else 0.0) + 0.3 * r_pick
                    elif p_pass >= 0.50:
                        best_act = ACT_FWD
                        best_val = 0.55 + 0.5 * r_step
                    else:
                        best_act = ACT_PICKUP
                        best_val = max(0.45, p_pick)

                if best_act is not None:
                    p = nav_to(pos, stop_adjacent=(best_act != ACT_FWD), wall_types=wall_types)
                    if p is not None:
                        voi = best_val / (1.0 + 0.08 * len(p))
                        obj_cands.append((voi, pos, best_act, p))

            if obj_cands:
                obj_cands.sort(key=lambda x: -x[0])
                _, pos, act_probe, path = obj_cands[0]
                probed.add((pos, ht, hc))
                for a in path:
                    done = do_step(a)
                    if done or steps >= self.max_steps:
                        break
                if not done and steps < self.max_steps:
                    if act_probe == ACT_PICKUP:
                        if carrying is not None:
                            orig_dir = adir
                            for d_try in range(4):
                                if d_try == orig_dir:
                                    continue
                                nx, ny = ax + DIR_VEC[d_try][0], ay + DIR_VEC[d_try][1]
                                if world_map.get((nx, ny), (0, 0, 0))[0] == 1:
                                    for ta in turn_actions(adir, d_try):
                                        done = do_step(ta)
                                    if not done and steps < self.max_steps:
                                        done = do_step(ACT_DROP)
                                    for ta in turn_actions(adir, orig_dir):
                                        if not done and steps < self.max_steps:
                                            done = do_step(ta)
                                    break
                        if not done and steps < self.max_steps:
                            prev_c = carrying
                            done = do_step(ACT_PICKUP)
                            # Always fall back to stepping onto it if PICKUP didn't pick it up!
                            if not done and carrying == prev_c and steps < self.max_steps:
                                done = do_step(ACT_FWD)
                    elif act_probe == ACT_FWD:
                        # If stepping onto it was blocked (solid object like a box/ball!), fall back to PICKUP!
                        if (ax, ay) != pos and abs(ax - pos[0]) + abs(ay - pos[1]) == 1 and steps < self.max_steps:
                            dx, dy = pos[0] - ax, pos[1] - ay
                            for ta in turn_actions(adir, DIR_VEC.index((dx, dy))):
                                done = do_step(ta)
                            if not done and carrying is not None and steps < self.max_steps:
                                orig_dir = adir
                                for d_try in range(4):
                                    if d_try == orig_dir:
                                        continue
                                    nx, ny = ax + DIR_VEC[d_try][0], ay + DIR_VEC[d_try][1]
                                    if world_map.get((nx, ny), (0, 0, 0))[0] == 1:
                                        for ta in turn_actions(adir, d_try):
                                            done = do_step(ta)
                                        if not done and steps < self.max_steps:
                                            done = do_step(ACT_DROP)
                                        for ta in turn_actions(adir, orig_dir):
                                            if not done and steps < self.max_steps:
                                                done = do_step(ta)
                                        break
                            if not done and steps < self.max_steps:
                                done = do_step(ACT_PICKUP)
                    else:
                        done = do_step(act_probe)
                continue

            # Frontier exploration
            frontier = []
            for (x, y), (t, col, st) in list(world_map.items()):
                if is_passable(t, st, wall_types) < 0.5:
                    continue
                if any((x + dx, y + dy) not in world_map for dx, dy in DIR_VEC):
                    p = nav_to((x, y), stop_adjacent=False, wall_types=wall_types)
                    if p is not None:
                        frontier.append((len(p), p))
            if frontier:
                frontier.sort(key=lambda x: x[0])
                for a in frontier[0][1]:
                    done = do_step(a)
                    if done or steps >= self.max_steps:
                        break
                if not done and steps < self.max_steps:
                    done = do_step(ACT_RIGHT)
                continue

            done = do_step(ACT_RIGHT)

        env.close()

        # OFFLINE SLEEP CONSOLIDATION (100% ID-FREE!)
        if self.use_sleep:
            for src, dst in [(local_pick, self.rel_pick), (local_tog, self.rel_toggle), (local_rew, self.rel_reward)]:
                for k, (a, b) in src.items():
                    lib = dst.setdefault(k, [1.0, 1.0])
                    lib[0] += (a - 1.0)
                    lib[1] += (b - 1.0)

        return ScrambledResult(env_id=env_id, seed=seed, won=won, steps=steps, waste=waste)


def main():
    curriculum = [
        ("MiniGrid-DoorKey-6x6-v0", [10, 11, 12, 13, 14, 15]),
        ("MiniGrid-DoorKey-8x8-v0", [20, 21, 22, 23, 24, 25]),
        ("MiniGrid-Unlock-v0", [30, 31, 32, 33, 34, 35]),
        ("MiniGrid-UnlockPickup-v0", [40, 41, 42, 43, 44, 45]),
        ("MiniGrid-KeyCorridorS3R1-v0", [50, 51, 52, 53, 54, 55]),
    ]

    stateless = RelationalWakeSleepAgent(use_sleep=False, max_steps=250)
    wakesleep = RelationalWakeSleepAgent(use_sleep=True, max_steps=250)

    print("=== v0.4 SCRAMBLED-ID RELATIONAL TRANSFER ON OFFICIAL MINIGRID ===")
    print("Every episode randomly scrambles ALL object type IDs & colors + strips mission text!\n")
    print(f"{'Environment':30s} | {'Stateless Win%':>14s} {'Steps':>6s} {'Waste':>5s} | {'WakeSleep Win%':>14s} {'Steps':>6s} {'Waste':>5s}")
    print("-" * 96)

    all_s, all_w = [], []
    for env_id, seeds in curriculum:
        rs = [stateless.solve_episode(env_id, s) for s in seeds]
        rw = [wakesleep.solve_episode(env_id, s) for s in seeds]
        all_s.extend(rs)
        all_w.extend(rw)
        print(
            f"{env_id:30s} | {100*sum(r.won for r in rs)/len(rs):13.1f}% {np.mean([r.steps for r in rs]):6.1f} {np.mean([r.waste for r in rs]):5.1f} | "
            f"{100*sum(r.won for r in rw)/len(rw):13.1f}% {np.mean([r.steps for r in rw]):6.1f} {np.mean([r.waste for r in rw]):5.1f}"
        )

    print("-" * 96)
    print(
        f"{'OVERALL (30 Scrambled Worlds)':30s} | {100*sum(r.won for r in all_s)/len(all_s):13.1f}% {np.mean([r.steps for r in all_s]):6.1f} {np.mean([r.waste for r in all_s]):5.1f} | "
        f"{100*sum(r.won for r in all_w)/len(all_w):13.1f}% {np.mean([r.steps for r in all_w]):6.1f} {np.mean([r.waste for r in all_w]):5.1f}"
    )

    print("\n--- ID-FREE RELATIONAL SLEEP LIBRARY (Zero Type IDs Stored!) ---")
    print("  Pickup (is_wall, is_choke, shares_choke_color) :", {k: f"{v[0]/(v[0]+v[1]):.2f} ({int(v[0]-1)}/{int(v[0]+v[1]-2)})" for k, v in wakesleep.rel_pick.items()})
    print("  Toggle (is_choke, holding_any, color_match)    :", {k: f"{v[0]/(v[0]+v[1]):.2f} ({int(v[0]-1)}/{int(v[0]+v[1]-2)})" for k, v in wakesleep.rel_toggle.items()})


if __name__ == "__main__":
    main()
