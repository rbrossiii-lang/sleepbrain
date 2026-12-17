"""SleepBrain v1.5 — Local Self-Healing Auto-Automation Compiler & Skill Cache."""

__version__ = "1.5.0"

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
from sleepbrain.repo_workflow import (
    RepoJob,
    generate_repo_curriculum,
    make_repo_library,
    materialize_and_compile_repo,
)
from sleepbrain.open_benchmark import OpenTask, generate_open_curriculum
from sleepbrain.synthesizer import (
    ASTSafetyGate,
    SafeSandboxRunner,
    SynthesizedSkill,
    OpenSkillLibrary,
    OpenSkillSynthesizer,
    SkillRouter,
)
from sleepbrain.open_agent import LocalCodeLLMAdapter, OpenCodeAgent
from sleepbrain.contracts import evaluate_contract, extract_default_kwargs, validate_contract
from sleepbrain.sandbox import HardenedASTGate, SandboxResult, SubprocessSandbox
from sleepbrain.skill_store import (
    ChainTraceRecord,
    EvidenceCase,
    SkillRecord,
    SkillRetriever,
    SkillStore,
    WorkspaceSleepLock,
)
from sleepbrain.composite import CompositeSkillSynthesizer
from sleepbrain.router import SkillCostRouter
from sleepbrain.llm_synthesizer import ASTLiteralExtractor, LLMSkillSynthesizer
from sleepbrain.git_sandbox import GitRepoWorkspace, PytestReport
from sleepbrain.healer import DriftEvent, DriftGuard, MorningDiff, SelfHealingSleep
from sleepbrain.sdk import SleepBrainEngine
from sleepbrain.mcp_client import MCPError, MCPStdioClient
from sleepbrain.mcp_server import SleepBrainMCPServer
from sleepbrain.watch import DreamWatchDaemon, get_watch_status
from sleepbrain.pack import export_skill_pack, import_skill_pack, inspect_skill_pack
from sleepbrain.frameworks import FrameworkToolBridge
from sleepbrain.repo_pr_benchmark import (
    RepoPRTask,
    generate_repo_pr_curriculum,
    run_repo_pytest,
)
from sleepbrain.repo_synthesizer import (
    ASTDiffDistiller,
    OpenRepoSkillLibrary,
    RepoASTSafetyGate,
    RepoSandboxRunner,
    RepoSkillRouter,
    RepoSkillSynthesizer,
    SynthesizedRepoSkill,
)
from sleepbrain.repo_pr_agent import LocalRepoPRLLMAdapter, RepoPRAgent
from sleepbrain.surgical_editor import (
    LocalizedTarget,
    SurgicalPatchResult,
    SurgicalRepoEditor,
    TracebackLocalizer,
)
from sleepbrain.github_replay import (
    CURATED_REAL_OSS_ISSUES,
    CompiledRepoPatchSkill,
    GitHubIssueReplayHarness,
    GitHubIssueSpec,
    GitHubReplayResult,
    ZeroTemplateASTPatchSynthesizer,
)
from sleepbrain.telemetry import CallRecord, CompoundingMetrics, EpochSummary, TrackedLocalQwenAdapter
from sleepbrain.demo import run_demo

__version__ = "1.5.0"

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
    "RepoJob",
    "generate_repo_curriculum",
    "make_repo_library",
    "materialize_and_compile_repo",
    "OpenTask",
    "generate_open_curriculum",
    "ASTSafetyGate",
    "SafeSandboxRunner",
    "SynthesizedSkill",
    "OpenSkillLibrary",
    "OpenSkillSynthesizer",
    "SkillRouter",
    "LocalCodeLLMAdapter",
    "OpenCodeAgent",
    "evaluate_contract",
    "extract_default_kwargs",
    "validate_contract",
    "HardenedASTGate",
    "SandboxResult",
    "SubprocessSandbox",
    "ChainTraceRecord",
    "EvidenceCase",
    "SkillRecord",
    "SkillRetriever",
    "SkillStore",
    "WorkspaceSleepLock",
    "CompositeSkillSynthesizer",
    "SkillCostRouter",
    "ASTLiteralExtractor",
    "LLMSkillSynthesizer",
    "GitRepoWorkspace",
    "PytestReport",
    "DriftEvent",
    "DriftGuard",
    "MorningDiff",
    "SelfHealingSleep",
    "SleepBrainEngine",
    "MCPError",
    "MCPStdioClient",
    "SleepBrainMCPServer",
    "DreamWatchDaemon",
    "get_watch_status",
    "export_skill_pack",
    "import_skill_pack",
    "inspect_skill_pack",
    "FrameworkToolBridge",
    "RepoPRTask",
    "generate_repo_pr_curriculum",
    "run_repo_pytest",
    "ASTDiffDistiller",
    "OpenRepoSkillLibrary",
    "RepoASTSafetyGate",
    "RepoSandboxRunner",
    "RepoSkillRouter",
    "RepoSkillSynthesizer",
    "SynthesizedRepoSkill",
    "LocalRepoPRLLMAdapter",
    "RepoPRAgent",
    "LocalizedTarget",
    "SurgicalPatchResult",
    "SurgicalRepoEditor",
    "TracebackLocalizer",
    "CURATED_REAL_OSS_ISSUES",
    "CompiledRepoPatchSkill",
    "GitHubIssueReplayHarness",
    "GitHubIssueSpec",
    "GitHubReplayResult",
    "ZeroTemplateASTPatchSynthesizer",
    "CallRecord",
    "CompoundingMetrics",
    "EpochSummary",
    "TrackedLocalQwenAdapter",
    "run_demo",
]

