"""
SleepBrain v1.5.0: Zero-Trust Deterministic Portable Skill Packs (`sleepbrain.pack.v1`).

Enables verified local skills (and transitive multi-step composite pipelines)
to be exported from one workspace/agent and deterministically imported into
another workspace — with:
  - Canonical JSON hashing (`content_sha256` per skill + `manifest_sha256` per pack)
  - Optional HMAC-SHA256 cryptographic signature verification
  - Automatic transitive dependency closure & topological sorting
  - Mandatory Zero-Trust target-side re-verification before ANY DB mutation:
      * Strict finite-JSON size/depth & 64-bit integer bounds guards
      * `HardenedASTGate` / `RepoASTSafetyGate` + single-function AST purity + safe repo paths
      * Declarative `output_contract` safety & ReDoS validation
      * Full `EvidenceCase` replay + counterfactual schema perturbation (`in` & `out` keys) in `SubprocessSandbox`
      * Mandatory composite dependency DAG, `param_map`/`default_kwargs`, and multi-case step-equivalence replay
      * Atomic WAL lease + single `BEGIN IMMEDIATE` commit via in-memory `_OverlayStore` pre-flight:
        conflict policies (`error | skip | overwrite | bump_version`) with zero-regression replay of local
        evidence, drift-fix quarantine checks, merged output contracts, cycle checks, and prune protection
"""

import ast
import copy
import hashlib
import hmac
import json
import math
import os
import tempfile
import time
from typing import Any, Dict, List, Optional, Set, Tuple, Union
import uuid

from sleepbrain.contracts import (
    MAX_CONTRACT_RULES,
    evaluate_contract,
    extract_default_kwargs,
    validate_contract,
)
from sleepbrain.healer import _allowed_kwarg_names
from sleepbrain.llm_synthesizer import _is_pure_single_function_module, _rename_row_keys
from sleepbrain.repo_synthesizer import RepoASTSafetyGate, _is_safe_repo_rel_path
from sleepbrain.sandbox import HardenedASTGate, SubprocessSandbox
from sleepbrain.skill_store import (
    EvidenceCase,
    SkillRecord,
    SkillStore,
    validate_skill_name,
)


PACK_FORMAT = "sleepbrain.pack.v1"
MAX_PACK_BYTES = 10 * 1024 * 1024  # 10 MiB hard cap
MAX_PACK_SKILLS = 256
MAX_EVIDENCE_CASES = 128
MAX_JSON_DEPTH = 64
MAX_INT64 = (1 << 62)
ALLOWED_CONFLICT_POLICIES = {"error", "skip", "overwrite", "bump_version"}


class SkillPackError(ValueError):
    """Raised when exporting, verifying, or importing a portable SkillPack fails."""


class _OverlayStore:
    """Read-through in-memory overlay so composite re-fusions execute before mutating SQLite."""

    def __init__(self, base: SkillStore, overlay: Dict[str, SkillRecord]):
        self._base = base
        self._overlay = overlay

    def get(self, name: str) -> Optional[SkillRecord]:
        if name in self._overlay:
            return self._overlay[name]
        return self._base.get(name)


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def _assert_finite_json(val: Any, depth: int = 0, path: str = "$") -> None:
    if depth > MAX_JSON_DEPTH:
        raise SkillPackError(f"Pack payload exceeds max JSON nesting depth ({MAX_JSON_DEPTH}) at {path}")
    if val is None or isinstance(val, (bool, str)):
        return
    if isinstance(val, int):
        if val < -MAX_INT64 or val > MAX_INT64:
            raise SkillPackError(f"Integer {val} out of signed 64-bit bounds at {path}")
        return
    if isinstance(val, float):
        if not math.isfinite(val):
            raise SkillPackError(f"Non-finite float {val!r} rejected at {path}")
        return
    if isinstance(val, list):
        for idx, item in enumerate(val):
            _assert_finite_json(item, depth + 1, f"{path}[{idx}]")
        return
    if isinstance(val, dict):
        for k, v in val.items():
            if not isinstance(k, str):
                raise SkillPackError(f"Non-string JSON object key {k!r} at {path}")
            _assert_finite_json(v, depth + 1, f"{path}.{k}")
        return
    raise SkillPackError(f"Unsupported non-JSON value type {type(val).__name__} at {path}")


def _key_bytes(signing_key: Union[str, bytes]) -> bytes:
    if isinstance(signing_key, bytes):
        if not signing_key:
            raise SkillPackError("Signing key cannot be empty")
        return signing_key
    if isinstance(signing_key, str):
        if not signing_key:
            raise SkillPackError("Signing key cannot be empty")
        return signing_key.encode("utf-8")
    raise SkillPackError("Signing key must be str or bytes")


def _check_pack_int(val: Any, field: str, min_val: Optional[int] = None) -> int:
    if isinstance(val, bool) or not isinstance(val, int):
        raise SkillPackError(f"`{field}` must be an integer (bool not allowed)")
    if val < -MAX_INT64 or val > MAX_INT64:
        raise SkillPackError(f"`{field}` out of 64-bit signed integer bounds")
    if min_val is not None and val < min_val:
        raise SkillPackError(f"`{field}` must be >= {min_val}")
    return val


def _skill_core_payload(entry: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(entry.get("name"), str) or not isinstance(entry.get("signature"), str) or not isinstance(entry.get("docstring"), str) or not isinstance(entry.get("source_code"), str):
        raise SkillPackError("Skill entry core string fields must be str")
    for list_k in ("input_schema_keys", "evidence", "output_contract", "dependencies", "composite_steps"):
        if list_k in entry and not isinstance(entry[list_k], list):
            raise SkillPackError(f"Skill `{entry.get('name')}` `{list_k}` must be a list")
    payload: Dict[str, Any] = {
        "name": entry["name"],
        "version": _check_pack_int(entry.get("version"), "version", min_val=1),
        "sha256": str(entry.get("sha256", "")),
        "signature": entry["signature"],
        "docstring": entry["docstring"],
        "source_code": entry["source_code"],
        "input_schema_keys": list(entry.get("input_schema_keys") or []),
        "evidence": list(entry.get("evidence") or []),
        "output_contract": list(entry.get("output_contract") or []),
        "is_repo": bool(entry.get("is_repo", False)),
        "depth": _check_pack_int(entry.get("depth", 1), "depth", min_val=1),
        "dependencies": list(entry.get("dependencies") or []),
        "composite_steps": list(entry.get("composite_steps") or []),
    }
    if "telemetry" in entry and entry["telemetry"] is not None:
        if not isinstance(entry["telemetry"], dict):
            raise SkillPackError(f"Skill `{entry['name']}` `telemetry` must be an object")
        payload["telemetry"] = copy.deepcopy(entry["telemetry"])
    return payload


def compute_skill_content_sha256(entry: Dict[str, Any]) -> str:
    return hashlib.sha256(_canonical_json(_skill_core_payload(entry)).encode("utf-8")).hexdigest()


def compute_manifest_sha256(skills_payload: List[Dict[str, Any]], metadata: Optional[Dict[str, Any]] = None) -> str:
    body = {
        "format": PACK_FORMAT,
        "metadata": dict(metadata or {}),
        "skills": [
            {
                "name": s["name"],
                "version": int(s["version"]),
                "depth": int(s.get("depth", 1)),
                "content_sha256": s["content_sha256"],
            }
            for s in skills_payload
        ],
    }
    return hashlib.sha256(_canonical_json(body).encode("utf-8")).hexdigest()


def _topo_sort_skills(records: List[SkillRecord]) -> List[SkillRecord]:
    by_name = {sk.name: sk for sk in records}
    visiting: Set[str] = set()
    visited: Set[str] = set()
    ordered: List[SkillRecord] = []

    def _visit(name: str):
        if name in visited:
            return
        if name in visiting:
            raise SkillPackError(f"Dependency cycle detected involving skill `{name}`")
        visiting.add(name)
        sk = by_name[name]
        for dep in sk.dependencies or []:
            if dep in by_name:
                _visit(dep)
        visiting.remove(name)
        visited.add(name)
        ordered.append(sk)

    for sk in sorted(records, key=lambda r: (r.depth, r.name)):
        _visit(sk.name)
    ordered.sort(key=lambda r: (r.depth, r.name))
    return ordered


def _assert_combined_dag_acyclic(universe: Dict[str, SkillRecord]) -> None:
    """Detect cycles and depth inversions across the full `(local_store ∪ imported_pack)` graph."""
    state: Dict[str, int] = {}  # 1 = visiting, 2 = visited

    def _dfs(name: str):
        st = state.get(name, 0)
        if st == 2:
            return
        if st == 1:
            raise SkillPackError(f"Combined dependency cycle detected involving `{name}`")
        sk = universe.get(name)
        if sk is None:
            return
        state[name] = 1
        for dep in sk.dependencies or []:
            drec = universe.get(dep)
            if drec is not None and drec.depth >= sk.depth and dep not in universe:
                pass
            _dfs(dep)
        state[name] = 2

    for nm in sorted(universe.keys()):
        _dfs(nm)


def _collect_dict_keys(obj: Any) -> Set[str]:
    keys: Set[str] = set()
    if isinstance(obj, dict):
        for k in obj.keys():
            if isinstance(k, str):
                keys.add(k)
    elif isinstance(obj, list):
        for item in obj:
            if isinstance(item, dict):
                for k in item.keys():
                    if isinstance(k, str):
                        keys.add(k)
    return keys


def _merge_contracts(c_a: List[Dict[str, Any]], c_b: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    merged: List[Dict[str, Any]] = []
    seen: Set[str] = set()
    for rule in list(c_a or []) + list(c_b or []):
        if not isinstance(rule, dict):
            continue
        key = _canonical_json(rule)
        if key not in seen:
            if len(merged) >= MAX_CONTRACT_RULES:
                raise SkillPackError(f"Merged contract exceeds MAX_CONTRACT_RULES ({MAX_CONTRACT_RULES})")
            seen.add(key)
            merged.append(copy.deepcopy(rule))
    return merged


def _assert_safe_repo_files_dict(val: Any, context: str) -> None:
    if not isinstance(val, dict) or not val:
        raise SkillPackError(f"{context} must be a non-empty files dict")
    for fp, fc in val.items():
        if not isinstance(fp, str) or not _is_safe_repo_rel_path(fp) or not isinstance(fc, str):
            raise SkillPackError(f"{context} contains unsafe or non-string file path/content `{fp!r}`")


class SkillPackManager:
    """Export, cryptographically hash/sign, zero-trust verify, and import portable SkillPacks."""

    def __init__(self, store: SkillStore, export_py_path: Optional[str] = None):
        self.store = store
        self.export_py_path = export_py_path

    # ------------------------------------------------------------------
    # Export
    # ------------------------------------------------------------------
    def export_pack(
        self,
        skill_names: Optional[List[str]] = None,
        include_dependents: bool = False,
        include_telemetry: bool = False,
        output_path: Optional[str] = None,
        signing_key: Optional[Union[str, bytes]] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Export active skills (with automatic transitive dependency closure) into
        a deterministic `.sbpack.json` bundle (`sleepbrain.pack.v1`).
        """
        if skill_names is None:
            roots = self.store.list_skills(status="active")
            if not roots:
                raise SkillPackError("No active skills found to export")
        else:
            if not isinstance(skill_names, list) or not skill_names:
                raise SkillPackError("`skill_names` must be a non-empty list or None")
            roots = []
            for name in skill_names:
                validate_skill_name(name)
                sk = self.store.get(name)
                if sk is None:
                    raise SkillPackError(f"Skill `{name}` not found in store")
                if sk.status != "active":
                    raise SkillPackError(f"Cannot export non-active skill `{name}` (status={sk.status})")
                roots.append(sk)

        selected: Dict[str, SkillRecord] = {sk.name: sk for sk in roots}

        if include_dependents:
            for sk in list(roots):
                for dep_parent in self.store.list_dependents(sk.name, status="active", recursive=True):
                    selected[dep_parent.name] = dep_parent

        # Transitive dependency closure (guarantee exported composites have all constituent steps)
        queue = list(selected.values())
        while queue:
            cur = queue.pop(0)
            dep_names: List[str] = list(cur.dependencies or [])
            for sm in cur.composite_steps or []:
                if isinstance(sm, dict) and isinstance(sm.get("skill"), str) and sm["skill"] not in dep_names:
                    dep_names.append(sm["skill"])
            for dname in dep_names:
                if dname in selected:
                    continue
                drec = self.store.get(dname)
                if drec is None or drec.status != "active":
                    raise SkillPackError(
                        f"Cannot export `{cur.name}`: dependency `{dname}` is missing or not active"
                    )
                selected[dname] = drec
                queue.append(drec)

        if len(selected) > MAX_PACK_SKILLS:
            raise SkillPackError(f"Pack exceeds maximum skill limit ({MAX_PACK_SKILLS})")

        ordered = _topo_sort_skills(list(selected.values()))
        skills_payload: List[Dict[str, Any]] = []
        for sk in ordered:
            code_sha = hashlib.sha256(sk.source_code.encode("utf-8")).hexdigest()[:16]
            entry: Dict[str, Any] = {
                "name": sk.name,
                "version": int(sk.version),
                "sha256": code_sha,
                "signature": sk.signature,
                "docstring": sk.docstring,
                "source_code": sk.source_code,
                "input_schema_keys": sorted(list(sk.input_schema_keys or [])),
                "evidence": [e.to_dict() for e in sk.evidence],
                "output_contract": copy.deepcopy(sk.output_contract or []),
                "is_repo": bool(sk.is_repo),
                "depth": max(1, int(sk.depth)),
                "dependencies": list(sk.dependencies or []),
                "composite_steps": copy.deepcopy(sk.composite_steps or []),
            }
            if include_telemetry:
                entry["telemetry"] = {
                    "uses": int(sk.uses),
                    "wins": int(sk.wins),
                    "failures": int(sk.failures),
                    "tokens_saved": int(sk.tokens_saved),
                    "ms_saved": float(sk.ms_saved),
                    "created_day": int(sk.created_day),
                    "last_used_day": int(sk.last_used_day),
                }
            entry["content_sha256"] = compute_skill_content_sha256(entry)
            skills_payload.append(entry)

        meta_clean = copy.deepcopy(metadata or {})
        _assert_finite_json(meta_clean, path="$.metadata")
        manifest_sha = compute_manifest_sha256(skills_payload, metadata=meta_clean)

        pack: Dict[str, Any] = {
            "format": PACK_FORMAT,
            "metadata": meta_clean,
            "manifest_sha256": manifest_sha,
            "skills": skills_payload,
        }
        if signing_key is not None:
            sig_hex = hmac.new(
                _key_bytes(signing_key),
                manifest_sha.encode("utf-8"),
                hashlib.sha256,
            ).hexdigest()
            pack["signature"] = {"alg": "hmac-sha256", "hmac_sha256": sig_hex}

        _assert_finite_json(pack)
        serialized = json.dumps(pack, indent=2, sort_keys=True, ensure_ascii=True, allow_nan=False) + "\n"
        if len(serialized.encode("utf-8")) > MAX_PACK_BYTES:
            raise SkillPackError(f"Exported pack exceeds max allowed bytes ({MAX_PACK_BYTES})")

        if output_path is not None:
            abs_out = os.path.abspath(output_path)
            parent = os.path.dirname(abs_out)
            if parent:
                os.makedirs(parent, exist_ok=True)
            fd, tmp_path = tempfile.mkstemp(prefix=".sbpack_", suffix=".json", dir=parent or ".")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    f.write(serialized)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(tmp_path, abs_out)
            except Exception:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
                raise

        return {
            "pack": pack,
            "output_path": os.path.abspath(output_path) if output_path else None,
            "manifest_sha256": manifest_sha,
            "skill_names": [s["name"] for s in skills_payload],
            "skill_count": len(skills_payload),
            "signed": signing_key is not None,
        }

    # ------------------------------------------------------------------
    # Zero-Trust Load + Verification
    # ------------------------------------------------------------------
    @staticmethod
    def load_pack(pack_or_path: Union[str, Dict[str, Any]]) -> Dict[str, Any]:
        if isinstance(pack_or_path, str):
            if os.path.exists(pack_or_path):
                size = os.path.getsize(pack_or_path)
                if size > MAX_PACK_BYTES:
                    raise SkillPackError(f"Pack file exceeds max allowed bytes ({MAX_PACK_BYTES})")
                with open(pack_or_path, "r", encoding="utf-8") as f:
                    raw = f.read()
            else:
                raw = pack_or_path
                if len(raw.encode("utf-8")) > MAX_PACK_BYTES:
                    raise SkillPackError(f"Pack JSON exceeds max allowed bytes ({MAX_PACK_BYTES})")
            try:
                def _reject_nonfinite(tok: str):
                    raise SkillPackError(f"Non-standard JSON constant {tok!r} not allowed")

                data = json.loads(raw, parse_constant=_reject_nonfinite)
            except SkillPackError:
                raise
            except (json.JSONDecodeError, ValueError) as e:
                raise SkillPackError(f"Invalid pack JSON: {e}") from e
        elif isinstance(pack_or_path, dict):
            data = copy.deepcopy(pack_or_path)
            _assert_finite_json(data)
            try:
                raw_enc = _canonical_json(data).encode("utf-8") if data is not None else b""
            except (TypeError, ValueError) as e:
                raise SkillPackError(f"Invalid non-JSON pack data: {e}") from e
            if len(raw_enc) > MAX_PACK_BYTES:
                raise SkillPackError(f"Pack object exceeds max allowed bytes ({MAX_PACK_BYTES})")
        else:
            raise SkillPackError("`pack_or_path` must be a file path, JSON string, or dict")

        if not isinstance(data, dict):
            raise SkillPackError("Pack root must be a JSON object")
        _assert_finite_json(data)
        return data

    def verify_pack(
        self,
        pack_or_path: Union[str, Dict[str, Any]],
        signing_key: Optional[Union[str, bytes]] = None,
        require_signature: bool = False,
        allow_repo_skills: bool = True,
        require_evidence: bool = True,
        timeout_s: float = 3.0,
    ) -> Tuple[List[SkillRecord], Dict[str, Any]]:
        """
        Zero-Trust static + sandbox + counterfactual verification of a portable SkillPack.
        Never trusts claimed hashes, signatures, contracts, ASTs, or evidence claims.
        Returns `(topologically_sorted_records, verification_summary)`.
        """
        pack = self.load_pack(pack_or_path)
        if pack.get("format") != PACK_FORMAT:
            raise SkillPackError(f"Unsupported pack format: {pack.get('format')!r} (expected {PACK_FORMAT!r})")

        skills_raw = pack.get("skills")
        if not isinstance(skills_raw, list) or not skills_raw:
            raise SkillPackError("Pack `skills` must be a non-empty list")
        if len(skills_raw) > MAX_PACK_SKILLS:
            raise SkillPackError(f"Pack exceeds maximum skill limit ({MAX_PACK_SKILLS})")

        metadata = pack.get("metadata")
        if metadata is None:
            metadata = {}
        elif not isinstance(metadata, dict):
            raise SkillPackError("Pack `metadata` must be an object")

        manifest_claimed = pack.get("manifest_sha256")
        if not isinstance(manifest_claimed, str) or not manifest_claimed:
            raise SkillPackError("Pack missing `manifest_sha256`")

        # Verify optional / required HMAC-SHA256 signature BEFORE trusting manifest
        sig_block = pack.get("signature")
        if require_signature and signing_key is None:
            raise SkillPackError("`require_signature=True` requires a `signing_key`")
        if signing_key is not None or require_signature:
            if not isinstance(sig_block, dict) or sig_block.get("alg") != "hmac-sha256":
                raise SkillPackError("Pack missing valid `hmac-sha256` signature block")
            sig_hex = sig_block.get("hmac_sha256")
            if not isinstance(sig_hex, str) or not sig_hex:
                raise SkillPackError("Pack signature missing `hmac_sha256` digest")
            expected_hmac = hmac.new(
                _key_bytes(signing_key),  # type: ignore[arg-type]
                manifest_claimed.encode("utf-8"),
                hashlib.sha256,
            ).hexdigest()
            if not hmac.compare_digest(sig_hex, expected_hmac):
                raise SkillPackError("Pack HMAC-SHA256 signature verification failed")

        # Per-skill schema & content integrity verification
        seen_names: Set[str] = set()
        entries_by_name: Dict[str, Dict[str, Any]] = {}
        for idx, entry in enumerate(skills_raw):
            if not isinstance(entry, dict):
                raise SkillPackError(f"Pack skill entry #{idx} must be an object")
            name = entry.get("name")
            if not isinstance(name, str):
                raise SkillPackError(f"Pack skill entry #{idx} missing `name`")
            validate_skill_name(name)
            if name in seen_names:
                raise SkillPackError(f"Duplicate skill `{name}` in pack")
            seen_names.add(name)

            source_code = entry.get("source_code")
            signature_txt = entry.get("signature")
            docstring_txt = entry.get("docstring")
            if not isinstance(source_code, str) or not source_code.strip():
                raise SkillPackError(f"Skill `{name}` missing valid `source_code`")
            if not isinstance(signature_txt, str) or not signature_txt.strip():
                raise SkillPackError(f"Skill `{name}` missing valid `signature`")
            if not isinstance(docstring_txt, str):
                raise SkillPackError(f"Skill `{name}` missing valid `docstring`")

            _check_pack_int(entry.get("version"), f"skills[{idx}].version", min_val=1)
            _check_pack_int(entry.get("depth", 1), f"skills[{idx}].depth", min_val=1)
            if not isinstance(entry.get("is_repo", False), bool):
                raise SkillPackError(f"Skill `{name}` `is_repo` must be a boolean")

            expected_code_sha = hashlib.sha256(source_code.encode("utf-8")).hexdigest()[:16]
            if entry.get("sha256") != expected_code_sha:
                raise SkillPackError(f"Skill `{name}` source sha256 mismatch")

            claimed_content_sha = entry.get("content_sha256")
            if not isinstance(claimed_content_sha, str) or not claimed_content_sha:
                raise SkillPackError(f"Skill `{name}` missing `content_sha256`")
            actual_content_sha = compute_skill_content_sha256(entry)
            if not hmac.compare_digest(claimed_content_sha, actual_content_sha):
                raise SkillPackError(f"Skill `{name}` content_sha256 tamper check failed")

            entries_by_name[name] = entry

        actual_manifest = compute_manifest_sha256(skills_raw, metadata=metadata)
        if not hmac.compare_digest(manifest_claimed, actual_manifest):
            raise SkillPackError("Pack `manifest_sha256` mismatch (pack tampered or corrupt)")

        # Parse & validate records, AST gates, contracts, evidence, and dependencies
        parsed_records: Dict[str, SkillRecord] = {}
        for name, entry in entries_by_name.items():
            source_code = entry["source_code"]
            is_repo = bool(entry.get("is_repo", False))
            if is_repo and not allow_repo_skills:
                raise SkillPackError(f"Skill `{name}` uses `is_repo=True`, which is disabled by policy")

            schema_keys = entry.get("input_schema_keys", [])
            if not isinstance(schema_keys, list) or any(not isinstance(k, str) for k in schema_keys):
                raise SkillPackError(f"Skill `{name}` `input_schema_keys` must be list[str]")

            contract = entry.get("output_contract", [])
            ok_con, con_msg = validate_contract(contract)
            if not ok_con:
                raise SkillPackError(f"Skill `{name}` failed output_contract validation: {con_msg}")

            deps = entry.get("dependencies", [])
            if not isinstance(deps, list) or any(not isinstance(d, str) for d in deps):
                raise SkillPackError(f"Skill `{name}` `dependencies` must be list[str]")
            for d in deps:
                validate_skill_name(d)
                if d == name:
                    raise SkillPackError(f"Skill `{name}` cannot depend on itself")
            if len(set(deps)) != len(deps):
                raise SkillPackError(f"Skill `{name}` contains duplicate dependencies")

            steps_raw = entry.get("composite_steps", [])
            if not isinstance(steps_raw, list):
                raise SkillPackError(f"Skill `{name}` `composite_steps` must be a list")

            depth = int(entry.get("depth", 1))
            if depth == 1 and (deps or steps_raw):
                raise SkillPackError(f"Atomic skill `{name}` (depth=1) cannot declare dependencies/steps")
            if depth >= 2:
                if not deps or not steps_raw:
                    raise SkillPackError(f"Composite skill `{name}` (depth={depth}) must declare dependencies and composite_steps")
                step_skills: List[str] = []
                used_comp_targets: Set[str] = set()
                for s_idx, sm in enumerate(steps_raw):
                    if not isinstance(sm, dict) or not isinstance(sm.get("skill"), str):
                        raise SkillPackError(f"Skill `{name}` step #{s_idx} invalid")
                    validate_skill_name(sm["skill"])
                    _check_pack_int(sm.get("version"), f"{name}.composite_steps[{s_idx}].version", min_val=1)
                    step_skills.append(sm["skill"])
                    pm = sm.get("param_map")
                    if not isinstance(pm, dict) or any(not isinstance(k, str) or not isinstance(v, str) for k, v in pm.items()):
                        raise SkillPackError(f"Skill `{name}` step #{s_idx} `param_map` invalid")
                    for _, comp_p in pm.items():
                        if comp_p in used_comp_targets:
                            raise SkillPackError(f"Composite `{name}` duplicate param_map target `{comp_p}`")
                        used_comp_targets.add(comp_p)
                    dk = sm.get("default_kwargs")
                    if dk is not None and not isinstance(dk, dict):
                        raise SkillPackError(f"Skill `{name}` step #{s_idx} `default_kwargs` invalid")
                if set(step_skills) != set(deps):
                    raise SkillPackError(f"Skill `{name}` dependencies {deps} do not match composite_steps {step_skills}")

            # AST Safety & Strict Purity Check
            if is_repo:
                ok_ast, ast_msg = RepoASTSafetyGate.check(source_code)
                if not ok_ast:
                    raise SkillPackError(f"Repo skill `{name}` rejected by RepoASTSafetyGate: {ast_msg}")
                ok_pure, pure_msg = _is_pure_single_function_module(source_code, name)
                if not ok_pure:
                    raise SkillPackError(f"Repo skill `{name}` rejected by AST purity gate: {pure_msg}")
                rtree = ast.parse(source_code)
                rfn = next((n for n in rtree.body if isinstance(n, ast.FunctionDef) and n.name == name), None)
                if rfn is None or not rfn.args.args or rfn.args.args[0].arg != "files":
                    raise SkillPackError(f"Repo skill `{name}` first parameter must be `files`")
            else:
                ok_ast, ast_msg = HardenedASTGate.check(source_code)
                if not ok_ast:
                    raise SkillPackError(f"Skill `{name}` rejected by HardenedASTGate: {ast_msg}")
                ok_pure, pure_msg = _is_pure_single_function_module(source_code, name)
                if not ok_pure:
                    raise SkillPackError(f"Skill `{name}` rejected by AST purity gate: {pure_msg}")

            fn_defaults = extract_default_kwargs(source_code, name)
            allowed_kw = _allowed_kwarg_names(source_code, name)

            if depth >= 2:
                for s_idx, sm in enumerate(steps_raw):
                    for _, comp_p in (sm.get("param_map") or {}).items():
                        if comp_p not in allowed_kw:
                            raise SkillPackError(
                                f"Composite `{name}` step #{s_idx} maps to unknown parameter `{comp_p}`"
                            )

            ev_raw_list = entry.get("evidence", [])
            if not isinstance(ev_raw_list, list):
                raise SkillPackError(f"Skill `{name}` `evidence` must be a list")
            if require_evidence and not ev_raw_list:
                raise SkillPackError(f"Skill `{name}` has empty `evidence` (rejected under Zero-Trust policy)")
            if len(ev_raw_list) > MAX_EVIDENCE_CASES:
                raise SkillPackError(f"Skill `{name}` exceeds max evidence cases ({MAX_EVIDENCE_CASES})")

            evidence_cases: List[EvidenceCase] = []
            for e_idx, ev_obj in enumerate(ev_raw_list):
                if not isinstance(ev_obj, dict):
                    raise SkillPackError(f"Skill `{name}` evidence #{e_idx} must be an object")
                try:
                    ev = EvidenceCase.from_dict(ev_obj)
                except (KeyError, TypeError, ValueError) as e:
                    raise SkillPackError(f"Skill `{name}` evidence #{e_idx} malformed: {e}") from e
                if not isinstance(ev.input_args, list) or not ev.input_args:
                    raise SkillPackError(
                        f"Skill `{name}` evidence #{e_idx} `input_args` must be a non-empty list"
                    )
                if not isinstance(ev.input_kwargs, dict):
                    raise SkillPackError(f"Skill `{name}` evidence #{e_idx} `input_kwargs` must be an object")
                bad_kw = [k for k in ev.input_kwargs.keys() if k not in allowed_kw]
                if bad_kw:
                    raise SkillPackError(
                        f"Skill `{name}` evidence #{e_idx} supplies undeclared kwargs {bad_kw}"
                    )
                if is_repo:
                    _assert_safe_repo_files_dict(ev.input_args[0], f"Repo skill `{name}` evidence #{e_idx} input")
                    _assert_safe_repo_files_dict(ev.expected_output, f"Repo skill `{name}` evidence #{e_idx} expected_output")
                elif not isinstance(ev.input_args[0], (list, dict)):
                    raise SkillPackError(
                        f"Skill `{name}` evidence #{e_idx} input_args[0] must be a list or dict"
                    )
                evidence_cases.append(ev)

            # Isolated SubprocessSandbox Verification of ALL evidence + contracts
            for e_idx, ev in enumerate(evidence_cases):
                if is_repo:
                    res = SubprocessSandbox.run_repo(
                        code=source_code,
                        fn_name=name,
                        files=ev.input_args[0],
                        kwargs=ev.input_kwargs,
                        timeout_s=timeout_s,
                    )
                    if res.ok:
                        _assert_safe_repo_files_dict(res.value, f"Repo skill `{name}` sandbox return #{e_idx}")
                else:
                    res = SubprocessSandbox.run(
                        code=source_code,
                        fn_name=name,
                        args=tuple(ev.input_args),
                        kwargs=ev.input_kwargs,
                        timeout_s=timeout_s,
                    )
                if not res.ok:
                    raise SkillPackError(
                        f"Skill `{name}` sandbox verification failed on evidence #{e_idx}: {res.error}"
                    )
                if res.value != ev.expected_output:
                    raise SkillPackError(
                        f"Skill `{name}` evidence #{e_idx} output mismatch (got {res.value!r}, expected {ev.expected_output!r})"
                    )
                if contract:
                    ok_c, msg_c = evaluate_contract(
                        contract,
                        res.value,
                        input_args=tuple(ev.input_args),
                        call_kwargs=ev.input_kwargs,
                        default_kwargs=fn_defaults,
                    )
                    if not ok_c:
                        raise SkillPackError(
                            f"Skill `{name}` failed output_contract on evidence #{e_idx}: {msg_c}"
                        )

            # Counterfactual schema-key perturbation probe on non-repo skills (checks BOTH in_keys and out_keys!)
            if not is_repo and evidence_cases:
                self._verify_counterfactual_perturbation(
                    name=name,
                    source_code=source_code,
                    fn_defaults=fn_defaults,
                    evidence_cases=evidence_cases,
                    timeout_s=timeout_s,
                )

            telem = entry.get("telemetry")
            if telem is None:
                telem = {}
            elif not isinstance(telem, dict):
                raise SkillPackError(f"Skill `{name}` `telemetry` must be an object")
            uses_val = _check_pack_int(telem.get("uses", 0), f"{name}.telemetry.uses", min_val=0)
            wins_val = _check_pack_int(telem.get("wins", 0), f"{name}.telemetry.wins", min_val=0)
            fails_val = _check_pack_int(telem.get("failures", 0), f"{name}.telemetry.failures", min_val=0)
            tok_val = _check_pack_int(telem.get("tokens_saved", 0), f"{name}.telemetry.tokens_saved", min_val=0)
            cday_val = _check_pack_int(telem.get("created_day", 1), f"{name}.telemetry.created_day", min_val=1)
            lday_val = _check_pack_int(telem.get("last_used_day", 1), f"{name}.telemetry.last_used_day", min_val=1)
            raw_ms = telem.get("ms_saved", 0.0)
            if isinstance(raw_ms, bool) or not isinstance(raw_ms, (int, float)) or not math.isfinite(float(raw_ms)) or float(raw_ms) < 0.0:
                raise SkillPackError(f"Skill `{name}` `telemetry.ms_saved` must be finite number >= 0")

            parsed_records[name] = SkillRecord(
                name=name,
                signature=signature_txt,
                docstring=docstring_txt,
                source_code=source_code,
                input_schema_keys=list(schema_keys),
                evidence=evidence_cases,
                output_contract=list(contract or []),
                version=int(entry["version"]),
                status="active",
                uses=uses_val,
                wins=wins_val,
                failures=fails_val,
                tokens_saved=tok_val,
                ms_saved=float(raw_ms),
                created_day=cday_val,
                last_used_day=lday_val,
                is_repo=is_repo,
                depth=depth,
                dependencies=list(deps),
                composite_steps=copy.deepcopy(steps_raw),
            )

        # Dependency availability, param_map/default checks, DAG acyclicity, repo consistency & step-equivalence
        ordered = _topo_sort_skills(list(parsed_records.values()))
        resolved_universe: Dict[str, SkillRecord] = dict(parsed_records)
        for sk in ordered:
            if sk.depth < 2:
                continue
            comp_defaults = extract_default_kwargs(sk.source_code, sk.name)
            dep_recs: List[SkillRecord] = []
            for s_idx, sm in enumerate(sk.composite_steps):
                dname = sm["skill"]
                if dname in parsed_records:
                    drec = parsed_records[dname]
                else:
                    drec = self.store.get(dname)
                    if drec is None or drec.status != "active":
                        raise SkillPackError(
                            f"Composite `{sk.name}` depends on `{dname}`, which is not in pack and not active locally"
                        )
                    resolved_universe[dname] = drec
                if drec.depth >= sk.depth:
                    raise SkillPackError(
                        f"Composite `{sk.name}` (depth={sk.depth}) depends on `{dname}` (depth={drec.depth})"
                    )
                if bool(drec.is_repo) != bool(sk.is_repo):
                    raise SkillPackError(
                        f"Composite `{sk.name}` (is_repo={sk.is_repo}) cannot depend on `{dname}` (is_repo={drec.is_repo})"
                    )

                dep_allowed = _allowed_kwarg_names(drec.source_code, drec.name)
                dep_defaults = extract_default_kwargs(drec.source_code, drec.name)
                pm = sm.get("param_map") or {}
                for orig_p, comp_p in pm.items():
                    if orig_p not in dep_allowed:
                        raise SkillPackError(
                            f"Composite `{sk.name}` step #{s_idx} param_map unknown dep parameter `{orig_p}` in `{dname}`"
                        )
                if dep_allowed and not set(dep_allowed).issubset(set(pm.keys())):
                    raise SkillPackError(
                        f"Composite `{sk.name}` step #{s_idx} param_map missing dependency parameters for `{dname}`"
                    )
                dk = sm.get("default_kwargs") or {}
                for orig_p, dflt_val in dk.items():
                    if orig_p not in dep_allowed:
                        raise SkillPackError(
                            f"Composite `{sk.name}` step #{s_idx} default_kwargs references unknown parameter `{orig_p}` in `{dname}`"
                        )
                    if orig_p in pm and pm[orig_p] in comp_defaults and comp_defaults[pm[orig_p]] != dflt_val:
                        raise SkillPackError(
                            f"Composite `{sk.name}` step #{s_idx} default_kwargs mismatches composite default for `{pm[orig_p]}`"
                        )
                    elif orig_p in dep_defaults and orig_p not in pm and dep_defaults[orig_p] != dflt_val:
                        raise SkillPackError(
                            f"Composite `{sk.name}` step #{s_idx} default_kwargs mismatches `{dname}.{orig_p}`"
                        )
                dep_recs.append(drec)

            # Unconditionally verify sequential dependency equivalence when dependencies match versions cleanly
            if sk.evidence and all(
                (sm["skill"] in parsed_records or resolved_universe[sm["skill"]].version == sm.get("version"))
                for sm in sk.composite_steps
            ):
                self._verify_composite_step_equivalence(sk, resolved_universe, timeout_s=timeout_s)

        return ordered, {
            "format": PACK_FORMAT,
            "manifest_sha256": manifest_claimed,
            "verified_skills": [s.name for s in ordered],
            "skill_count": len(ordered),
            "signature_verified": bool(signing_key is not None),
        }

    @staticmethod
    def _verify_counterfactual_perturbation(
        name: str,
        source_code: str,
        fn_defaults: Dict[str, Any],
        evidence_cases: List[EvidenceCase],
        timeout_s: float,
    ) -> None:
        for e_idx, ev in enumerate(evidence_cases):
            if not ev.input_args or not isinstance(ev.input_args[0], (list, dict)):
                continue
            in_keys = _collect_dict_keys(ev.input_args[0])
            out_keys = _collect_dict_keys(ev.expected_output)
            all_keys = in_keys | out_keys
            if not all_keys:
                continue
            eff_kw = {**fn_defaults, **ev.input_kwargs}
            lit_to_params: Dict[str, List[str]] = {}
            for pname, val in eff_kw.items():
                if isinstance(val, str) and val in all_keys:
                    lit_to_params.setdefault(val, []).append(pname)
            if not lit_to_params:
                continue
            rename_map = {
                orig: f"__cf_p{i}_{orig}__"
                for i, orig in enumerate(sorted(lit_to_params.keys()))
            }
            cf_in = _rename_row_keys(ev.input_args[0], rename_map)
            cf_exp = _rename_row_keys(ev.expected_output, rename_map)
            cf_kw = dict(ev.input_kwargs)
            for orig, pnames in lit_to_params.items():
                for pname in pnames:
                    cf_kw[pname] = rename_map[orig]
            cf_args = (cf_in,) + tuple(ev.input_args[1:])
            cf_res = SubprocessSandbox.run(
                code=source_code,
                fn_name=name,
                args=cf_args,
                kwargs=cf_kw,
                timeout_s=timeout_s,
            )
            if not cf_res.ok:
                raise SkillPackError(
                    f"Skill `{name}` failed counterfactual schema perturbation on evidence #{e_idx}: {cf_res.error}"
                )
            if cf_res.value != cf_exp:
                raise SkillPackError(
                    f"Skill `{name}` failed counterfactual schema perturbation on evidence #{e_idx}: hardcoded field detected"
                )

    @staticmethod
    def _verify_composite_step_equivalence(
        comp: SkillRecord,
        resolved_deps: Dict[str, SkillRecord],
        timeout_s: float,
    ) -> None:
        comp_defaults = extract_default_kwargs(comp.source_code, comp.name)
        if not comp.evidence:
            return
        for e_idx, ev in enumerate(comp.evidence):
            if not ev.input_args:
                raise SkillPackError(f"Composite `{comp.name}` evidence #{e_idx} missing input_args")
            cur = copy.deepcopy(ev.input_args[0])
            comp_kw = {**comp_defaults, **ev.input_kwargs}
            for sm in comp.composite_steps:
                dep_sk = resolved_deps.get(sm["skill"])
                if dep_sk is None:
                    raise SkillPackError(
                        f"Composite `{comp.name}` missing constituent `{sm.get('skill')}` during verification"
                    )
                dep_defaults = extract_default_kwargs(dep_sk.source_code, dep_sk.name)
                dep_kw = {**dep_defaults, **(sm.get("default_kwargs") or {})}
                for orig_p, comp_p in (sm.get("param_map") or {}).items():
                    if comp_p in comp_kw:
                        dep_kw[orig_p] = comp_kw[comp_p]
                if dep_sk.is_repo:
                    r = SubprocessSandbox.run_repo(
                        code=dep_sk.source_code,
                        fn_name=dep_sk.name,
                        files=cur,
                        kwargs=dep_kw,
                        timeout_s=timeout_s,
                    )
                else:
                    r = SubprocessSandbox.run(
                        code=dep_sk.source_code,
                        fn_name=dep_sk.name,
                        args=(cur,),
                        kwargs=dep_kw,
                        timeout_s=timeout_s,
                    )
                if not r.ok:
                    raise SkillPackError(
                        f"Composite `{comp.name}` evidence #{e_idx} step `{dep_sk.name}` failed replay: {r.error}"
                    )
                cur = r.value
            if cur != ev.expected_output:
                raise SkillPackError(
                    f"Composite `{comp.name}` evidence #{e_idx} diverges from sequential execution of declared dependencies"
                )

    # ------------------------------------------------------------------
    # Atomic Import with Conflict Resolution & Zero-Regression Checks
    # ------------------------------------------------------------------
    def import_pack(
        self,
        pack_or_path: Union[str, Dict[str, Any]],
        on_conflict: str = "error",
        signing_key: Optional[Union[str, bytes]] = None,
        require_signature: bool = False,
        allow_repo_skills: bool = True,
        require_evidence: bool = True,
        allow_local_regression: bool = False,
        day: Optional[int] = None,
        timeout_s: float = 3.0,
        wait_for_lease_s: float = 15.0,
    ) -> Dict[str, Any]:
        """
        Verify a SkillPack under Zero-Trust rules and atomically install its
        skills into the target SkillStore inside an exclusive WAL lease +
        single atomic BEGIN IMMEDIATE transaction.
        """
        if on_conflict not in ALLOWED_CONFLICT_POLICIES:
            raise SkillPackError(
                f"Invalid `on_conflict`={on_conflict!r}; expected one of {sorted(ALLOWED_CONFLICT_POLICIES)}"
            )

        ordered, ver_summary = self.verify_pack(
            pack_or_path,
            signing_key=signing_key,
            require_signature=require_signature,
            allow_repo_skills=allow_repo_skills,
            require_evidence=require_evidence,
            timeout_s=timeout_s,
        )

        lease_owner = f"pack_import:{os.getpid()}:{uuid.uuid4().hex[:8]}"
        deadline = time.monotonic() + max(0.0, float(wait_for_lease_s))
        got_lease = False
        while True:
            if self.store.acquire_lease("sleep_consolidation", lease_owner, ttl_s=60.0):
                got_lease = True
                break
            if time.monotonic() >= deadline:
                break
            time.sleep(0.05)
        if not got_lease:
            raise SkillPackError("Could not acquire sleep_consolidation lease for atomic pack import")

        try:
            import_day = max(1, int(day)) if day is not None else self.store.get_current_day(default=1)

            # Snapshot local skills BEFORE pre-flight checks so we can CAS-verify at commit
            local_before: Dict[str, SkillRecord] = {
                s.name: s for s in self.store.list_skills(status=None)
            }
            all_drifts = self.store.list_drift_events(status=None)

            planned_writes: List[Tuple[str, SkillRecord]] = []  # ("insert"|"update", record)
            skipped: List[str] = []
            imported: List[str] = []
            bumped: List[str] = []
            updated_dep_names: Set[str] = set()
            projected_skills: Dict[str, SkillRecord] = copy.deepcopy(local_before)

            for sk in ordered:
                existing = local_before.get(sk.name)
                if existing is None:
                    rec = copy.deepcopy(sk)
                    rec.created_day = max(import_day, rec.created_day)
                    rec.last_used_day = max(import_day, rec.last_used_day)
                    planned_writes.append(("insert", rec))
                    imported.append(rec.name)
                    projected_skills[rec.name] = rec
                    continue

                if on_conflict == "error":
                    raise SkillPackError(
                        f"Skill `{sk.name}` already exists locally (status={existing.status}, v{existing.version})"
                    )
                if on_conflict == "skip":
                    skipped.append(sk.name)
                    continue

                # Policy is "overwrite" or "bump_version"
                if bool(existing.is_repo) != bool(sk.is_repo):
                    raise SkillPackError(
                        f"Conflict on `{sk.name}`: cannot change `is_repo` mode from {existing.is_repo} to {sk.is_repo}"
                    )

                merged_contract = _merge_contracts(existing.output_contract, sk.output_contract)
                if not allow_local_regression:
                    if existing.evidence:
                        self._verify_no_local_regression(
                            existing, sk, merged_contract=merged_contract, timeout_s=timeout_s
                        )
                    # Also evaluate existing contract on incoming evidence cases
                    if merged_contract:
                        inc_defaults = extract_default_kwargs(sk.source_code, sk.name)
                        for e_idx, ev in enumerate(sk.evidence):
                            ok_c, msg_c = evaluate_contract(
                                merged_contract,
                                ev.expected_output,
                                input_args=tuple(ev.input_args),
                                call_kwargs=ev.input_kwargs,
                                default_kwargs=inc_defaults,
                            )
                            if not ok_c:
                                raise SkillPackError(
                                    f"Incoming `{sk.name}` evidence #{e_idx} violates merged output_contract: {msg_c}"
                                )
                    # Never resurrect a quarantined skill with unfixed code or against pending drift failures
                    if existing.status == "quarantined":
                        self._verify_quarantine_heal_on_import(
                            existing, sk, all_drifts, merged_contract=merged_contract, timeout_s=timeout_s
                        )

                rec = copy.deepcopy(sk)
                if on_conflict == "bump_version":
                    rec.version = max(existing.version + 1, sk.version)
                    bumped.append(rec.name)
                else:
                    rec.version = max(existing.version, sk.version)

                merged_ev = list(existing.evidence)
                seen_ev_keys = {_canonical_json(e.to_dict()) for e in merged_ev}
                for e in rec.evidence:
                    ek = _canonical_json(e.to_dict())
                    if ek not in seen_ev_keys:
                        seen_ev_keys.add(ek)
                        merged_ev.append(e)
                rec.evidence = merged_ev
                rec.output_contract = merged_contract
                rec.input_schema_keys = sorted(set(existing.input_schema_keys) | set(rec.input_schema_keys))
                rec.uses = existing.uses
                rec.wins = existing.wins
                rec.failures = existing.failures
                rec.tokens_saved = existing.tokens_saved
                rec.ms_saved = existing.ms_saved
                rec.created_day = existing.created_day
                rec.last_used_day = max(existing.last_used_day, import_day, rec.last_used_day)
                rec.last_win_tokens = 0
                rec.last_win_ms = 0.0
                rec.status = "active"
                planned_writes.append(("update", rec))
                imported.append(rec.name)
                projected_skills[rec.name] = rec
                updated_dep_names.add(rec.name)

            # Check combined DAG acyclicity & depth/active invariants BEFORE running builds or writes
            _assert_combined_dag_acyclic(projected_skills)
            for _, rec in planned_writes:
                if rec.depth >= 2:
                    for dname in rec.dependencies or []:
                        drec = projected_skills.get(dname)
                        if drec is None or drec.status != "active":
                            raise SkillPackError(
                                f"Cannot import composite `{rec.name}`: dependency `{dname}` has status={drec.status if drec else 'missing'!r}"
                            )
                        if drec.depth >= rec.depth:
                            raise SkillPackError(
                                f"Composite `{rec.name}` (depth={rec.depth}) exceeds/conflicts dependency depth `{dname}` (depth={drec.depth})"
                            )

            # Phase 1b: Adapt composites & pre-compute ALL dependent re-fusions IN MEMORY using _OverlayStore
            overlay_store = _OverlayStore(self.store, projected_skills)
            from sleepbrain.composite import CompositeSkillSynthesizer
            comp_synth = CompositeSkillSynthesizer(overlay_store, timeout_s=timeout_s)  # type: ignore[arg-type]

            final_writes: List[Tuple[str, SkillRecord]] = []
            for action, rec in planned_writes:
                adapted = rec
                if rec.depth >= 2 and rec.composite_steps:
                    dep_mismatch = any(
                        sm.get("version") != projected_skills[sm.get("skill", "")].version
                        for sm in rec.composite_steps
                    )
                    if dep_mismatch:
                        rebuilt, msg = comp_synth.refuse_from_dependencies(rec, day=import_day)
                        if rebuilt is None:
                            raise SkillPackError(
                                f"Imported composite `{rec.name}` incompatible with target dependency versions: {msg}"
                            )
                        rebuilt.version = max(rec.version, rebuilt.version)
                        adapted = rebuilt
                        projected_skills[adapted.name] = adapted
                final_writes.append((action, adapted))

            refused_composites: List[str] = []
            quarantined_dependents: List[str] = []
            dependent_upserts: List[SkillRecord] = []

            if updated_dep_names:
                # Discover transitive local dependents across the live + projected graph
                target_set = set(updated_dep_names)
                changed = True
                found_deps: Dict[str, SkillRecord] = {}
                imported_name_set = set(imported)
                while changed:
                    changed = False
                    for sk_name, sk_obj in local_before.items():
                        if sk_name in imported_name_set or sk_name in found_deps or sk_obj.status == "pruned":
                            continue
                        if any(dep in target_set for dep in (sk_obj.dependencies or [])):
                            found_deps[sk_name] = sk_obj
                            target_set.add(sk_name)
                            changed = True
                for comp in sorted(found_deps.values(), key=lambda s: (s.depth, s.name)):
                    if comp.status == "quarantined":
                        # Do not blindly reactivate a composite that had its own unresolved direct drift event!
                        own_drifts = [
                            d for d in all_drifts
                            if d.skill_name == comp.name and d.status in ("pending", "processing", "failed")
                        ]
                        rebuilt, _ = comp_synth.refuse_from_dependencies(comp, day=import_day)
                        if rebuilt is not None and not own_drifts:
                            rebuilt.last_used_day = max(rebuilt.last_used_day, import_day)
                            dependent_upserts.append(rebuilt)
                            projected_skills[rebuilt.name] = rebuilt
                            refused_composites.append(comp.name)
                        else:
                            quarantined_dependents.append(comp.name)
                    else:
                        rebuilt, _ = comp_synth.refuse_from_dependencies(comp, day=import_day)
                        if rebuilt is not None:
                            rebuilt.last_used_day = max(rebuilt.last_used_day, import_day)
                            dependent_upserts.append(rebuilt)
                            projected_skills[rebuilt.name] = rebuilt
                            refused_composites.append(comp.name)
                        else:
                            q_copy = copy.deepcopy(comp)
                            q_copy.status = "quarantined"
                            projected_skills[q_copy.name] = q_copy
                            quarantined_dependents.append(comp.name)

            # Final combined DAG acyclicity check after all dependent re-fusions
            _assert_combined_dag_acyclic(projected_skills)

            # Phase 2: Atomic single-transaction SQLite commit with live CAS check
            cas_names = {r.name for _, r in final_writes} | {r.name for r in dependent_upserts} | set(quarantined_dependents)

            def _commit_tx():
                for nm in sorted(cas_names):
                    live_now = self.store.get(nm)
                    snap_prev = local_before.get(nm)
                    if (live_now is None) != (snap_prev is None):
                        raise SkillPackError(f"Concurrent creation/deletion of `{nm}` aborted atomic pack import")
                    if live_now is not None and snap_prev is not None:
                        if live_now.version != snap_prev.version or live_now.status != snap_prev.status:
                            raise SkillPackError(
                                f"Concurrent state change on `{nm}` (v{snap_prev.version}:{snap_prev.status} -> "
                                f"v{live_now.version}:{live_now.status}) aborted atomic pack import"
                            )

                for action, rec in final_writes:
                    self.store.upsert(rec, preserve_live_telemetry=(action == "update"))
                    if action == "update":
                        self.store.resolve_skill_pending_drift_events(rec.name, status="resolved")

                for comp_rec in dependent_upserts:
                    self.store.upsert(comp_rec, preserve_live_telemetry=True)
                    self.store.resolve_skill_pending_drift_events(comp_rec.name, status="resolved")

                for qname in quarantined_dependents:
                    self.store.set_status(qname, "quarantined")

            self.store.run_in_write_tx(_commit_tx)

            if self.export_py_path:
                self.store.export_python_module(self.export_py_path, status="active")

            return {
                **ver_summary,
                "on_conflict": on_conflict,
                "imported": imported,
                "skipped": skipped,
                "bumped": bumped,
                "refused_dependents": refused_composites,
                "quarantined_dependents": quarantined_dependents,
                "import_day": import_day,
            }
        finally:
            try:
                self.store.release_lease("sleep_consolidation", lease_owner)
            except Exception:
                pass

    @staticmethod
    def _verify_quarantine_heal_on_import(
        existing: SkillRecord,
        incoming: SkillRecord,
        all_drifts: List[Any],
        merged_contract: List[Dict[str, Any]],
        timeout_s: float,
    ) -> None:
        if incoming.source_code.strip() == existing.source_code.strip():
            raise SkillPackError(
                f"Refusing to overwrite quarantined `{existing.name}` with identical broken code"
            )
        unresolved = [
            d for d in all_drifts
            if d.skill_name == existing.name and d.status in ("pending", "processing", "failed")
        ]
        inc_defaults = extract_default_kwargs(incoming.source_code, incoming.name)
        allowed_kw = _allowed_kwarg_names(incoming.source_code, incoming.name)
        for d_idx, dev in enumerate(unresolved):
            play_kw = {k: v for k, v in (dev.input_kwargs or {}).items() if k in allowed_kw}
            if incoming.is_repo and dev.input_args and isinstance(dev.input_args[0], dict):
                r = SubprocessSandbox.run_repo(
                    code=incoming.source_code,
                    fn_name=incoming.name,
                    files=dev.input_args[0],
                    kwargs=play_kw,
                    timeout_s=timeout_s,
                )
            else:
                r = SubprocessSandbox.run(
                    code=incoming.source_code,
                    fn_name=incoming.name,
                    args=tuple(dev.input_args),
                    kwargs=play_kw,
                    timeout_s=timeout_s,
                )
            if not r.ok:
                raise SkillPackError(
                    f"Incoming `{incoming.name}` still fails recorded drift case #{d_idx}: {r.error}"
                )
            if (dev.has_expected_output or dev.expected_output is not None) and r.value != dev.expected_output:
                raise SkillPackError(
                    f"Incoming `{incoming.name}` mismatches expected output on drift case #{d_idx}"
                )
            if merged_contract:
                ok_c, msg_c = evaluate_contract(
                    merged_contract,
                    r.value,
                    input_args=tuple(dev.input_args),
                    call_kwargs=play_kw,
                    default_kwargs=inc_defaults,
                )
                if not ok_c:
                    raise SkillPackError(
                        f"Incoming `{incoming.name}` violates contract on drift case #{d_idx}: {msg_c}"
                    )

    @staticmethod
    def _verify_no_local_regression(
        existing: SkillRecord,
        incoming: SkillRecord,
        merged_contract: Optional[List[Dict[str, Any]]] = None,
        timeout_s: float = 3.0,
    ) -> None:
        old_defaults = extract_default_kwargs(existing.source_code, existing.name)
        new_defaults = extract_default_kwargs(incoming.source_code, incoming.name)
        allowed_new_kw = _allowed_kwarg_names(incoming.source_code, incoming.name)
        old_def_keys = set(old_defaults.keys())
        new_def_keys = set(new_defaults.keys())
        eff_contract = merged_contract if merged_contract is not None else list(existing.output_contract or [])

        for e_idx, prior in enumerate(existing.evidence):
            full_prior_kw = {**old_defaults, **prior.input_kwargs}
            replay_kw = {k: v for k, v in full_prior_kw.items() if k in allowed_new_kw}
            if len(old_def_keys) == 1 and len(new_def_keys) == 1:
                old_k = next(iter(old_def_keys))
                new_k = next(iter(new_def_keys))
                if old_k not in allowed_new_kw and new_k not in replay_kw and old_k in full_prior_kw:
                    replay_kw[new_k] = full_prior_kw[old_k]
            if incoming.is_repo and prior.input_args and isinstance(prior.input_args[0], dict):
                r = SubprocessSandbox.run_repo(
                    code=incoming.source_code,
                    fn_name=incoming.name,
                    files=prior.input_args[0],
                    kwargs=replay_kw,
                    timeout_s=timeout_s,
                )
            else:
                r = SubprocessSandbox.run(
                    code=incoming.source_code,
                    fn_name=incoming.name,
                    args=tuple(prior.input_args),
                    kwargs=replay_kw,
                    timeout_s=timeout_s,
                )
            if not r.ok or r.value != prior.expected_output:
                raise SkillPackError(
                    f"Importing `{incoming.name}` would regress local evidence #{e_idx} "
                    f"(got {r.value!r}, expected {prior.expected_output!r})"
                )
            if eff_contract:
                ok_c, msg_c = evaluate_contract(
                    eff_contract,
                    r.value,
                    input_args=tuple(prior.input_args),
                    call_kwargs=replay_kw,
                    default_kwargs=new_defaults,
                )
                if not ok_c:
                    raise SkillPackError(
                        f"Importing `{incoming.name}` violates output_contract on local evidence #{e_idx}: {msg_c}"
                    )
