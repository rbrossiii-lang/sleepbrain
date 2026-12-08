"""SleepBrain v0.5 — Verify-First & Executable Sleep-Skill Compilation Co-Processor."""

from sleepbrain.world import (
    World,
    ControlPanelWorld,
    AlchemyLabWorld,
    DelayedReactorWorld,
)
from sleepbrain.memory import SleepPlaybook
from sleepbrain.verifier import VerifyFirstGate, VerifiedRule
from sleepbrain.brain import SleepBrain, RunSummary
from sleepbrain.llm_adapter import LocalQwenAdapter, OpenAIAdapter
from sleepbrain.procedural_world import (
    BlueprintLevel,
    ProceduralBuilderWorld,
    generate_procedural_curriculum,
)
from sleepbrain.compiler import (
    CompiledSkill,
    SkillLibrary,
    SleepSkillCompiler,
    ProceduralSolver,
)

__version__ = "0.5.0"

__all__ = [
    "World",
    "ControlPanelWorld",
    "AlchemyLabWorld",
    "DelayedReactorWorld",
    "SleepPlaybook",
    "VerifyFirstGate",
    "VerifiedRule",
    "SleepBrain",
    "RunSummary",
    "LocalQwenAdapter",
    "OpenAIAdapter",
    "BlueprintLevel",
    "ProceduralBuilderWorld",
    "generate_procedural_curriculum",
    "CompiledSkill",
    "SkillLibrary",
    "SleepSkillCompiler",
    "ProceduralSolver",
]
