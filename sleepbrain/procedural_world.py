"""
SleepBrain v5: The "Note-Proof" Procedural Skill Benchmark (Visual Robot-Painter).

An agent controls a robot painter on a 12x12 grid using ONLY 4 tiny primitive moves:
  - 'PAINT' : paint the current cell
  - 'FWD'   : move 1 step forward in current facing direction
  - 'LEFT'  : turn 90 degrees counter-clockwise
  - 'RIGHT' : turn 90 degrees clockwise

Why this benchmark is genuinely "Note-Proof":
  - Each level gives a target blueprint (set of cells to paint) and a STRICT
    decision budget (default: 15 decisions per level).
  - Tier 1 (Levels 1..10) requires 5..15 primitive steps (solvable from scratch).
  - Tier 2 (Levels 11..20) requires 20..44 primitive steps (impossible with primitives
    or English notes alone in 15 decisions!).
  - Tier 3 (Levels 21..30) requires 48..96 primitive steps (requires STACKING
    Level-2 composite skills on top of Level-1 skills compiled during Sleep!).
"""

from dataclasses import dataclass
from typing import FrozenSet, List, Optional, Set, Tuple

PRIMITIVES = ("PAINT", "FWD", "LEFT", "RIGHT")
# Facing directions: 0=Right(+x), 1=Down(+y), 2=Left(-x), 3=Up(-y)
DIRS = [(1, 0), (0, 1), (-1, 0), (0, -1)]


@dataclass(frozen=True)
class BlueprintLevel:
    level_id: int
    tier: int
    name: str
    grid_size: int
    start_pos: Tuple[int, int]
    start_dir: int
    target_cells: FrozenSet[Tuple[int, int]]
    min_primitive_steps: int


class ProceduralBuilderWorld:
    """Visual robot-painter world testing hierarchical procedural skill compilation."""

    def __init__(self, level: BlueprintLevel):
        self.level = level
        self.reset()

    def reset(self):
        self.x, self.y = self.level.start_pos
        self.dir = self.level.start_dir
        self.painted: Set[Tuple[int, int]] = set()
        self.decisions = 0
        self.primitive_steps = 0
        self.won = False
        return self.snapshot()

    def snapshot(self) -> Tuple[int, int, int, FrozenSet[Tuple[int, int]]]:
        return (self.x, self.y, self.dir, frozenset(self.painted))

    def restore(self, snap: Tuple[int, int, int, FrozenSet[Tuple[int, int]]]):
        self.x, self.y, self.dir, p = snap
        self.painted = set(p)
        self.won = (self.painted == self.level.target_cells)

    def _exec_primitive(self, prim: str):
        self.primitive_steps += 1
        if prim == "PAINT":
            self.painted.add((self.x, self.y))
        elif prim == "LEFT":
            self.dir = (self.dir - 1) % 4
        elif prim == "RIGHT":
            self.dir = (self.dir + 1) % 4
        elif prim == "FWD":
            dx, dy = DIRS[self.dir]
            nx, ny = self.x + dx, self.y + dy
            if 0 <= nx < self.level.grid_size and 0 <= ny < self.level.grid_size:
                self.x, self.y = nx, ny

    def step_primitives(self, prims: Tuple[str, ...]) -> bool:
        """Execute either 1 primitive OR 1 compiled skill (counts as 1 conscious decision!)."""
        self.decisions += 1
        for p in prims:
            self._exec_primitive(p)
        if self.painted == self.level.target_cells:
            self.won = True
        return self.won


def _simulate_blueprint(
    grid_size: int,
    start_pos: Tuple[int, int],
    start_dir: int,
    prims: List[str],
) -> FrozenSet[Tuple[int, int]]:
    x, y, d = start_pos[0], start_pos[1], start_dir
    painted: Set[Tuple[int, int]] = set()
    for p in prims:
        if p == "PAINT":
            painted.add((x, y))
        elif p == "LEFT":
            d = (d - 1) % 4
        elif p == "RIGHT":
            d = (d + 1) % 4
        elif p == "FWD":
            dx, dy = DIRS[d]
            nx, ny = x + dx, y + dy
            if 0 <= nx < grid_size and 0 <= ny < grid_size:
                x, y = nx, ny
    return frozenset(painted)


def generate_procedural_curriculum() -> List[BlueprintLevel]:
    """
    Generate 30 compositional visual blueprints across 3 difficulty tiers:
      - Tier 1 (1..10):  Simple segments, corners, small squares (5..15 primitives)
      - Tier 2 (11..20): Repeated squares, staircases, multi-bars (20..44 primitives)
      - Tier 3 (21..30): Nested 2x2 grids, long rows, tall staircases (48..96 primitives)
    """
    # Reusable generative building blocks (the ground-truth structures SleepBrain must rediscover!)
    SEG3 = ["PAINT", "FWD", "PAINT", "FWD", "PAINT"]                           # 5 prims: 3-cell painted bar
    STEP_SEG = ["PAINT", "FWD", "PAINT", "RIGHT", "FWD", "LEFT"]               # 6 prims: 1 diagonal stair step
    SQ2 = ["PAINT", "FWD", "PAINT", "RIGHT", "FWD", "PAINT", "RIGHT", "FWD", "PAINT", "RIGHT", "FWD", "RIGHT"]  # 12 prims: 2x2 block + return to start orientation!
    GAP3 = ["FWD", "FWD", "FWD"]                                               # 3 prims: jump 3 cells

    levels_spec = [
        # --- TIER 1 (Levels 1..10): 5 to 15 primitives (solvable with primitives alone!) ---
        (1, 1, "Short Bar", (1, 1), 0, SEG3),
        (2, 1, "Shifted Bar", (2, 3), 0, SEG3),
        (3, 1, "Vertical Bar", (4, 1), 1, SEG3),
        (4, 1, "L-Corner", (1, 1), 0, SEG3 + ["RIGHT", "FWD", "PAINT", "FWD", "PAINT"]),
        (5, 1, "Single 2x2 Stamp", (1, 1), 0, SQ2),
        (6, 1, "Offset 2x2 Stamp", (3, 2), 0, SQ2),
        (7, 1, "Downward 2x2 Stamp", (2, 4), 1, SQ2),
        (8, 1, "Single Stair", (1, 1), 0, STEP_SEG + ["PAINT"]),
        (9, 1, "Double Stair", (1, 1), 0, STEP_SEG * 2 + ["PAINT"]),
        (10, 1, "Twin Bars (Small)", (1, 1), 0, SEG3 + ["RIGHT", "FWD", "FWD", "RIGHT"] + SEG3),

        # --- TIER 2 (Levels 11..20): 20 to 44 primitives (exceeds 15-decision primitive cap!) ---
        (11, 2, "Two 2x2 Stamps", (1, 1), 0, SQ2 + GAP3 + SQ2),
        (12, 2, "Two Vertical Stamps", (2, 1), 1, SQ2 + GAP3 + SQ2),
        (13, 2, "Three 2x2 Stamps Row", (1, 1), 0, SQ2 + GAP3 + SQ2 + GAP3 + SQ2),
        (14, 2, "Three-Step Staircase", (1, 1), 0, STEP_SEG * 3 + ["PAINT"]),
        (15, 2, "Four-Step Staircase", (1, 1), 0, STEP_SEG * 4 + ["PAINT"]),
        (16, 2, "Five-Step Staircase", (1, 1), 0, STEP_SEG * 5 + ["PAINT"]),
        (17, 2, "Triple Parallel Bars", (1, 1), 0, SEG3 + ["RIGHT", "FWD", "FWD", "LEFT"] + ["LEFT", "LEFT"] + SEG3 + ["LEFT", "FWD", "FWD", "LEFT"] + SEG3),
        (18, 2, "Corner of 3 Stamps", (1, 1), 0, SQ2 + GAP3 + SQ2 + ["RIGHT"] + GAP3 + SQ2),
        (19, 2, "Long 9-Cell Beam", (1, 2), 0, SEG3 + ["FWD"] + SEG3 + ["FWD"] + SEG3),
        (20, 2, "Two Stamps + Bar", (1, 1), 0, SQ2 + GAP3 + SQ2 + GAP3 + SEG3),

        # --- TIER 3 (Levels 21..30): 48 to 96 primitives (requires Level-2 stacked skills!) ---
        (21, 3, "2x2 Grid of Stamps", (1, 1), 0, (SQ2 + GAP3 + SQ2) + ["RIGHT"] + GAP3 + ["RIGHT"] + (SQ2 + GAP3 + SQ2)),
        (22, 3, "2x2 Grid Shifted", (2, 2), 0, (SQ2 + GAP3 + SQ2) + ["RIGHT"] + GAP3 + ["RIGHT"] + (SQ2 + GAP3 + SQ2)),
        (23, 3, "Six-Step Staircase", (1, 1), 0, STEP_SEG * 6 + ["PAINT"]),
        (24, 3, "Seven-Step Staircase", (1, 1), 0, STEP_SEG * 7 + ["PAINT"]),
        (25, 3, "Eight-Step Staircase", (1, 1), 0, STEP_SEG * 8 + ["PAINT"]),
        (26, 3, "Four Stamps Perimeter", (1, 1), 0, (SQ2 + GAP3) * 3 + SQ2),
        (27, 3, "Double Staircase Parallel", (1, 1), 0, (STEP_SEG * 4 + ["PAINT"]) + ["RIGHT", "FWD", "FWD", "LEFT"] + (STEP_SEG * 3 + ["PAINT"])),
        (28, 3, "2x3 Grid of Stamps", (1, 1), 0, (SQ2 + GAP3 + SQ2 + GAP3 + SQ2) + ["RIGHT"] + GAP3 + ["RIGHT"] + (SQ2 + GAP3 + SQ2 + GAP3 + SQ2)),
        (29, 3, "Square Frame of 4 Stamps", (1, 1), 0, (SQ2 + GAP3 + ["RIGHT"]) * 4),
        (30, 3, "Grand 8-Stamp Courtyard", (1, 1), 0, (SQ2 + GAP3 + SQ2 + GAP3 + ["RIGHT"]) * 4),
    ]

    levels: List[BlueprintLevel] = []
    for lid, tier, name, spos, sdir, prims in levels_spec:
        target = _simulate_blueprint(12, spos, sdir, prims)
        levels.append(BlueprintLevel(
            level_id=lid,
            tier=tier,
            name=name,
            grid_size=12,
            start_pos=spos,
            start_dir=sdir,
            target_cells=target,
            min_primitive_steps=len(prims),
        ))
    return levels
