"""SleepBrain v0.7 — Persistent Self-Compiling Agent Engine (Verify-First + Code-Compiling Sleep)."""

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
from sleepbrain.data_workflow import (
    DataJob,
    DataToolLibrary,
    DataSkillCompiler,
    DataWorkflowSolver,
    generate_data_curriculum,
)
from sleepbrain.dreamer import (
    DreamTool,
    TraceRecord,
    DreamReport,
    PersistentToolLibrary,
    DreamConsolidator,
)
from sleepbrain.persistent_agent import (
    LocalWorkflowLLMAdapter,
    PersistentToolAgent,
)
from sleepbrain.ops_workflow import (
    OpsJob,
    GenericWorkflowSolver,
    generate_ops_curriculum,
    make_ops_library,
)

__version__ = "0.7.0"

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
    "DataJob",
    "DataToolLibrary",
    "DataSkillCompiler",
    "DataWorkflowSolver",
    "generate_data_curriculum",
    "DreamTool",
    "TraceRecord",
    "DreamReport",
    "PersistentToolLibrary",
    "DreamConsolidator",
    "LocalWorkflowLLMAdapter",
    "PersistentToolAgent",
    "OpsJob",
    "GenericWorkflowSolver",
    "generate_ops_curriculum",
    "make_ops_library",
]

