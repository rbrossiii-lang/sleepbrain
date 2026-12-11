"""
SleepBrain v1.1.0: Traceback-Localized Surgical AST & Line-Diff Repo Editor.

Replaces error-prone whole-file string rewrites (`out["src/..."] = "..."`) with
deterministic fault localization + multi-modal surgical patching:
  1. `TracebackLocalizer`: inspects ONLY failing pytest logs, non-test ASTs,
     and failing test imports/call sites (zero oracle leakage!) to extract
     exact failing `(file_path, symbol_name, lines, snippet)` targets — scaling
     from tiny 2-line functions to 3,500-line real open-source Python modules.
  2. `SurgicalRepoEditor`: cleanly applies:
       - Sleep-compiled skills via `def fix_repo(files):` (`RepoSandboxRunner`)
       - Surgical AST function / method replacements (`def target_fn(...): ...`)
       - `<<<<<<< SEARCH ... ======= ... >>>>>>> REPLACE` diff hunks
       - Standard unified diffs (`--- a/... +++ b/... @@ ... @@`)
     while enforcing strict path-traversal protection, AST syntax validity,
     and immutable `tests/` & `pyproject.toml` protection.
"""

import ast
from dataclasses import dataclass, field
import io
import os
import posixpath
import re
import textwrap
import tokenize
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from sleepbrain.repo_pr_benchmark import RepoPRTask
from sleepbrain.repo_synthesizer import (
    RepoSandboxRunner,
    _canon_repo_path,
    _is_protected_repo_path,
    _is_safe_repo_rel_path,
)


@dataclass
class LocalizedTarget:
    file_path: str
    symbol_name: str
    start_line: int
    end_line: int
    source_snippet: str
    reason: str


@dataclass
class SurgicalPatchResult:
    ok: bool
    patched_files: Optional[Dict[str, str]]
    mode: str
    touched_files: List[str] = field(default_factory=list)
    error: str = ""


def default_protected_paths(files: Dict[str, str], extra_protected: Optional[Sequence[str]] = None) -> Set[str]:
    """Identify test suites and build/VCS configs that patches must NEVER modify."""
    extra_norms = {_canon_repo_path(p) for p in (extra_protected or ())} | {
        _canon_repo_path(p).lower() for p in (extra_protected or ())
    }
    protected: Set[str] = set(extra_protected or ())
    for p in files:
        if _is_protected_repo_path(p, extra_norms):
            protected.add(p)
    return protected


def _is_safe_rel_path(rel_path: str) -> bool:
    return _is_safe_repo_rel_path(rel_path)


def _extract_code_blocks(reply: str) -> List[str]:
    blocks = re.findall(r"```(?:python|diff|patch)?\s*\n(.*?)```", reply, flags=re.DOTALL | re.IGNORECASE)
    if blocks:
        return [b.strip("\n") for b in blocks if b.strip()]
    return [reply.strip()] if reply.strip() else []


class TracebackLocalizer:
    """
    Zero-leakage fault localizer: maps failing `pytest` output + import graph
    to exact `(file_path, symbol_name, snippet)` targets inside non-test `.py` files.
    """

    @staticmethod
    def _is_source_py(path: str, protected: Set[str]) -> bool:
        return path.endswith(".py") and path not in protected

    @staticmethod
    def _parse_test_nodeids(pytest_output: str) -> List[Tuple[str, Optional[str], str]]:
        """Extract (test_file, class_name, test_fn_name) pairs from pytest output."""
        results: List[Tuple[str, Optional[str], str]] = []
        seen: Set[Tuple[str, Optional[str], str]] = set()
        for m in re.finditer(r"([A-Za-z0-9_./\\-]+\.py)::([A-Za-z0-9_]+)(?:::([A-Za-z0-9_]+))?", pytest_output):
            tpath = m.group(1).replace("\\", "/")
            part1, part2 = m.group(2), m.group(3)
            if part2:
                key = (tpath, part1, part2)
            else:
                key = (tpath, None, part1)
            if key not in seen:
                seen.add(key)
                results.append(key)
        return results

    @staticmethod
    def _extract_test_imports_and_calls(
        test_src: str,
        class_name: Optional[str],
        fn_name: str,
    ) -> Tuple[Set[str], Set[str]]:
        """Return (imported_modules, referenced_symbols) used by the failing test."""
        modules: Set[str] = set()
        symbols: Set[str] = set()
        try:
            tree = ast.parse(test_src)
        except SyntaxError:
            return modules, symbols

        alias_to_mod: Dict[str, str] = {}
        alias_to_sym: Dict[str, Tuple[str, str]] = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for a in node.names:
                    alias = a.asname or a.name.split(".")[0]
                    alias_to_mod[alias] = a.name
            elif isinstance(node, ast.ImportFrom) and node.module:
                for a in node.names:
                    alias = a.asname or a.name
                    alias_to_sym[alias] = (node.module, a.name)

        target_node: Optional[ast.AST] = None
        for node in tree.body:
            if class_name and isinstance(node, ast.ClassDef) and node.name == class_name:
                for sub in node.body:
                    if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)) and sub.name == fn_name:
                        target_node = sub
                        break
            elif not class_name and isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == fn_name:
                target_node = node
                break

        scan_root = target_node or tree
        for node in ast.walk(scan_root):
            if isinstance(node, ast.Name):
                if node.id in alias_to_sym:
                    mod, sym = alias_to_sym[node.id]
                    modules.add(mod)
                    symbols.add(sym)
                elif node.id in alias_to_mod:
                    modules.add(alias_to_mod[node.id])
            elif isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
                if node.value.id in alias_to_mod:
                    modules.add(alias_to_mod[node.value.id])
                    symbols.add(node.attr)
                elif node.value.id in alias_to_sym:
                    mod, sym = alias_to_sym[node.value.id]
                    modules.add(mod)
                    symbols.add(sym)
                    symbols.add(node.attr)
                else:
                    symbols.add(node.attr)
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                symbols.add(node.func.attr)

        # Fallback: include top-level module imports if test uses module aliases like `mi.replace`
        if not modules:
            modules.update(alias_to_mod.values())
            modules.update(m for m, _ in alias_to_sym.values())

        return modules, symbols

    @staticmethod
    def compact_snippet(snippet: str, max_doc_lines: int = 2) -> str:
        """Abbreviate giant multi-line docstrings inside a localized function snippet while preserving code verbatim."""
        try:
            tree = ast.parse(snippet)
        except SyntaxError:
            return snippet
        if not tree.body or not isinstance(tree.body[0], (ast.FunctionDef, ast.AsyncFunctionDef)):
            return snippet
        fn = tree.body[0]
        if (
            fn.body
            and isinstance(fn.body[0], ast.Expr)
            and isinstance(fn.body[0].value, ast.Constant)
            and isinstance(fn.body[0].value.value, str)
        ):
            doc = fn.body[0]
            s_ln = doc.lineno
            e_ln = getattr(doc, "end_lineno", s_ln)
            if (e_ln - s_ln + 1) > max_doc_lines:
                lines = snippet.splitlines()
                indent = " " * getattr(doc, "col_offset", 4)
                return "\n".join(lines[: s_ln - 1] + [f'{indent}"""..."""'] + lines[e_ln:])
        return snippet

    @staticmethod
    def _module_matches_path(module_name: str, file_path: str) -> bool:
        norm = file_path.replace("\\", "/")
        if norm.startswith("src/"):
            norm = norm[4:]
        if norm.endswith("/__init__.py"):
            mod_from_path = norm[:-12].replace("/", ".")
        elif norm.endswith(".py"):
            mod_from_path = norm[:-3].replace("/", ".")
        else:
            return False
        return mod_from_path == module_name or module_name.endswith("." + mod_from_path) or mod_from_path.endswith("." + module_name)

    @staticmethod
    def _find_defs_in_file(src: str) -> List[Tuple[str, int, int]]:
        defs: List[Tuple[str, int, int]] = []
        try:
            tree = ast.parse(src)
        except SyntaxError:
            return defs
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                end_ln = getattr(node, "end_lineno", node.lineno)
                defs.append((node.name, node.lineno, end_ln))
                if isinstance(node, ast.ClassDef):
                    for sub in node.body:
                        if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
                            sub_end = getattr(sub, "end_lineno", sub.lineno)
                            defs.append((f"{node.name}.{sub.name}", sub.lineno, sub_end))
                            defs.append((sub.name, sub.lineno, sub_end))
        return defs

    @classmethod
    def localize(
        cls,
        files: Dict[str, str],
        pytest_output: str,
        issue_description: str = "",
        protected_paths: Optional[Set[str]] = None,
        max_targets: int = 4,
    ) -> List[LocalizedTarget]:
        protected = protected_paths if protected_paths is not None else default_protected_paths(files)
        src_paths = sorted(p for p in files if cls._is_source_py(p, protected))
        if not src_paths:
            return []

        scored: Dict[Tuple[str, str], Tuple[int, LocalizedTarget]] = {}

        def add_target(path: str, sym: str, start_ln: int, end_ln: int, score: int, reason: str):
            lines = files[path].splitlines()
            s_idx = max(1, start_ln)
            e_idx = min(len(lines), end_ln)
            snippet = "\n".join(lines[s_idx - 1 : e_idx])
            key = (path, sym)
            prev = scored.get(key)
            if prev is None or score > prev[0]:
                scored[key] = (
                    score,
                    LocalizedTarget(
                        file_path=path,
                        symbol_name=sym,
                        start_line=s_idx,
                        end_line=e_idx,
                        source_snippet=snippet,
                        reason=reason,
                    ),
                )

        # 1. Direct traceback file:line references pointing into source files
        for m in re.finditer(r"([A-Za-z0-9_./\\-]+\.py):(\d+):", pytest_output):
            raw_p = m.group(1).replace("\\", "/")
            ln = int(m.group(2))
            matched_path = next(
                (p for p in src_paths if p == raw_p or raw_p.endswith("/" + p) or p.endswith("/" + raw_p)),
                None,
            )
            if matched_path:
                defs = cls._find_defs_in_file(files[matched_path])
                enclosing_dotted = [d for d in defs if d[1] <= ln <= d[2] and "." in d[0]]
                enclosing_plain = [d for d in defs if d[1] <= ln <= d[2] and "." not in d[0]]
                enclosing = enclosing_dotted or enclosing_plain
                if enclosing:
                    name, sl, el = enclosing[-1]
                    add_target(matched_path, name, sl, el, 100, f"traceback:{matched_path}:{ln}")
                else:
                    lines = files[matched_path].splitlines()
                    sl = max(1, ln - 10)
                    el = min(len(lines), ln + 10)
                    add_target(matched_path, "", sl, el, 85, f"traceback:{matched_path}:{ln}")

        # 2. Failing pytest nodeids -> inspect test imports & called symbols
        for test_path, cls_name, test_fn in cls._parse_test_nodeids(pytest_output):
            matched_test = next(
                (p for p in files if p == test_path or p.endswith("/" + test_path) or test_path.endswith("/" + p)),
                None,
            )
            if not matched_test:
                continue
            mods, syms = cls._extract_test_imports_and_calls(files[matched_test], cls_name, test_fn)
            for sp in src_paths:
                mod_match = any(cls._module_matches_path(m, sp) for m in mods)
                defs = cls._find_defs_in_file(files[sp])
                sym_hits = [d for d in defs if d[0] in syms and "." not in d[0]]
                if mod_match and sym_hits:
                    for name, sl, el in sym_hits:
                        add_target(sp, name, sl, el, 95, f"failing_test:{test_fn}->{name}")
                elif sym_hits:
                    for name, sl, el in sym_hits:
                        add_target(sp, name, sl, el, 80, f"symbol_match:{test_fn}->{name}")
                elif mod_match:
                    lines = files[sp].splitlines()
                    add_target(sp, "", 1, min(len(lines), 80), 65, f"module_import:{test_fn}->{sp}")

        # 3. Symbol/filename mentions in pytest_output (+ issue_description only as fallback)
        has_strong_hit = any(sc >= 90 for sc, _ in scored.values())
        blob = pytest_output if has_strong_hit else (pytest_output + "\n" + issue_description)
        if not has_strong_hit:
            for sp in src_paths:
                base = os.path.basename(sp)
                if base != "__init__.py" and re.search(rf"\b{re.escape(base)}\b", blob):
                    lines = files[sp].splitlines()
                    add_target(sp, "", 1, min(len(lines), 80), 50, f"mentioned_file:{base}")
                defs_in_sp = cls._find_defs_in_file(files[sp])
                dotted_matched_leafs: Set[str] = set()
                for name, sl, el in defs_in_sp:
                    if "." in name and len(name) >= 3 and re.search(rf"\b{re.escape(name)}\b", blob):
                        add_target(sp, name, sl, el, 88, f"mentioned_method:{name}")
                        dotted_matched_leafs.add(name.split(".", 1)[1])
                for name, sl, el in defs_in_sp:
                    if "." in name or len(name) < 3 or name in dotted_matched_leafs:
                        continue
                    if re.search(rf"\b{re.escape(name)}\b", blob):
                        add_target(sp, name, sl, el, 70, f"mentioned_symbol:{name}")

        ranked = sorted(scored.values(), key=lambda x: (-x[0], x[1].file_path, x[1].start_line))
        # Deduplicate overlapping snippets: skip whole-file and enclosing ClassDef targets
        # when specific functions/methods in the same file are already localized!
        out: List[LocalizedTarget] = []
        covered_files_with_fn = {t.file_path for _, t in ranked if t.symbol_name}
        file_methods: Dict[str, List[LocalizedTarget]] = {}
        for _, t in ranked:
            if t.symbol_name and (t.end_line - t.start_line) < 120:
                file_methods.setdefault(t.file_path, []).append(t)

        for _, t in ranked:
            if not t.symbol_name and t.file_path in covered_files_with_fn:
                continue
            # Skip giant container classes if narrower method targets overlap inside their span
            if t.symbol_name and any(
                m.symbol_name != t.symbol_name and t.start_line <= m.start_line and m.end_line <= t.end_line
                for m in file_methods.get(t.file_path, [])
            ):
                continue
            out.append(t)
            if len(out) >= max_targets:
                break
        return out


class SurgicalRepoEditor:
    """
    Applies multi-modal surgical patches (`fix_repo(files)`, `SEARCH/REPLACE` blocks,
    unified diffs, or AST function/method replacements) safely with strict immutability guards.
    """

    _SEARCH_RE = re.compile(
        r"(?:^|\n)(?:(?:#\s*)?FILE:\s*(?P<file>[^\n]+)\n)?<<<<<<<\s*SEARCH\s*\n(?P<search>.*?)\n=======\s*\n(?:(?P<replace>.*?)\n)?>>>>>>>\s*REPLACE",
        flags=re.DOTALL,
    )

    @staticmethod
    def _resolve_repo_path(fpath: str, files: Dict[str, str]) -> str:
        if fpath in files:
            return fpath
        canon = _canon_repo_path(fpath)
        for existing in files:
            if _canon_repo_path(existing) == canon:
                return existing
        return fpath

    @staticmethod
    def _validate_protected(
        orig_files: Dict[str, str],
        new_files: Dict[str, str],
        protected: Set[str],
    ) -> Optional[str]:
        protected_norms = {_canon_repo_path(p) for p in protected} | {
            _canon_repo_path(p).lower() for p in protected
        }
        canon_orig: Dict[str, str] = {}
        for k, v in orig_files.items():
            if _is_safe_rel_path(k):
                canon_orig[_canon_repo_path(k)] = v

        canon_new: Dict[str, str] = {}
        for path, content in new_files.items():
            if not _is_safe_rel_path(path):
                return f"Unsafe relative path blocked: `{path}`"
            norm = _canon_repo_path(path)
            if _is_protected_repo_path(norm, protected_norms):
                if norm not in canon_orig or canon_orig[norm] != content:
                    return f"Blocked: cannot modify or create protected file `{path}`."
            if norm in canon_new and canon_new[norm] != content:
                return f"Blocked duplicate conflicting normalized path `{path}`."
            canon_new[norm] = content

        for p in protected:
            np = _canon_repo_path(p)
            if np in canon_orig and canon_new.get(np) != canon_orig[np]:
                return f"Blocked: cannot modify or delete protected file `{p}`."
        return None

    @staticmethod
    def _insert_missing_imports(target_src: str, import_lines: List[str]) -> str:
        if not import_lines:
            return target_src
        existing = {ln.strip() for ln in target_src.splitlines() if ln.strip().startswith(("import ", "from "))}
        missing = [ln.strip() for ln in import_lines if ln.strip() and ln.strip() not in existing]
        if not missing:
            return target_src
        future_missing = [ln for ln in missing if re.match(r"^from\s+__future__\s+import\b", ln)]
        reg_missing = [ln for ln in missing if ln not in future_missing]

        lines = target_src.splitlines()
        doc_end = 0
        future_end = 0
        try:
            tree = ast.parse(target_src)
            body = list(tree.body)
            idx = 0
            if (
                body
                and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)
                and isinstance(body[0].value.value, str)
            ):
                doc_end = getattr(body[0], "end_lineno", body[0].lineno)
                future_end = doc_end
                idx = 1
            while idx < len(body):
                stmt = body[idx]
                if isinstance(stmt, ast.ImportFrom) and stmt.module == "__future__":
                    future_end = getattr(stmt, "end_lineno", stmt.lineno)
                    idx += 1
                else:
                    break
        except SyntaxError:
            pass

        new_lines = (
            lines[:doc_end]
            + future_missing
            + lines[doc_end:future_end]
            + reg_missing
            + lines[future_end:]
        )
        return "\n".join(new_lines) + ("\n" if target_src.endswith("\n") or new_lines else "")

    @classmethod
    def _apply_search_replace(
        cls,
        files: Dict[str, str],
        text: str,
        localized: Optional[List[LocalizedTarget]],
        protected: Set[str],
    ) -> Optional[SurgicalPatchResult]:
        matches = list(cls._SEARCH_RE.finditer(text))
        if not matches:
            return None

        out = dict(files)
        touched: List[str] = []
        default_file = localized[0].file_path if localized and len({t.file_path for t in localized}) == 1 else None
        protected_norms = {_canon_repo_path(p) for p in protected} | {
            _canon_repo_path(p).lower() for p in protected
        }

        for m in matches:
            raw_fpath = (m.group("file") or default_file or "").strip()
            search_blk = m.group("search")
            replace_blk = m.group("replace") or ""
            if not raw_fpath:
                candidates = [
                    p for p, src in out.items()
                    if not _is_protected_repo_path(p, protected_norms) and p.endswith(".py") and search_blk in src
                ]
                if len(candidates) == 1:
                    raw_fpath = candidates[0]
                else:
                    return SurgicalPatchResult(
                        False, None, "search_replace",
                        error="SEARCH/REPLACE missing FILE header and did not uniquely match a source file.",
                    )

            if not _is_safe_rel_path(raw_fpath):
                return SurgicalPatchResult(False, None, "search_replace", error=f"Unsafe relative path blocked: `{raw_fpath}`")
            if _is_protected_repo_path(raw_fpath, protected_norms):
                return SurgicalPatchResult(False, None, "search_replace", error=f"Blocked: cannot modify protected file `{raw_fpath}`.")
            fpath = cls._resolve_repo_path(raw_fpath, out)
            if fpath not in out:
                return SurgicalPatchResult(False, None, "search_replace", error=f"Target file not found: `{raw_fpath}`")

            src = out[fpath]
            cnt = src.count(search_blk)
            if cnt == 1:
                out[fpath] = src.replace(search_blk, replace_blk, 1)
            elif cnt > 1:
                return SurgicalPatchResult(False, None, "search_replace", error=f"Ambiguous SEARCH block ({cnt} matches) in `{fpath}`.")
            else:
                src_lines = src.splitlines()
                s_lines = [ln.rstrip() for ln in search_blk.splitlines()]
                hit_idx = -1
                hit_count = 0
                for i in range(len(src_lines) - len(s_lines) + 1):
                    if [ln.rstrip() for ln in src_lines[i : i + len(s_lines)]] == s_lines:
                        hit_idx = i
                        hit_count += 1
                if hit_count != 1:
                    return SurgicalPatchResult(False, None, "search_replace", error=f"SEARCH block not found cleanly in `{fpath}`.")
                r_lines = replace_blk.splitlines() if replace_blk != "" else []
                merged = src_lines[:hit_idx] + r_lines + src_lines[hit_idx + len(s_lines) :]
                out[fpath] = "\n".join(merged) + ("\n" if src.endswith("\n") else "")

            if fpath.endswith(".py"):
                try:
                    compile(out[fpath], fpath, "exec")
                except SyntaxError as e:
                    return SurgicalPatchResult(False, None, "search_replace", error=f"SyntaxError after patching `{fpath}`: {e}")
            if fpath not in touched:
                touched.append(fpath)

        err_prot = cls._validate_protected(files, out, protected)
        if err_prot:
            return SurgicalPatchResult(False, None, "search_replace", error=err_prot)
        return SurgicalPatchResult(True, out, "search_replace", touched_files=touched)

    @staticmethod
    def _extract_ast_chunks(raw_reply: str, code_blocks: List[str]) -> List[Tuple[Optional[str], str, bool]]:
        """Extract `(explicit_file, snippet, is_fenced_code)` tuples preserving `# FILE:` headers outside or inside fences."""
        chunks: List[Tuple[Optional[str], str, bool]] = []
        fence_iter = list(
            re.finditer(
                r"(?:(?:^|\n)[ \t]*(?:#\s*)?FILE:\s*(?P<outer_file>[^\n]+)\s*\n[ \t]*)?```(?:[A-Za-z0-9_+-]*)[ \t]*\n(?P<body>.*?)```",
                raw_reply,
                flags=re.DOTALL,
            )
        )
        if fence_iter:
            for fm in fence_iter:
                outer_fp = (fm.group("outer_file") or "").strip() or None
                body = fm.group("body")
                sections = re.split(r"(?:^|\n)[ \t]*(?:#\s*)?FILE:\s*([^\n]+)\n", body)
                if len(sections) >= 3:
                    if sections[0].strip():
                        chunks.append((outer_fp, sections[0].strip(), True))
                    for i in range(1, len(sections), 2):
                        fp = sections[i].strip() or outer_fp
                        sec_body = sections[i + 1] if i + 1 < len(sections) else ""
                        if sec_body.strip():
                            chunks.append((fp, sec_body.strip(), True))
                else:
                    m_head = re.match(r"^\s*#\s*(?:FILE:\s*)?([A-Za-z0-9_./\\-]+\.py)\s*\n(.*)$", body, flags=re.DOTALL)
                    if m_head:
                        chunks.append((m_head.group(1).strip(), m_head.group(2).strip(), True))
                    elif body.strip():
                        chunks.append((outer_fp, body.strip(), True))
            return chunks

        if code_blocks:
            joined = "\n\n".join(code_blocks)
            sections = re.split(r"(?:^|\n)[ \t]*(?:#\s*)?FILE:\s*([^\n]+)\n", joined)
            if len(sections) >= 3:
                for i in range(1, len(sections), 2):
                    fp = sections[i].strip()
                    sec_body = sections[i + 1] if i + 1 < len(sections) else ""
                    if sec_body.strip():
                        chunks.append((fp, sec_body.strip(), True))
                return chunks
            for blk in code_blocks:
                m_head = re.match(r"^\s*#\s*(?:FILE:\s*)?([A-Za-z0-9_./\\-]+\.py)\s*\n(.*)$", blk, flags=re.DOTALL)
                if m_head:
                    chunks.append((m_head.group(1).strip(), m_head.group(2).strip(), True))
                elif blk.strip():
                    chunks.append((None, blk.strip(), True))
            return chunks

        if raw_reply.strip():
            sections = re.split(r"(?:^|\n)[ \t]*(?:#\s*)?FILE:\s*([^\n]+)\n", raw_reply)
            if len(sections) >= 3:
                for i in range(1, len(sections), 2):
                    fp = sections[i].strip()
                    sec_body = sections[i + 1] if i + 1 < len(sections) else ""
                    if sec_body.strip():
                        chunks.append((fp, sec_body.strip(), False))
            else:
                chunks.append((None, raw_reply.strip(), False))
        return chunks

    @staticmethod
    def _indent_def_src_safely(def_src: str, indent: str) -> List[str]:
        """Indent a top-level def/async-def/class snippet without altering multiline string literal interiors."""
        clean_src = textwrap.dedent(def_src) if def_src and def_src[0].isspace() else def_src
        if not indent:
            return clean_src.splitlines()
        multiline_cont: Set[int] = set()
        fstr_mid = getattr(tokenize, "FSTRING_MIDDLE", -1)
        fstr_end = getattr(tokenize, "FSTRING_END", -1)
        try:
            for tok in tokenize.generate_tokens(io.StringIO(clean_src).readline):
                if tok.type in (tokenize.STRING, fstr_mid, fstr_end):
                    s_ln, e_ln = tok.start[0], tok.end[0]
                    if e_ln > s_ln:
                        for ln_no in range(s_ln + 1, e_ln + 1):
                            multiline_cont.add(ln_no)
        except tokenize.TokenError:
            pass

        out_lines: List[str] = []
        for idx, ln in enumerate(clean_src.splitlines(), start=1):
            if idx in multiline_cont:
                out_lines.append(ln)
            elif ln.strip():
                out_lines.append(indent + ln)
            else:
                out_lines.append("")
        return out_lines

    @classmethod
    def _apply_ast_function_patch(
        cls,
        files: Dict[str, str],
        code_blocks: List[str],
        raw_reply: str,
        localized: Optional[List[LocalizedTarget]],
        protected: Set[str],
    ) -> Optional[SurgicalPatchResult]:
        """Replace one or more named Python functions/classes cleanly via AST line spans."""
        chunks = cls._extract_ast_chunks(raw_reply, code_blocks)
        if not chunks:
            return None

        out = dict(files)
        touched: List[str] = []
        parsed_any_def = False
        syntax_errors: List[str] = []
        protected_norms = {_canon_repo_path(p) for p in protected} | {
            _canon_repo_path(p).lower() for p in protected
        }

        for explicit_path, raw_snippet, is_fenced in chunks:
            snippet = raw_snippet
            try:
                patch_tree = ast.parse(snippet)
            except IndentationError:
                dedented = textwrap.dedent(raw_snippet)
                try:
                    patch_tree = ast.parse(dedented)
                    snippet = dedented
                except SyntaxError as e:
                    if is_fenced or re.search(r"^\s*(?:async\s+)?def\s+|^\s*class\s+", raw_snippet, flags=re.MULTILINE):
                        syntax_errors.append(f"SyntaxError in patch snippet: {e}")
                    continue
            except SyntaxError as e:
                if is_fenced or re.search(r"^\s*(?:async\s+)?def\s+|^\s*class\s+", raw_snippet, flags=re.MULTILINE):
                    syntax_errors.append(f"SyntaxError in patch snippet: {e}")
                continue

            imports = [
                ast.get_source_segment(snippet, n) or ast.unparse(n)
                for n in patch_tree.body
                if isinstance(n, (ast.Import, ast.ImportFrom))
            ]
            defs = [
                n for n in patch_tree.body
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
            ]
            if not defs:
                continue
            parsed_any_def = True

            for def_node in defs:
                if def_node.name == "fix_repo":
                    continue
                dec_lines = [d.lineno for d in getattr(def_node, "decorator_list", [])]
                start_ln = min([def_node.lineno] + dec_lines)
                end_ln = getattr(def_node, "end_lineno", def_node.lineno)
                if dec_lines:
                    def_src = "\n".join(snippet.splitlines()[start_ln - 1 : end_ln])
                else:
                    def_src = ast.get_source_segment(snippet, def_node) or "\n".join(
                        snippet.splitlines()[def_node.lineno - 1 : end_ln]
                    )

                raw_target_path = explicit_path
                if not raw_target_path:
                    loc_hits = [
                        t.file_path for t in (localized or [])
                        if t.symbol_name == def_node.name or t.symbol_name.endswith("." + def_node.name)
                    ]
                    if len(set(loc_hits)) == 1:
                        raw_target_path = loc_hits[0]
                    elif localized and len({t.file_path for t in localized}) == 1:
                        raw_target_path = localized[0].file_path
                    else:
                        sym_files = []
                        for sp in sorted(out):
                            if _is_protected_repo_path(sp, protected_norms) or not sp.endswith(".py"):
                                continue
                            if any(
                                d[0] == def_node.name or d[0].endswith("." + def_node.name)
                                for d in TracebackLocalizer._find_defs_in_file(out[sp])
                            ):
                                sym_files.append(sp)
                        if len(sym_files) == 1:
                            raw_target_path = sym_files[0]

                if not raw_target_path:
                    return SurgicalPatchResult(
                        False, None, "ast_function",
                        error=f"Could not resolve target file for `{def_node.name}`.",
                    )
                if not _is_safe_rel_path(raw_target_path):
                    return SurgicalPatchResult(
                        False, None, "ast_function",
                        error=f"Unsafe relative path blocked: `{raw_target_path}`",
                    )
                if _is_protected_repo_path(raw_target_path, protected_norms):
                    return SurgicalPatchResult(
                        False, None, "ast_function",
                        error=f"Blocked: cannot modify protected file `{raw_target_path}`.",
                    )
                target_path = cls._resolve_repo_path(raw_target_path, out)
                if target_path not in out:
                    return SurgicalPatchResult(
                        False, None, "ast_function",
                        error=f"Target file not found: `{raw_target_path}`",
                    )

                cur_src = cls._insert_missing_imports(out[target_path], imports)
                try:
                    cur_tree = ast.parse(cur_src)
                except SyntaxError as e:
                    return SurgicalPatchResult(False, None, "ast_function", error=f"Target file syntax error: {e}")

                preferred_classes = {
                    t.symbol_name.split(".", 1)[0]
                    for t in (localized or [])
                    if _canon_repo_path(t.file_path) == _canon_repo_path(target_path)
                    and "." in t.symbol_name
                    and t.symbol_name.endswith("." + def_node.name)
                }

                match_node: Optional[ast.AST] = None
                indent = ""
                if isinstance(def_node, ast.ClassDef):
                    for n in cur_tree.body:
                        if isinstance(n, ast.ClassDef) and n.name == def_node.name:
                            match_node = n
                            break
                else:
                    fn_types = (ast.FunctionDef, ast.AsyncFunctionDef)
                    top_matches = [
                        n for n in cur_tree.body
                        if isinstance(n, fn_types) and n.name == def_node.name
                    ]
                    cls_matches: List[Tuple[str, ast.AST]] = [
                        (n.name, sub)
                        for n in cur_tree.body
                        if isinstance(n, ast.ClassDef)
                        for sub in n.body
                        if isinstance(sub, fn_types) and sub.name == def_node.name
                    ]
                    if preferred_classes:
                        pref_hits = [sub for cname, sub in cls_matches if cname in preferred_classes]
                        if len(pref_hits) == 1:
                            match_node = pref_hits[0]
                            indent = " " * match_node.col_offset
                        elif len(pref_hits) > 1:
                            return SurgicalPatchResult(
                                False, None, "ast_function",
                                error=f"Ambiguous localized matches for `{def_node.name}` in `{target_path}`.",
                            )
                    if match_node is None and top_matches and not preferred_classes:
                        match_node = top_matches[0]
                    elif match_node is None and len(cls_matches) == 1:
                        match_node = cls_matches[0][1]
                        indent = " " * match_node.col_offset
                    elif match_node is None and len(cls_matches) > 1:
                        cls_names = [cname for cname, _ in cls_matches]
                        return SurgicalPatchResult(
                            False, None, "ast_function",
                            error=f"Ambiguous method `{def_node.name}` exists in multiple classes {cls_names} in `{target_path}`.",
                        )

                if match_node is None:
                    return SurgicalPatchResult(
                        False, None, "ast_function",
                        error=f"Function `{def_node.name}` not found in `{target_path}`.",
                    )

                lines = cur_src.splitlines()
                match_dec_lines = [d.lineno for d in getattr(match_node, "decorator_list", [])]
                s_ln = min([match_node.lineno] + match_dec_lines)
                e_ln = getattr(match_node, "end_lineno", match_node.lineno)
                rep_lines = cls._indent_def_src_safely(def_src, indent)

                # Preserve original docstring when replacement contains placeholder `"""..."""`
                if (
                    isinstance(match_node, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and isinstance(def_node, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and match_node.body
                    and isinstance(match_node.body[0], ast.Expr)
                    and isinstance(match_node.body[0].value, ast.Constant)
                    and isinstance(match_node.body[0].value.value, str)
                    and def_node.body
                    and isinstance(def_node.body[0], ast.Expr)
                    and isinstance(def_node.body[0].value, ast.Constant)
                    and def_node.body[0].value.value == "..."
                ):
                    od = match_node.body[0]
                    nd = def_node.body[0]
                    orig_doc = lines[od.lineno - 1 : getattr(od, "end_lineno", od.lineno)]
                    rel_s = nd.lineno - start_ln
                    rel_e = getattr(nd, "end_lineno", nd.lineno) - start_ln
                    if 0 <= rel_s <= rel_e < len(rep_lines):
                        rep_lines = rep_lines[:rel_s] + orig_doc + rep_lines[rel_e + 1 :]

                merged = lines[: s_ln - 1] + rep_lines + lines[e_ln:]
                new_src = "\n".join(merged) + ("\n" if cur_src.endswith("\n") else "")
                try:
                    compile(new_src, target_path, "exec")
                except SyntaxError as e:
                    return SurgicalPatchResult(
                        False, None, "ast_function",
                        error=f"SyntaxError after replacing `{def_node.name}` in `{target_path}`: {e}",
                    )

                out[target_path] = new_src
                if target_path not in touched:
                    touched.append(target_path)

        if not parsed_any_def or not touched:
            if syntax_errors:
                return SurgicalPatchResult(False, None, "ast_function", error=syntax_errors[0])
            return None

        err_prot = cls._validate_protected(files, out, protected)
        if err_prot:
            return SurgicalPatchResult(False, None, "ast_function", error=err_prot)
        return SurgicalPatchResult(True, out, "ast_function", touched_files=touched)

    @classmethod
    def _apply_unified_diff(
        cls,
        files: Dict[str, str],
        text: str,
        protected: Set[str],
    ) -> Optional[SurgicalPatchResult]:
        """Parse and apply standard unified diff (`--- a/... +++ b/... @@ ... @@`) hunks safely."""
        if "--- " not in text or "+++ " not in text or "@@ " not in text:
            return None

        lines = text.splitlines()
        out = dict(files)
        touched: List[str] = []
        i = 0
        saw_hunk = False
        protected_norms = {_canon_repo_path(p) for p in protected} | {
            _canon_repo_path(p).lower() for p in protected
        }

        while i < len(lines):
            ln = lines[i]
            if ln.startswith("--- ") and i + 1 < len(lines) and lines[i + 1].startswith("+++ "):
                raw_target = lines[i + 1][4:].strip().split("\t")[0]
                if raw_target.startswith("b/"):
                    raw_target = raw_target[2:]
                i += 2
                if not _is_safe_rel_path(raw_target):
                    return SurgicalPatchResult(False, None, "unified_diff", error=f"Unsafe relative path blocked: `{raw_target}`")
                if _is_protected_repo_path(raw_target, protected_norms):
                    return SurgicalPatchResult(False, None, "unified_diff", error=f"Blocked: cannot modify protected file `{raw_target}`.")
                target_path = cls._resolve_repo_path(raw_target, out)
                if target_path not in out:
                    return SurgicalPatchResult(False, None, "unified_diff", error=f"Target file not found: `{raw_target}`")

                file_lines = out[target_path].splitlines()
                line_offset = 0
                while i < len(lines) and not (lines[i].startswith("--- ") or lines[i].startswith("diff --git ")):
                    if not lines[i].startswith("@@ "):
                        i += 1
                        continue
                    m_hunk = re.match(r"^@@\s+-(\d+)(?:,(\d+))?\s+\+(\d+)(?:,(\d+))?\s+@@", lines[i])
                    if not m_hunk:
                        return SurgicalPatchResult(False, None, "unified_diff", error=f"Malformed hunk header: {lines[i]}")
                    saw_hunk = True
                    orig_start = max(1, int(m_hunk.group(1))) - 1
                    exp_old = int(m_hunk.group(2)) if m_hunk.group(2) is not None else 1
                    exp_new = int(m_hunk.group(4)) if m_hunk.group(4) is not None else 1
                    i += 1
                    old_seq: List[str] = []
                    new_seq: List[str] = []
                    seen_old = 0
                    seen_new = 0
                    while i < len(lines):
                        hline = lines[i]
                        if hline.startswith(("@@ ", "diff --git ", "```")):
                            break
                        if seen_old >= exp_old and seen_new >= exp_new and hline.startswith(("--- ", "+++ ")):
                            break
                        if hline.startswith(" "):
                            old_seq.append(hline[1:])
                            new_seq.append(hline[1:])
                            seen_old += 1
                            seen_new += 1
                        elif hline.startswith("-"):
                            old_seq.append(hline[1:])
                            seen_old += 1
                        elif hline.startswith("+"):
                            new_seq.append(hline[1:])
                            seen_new += 1
                        elif hline.startswith("\\"):
                            pass
                        else:
                            break
                        i += 1

                    pos = orig_start + line_offset
                    matched_idx = None
                    if old_seq:
                        if file_lines[pos : pos + len(old_seq)] == old_seq:
                            matched_idx = pos
                        else:
                            hits = [
                                idx for idx in range(len(file_lines) - len(old_seq) + 1)
                                if file_lines[idx : idx + len(old_seq)] == old_seq
                            ]
                            if len(hits) == 1:
                                matched_idx = hits[0]
                    else:
                        matched_idx = min(pos, len(file_lines))

                    if matched_idx is None:
                        return SurgicalPatchResult(
                            False, None, "unified_diff",
                            error=f"Unified diff hunk did not match cleanly in `{target_path}`.",
                        )
                    file_lines = file_lines[:matched_idx] + new_seq + file_lines[matched_idx + len(old_seq) :]
                    line_offset += len(new_seq) - len(old_seq)

                new_src = "\n".join(file_lines) + ("\n" if out[target_path].endswith("\n") or file_lines else "")
                if target_path.endswith(".py"):
                    try:
                        compile(new_src, target_path, "exec")
                    except SyntaxError as e:
                        return SurgicalPatchResult(False, None, "unified_diff", error=f"SyntaxError after unified diff on `{target_path}`: {e}")
                out[target_path] = new_src
                if target_path not in touched:
                    touched.append(target_path)
            else:
                i += 1

        if not saw_hunk:
            return None
        err_prot = cls._validate_protected(files, out, protected)
        if err_prot:
            return SurgicalPatchResult(False, None, "unified_diff", error=err_prot)
        return SurgicalPatchResult(True, out, "unified_diff", touched_files=touched)

    @classmethod
    def apply(
        cls,
        files: Dict[str, str],
        reply: str,
        task: Optional[RepoPRTask] = None,
        localized: Optional[List[LocalizedTarget]] = None,
        extra_globals: Optional[Dict[str, Any]] = None,
        protected_paths: Optional[Set[str]] = None,
    ) -> SurgicalPatchResult:
        """
        Apply a patch from `reply` using whichever clean modality the agent produced:
          1. `<<<<<<< SEARCH ... ======= ... >>>>>>> REPLACE` blocks
          2. Standard unified diffs (`--- a/... +++ b/... @@ ... @@`)
          3. `def fix_repo(files):` via `RepoSandboxRunner` (when `task` or `extra_globals` used)
          4. Surgical AST function/class replacement (`def target_fn(...): ...`)
        """
        protected = protected_paths if protected_paths is not None else default_protected_paths(files)

        # 1. Check SEARCH/REPLACE blocks first
        sr_res = cls._apply_search_replace(files, reply, localized, protected)
        if sr_res is not None:
            return sr_res

        # 2. Check unified diffs (`--- a/... +++ b/...`)
        ud_res = cls._apply_unified_diff(files, reply, protected)
        if ud_res is not None:
            return ud_res

        blocks = _extract_code_blocks(reply)

        # 3. Check `def fix_repo(files):` skill-composition / sandboxed script
        fix_block = next((b for b in blocks if "def fix_repo" in b), None)
        if fix_block is None and "def fix_repo(" in reply:
            fix_block = reply[reply.find("def fix_repo(") :].strip()
        if fix_block is not None:
            if task is not None:
                ok, patched, err = RepoSandboxRunner.run_fix_code(
                    fix_block,
                    task,
                    extra_globals=extra_globals,
                    files_override=files,
                )
            else:
                dummy = RepoPRTask(0, 1, "repo", "", "", files)
                ok, patched, err = RepoSandboxRunner.run_fix_code(
                    fix_block,
                    dummy,
                    extra_globals=extra_globals,
                    files_override=files,
                )
            if not ok or patched is None:
                return SurgicalPatchResult(False, None, "fix_repo", error=err)
            err_prot = cls._validate_protected(files, patched, protected)
            if err_prot:
                return SurgicalPatchResult(False, None, "fix_repo", error=err_prot)
            touched = [p for p in patched if patched.get(p) != files.get(p)]
            return SurgicalPatchResult(True, patched, "fix_repo", touched_files=touched)

        # 4. Surgical AST function/class replacement
        ast_res = cls._apply_ast_function_patch(files, blocks, reply, localized, protected)
        if ast_res is not None:
            return ast_res

        return SurgicalPatchResult(
            False,
            None,
            "unknown",
            error="Could not parse a valid fix_repo(files), SEARCH/REPLACE block, unified diff, or Python function patch.",
        )
