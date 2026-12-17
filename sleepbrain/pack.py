"""
SleepBrain v1.5.0: Zero-Trust Deterministic Portable Skill Packs (`sleepbrain pack` / `sleepbrain import`).

Packages verified active skills + transitive dependencies into deterministic,
hash-verified (and optionally HMAC-signed) JSON bundles (`*.sbpack.json`) — and
NEVER trusts incoming metadata on import:
  - Enforces strict JSON finite/depth/size bounds and SHA-256 manifest + HMAC verification.
  - Validates dependency DAG acyclicity and topological ordering (Depth 1 -> Depth 2+).
  - Strips untrusted telemetry (`wins`, `uses`, `tokens_saved`) to prevent ranking spoofing.
  - Re-runs `HardenedASTGate`, strict single-function AST purity, declarative contracts,
    all evidence cases, and Counterfactual Schema-Perturbation inside the target machine's
    `SubprocessSandbox` BEFORE committing any skill into `SkillStore`.
"""

import ast
import copy
import hashlib
import hmac
import json
import math
import os
from pathlib import Path
import re
import stat
import tempfile
from typing import Any, Dict, List, Optional, Set, Tuple

from sleepbrain.composite import (
    CompositeSkillSynthesizer,
    _extract_fn_defaults,
    _is_valid_const_default,
    _remap_contract_for_step,
)
from sleepbrain.contracts import evaluate_contract, extract_default_kwargs, validate_contract
from sleepbrain.llm_synthesizer import (
    ASTLiteralExtractor,
    LLMSkillSynthesizer,
    _is_pure_single_function_module,
)
from sleepbrain.repo_synthesizer import RepoASTSafetyGate
from sleepbrain.sandbox import HardenedASTGate, SubprocessSandbox
from sleepbrain.skill_store import (
    EvidenceCase,
    SkillRecord,
    WorkspaceSleepLock,
    validate_skill_name,
)

PACK_FORMAT = "sleepbrain-pack/v1"
MAX_PACK_BYTES = 10 * 1024 * 1024
MAX_PACK_SKILLS = 500
_MAX_JSON_DEPTH = 64


def _reject_nonfinite(tok: str):
    raise ValueError(f"Non-standard JSON constant not allowed in Skill Pack: {tok}")


def _validate_pack_json_tree(obj: Any, path: str = "pack", _depth: int = 0):
    if _depth > _MAX_JSON_DEPTH:
        raise ValueError(f"`{path}` exceeds max JSON nesting depth ({_MAX_JSON_DEPTH})")
    if isinstance(obj, float):
        if not math.isfinite(obj):
            raise ValueError(f"Non-finite float at `{path}`")
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            _validate_pack_json_tree(item, f"{path}[{idx}]", _depth + 1)
    elif isinstance(obj, dict):
        for k, v in obj.items():
            if not isinstance(k, str):
                raise ValueError(f"Non-string JSON key at `{path}`")
            _validate_pack_json_tree(v, f"{path}.{k}", _depth + 1)


def _validate_fs_path(path: str) -> str:
    if not isinstance(path, str) or not path.strip():
        raise ValueError("Pack path must be a non-empty string")
    if "\x00" in path or any(ord(ch) < 32 for ch in path):
        raise ValueError("Pack path contains unsafe control characters")
    return path


def _canonical_json(payload: Dict[str, Any]) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def _compute_manifest_sha256(canonical_payload: Dict[str, Any]) -> str:
    return hashlib.sha256(_canonical_json(canonical_payload).encode("utf-8")).hexdigest()


def _compute_hmac(canonical_payload: Dict[str, Any], key: str) -> str:
    if not isinstance(key, str) or not key:
        raise ValueError("Signing/verification key must be a non-empty string")
    return hmac.new(key.encode("utf-8"), _canonical_json(canonical_payload).encode("utf-8"), hashlib.sha256).hexdigest()


def _extract_fn_param_names(source_code: str, fn_name: str) -> List[str]:
    tree = ast.parse(source_code)
    fn = next((n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == fn_name), None)
    if fn is None:
        return []
    return [a.arg for a in list(fn.args.posonlyargs) + list(fn.args.args) + list(fn.args.kwonlyargs)]


def _parse_sig_param_names(signature: str, fn_name: str) -> Optional[List[str]]:
    if not isinstance(signature, str):
        return None
    if any(ord(c) < 32 for c in signature):
        return None
    s = signature.strip()
    if s.startswith("def "):
        s = s[4:].strip()
    if s.endswith(":"):
        s = s[:-1].strip()
    try:
        node = ast.parse(f"def {s}: pass")
        if len(node.body) != 1:
            return None
        fn = node.body[0]
        if not isinstance(fn, ast.FunctionDef) or fn.name != fn_name:
            return None
        if len(fn.body) != 1 or not isinstance(fn.body[0], ast.Pass):
            return None
        return [a.arg for a in list(fn.args.posonlyargs) + list(fn.args.args) + list(fn.args.kwonlyargs)]
    except SyntaxError:
        return None


def _assert_no_symlink_components(path_str: str):
    """Reject symlinks along every lexical segment (before any `..` normalization) and resolved ancestors."""
    p = Path(path_str)
    cur = Path(p.anchor) if p.is_absolute() else Path.cwd()
    # Check ancestor directories of cwd/anchor
    anc = cur
    while anc and anc != anc.parent:
        if anc.is_symlink():
            raise ValueError(f"Refusing path containing symlink component `{anc}`")
        anc = anc.parent
    # Walk raw un-normalized path parts in order so `symlink/..` cannot collapse before inspection
    for part in p.parts:
        if part in ("", ".", p.anchor):
            continue
        if part == "..":
            cur = cur.parent
        else:
            cur = cur / part
        if cur.is_symlink():
            raise ValueError(f"Refusing path containing symlink component `{cur}`")


def _has_transitive_dependency(
    start_dep: str,
    target_name: str,
    staged_active: Dict[str, SkillRecord],
    store: Any,
    visited: Optional[Set[str]] = None,
) -> bool:
    seen = visited if visited is not None else set()
    if start_dep == target_name:
        return True
    if start_dep in seen:
        return False
    seen.add(start_dep)
    rec = staged_active.get(start_dep) or store.get(start_dep)
    if rec is None:
        return False
    for nxt in (rec.dependencies or []):
        if _has_transitive_dependency(nxt, target_name, staged_active, store, seen):
            return True
    return False


def _toposort_skill_dicts(skills: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    by_name: Dict[str, Dict[str, Any]] = {}
    for sk in skills:
        nm = sk.get("name")
        if not isinstance(nm, str):
            raise ValueError("Skill entry missing string `name`")
        validate_skill_name(nm)
        if nm in by_name:
            raise ValueError(f"Duplicate skill `{nm}` in pack")
        by_name[nm] = sk

    state: Dict[str, int] = {}  # 0=unvisited, 1=visiting, 2=visited
    order: List[Dict[str, Any]] = []

    def _visit(name: str):
        st = state.get(name, 0)
        if st == 1:
            raise ValueError(f"Cyclic dependency detected involving `{name}`")
        if st == 2:
            return
        state[name] = 1
        rec = by_name[name]
        deps = rec.get("dependencies") or []
        if not isinstance(deps, list):
            raise ValueError(f"Skill `{name}` dependencies must be a list")
        for dep in deps:
            if not isinstance(dep, str):
                raise ValueError(f"Invalid dependency entry in `{name}`")
            validate_skill_name(dep)
            if dep == name:
                raise ValueError(f"Self-dependency cycle on `{name}`")
            if dep in by_name:
                _visit(dep)
        state[name] = 2
        order.append(rec)

    for nm in sorted(by_name.keys(), key=lambda k: (int(by_name[k].get("depth", 1)) if isinstance(by_name[k].get("depth", 1), int) else 1, k)):
        _visit(nm)
    return order


def export_skill_pack(
    engine: Any,
    output_path: Optional[str] = None,
    skill_names: Optional[List[str]] = None,
    pack_name: str = "sleepbrain_pack",
    pack_version: str = "1.0.0",
    signing_key: Optional[str] = None,
    include_skill_md: bool = False,
) -> Dict[str, Any]:
    """
    Export active verified skills (plus transitive dependencies) into a deterministic,
    SHA-256 checksummed (and optionally HMAC-signed) Skill Pack (`sleepbrain-pack/v1`).
    """
    if not isinstance(pack_name, str) or not re.match(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}$", pack_name):
        raise ValueError(f"Invalid `pack_name`: {pack_name!r}")
    if not isinstance(pack_version, str) or not re.match(r"^[a-zA-Z0-9][a-zA-Z0-9_.+-]{0,63}$", pack_version):
        raise ValueError(f"Invalid `pack_version`: {pack_version!r}")

    active_list = engine.store.list_skills(status="active")
    by_name = {s.name: s for s in active_list}

    selected: Dict[str, SkillRecord] = {}
    if skill_names is None:
        selected = dict(by_name)
    else:
        queue = list(skill_names)
        while queue:
            nm = queue.pop(0)
            validate_skill_name(nm)
            if nm in selected:
                continue
            sk = by_name.get(nm)
            if sk is None:
                raw_sk = engine.store.get(nm)
                if raw_sk is None:
                    raise ValueError(f"Cannot export missing skill `{nm}`")
                raise ValueError(f"Cannot export non-active skill `{nm}` (status={raw_sk.status})")
            selected[nm] = sk
            for dep in sk.dependencies or []:
                if dep not in selected:
                    queue.append(dep)

    if not selected:
        raise ValueError("No active skills available to export")

    ordered = sorted(selected.values(), key=lambda s: (s.depth, s.name))
    packed_skills: List[Dict[str, Any]] = []
    for sk in ordered:
        extra = {"ast", "typing", "synthesized_repo_skills"} if sk.is_repo else None
        ok_ast, msg_ast = HardenedASTGate.check(sk.source_code, extra_allowed_imports=extra)
        if not ok_ast:
            raise ValueError(f"Refusing to export unsafe skill `{sk.name}`: {msg_ast}")
        ok_pure, msg_pure = _is_pure_single_function_module(sk.source_code, sk.name)
        if not ok_pure:
            raise ValueError(f"Refusing to export impure skill `{sk.name}`: {msg_pure}")
        if not sk.evidence:
            raise ValueError(f"Refusing to export skill `{sk.name}` with zero replayable evidence")
        for dep in sk.dependencies or []:
            if dep not in selected:
                raise ValueError(f"Skill `{sk.name}` dependency `{dep}` is missing or not active")

        packed_skills.append(
            {
                "name": sk.name,
                "version": int(sk.version),
                "depth": int(sk.depth),
                "dependencies": sorted(set(sk.dependencies or [])),
                "composite_steps": list(sk.composite_steps or []),
                "signature": sk.signature,
                "docstring": sk.docstring,
                "source_code": sk.source_code,
                "input_schema_keys": sorted(sk.input_schema_keys or []),
                "evidence": [ev.to_dict() for ev in sk.evidence],
                "output_contract": list(sk.output_contract or []),
                "is_repo": bool(sk.is_repo),
                "content_sha256": hashlib.sha256(sk.source_code.encode("utf-8")).hexdigest(),
            }
        )

    canonical_payload = {
        "format": PACK_FORMAT,
        "pack_name": pack_name,
        "pack_version": pack_version,
        "skills": packed_skills,
    }
    import sleepbrain as _sb_pkg

    manifest_sha256 = _compute_manifest_sha256(canonical_payload)
    pack_doc: Dict[str, Any] = {
        **canonical_payload,
        "source_sleepbrain_version": getattr(_sb_pkg, "__version__", "1.5.0"),
        "manifest_sha256": manifest_sha256,
    }
    if signing_key is not None:
        pack_doc["hmac_sha256"] = _compute_hmac(canonical_payload, signing_key)

    _validate_pack_json_tree(pack_doc)
    serialized = json.dumps(pack_doc, indent=2, sort_keys=True, allow_nan=False) + "\n"

    skill_md_path: Optional[str] = None
    if output_path is not None:
        _validate_fs_path(output_path)
        abs_out = os.path.abspath(output_path)
        parent = os.path.dirname(abs_out)
        if parent:
            os.makedirs(parent, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(prefix=".sbpack_", suffix=".json", dir=parent or ".")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(serialized)
            os.replace(tmp_path, abs_out)
        except Exception:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            raise

        if include_skill_md:
            from sleepbrain.frameworks import FrameworkToolBridge

            md_text = FrameworkToolBridge(engine).export_agent_skills_md(
                skill_names=[s["name"] for s in packed_skills],
                pack_name=pack_name,
                pack_version=pack_version,
                manifest_sha256=manifest_sha256,
            )
            skill_md_path = abs_out + ".SKILL.md"
            fd_m, tmp_m = tempfile.mkstemp(prefix=".sbpack_md_", suffix=".md", dir=parent or ".")
            try:
                with os.fdopen(fd_m, "w", encoding="utf-8") as fm:
                    fm.write(md_text)
                os.replace(tmp_m, skill_md_path)
            except Exception:
                try:
                    os.unlink(tmp_m)
                except OSError:
                    pass
                raise

    return {
        "pack_name": pack_name,
        "pack_version": pack_version,
        "format": PACK_FORMAT,
        "skills_count": len(packed_skills),
        "skill_names": [s["name"] for s in packed_skills],
        "manifest_sha256": manifest_sha256,
        "signed": signing_key is not None,
        "output_path": os.path.abspath(output_path) if output_path else None,
        "skill_md_path": skill_md_path,
        "pack": pack_doc,
    }


def _load_pack_doc(pack_source: Any) -> Dict[str, Any]:
    if isinstance(pack_source, dict):
        doc = copy.deepcopy(pack_source)
    elif isinstance(pack_source, str):
        stripped = pack_source.strip()
        if stripped.startswith("{"):
            if len(pack_source.encode("utf-8")) > MAX_PACK_BYTES:
                raise ValueError(f"Skill pack JSON exceeds {MAX_PACK_BYTES} byte cap")
            doc = json.loads(pack_source, parse_constant=_reject_nonfinite)
        else:
            p = _validate_fs_path(pack_source)
            _assert_no_symlink_components(p)
            flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
            try:
                fd = os.open(p, flags)
            except FileNotFoundError:
                raise FileNotFoundError(f"Skill pack file not found: {p}")
            except OSError as e:
                raise ValueError(f"Refusing unsafe or symlink Skill Pack path `{p}`: {e}") from e
            try:
                st = os.fstat(fd)
                if not stat.S_ISREG(st.st_mode):
                    raise ValueError(f"Skill pack path is not a regular file: {p}")
                if st.st_size > MAX_PACK_BYTES:
                    raise ValueError(f"Skill pack file exceeds {MAX_PACK_BYTES} byte cap")
                with os.fdopen(fd, "r", encoding="utf-8") as f:
                    raw = f.read(MAX_PACK_BYTES + 1)
            except Exception:
                try:
                    os.close(fd)
                except OSError:
                    pass
                raise
            if len(raw.encode("utf-8")) > MAX_PACK_BYTES:
                raise ValueError(f"Skill pack file exceeds {MAX_PACK_BYTES} byte cap")
            doc = json.loads(raw, parse_constant=_reject_nonfinite)
    else:
        raise ValueError("`pack_source` must be a file path, JSON string, or dict")

    if not isinstance(doc, dict):
        raise ValueError("Skill pack root must be a JSON object")
    _validate_pack_json_tree(doc)
    return doc


def inspect_skill_pack(
    pack_source: Any,
    verify_key: Optional[str] = None,
    require_signature: bool = False,
) -> Dict[str, Any]:
    """Validate pack schema, canonical SHA-256 manifest, optional HMAC signature, and DAG structure."""
    doc = _load_pack_doc(pack_source)
    if doc.get("format") != PACK_FORMAT:
        raise ValueError(f"Unsupported pack format: {doc.get('format')!r}")
    pack_name = doc.get("pack_name")
    pack_version = doc.get("pack_version")
    if not isinstance(pack_name, str) or not re.match(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}$", pack_name):
        raise ValueError(f"Invalid `pack_name` in pack: {pack_name!r}")
    if not isinstance(pack_version, str) or not re.match(r"^[a-zA-Z0-9][a-zA-Z0-9_.+-]{0,63}$", pack_version):
        raise ValueError(f"Invalid `pack_version` in pack: {pack_version!r}")

    skills = doc.get("skills")
    if not isinstance(skills, list) or not skills:
        raise ValueError("Skill pack contains no skills")
    if len(skills) > MAX_PACK_SKILLS:
        raise ValueError(f"Skill pack exceeds max {MAX_PACK_SKILLS} skills")

    canonical_payload = {
        "format": PACK_FORMAT,
        "pack_name": pack_name,
        "pack_version": pack_version,
        "skills": skills,
    }
    expected_sha = _compute_manifest_sha256(canonical_payload)
    got_sha = doc.get("manifest_sha256")
    if not isinstance(got_sha, str) or not hmac.compare_digest(expected_sha, got_sha):
        raise ValueError("Skill pack integrity check failed: `manifest_sha256` mismatch")

    sig = doc.get("hmac_sha256")
    if require_signature and (not isinstance(sig, str) or not verify_key):
        raise ValueError("Skill pack signature required but missing `hmac_sha256` or `verify_key`")
    if verify_key is not None:
        if not isinstance(sig, str):
            raise ValueError("Skill pack missing `hmac_sha256` signature")
        expected_hmac = _compute_hmac(canonical_payload, verify_key)
        if not hmac.compare_digest(expected_hmac, sig):
            raise ValueError("Skill pack HMAC signature verification failed")

    ordered = _toposort_skill_dicts(skills)
    return {
        "pack_name": pack_name,
        "pack_version": pack_version,
        "manifest_sha256": expected_sha,
        "signature_verified": verify_key is not None,
        "skills": ordered,
        "skill_names": [s["name"] for s in ordered],
    }


def _verify_pack_skill_zero_trust(
    engine: Any,
    sk_dict: Dict[str, Any],
    staged_active: Dict[str, SkillRecord],
    allow_repo_skills: bool,
    day: int,
) -> SkillRecord:
    name = sk_dict["name"]
    validate_skill_name(name)

    for bool_bad_field in ("version", "depth"):
        val = sk_dict.get(bool_bad_field, 1)
        if isinstance(val, bool) or not isinstance(val, int) or val < 1 or val > (1 << 30):
            raise ValueError(f"Invalid `{bool_bad_field}` for pack skill `{name}`")

    is_repo = sk_dict.get("is_repo", False)
    if not isinstance(is_repo, bool):
        raise ValueError(f"Invalid `is_repo` flag for pack skill `{name}`")
    if is_repo and not allow_repo_skills:
        raise ValueError(f"Refusing to import repo-mode skill `{name}` unless `allow_repo_skills=True`")

    src = sk_dict.get("source_code")
    sig = sk_dict.get("signature")
    doc = sk_dict.get("docstring")
    if not isinstance(src, str) or not src.strip() or len(src) > 250_000:
        raise ValueError(f"Invalid `source_code` for pack skill `{name}`")
    if not isinstance(sig, str) or not isinstance(doc, str):
        raise ValueError(f"Invalid `signature` or `docstring` for pack skill `{name}`")

    claimed_sha = sk_dict.get("content_sha256")
    actual_full_sha = hashlib.sha256(src.encode("utf-8")).hexdigest()
    if not isinstance(claimed_sha, str) or not hmac.compare_digest(actual_full_sha, claimed_sha):
        raise ValueError(f"Content SHA-256 missing or mismatch for pack skill `{name}`")

    # 1. Static AST Security + Purity Verification (NEVER trust exported source blindly!)
    extra = {"ast", "typing", "synthesized_repo_skills"} if is_repo else None
    if is_repo:
        ok_repo_ast, msg_repo_ast = RepoASTSafetyGate.check(src)
        if not ok_repo_ast:
            raise ValueError(f"RepoASTSafetyGate blocked pack skill `{name}`: {msg_repo_ast}")
    ok_gate, msg_gate = HardenedASTGate.check(src, extra_allowed_imports=extra)
    if not ok_gate:
        raise ValueError(f"HardenedASTGate blocked pack skill `{name}`: {msg_gate}")
    ok_pure, msg_pure = _is_pure_single_function_module(src, name)
    if not ok_pure:
        raise ValueError(f"Purity gate blocked pack skill `{name}`: {msg_pure}")

    actual_params = _extract_fn_param_names(src, name)
    sig_params = _parse_sig_param_names(sig, name)
    if not actual_params or sig_params != actual_params:
        raise ValueError(f"Signature mismatch for pack skill `{name}`: {sig!r} vs AST params {actual_params}")

    # 2. Declarative Contract Validation
    contract = list(sk_dict.get("output_contract") or [])
    ok_con, msg_con = validate_contract(contract)
    if not ok_con:
        raise ValueError(f"Invalid contract for pack skill `{name}`: {msg_con}")

    # 3. Evidence Shape Validation (must have >= 1 replayable test case)
    raw_ev = sk_dict.get("evidence")
    if not isinstance(raw_ev, list) or not raw_ev:
        raise ValueError(f"Pack skill `{name}` rejected: missing replayable `evidence` cases")
    ev_cases: List[EvidenceCase] = []
    for idx, e_item in enumerate(raw_ev):
        if not isinstance(e_item, dict) or not isinstance(e_item.get("input_args"), list) or "expected_output" not in e_item:
            raise ValueError(f"Pack skill `{name}` invalid evidence #{idx}")
        ikw = e_item.get("input_kwargs", {})
        if not isinstance(ikw, dict):
            raise ValueError(f"Pack skill `{name}` evidence #{idx} `input_kwargs` must be object")
        ev_cases.append(
            EvidenceCase(
                input_args=copy.deepcopy(e_item["input_args"]),
                input_kwargs=copy.deepcopy(ikw),
                expected_output=copy.deepcopy(e_item["expected_output"]),
                source="pack_import",
            )
        )

    # 4. Dependency Graph, Depth, Step Schema, Cross-DB Cycle & Constituent Contract Integrity
    depth = int(sk_dict.get("depth", 1))
    deps = sk_dict.get("dependencies") or []
    comp_steps = sk_dict.get("composite_steps") or []
    if not isinstance(deps, list) or not all(isinstance(d, str) for d in deps):
        raise ValueError(f"Invalid `dependencies` in pack skill `{name}`")
    if depth == 1 and (deps or comp_steps):
        raise ValueError(f"Depth-1 skill `{name}` cannot declare dependencies or composite_steps")
    normalized_steps: List[Dict[str, Any]] = []
    step_records: List[Tuple[Dict[str, Any], SkillRecord]] = []
    if depth >= 2:
        if not deps or not isinstance(comp_steps, list) or not comp_steps:
            raise ValueError(f"Composite skill `{name}` (depth={depth}) missing dependencies/composite_steps")
        step_skills: List[str] = []
        max_dep_depth = 0
        seen_rules = {repr(sorted(r.items())) for r in contract if isinstance(r, dict)}
        for sm in comp_steps:
            if not isinstance(sm, dict) or not isinstance(sm.get("skill"), str):
                raise ValueError(f"Composite skill `{name}` invalid composite_steps entry")
            dname = sm["skill"]
            drec = staged_active.get(dname) or engine.store.get(dname)
            if drec is None or drec.status != "active":
                raise ValueError(f"Composite skill `{name}` dependency `{dname}` is missing or not active")
            if bool(drec.is_repo) != bool(is_repo):
                raise ValueError(f"Composite skill `{name}` cross-mode mismatch with dependency `{dname}`")
            if drec.depth >= depth:
                raise ValueError(f"Composite skill `{name}` depth ({depth}) must exceed dependency `{dname}` ({drec.depth})")
            if _has_transitive_dependency(dname, name, staged_active, engine.store):
                raise ValueError(f"Cyclic dependency detected involving `{name}` and `{dname}`")

            pmap = sm.get("param_map")
            if pmap is not None:
                if not isinstance(pmap, dict) or not all(
                    isinstance(k, str) and isinstance(v, str) and k.isidentifier() and v.isidentifier()
                    for k, v in pmap.items()
                ):
                    raise ValueError(f"Composite skill `{name}` step `{dname}` invalid `param_map`")
                for comp_p in pmap.values():
                    if comp_p not in actual_params[1:]:
                        raise ValueError(f"Composite skill `{name}` step `{dname}` param `{comp_p}` missing from signature")
            dflts_m = sm.get("default_kwargs")
            if dflts_m is not None:
                if not isinstance(dflts_m, dict) or not all(
                    isinstance(k, str) and k.isidentifier() and _is_valid_const_default(v)
                    for k, v in dflts_m.items()
                ):
                    raise ValueError(f"Composite skill `{name}` step `{dname}` invalid `default_kwargs`")

            # Enforce/merge every constituent output_contract rule so pack cannot strip dependency contracts!
            d_defs = extract_default_kwargs(drec.source_code, drec.name)
            d_params = _extract_fn_param_names(drec.source_code, drec.name)[1:]
            eff_pmap = dict(pmap or {})
            if drec.output_contract or d_params:
                if not is_repo and d_params and not eff_pmap:
                    raise ValueError(f"Composite skill `{name}` step `{dname}` missing required `param_map`")
                str_params = [p for p in d_params if isinstance(d_defs.get(p), str)]
                prim = next(
                    (
                        p
                        for p in ("out_field", "field", "field_0", "out_field_0")
                        if p in d_params and isinstance(d_defs.get(p), str)
                    ),
                    str_params[0] if str_params else (d_params[0] if d_params else None),
                )
                if drec.output_contract:
                    remapped = _remap_contract_for_step(
                        drec.output_contract, eff_pmap, prim, skill_name=drec.name
                    )
                    for rr in remapped:
                        rkey = repr(sorted(rr.items()))
                        if rkey not in seen_rules:
                            seen_rules.add(rkey)
                            contract.append(rr)

            sm_clean = copy.deepcopy(sm)
            sm_clean["version"] = drec.version
            normalized_steps.append(sm_clean)
            step_records.append((sm_clean, drec))
            max_dep_depth = max(max_dep_depth, drec.depth)
            if dname not in step_skills:
                step_skills.append(dname)
        if set(step_skills) != set(deps) or depth != max_dep_depth + 1:
            raise ValueError(f"Composite skill `{name}` dependency metadata mismatch")
        ok_con2, msg_con2 = validate_contract(contract)
        if not ok_con2:
            raise ValueError(f"Invalid merged composite contract for `{name}`: {msg_con2}")
        comp_steps = normalized_steps

    # 5. Execute ALL evidence + contracts + constituent semantic check + counterfactuals in target SubprocessSandbox
    defaults = extract_default_kwargs(src, name)
    timeout_s = engine.guard.timeout_s
    for idx, ev in enumerate(ev_cases):
        if is_repo and ev.input_args and isinstance(ev.input_args[0], dict):
            res = SubprocessSandbox.run_repo(
                code=src, fn_name=name, files=ev.input_args[0], kwargs=ev.input_kwargs, timeout_s=timeout_s
            )
        else:
            res = SubprocessSandbox.run(
                code=src, fn_name=name, args=tuple(ev.input_args), kwargs=ev.input_kwargs, timeout_s=timeout_s
            )
        if not res.ok:
            raise ValueError(f"Pack skill `{name}` sandbox verification failed on evidence #{idx}: {res.error}")
        if res.value != ev.expected_output:
            raise ValueError(f"Pack skill `{name}` evidence #{idx} output mismatch in target sandbox")
        if contract:
            ok_c, msg_c = evaluate_contract(
                contract, res.value, input_args=tuple(ev.input_args), call_kwargs=ev.input_kwargs, default_kwargs=defaults
            )
            if not ok_c:
                raise ValueError(f"Pack skill `{name}` failed declarative contract on evidence #{idx}: {msg_c}")

        # Semantic equivalence: depth>=2 non-repo composite must match executing its declared constituent pipeline step-by-step
        if depth >= 2 and not is_repo:
            if not ev.input_args:
                raise ValueError(f"Pack composite `{name}` evidence #{idx} missing required positional input argument")
            cur_val = copy.deepcopy(ev.input_args[0])
            for s_idx, (sm_clean, drec) in enumerate(step_records):
                drec_defs = extract_default_kwargs(drec.source_code, drec.name)
                step_kw: Dict[str, Any] = {**drec_defs, **dict(sm_clean.get("default_kwargs") or {})}
                for orig_p, comp_p in (sm_clean.get("param_map") or {}).items():
                    if comp_p in ev.input_kwargs:
                        step_kw[orig_p] = ev.input_kwargs[comp_p]
                    elif comp_p in defaults:
                        step_kw[orig_p] = defaults[comp_p]
                step_res = SubprocessSandbox.run(
                    code=drec.source_code,
                    fn_name=drec.name,
                    args=(cur_val,),
                    kwargs=step_kw,
                    timeout_s=timeout_s,
                )
                if not step_res.ok:
                    raise ValueError(
                        f"Pack composite `{name}` constituent step #{s_idx} (`{drec.name}`) failed on evidence #{idx}: {step_res.error}"
                    )
                if drec.output_contract:
                    ok_sc, msg_sc = evaluate_contract(
                        drec.output_contract,
                        step_res.value,
                        input_args=(cur_val,),
                        call_kwargs=step_kw,
                        default_kwargs=drec_defs,
                    )
                    if not ok_sc:
                        raise ValueError(
                            f"Pack composite `{name}` violated constituent `{drec.name}` contract on evidence #{idx}: {msg_sc}"
                        )
                cur_val = step_res.value
            if cur_val != ev.expected_output:
                raise ValueError(
                    f"Pack composite `{name}` evidence #{idx} output diverges from declared dependencies pipeline"
                )

    if not is_repo:
        if depth >= 2:
            exposed_params = [(k, defaults[k]) for k in actual_params[1:] if k in defaults]
            comp_synth = CompositeSkillSynthesizer(engine.store, timeout_s=timeout_s)
            ok_cf, msg_cf = comp_synth._verify_composite(
                source_code=src,
                comp_name=name,
                expected_args=actual_params,
                evidence_cases=ev_cases,
                exposed_params=exposed_params,
                output_contract=contract,
                is_repo=False,
            )
            if not ok_cf:
                raise ValueError(f"Pack composite `{name}` counterfactual verification failed: {msg_cf}")
        else:
            ev0 = ev_cases[0]
            lit_map: Dict[str, str] = {}
            if ev0.input_args and isinstance(ev0.input_args[0], (list, dict)):
                in_rows = ev0.input_args[0] if isinstance(ev0.input_args[0], list) else [ev0.input_args[0]]
                out_rows = ev0.expected_output if isinstance(ev0.expected_output, list) else (
                    [ev0.expected_output] if isinstance(ev0.expected_output, dict) else []
                )
                in_keys = {k for r in in_rows if isinstance(r, dict) for k in r.keys()}
                out_keys = {k for r in out_rows if isinstance(r, dict) for k in r.keys()}
                for p in actual_params[1:]:
                    val = ev0.input_kwargs.get(p, defaults.get(p))
                    if isinstance(val, str) and val and val not in lit_map and (val in in_keys or val in out_keys):
                        lit_map[val] = p
            ok_cf, msg_cf = LLMSkillSynthesizer(engine.store, timeout_s=timeout_s)._verify_with_counterfactuals(
                source_code=src,
                fn_name=name,
                evidence_cases=ev_cases,
                literal_to_param=lit_map,
                expected_arg_names=actual_params,
            )
            if not ok_cf:
                raise ValueError(f"Pack skill `{name}` counterfactual verification failed: {msg_cf}")

    schema_keys = sk_dict.get("input_schema_keys") or []
    if not isinstance(schema_keys, list) or not all(isinstance(k, str) for k in schema_keys):
        raise ValueError(f"Invalid `input_schema_keys` for pack skill `{name}`")

    # Zero telemetry spoofing: always reset counters to 0 on imported record!
    return SkillRecord(
        name=name,
        signature=sig,
        docstring=doc,
        source_code=src,
        input_schema_keys=sorted(set(schema_keys)),
        evidence=ev_cases,
        output_contract=copy.deepcopy(contract),
        version=1,
        status="active",
        uses=0,
        wins=0,
        failures=0,
        tokens_saved=0,
        ms_saved=0.0,
        created_day=day,
        last_used_day=day,
        is_repo=is_repo,
        last_win_tokens=0,
        last_win_ms=0.0,
        depth=depth,
        dependencies=sorted(set(deps)),
        composite_steps=copy.deepcopy(comp_steps),
    )


def import_skill_pack(
    engine: Any,
    pack_source: Any,
    on_conflict: str = "skip",
    verify_key: Optional[str] = None,
    require_signature: bool = False,
    allow_repo_skills: bool = False,
    day: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Zero-trust staged two-phase import:
      Phase 1: Inspect manifest/HMAC, check conflicts, and re-verify ALL skills inside
               target SubprocessSandbox (failing closed BEFORE mutating store.db).
      Phase 2: Acquire `.sleep.lock`, commit verified records preserving local telemetry
               on upgrades, and export `compiled_skills.py`.
    """
    if on_conflict not in ("skip", "upgrade", "overwrite", "fail"):
        raise ValueError(f"Invalid `on_conflict` policy: {on_conflict!r}")

    eff_day = engine.store.get_current_day(default=1) if day is None else int(day)
    if isinstance(day, bool):
        raise ValueError("`day` must be an integer, not bool")

    info = inspect_skill_pack(pack_source, verify_key=verify_key, require_signature=require_signature)
    ordered_dicts = info["skills"]

    with WorkspaceSleepLock(engine.workspace_dir, lock_name=".sleep.lock", timeout_s=30.0):
        staged_active: Dict[str, SkillRecord] = {
            s.name: s for s in engine.store.list_skills(status="active")
        }
        to_commit: List[Tuple[SkillRecord, Optional[SkillRecord], str]] = []
        skipped: List[str] = []

        # Phase 1: Full verification across every skill before committing anything
        for sk_dict in ordered_dicts:
            name = sk_dict["name"]
            existing = engine.store.get(name)
            if existing is not None:
                if on_conflict == "fail":
                    raise ValueError(f"Conflict importing `{name}`: skill already exists locally")
                if on_conflict == "skip":
                    if existing.status != "active":
                        raise ValueError(
                            f"Cannot skip `{name}`: existing local copy has status `{existing.status}`"
                        )
                    skipped.append(name)
                    staged_active[name] = existing
                    continue
                if existing.status == "quarantined" and on_conflict != "overwrite":
                    raise ValueError(
                        f"Refusing to un-quarantine broken local skill `{name}` under `on_conflict={on_conflict}`"
                    )

            verified_rec = _verify_pack_skill_zero_trust(
                engine=engine,
                sk_dict=sk_dict,
                staged_active=staged_active,
                allow_repo_skills=allow_repo_skills,
                day=eff_day,
            )

            # Forbid upgrading/overwriting a base skill to a depth >= any existing local dependent composite not in this pack
            pack_skill_names = {s["name"] for s in ordered_dicts}
            if existing is not None:
                for loc_sk in engine.store.list_skills(status="active"):
                    if (
                        loc_sk.name not in pack_skill_names
                        and name in (loc_sk.dependencies or [])
                        and loc_sk.depth <= verified_rec.depth
                    ):
                        raise ValueError(
                            f"Cannot change `{name}` to depth {verified_rec.depth}: active dependent `{loc_sk.name}` has depth {loc_sk.depth}"
                        )

            # On upgrade, preserve local output_contract AND verify 100% of existing + new evidence (0 regressions!)
            if existing is not None and on_conflict == "upgrade":
                merged_contract: List[Dict[str, Any]] = list(copy.deepcopy(existing.output_contract or []))
                seen_cr = {repr(sorted(r.items())) for r in merged_contract if isinstance(r, dict)}
                for inc_r in (verified_rec.output_contract or []):
                    rk = repr(sorted(inc_r.items()))
                    if rk not in seen_cr:
                        seen_cr.add(rk)
                        merged_contract.append(copy.deepcopy(inc_r))
                ok_mc, msg_mc = validate_contract(merged_contract)
                if not ok_mc:
                    raise ValueError(f"Merged contract invalid upgrading `{name}`: {msg_mc}")

                old_defaults = extract_default_kwargs(existing.source_code, existing.name)
                new_defaults = extract_default_kwargs(verified_rec.source_code, verified_rec.name)
                allowed_new_kw = set(_extract_fn_param_names(verified_rec.source_code, verified_rec.name)[1:])
                old_keys = set(old_defaults.keys())
                new_keys = set(new_defaults.keys())
                for idx, prior in enumerate(existing.evidence):
                    full_kw = {**old_defaults, **prior.input_kwargs}
                    replay_kw = {k: v for k, v in full_kw.items() if k in allowed_new_kw}
                    if len(old_keys) == 1 and len(new_keys) == 1:
                        ok_k = next(iter(old_keys))
                        nk_k = next(iter(new_keys))
                        if ok_k not in allowed_new_kw and nk_k not in replay_kw and ok_k in full_kw:
                            replay_kw[nk_k] = full_kw[ok_k]
                    if verified_rec.is_repo and prior.input_args and isinstance(prior.input_args[0], dict):
                        r_loc = SubprocessSandbox.run_repo(
                            code=verified_rec.source_code,
                            fn_name=verified_rec.name,
                            files=prior.input_args[0],
                            kwargs=replay_kw,
                            timeout_s=engine.guard.timeout_s,
                        )
                    else:
                        r_loc = SubprocessSandbox.run(
                            code=verified_rec.source_code,
                            fn_name=verified_rec.name,
                            args=tuple(prior.input_args),
                            kwargs=replay_kw,
                            timeout_s=engine.guard.timeout_s,
                        )
                    if not r_loc.ok or r_loc.value != prior.expected_output:
                        raise ValueError(
                            f"Upgrade `{name}` regressed local evidence #{idx}: {r_loc.error or 'output mismatch'}"
                        )
                    if merged_contract:
                        ok_lc, msg_lc = evaluate_contract(
                            merged_contract,
                            r_loc.value,
                            input_args=tuple(prior.input_args),
                            call_kwargs=replay_kw,
                            default_kwargs=new_defaults,
                        )
                        if not ok_lc:
                            raise ValueError(
                                f"Upgrade `{name}` violated local contract on prior evidence #{idx}: {msg_lc}"
                            )

                if merged_contract and existing.output_contract:
                    for idx, inc_ev in enumerate(verified_rec.evidence):
                        ok_ic, msg_ic = evaluate_contract(
                            merged_contract,
                            inc_ev.expected_output,
                            input_args=tuple(inc_ev.input_args),
                            call_kwargs=inc_ev.input_kwargs,
                            default_kwargs=new_defaults,
                        )
                        if not ok_ic:
                            raise ValueError(
                                f"Upgrade `{name}` violated preserved local contract on incoming evidence #{idx}: {msg_ic}"
                            )

                verified_rec.output_contract = merged_contract
                verified_rec.evidence = list(existing.evidence) + list(verified_rec.evidence)
                verified_rec.input_schema_keys = sorted(
                    set(existing.input_schema_keys) | set(verified_rec.input_schema_keys)
                )
                verified_rec.version = existing.version + 1
                verified_rec.uses = existing.uses
                verified_rec.wins = existing.wins
                verified_rec.failures = existing.failures
                verified_rec.tokens_saved = existing.tokens_saved
                verified_rec.ms_saved = existing.ms_saved
                verified_rec.created_day = existing.created_day
                verified_rec.last_used_day = max(existing.last_used_day, eff_day)
            elif existing is not None and on_conflict == "overwrite":
                verified_rec.version = existing.version + 1
                verified_rec.created_day = existing.created_day

            staged_active[name] = verified_rec
            action = "upgraded" if existing is not None else "imported"
            to_commit.append((verified_rec, existing, action))

        # Phase 2: Atomic single-transaction batch commit (all or nothing)
        imported_names: List[str] = []
        upgraded_names: List[str] = []
        refused_dependents: List[str] = []
        if to_commit:
            batch_items = [
                (
                    rec,
                    existing.version if existing is not None else None,
                    (on_conflict != "overwrite"),
                    action,
                )
                for rec, existing, action in to_commit
            ]
            imported_names, upgraded_names = engine.store.commit_skill_batch(batch_items)

            # Re-fuse any local active composites depending on newly upgraded/overwritten skills
            changed_names = {
                rec.name
                for rec, existing, _ in to_commit
                if existing is not None
            }
            if changed_names:
                comp_synth = CompositeSkillSynthesizer(engine.store, timeout_s=engine.guard.timeout_s)
                local_comps = sorted(
                    [
                        s
                        for s in engine.store.list_skills(status="active")
                        if s.depth >= 2 and s.composite_steps and s.name not in {rec.name for rec, _, _ in to_commit}
                    ],
                    key=lambda s: (s.depth, s.name),
                )
                for lcomp in local_comps:
                    if not (set(lcomp.dependencies or []) & changed_names):
                        continue
                    dep_recs = [engine.store.get(str(sm.get("skill", ""))) for sm in lcomp.composite_steps]
                    if any(dr is None or dr.status != "active" for dr in dep_recs):
                        engine.store.quarantine_skill_atomic(lcomp.name, day=eff_day, reason="dependency_inactive_after_pack")
                        engine.guard._cascade_quarantine_dependents(lcomp.name, day=eff_day, reason="dependency_inactive_after_pack")
                        continue
                    exp_deps = {dr.name: dr.version for dr in dep_recs if dr is not None}
                    healed_comp, _ = comp_synth.refuse_from_dependencies(lcomp, day=eff_day)
                    if healed_comp is not None:
                        ok_cp, _ = engine.store.promote_skill_version(
                            healed_comp,
                            expected_old_version=lcomp.version,
                            forbid_if_quarantined=True,
                            expected_active_deps=exp_deps,
                        )
                        if ok_cp:
                            changed_names.add(healed_comp.name)
                            refused_dependents.append(healed_comp.name)
                            continue
                    engine.store.quarantine_skill_atomic(lcomp.name, day=eff_day, reason="pack_upgrade_dependent_refusion_failed")
                    engine.guard._cascade_quarantine_dependents(lcomp.name, day=eff_day, reason="pack_upgrade_dependent_refusion_failed")

            engine.store.export_python_module(engine.export_py_path, status="active")

    return {
        "pack_name": info["pack_name"],
        "pack_version": info["pack_version"],
        "manifest_sha256": info["manifest_sha256"],
        "signature_verified": info["signature_verified"],
        "imported": imported_names,
        "upgraded": upgraded_names,
        "refused_dependents": refused_dependents,
        "skipped": skipped,
        "total_verified": len(to_commit),
    }
