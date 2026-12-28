"""Repository architecture & red-line guardrails (Python 3.13 stdlib only).

Deterministic checks that replace soft prose reminders in AGENTS.md:
  - SEC001: Hardcoded API key / secret literal detection (quoted & unquoted `.env`/YAML).
  - NET001: Outbound network host whitelist (Python AST with alias & local resolution + R scan).
  - RAW001: Immutable raw-data guard (Python AST + R writes targeting `data/raw/`).
  - VER001: Single-best-version naming drift guard (v2+/backup/final/timestamps + baseline allowlist).
  - STAT001: R complex-survey contract static guard (`svydesign` / pre-design filtering / `svyglm`).
  - PROV001: Provenance & verification-state integrity (claims CSV/JSON, exports, verified params).

Explicit per-line exemption syntax (same line or line immediately above):
    # epistat-guard: allow(RULE_ID): <non-empty reason>
"""
from __future__ import annotations

import argparse
import ast
import csv
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import sys
from typing import Any, Final
from urllib.parse import urlparse

ROOT: Final[Path] = Path(__file__).resolve().parents[1]
DEFAULT_BASELINE: Final[Path] = ROOT / "config" / "repo_guard_baseline.json"

ALL_RULES: Final[tuple[str, ...]] = ("SEC001", "NET001", "RAW001", "VER001", "STAT001", "PROV001")

# Directories excluded globally (environments, immutable archives, third-party sources).
SKIP_DIRS: Final[frozenset[str]] = frozenset({
    ".git",
    ".venv",
    ".venv-dev",
    ".venv-knowledge",
    ".r-library",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".models",
    ".tools",
    ".development-runs",
    "__pycache__",
    "third_party",
    "library",
    "node_modules",
    "runs",
    "baseline",
    "knowledge",
    "snapshots",
    "evidence_snapshots",
    "reviews",
})

EXEMPT_RE: Final[re.Pattern[str]] = re.compile(
    r"#\s*epistat-guard:\s*allow\((?P<rules>[A-Z0-9_,\s]+)\)\s*:\s*(?P<reason>\S.*)$"
)

# --- SEC001 patterns ---
SECRET_TOKEN_PATTERNS: Final[tuple[tuple[str, re.Pattern[str]], ...]] = (
    ("openai_key", re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_-]{20,}\b")),
    ("anthropic_key", re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}\b")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("github_token", re.compile(r"\b(?:ghp_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,})\b")),
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
)
KEY_ASSIGN_QUOTED_RE: Final[re.Pattern[str]] = re.compile(
    r"""(?ix)
    \b(IMAGE_API_KEY|OPENAI_API_KEY|ANTHROPIC_API_KEY|GEMINI_API_KEY|API_SECRET|SECRET_KEY)\b
    \s*[:=]\s*
    (["'])(?P<val>[^"'\r\n]{8,})\2
    """
)
# Unquoted `.env` / YAML literal assignment (excludes env-var lookups like $VAR, os.environ, etc.)
KEY_ASSIGN_UNQUOTED_RE: Final[re.Pattern[str]] = re.compile(
    r"""(?ix)
    ^\s*(?:export\s+)?(IMAGE_API_KEY|OPENAI_API_KEY|ANTHROPIC_API_KEY|GEMINI_API_KEY|API_SECRET|SECRET_KEY)\s*[:=]\s*
    (?P<val>[A-Za-z0-9_./+=-]{12,})\s*(?:\#.*)?$
    """
)
PLACEHOLDER_TOKENS: Final[tuple[str, ...]] = (
    "your_",
    "placeholder",
    "example",
    "dummy",
    "changeme",
    "replace_me",
    "redacted",
    "test-key",
    "fake",
    "****",
    "<",
    "${",
    "env:",
    "environ",
    "getenv",
)

# --- NET001 patterns ---
ALLOWED_HOST_SUFFIXES: Final[tuple[str, ...]] = (
    "ncbi.nlm.nih.gov",
    "crossref.org",
    "openalex.org",
    "cdc.gov",
    "fda.gov",
    "osf.io",
    "clinicaltrials.gov",
    "nih.gov",
    "r-project.org",
    "r-universe.dev",
    "github.com",
    "githubusercontent.com",
    "doi.org",
    "biologicalvariation.eu",
    "who.int",
    "chinacdc.cn",
    "nhc.gov.cn",
    "epistat.local",
    "example.org",
    "example.com",
    "localhost",
    "127.0.0.1",
)
URL_EXTRACT_RE: Final[re.Pattern[str]] = re.compile(r"https?://[^\s\"'<>`)\]]+", re.IGNORECASE)
FORBIDDEN_SDK_IMPORTS: Final[frozenset[str]] = frozenset({
    "openai",
    "anthropic",
    "google.generativeai",
    "google.genai",
})
R_NET_CALL_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:download\.file|httr::|httr2::|curl::|RCurl::|url\s*\(|read\.csv\s*\(|read\.table\s*\(|fromJSON\s*\(|readLines\s*\()",
    re.IGNORECASE,
)

# --- RAW001 R write pattern ---
R_RAW_WRITE_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:write\.csv|write\.table|saveRDS|writeLines|write_json|file\.copy)\s*\([^)]*data[/\\]+raw\b",
    re.IGNORECASE,
)

# --- VER001 patterns ---
VERSION_BLOAT_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:^|[_\-\s.])(v[2-9]\d*|backup|bak|copy|final|最终版|定稿|副本|20\d{6}(?:T\d{6,})?|20\d{2}-\d{2}-\d{2})(?=[_\-\s.]|$)",
    re.IGNORECASE,
)
EDITABLE_STUDY_SUBDIRS: Final[frozenset[str]] = frozenset({
    "proposal",
    "protocol",
    "manuscript",
    "reports",
    "exports",
})

# --- STAT001 patterns ---
SURVEY_COL_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(SDMVSTRA|SDMVPSU|WTMEC2YR|WTMEC|WTINT|svydesign|svyglm|svymean)\b"
)
STRATA_HINT_RE: Final[re.Pattern[str]] = re.compile(r"\b(SDMVSTRA|stratum|strata)\b")
SVYDESIGN_CALL_RE: Final[re.Pattern[str]] = re.compile(r"\bsvydesign\s*\(")
DESIGN_CREATE_RE: Final[re.Pattern[str]] = re.compile(
    r"([A-Za-z_.][A-Za-z0-9_.]*)\s*(?:<-|=)\s*(?:survey::)?(?:svydesign|make_design)\s*\("
)
BARE_LM_GLM_RE: Final[re.Pattern[str]] = re.compile(r"(?<![A-Za-z0-9_.])(?:stats::)?(lm|glm)\s*\(")
R_PRE_FILTER_RE: Final[re.Pattern[str]] = re.compile(
    r"""(?x)
    (?:\bsubset\s*\(\s*(?P<sub_var>[A-Za-z_.][A-Za-z0-9_.]*)\s*,)
    |(?:\b(?:dplyr::)?filter\s*\(\s*(?P<flt_var>[A-Za-z_.][A-Za-z0-9_.]*)\s*,)
    |(?:\bna\.omit\s*\(\s*(?P<nao_var>[A-Za-z_.][A-Za-z0-9_.]*)\s*\))
    |(?:\b(?P<brk_lhs>[A-Za-z_.][A-Za-z0-9_.]*)\s*(?:<-|=)\s*(?P<brk_var>[A-Za-z_.][A-Za-z0-9_.]*)\s*\[[^\]]*,\s*\])
    """
)
POP_FRAME_NAMES: Final[frozenset[str]] = frozenset({"pop", "population", "finite_pop"})


@dataclass(frozen=True, slots=True)
class Violation:
    rule_id: str
    path: str
    line: int
    message: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "rule_id": self.rule_id,
            "path": self.path,
            "line": self.line,
            "message": self.message,
        }


def _rel_posix(root: Path, path: Path) -> str:
    return path.resolve().relative_to(root.resolve()).as_posix()


def _is_skipped_dir(rel_parts: tuple[str, ...], *, skip_scratch: bool = True, skip_tasks: bool = True) -> bool:
    for part in rel_parts:
        if part in SKIP_DIRS:
            return True
        if skip_scratch and part == "scratch":
            return True
        if part.startswith("reproduction_patch_") or part.startswith("attempt-"):
            return True
    if skip_tasks and len(rel_parts) >= 2 and rel_parts[0] == "workflow" and rel_parts[1] == "tasks":
        return True
    if "workflow" in rel_parts:
        idx = rel_parts.index("workflow")
        if idx + 1 < len(rel_parts):
            nxt = rel_parts[idx + 1]
            if nxt in {"skills", "snapshots", "reviews"} or (skip_tasks and nxt == "tasks"):
                return True
    return False


def _line_is_exempt(lines: list[str], line_no: int, rule_id: str) -> bool:
    """Check `# epistat-guard: allow(RULE): reason` on line_no or line_no - 1."""
    for idx in (line_no - 1, line_no - 2):
        if 0 <= idx < len(lines):
            m = EXEMPT_RE.search(lines[idx])
            if m:
                rules = {r.strip() for r in m.group("rules").split(",") if r.strip()}
                if rule_id in rules and m.group("reason").strip():
                    return True
    return False


def _host_allowed(url: str) -> bool:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if not host:
        return True
    return any(host == suffix or host.endswith("." + suffix) for suffix in ALLOWED_HOST_SUFFIXES)


def _walk_files(
    root: Path,
    subdirs: tuple[str, ...],
    *,
    skip_scratch: bool = True,
    skip_tasks: bool = True,
) -> list[Path]:
    found: list[Path] = []
    root_res = root.resolve()
    for sub in subdirs:
        base = root_res / sub
        if not base.exists():
            continue
        for dirpath, dirnames, filenames in os.walk(base, followlinks=False):
            rel_dir = Path(dirpath).relative_to(root_res).parts
            if _is_skipped_dir(rel_dir, skip_scratch=skip_scratch, skip_tasks=skip_tasks):
                dirnames[:] = []
                continue
            dirnames[:] = [
                d for d in sorted(dirnames)
                if not _is_skipped_dir((*rel_dir, d), skip_scratch=skip_scratch, skip_tasks=skip_tasks)
                and not (Path(dirpath) / d).is_symlink()
            ]
            for name in sorted(filenames):
                p = Path(dirpath) / name
                if not p.is_symlink():
                    found.append(p)
    return found


def _iter_track2_code_files(root: Path, suffix: str) -> list[Path]:
    """Return Python or R files in src/, scripts/, and Track 2 study dirs."""
    files: list[Path] = []
    for p in _walk_files(root, ("src", "scripts")):
        if p.suffix.lower() == suffix.lower():
            files.append(p)
    studies_dir = root / "studies"
    if studies_dir.is_dir():
        for study in sorted(studies_dir.iterdir()):
            if not study.is_dir() or study.is_symlink():
                continue
            for sub in ("analysis", "workflow", "manuscript", "pilot"):
                rel_sub = f"studies/{study.name}/{sub}"
                for p in _walk_files(root, (rel_sub,)):
                    if p.suffix.lower() == suffix.lower():
                        files.append(p)
    return files


def check_sec001(root: Path) -> list[Violation]:
    """SEC001: Detect hardcoded API keys / secrets (quoted & unquoted, including .env/logs/scratch)."""
    violations: list[Violation] = []
    text_exts = {
        ".py", ".r", ".json", ".yaml", ".yml", ".toml", ".md",
        ".cmd", ".ps1", ".sh", ".mjs", ".js", ".env", ".txt", ".log",
    }
    candidates = _walk_files(
        root,
        ("src", "scripts", "config", "studies", "scratch", "workflow"),
        skip_scratch=False,
        skip_tasks=True,
    )
    for top in sorted(root.iterdir()):
        if top.is_file() and not top.is_symlink():
            if top.name.startswith(".env") or top.suffix.lower() in text_exts:
                candidates.append(top)

    seen: set[Path] = set()
    for path in candidates:
        if path in seen:
            continue
        seen.add(path)
        if not path.name.startswith(".env") and path.suffix.lower() not in text_exts:
            continue
        rel = _rel_posix(root, path)
        if "/data/raw/" in f"/{rel}":
            continue
        try:
            if path.stat().st_size > 4 * 1024 * 1024:
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        lines = text.splitlines()
        for lineno, line in enumerate(lines, start=1):
            if _line_is_exempt(lines, lineno, "SEC001"):
                continue
            hit = False
            for label, pat in SECRET_TOKEN_PATTERNS:
                if pat.search(line):
                    violations.append(Violation("SEC001", rel, lineno, f"Hardcoded secret pattern detected ({label})"))
                    hit = True
                    break
            if hit:
                continue
            m = KEY_ASSIGN_QUOTED_RE.search(line) or KEY_ASSIGN_UNQUOTED_RE.search(line)
            if m:
                val = m.group("val").strip()
                low = val.lower()
                if not any(tok in low for tok in PLACEHOLDER_TOKENS):
                    violations.append(
                        Violation("SEC001", rel, lineno, f"Hardcoded credential literal assigned to {m.group(1)}")
                    )
    return violations


def _extract_const_str(node: ast.AST, env: dict[str, str]) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Name) and node.id in env:
        return env[node.id]
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left = _extract_const_str(node.left, env)
        right = _extract_const_str(node.right, env)
        if left is not None and right is not None:
            return left + right
        if left is not None and left.startswith(("http://", "https://")):
            return left
    if isinstance(node, ast.JoinedStr):
        parts: list[str] = []
        for v in node.values:
            if isinstance(v, ast.Constant) and isinstance(v.value, str):
                parts.append(v.value)
            elif isinstance(v, ast.FormattedValue):
                s = _extract_const_str(v.value, env)
                parts.append(s if s is not None else "PLACEHOLDER")
        joined = "".join(parts)
        return joined if joined else None
    return None


def _call_name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        parent = _call_name(node.value)
        return f"{parent}.{node.attr}" if parent else node.attr
    return ""


def _resolve_alias(cname: str, aliases: dict[str, str]) -> str:
    parts = cname.split(".")
    if parts and parts[0] in aliases:
        return ".".join([aliases[parts[0]], *parts[1:]])
    return cname


def _is_python_network_call(name: str) -> bool:
    low = name.lower()
    if low in {
        "urlopen",
        "urllib.request.urlopen",
        "urllib.request.urlretrieve",
        "urllib.request.request",
        "http.client.httpconnection",
        "http.client.httpsconnection",
    }:
        return True
    parts = low.split(".")
    if len(parts) >= 2 and parts[0] in {"requests", "httpx", "aiohttp"} and parts[-1] in {
        "get", "post", "put", "patch", "delete", "head", "request"
    }:
        return True
    if len(parts) >= 2 and parts[-1] in {"get", "post", "put", "patch", "delete", "request"} and parts[0] in {
        "s", "sess", "session", "client", "http"
    }:
        return True
    return False


def _ast_reads_image_api_env(tree: ast.AST) -> bool:
    """Verify via AST (not comments) that code reads both IMAGE_API_KEY and IMAGE_API_BASE_URL from os.environ/os.getenv."""
    found_keys: set[str] = set()
    for node in ast.walk(tree):
        # os.environ["IMAGE_API_KEY"]
        if isinstance(node, ast.Subscript):
            val_name = _call_name(node.value)
            if val_name.endswith("environ") and isinstance(node.slice, ast.Constant) and isinstance(node.slice.value, str):
                found_keys.add(node.slice.value)
        # os.getenv("IMAGE_API_KEY") / os.environ.get("IMAGE_API_KEY")
        elif isinstance(node, ast.Call):
            cname = _call_name(node.func)
            if cname in {"os.getenv", "getenv", "os.environ.get", "environ.get"} and node.args:
                if isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                    found_keys.add(node.args[0].value)
    return {"IMAGE_API_KEY", "IMAGE_API_BASE_URL"}.issubset(found_keys)


def _collect_string_env(stmts: list[ast.stmt], base: dict[str, str]) -> dict[str, str]:
    env = dict(base)
    for stmt in stmts:
        if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
            val = _extract_const_str(stmt.value, env)
            if val is not None:
                env[stmt.targets[0].id] = val
        elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name) and stmt.value is not None:
            val = _extract_const_str(stmt.value, env)
            if val is not None:
                env[stmt.target.id] = val
    return env


def check_net001(root: Path) -> list[Violation]:
    """NET001: Outbound network host whitelist (Python AST with alias/local resolution + R check)."""
    violations: list[Violation] = []
    for path in _iter_track2_code_files(root, ".py"):
        rel = _rel_posix(root, path)
        if rel == "scripts/repo_guard.py":
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
            tree = ast.parse(text, filename=rel)
        except (OSError, SyntaxError):
            continue
        lines = text.splitlines()
        reads_image_env = _ast_reads_image_api_env(tree)

        aliases: dict[str, str] = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    local = alias.asname or alias.name.split(".")[0]
                    aliases[local] = alias.name
                    top = alias.name.split(".")[0]
                    is_openai = alias.name == "openai" or top == "openai"
                    is_forbidden = alias.name in FORBIDDEN_SDK_IMPORTS or top in FORBIDDEN_SDK_IMPORTS
                    if is_forbidden and not (is_openai and reads_image_env):
                        if not _line_is_exempt(lines, node.lineno, "NET001"):
                            violations.append(
                                Violation("NET001", rel, node.lineno, f"Unauthorized external AI SDK import: {alias.name}")
                            )
            elif isinstance(node, ast.ImportFrom) and node.module:
                for alias in node.names:
                    local = alias.asname or alias.name
                    aliases[local] = f"{node.module}.{alias.name}"
                top = node.module.split(".")[0]
                is_openai = node.module == "openai" or top == "openai"
                is_forbidden = node.module in FORBIDDEN_SDK_IMPORTS or top in FORBIDDEN_SDK_IMPORTS
                if is_forbidden and not (is_openai and reads_image_env):
                    if not _line_is_exempt(lines, node.lineno, "NET001"):
                        violations.append(
                            Violation("NET001", rel, node.lineno, f"Unauthorized external AI SDK import: {node.module}")
                        )

        mod_env = _collect_string_env(tree.body, {})

        def scan_scope(scope_node: ast.AST, env: dict[str, str]) -> None:
            for sub in ast.walk(scope_node):
                if sub is not scope_node and isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                if isinstance(sub, ast.Call):
                    raw_name = _call_name(sub.func)
                    resolved_name = _resolve_alias(raw_name, aliases)
                    if not (_is_python_network_call(raw_name) or _is_python_network_call(resolved_name)):
                        continue
                    if _line_is_exempt(lines, sub.lineno, "NET001"):
                        continue
                    arg_nodes: list[ast.AST] = [*sub.args, *(kw.value for kw in sub.keywords)]
                    for arg in arg_nodes:
                        resolved_str = _extract_const_str(arg, env)
                        if not resolved_str:
                            continue
                        for url in URL_EXTRACT_RE.findall(resolved_str):
                            if not _host_allowed(url):
                                host = urlparse(url).hostname or url
                                violations.append(
                                    Violation(
                                        "NET001",
                                        rel,
                                        sub.lineno,
                                        f"Non-whitelisted outbound network host in {resolved_name}(): {host}",
                                    )
                                )

        top_nodes = [s for s in tree.body if not isinstance(s, (ast.FunctionDef, ast.AsyncFunctionDef))]
        scan_scope(ast.Module(body=top_nodes, type_ignores=[]), mod_env)
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                local_env = _collect_string_env(node.body, mod_env)
                scan_scope(node, local_env)

    # Check R scripts for non-whitelisted outbound calls
    for path in _iter_track2_code_files(root, ".R"):
        rel = _rel_posix(root, path)
        try:
            lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
        except OSError:
            continue
        code_lines = _strip_r_comments(lines).splitlines()
        for lineno, code_line in enumerate(code_lines, start=1):
            if not code_line.strip() or _line_is_exempt(lines, lineno, "NET001"):
                continue
            if R_NET_CALL_RE.search(code_line):
                for url in URL_EXTRACT_RE.findall(code_line):
                    if not _host_allowed(url):
                        host = urlparse(url).hostname or url
                        violations.append(
                            Violation("NET001", rel, lineno, f"Non-whitelisted outbound host in R script: {host}")
                        )
    return violations


def _is_raw_metadata_file(node: ast.AST) -> bool:
    src = (ast.unparse(node) if hasattr(ast, "unparse") else "").lower()
    return any(tok in src for tok in ("readme.md", "manifest", "receipt", "dictionary", ".part", ".tmp"))


def _expr_is_raw_dest(node: ast.AST, raw_vars: set[str]) -> bool:
    """True when destination path expression actually writes inside `data/raw/`.

    Avoids false positives like `(processed / raw_file.name).write_bytes(...)`
    where `raw_file` is only read for `.name`/`.stem`.
    """
    src = ast.unparse(node).lower().replace("\\", "/") if hasattr(ast, "unparse") else ""
    if "data/raw" in src or '"/raw"' in src or "'/raw'" in src:
        return True
    if isinstance(node, ast.Name):
        return node.id in raw_vars
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
        return _expr_is_raw_dest(node.left, raw_vars)
    if isinstance(node, ast.Call):
        cname = _call_name(node.func)
        if cname in {"Path", "pathlib.Path", "os.path.join"} and node.args:
            return _expr_is_raw_dest(node.args[0], raw_vars)
    return False


def _scope_guards_target(scope_node: ast.AST, target_expr: ast.AST) -> bool:
    """Require an immutability guard referencing target existence + content/SHA check (or atomic link)."""
    src = ast.unparse(scope_node).lower() if hasattr(ast, "unparse") else ""
    if "fileexistserror" in src and "os.link(" in src:
        return True
    target_src = ast.unparse(target_expr).lower() if hasattr(ast, "unparse") else ""
    has_exists = f"{target_src}.exists()" in src or f"exists({target_src})" in src
    if not has_exists and isinstance(target_expr, ast.Name):
        has_exists = f"{target_expr.id.lower()}.exists()" in src
    has_verify = any(tok in src for tok in ("sha256", "digest(", "read_bytes() !="))
    return has_exists and has_verify


def check_raw001(root: Path) -> list[Violation]:
    """RAW001: Flag unprotected writes/overwrites/deletions targeting `data/raw/` (Python + R)."""
    violations: list[Violation] = []
    write_methods = {"write_bytes", "write_text", "to_csv", "to_parquet", "to_json", "replace", "unlink"}
    for path in _iter_track2_code_files(root, ".py"):
        rel = _rel_posix(root, path)
        if rel == "scripts/repo_guard.py":
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
            tree = ast.parse(text, filename=rel)
        except (OSError, SyntaxError):
            continue
        lines = text.splitlines()

        def is_raw_init(val: ast.AST, known: set[str]) -> bool:
            if _is_raw_metadata_file(val):
                return False
            return _expr_is_raw_dest(val, known)

        mod_raw_vars: set[str] = set()
        for stmt in tree.body:
            if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
                if is_raw_init(stmt.value, mod_raw_vars):
                    mod_raw_vars.add(stmt.targets[0].id)

        scopes: list[tuple[ast.AST, set[str]]] = []
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                local_vars = set(mod_raw_vars)
                for sub in ast.walk(node):
                    if isinstance(sub, ast.Assign) and len(sub.targets) == 1 and isinstance(sub.targets[0], ast.Name):
                        if is_raw_init(sub.value, local_vars):
                            local_vars.add(sub.targets[0].id)
                scopes.append((node, local_vars))
        top_body = [s for s in tree.body if not isinstance(s, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))]
        if top_body:
            scopes.append((ast.Module(body=top_body, type_ignores=[]), set(mod_raw_vars)))

        for scope_node, raw_vars in scopes:
            for node in ast.walk(scope_node):
                if not isinstance(node, ast.Call):
                    continue
                if _line_is_exempt(lines, node.lineno, "RAW001"):
                    continue
                target_expr: ast.AST | None = None
                cname = _call_name(node.func)
                if isinstance(node.func, ast.Attribute) and node.func.attr in write_methods:
                    if node.func.attr in {"to_csv", "to_parquet", "to_json"} and node.args:
                        target_expr = node.args[0]
                    elif node.func.attr == "replace" and node.args:
                        target_expr = node.args[0]
                    else:
                        target_expr = node.func.value
                elif cname == "open" or cname.endswith(".open"):
                    mode_str = ""
                    if cname == "open" and len(node.args) >= 2 and isinstance(node.args[1], ast.Constant):
                        mode_str = str(node.args[1].value)
                    elif cname.endswith(".open") and len(node.args) >= 1 and isinstance(node.args[0], ast.Constant):
                        mode_str = str(node.args[0].value)
                    for kw in node.keywords:
                        if kw.arg == "mode" and isinstance(kw.value, ast.Constant):
                            mode_str = str(kw.value.value)
                    if any(ch in mode_str for ch in ("w", "a", "+")):
                        target_expr = node.args[0] if cname == "open" and node.args else (
                            node.func.value if isinstance(node.func, ast.Attribute) else None
                        )
                elif cname == "os.open" and len(node.args) >= 2:
                    flag_src = ast.unparse(node.args[1])
                    if any(fl in flag_src for fl in ("O_WRONLY", "O_RDWR", "O_CREAT", "O_TRUNC", "O_APPEND")):
                        target_expr = node.args[0]
                elif cname in {"shutil.copy", "shutil.copy2", "shutil.copyfile", "shutil.move", "os.replace"} and len(node.args) >= 2:
                    target_expr = node.args[1]
                elif cname in {"os.remove", "os.unlink"} and node.args:
                    target_expr = node.args[0]

                if target_expr is None:
                    continue
                if _expr_is_raw_dest(target_expr, raw_vars) and not _is_raw_metadata_file(target_expr):
                    if not _scope_guards_target(scope_node, target_expr):
                        violations.append(
                            Violation(
                                "RAW001",
                                rel,
                                node.lineno,
                                f"Unprotected write/overwrite/delete on data/raw via {cname}() without target exists()+SHA-256 guard",
                            )
                        )

    # Check R scripts for raw writes
    for path in _iter_track2_code_files(root, ".R"):
        rel = _rel_posix(root, path)
        try:
            lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
        except OSError:
            continue
        code_lines = _strip_r_comments(lines).splitlines()
        for lineno, code_line in enumerate(code_lines, start=1):
            if not code_line.strip() or _line_is_exempt(lines, lineno, "RAW001"):
                continue
            if R_RAW_WRITE_RE.search(code_line):
                violations.append(
                    Violation("RAW001", rel, lineno, "Unprotected R write targeting data/raw/")
                )
    return violations


def _canonical_idea_cycle(root: Path, path: Path, rel: str) -> bool:
    """Only the workflow's exact completed-cycle location, bound to its own pool."""
    match = re.fullmatch(
        r"studies/([A-Za-z0-9][A-Za-z0-9_-]{0,79})/protocol/idea_cycles/([A-Za-z0-9][A-Za-z0-9_-]{0,63})/cycle_final[.]json",
        rel,
    )
    if not match:
        return False
    pool = path.with_name("initial_pool.json")
    try:
        for member in (path, pool):
            if (member.resolve() != member.absolute() or member.stat().st_nlink != 1
                    or not member.is_relative_to(root)):
                return False
        obj = json.loads(path.read_bytes())
        raw = pool.read_bytes()
        before = json.loads(raw)
        link = obj.get("baseline_binding", {})
        return bool(obj["study"] == before["study"] == match[1]
                    and obj["schema_version"] == before["schema_version"] == 2
                    and obj["execution_status"] == "completed" and before["execution_status"] == "planned"
                    and link["path"] == f"protocol/idea_cycles/{match[2]}/initial_pool.json"
                    and link["sha256"] == hashlib.sha256(raw).hexdigest())
    except (AttributeError, KeyError, OSError, TypeError, ValueError, RecursionError):
        return False


def check_ver001(root: Path, baseline_paths: set[str]) -> list[Violation]:
    """VER001: Detect new version/timestamp-proliferation filenames in editable deliverable dirs."""
    violations: list[Violation] = []
    roots_to_scan: list[str] = ["docs"]
    studies_dir = root / "studies"
    if studies_dir.is_dir():
        for study in sorted(studies_dir.iterdir()):
            if not study.is_dir() or study.is_symlink():
                continue
            for sub in sorted(EDITABLE_STUDY_SUBDIRS):
                if (study / sub).is_dir():
                    roots_to_scan.append(f"studies/{study.name}/{sub}")

    for path in _walk_files(root, tuple(roots_to_scan)):
        rel = _rel_posix(root, path)
        if rel in baseline_paths:
            continue
        if VERSION_BLOAT_RE.search(path.stem) and not _canonical_idea_cycle(root, path, rel):
            violations.append(
                Violation(
                    "VER001",
                    rel,
                    0,
                    f"Version/timestamp-proliferation filename in editable deliverable directory: {path.name} "
                    "(replace canonical path or register historical file in baseline)",
                )
            )
    return violations


def _extract_balanced_call(text: str, open_paren_idx: int) -> str:
    depth = 0
    for i in range(open_paren_idx, len(text)):
        ch = text[i]
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return text[open_paren_idx + 1 : i]
    return text[open_paren_idx + 1 :]


def _strip_r_comments(lines: list[str]) -> str:
    """Strip `# ...` R comments outside quotes while preserving exact line breaks."""
    out: list[str] = []
    for line in lines:
        in_sq = False
        in_dq = False
        cut = len(line)
        i = 0
        while i < len(line):
            ch = line[i]
            if ch == "\\" and (in_sq or in_dq):
                i += 2
                continue
            if ch == "'" and not in_dq:
                in_sq = not in_sq
            elif ch == '"' and not in_sq:
                in_dq = not in_dq
            elif ch == "#" and not in_sq and not in_dq:
                cut = i
                break
            i += 1
        out.append(line[:cut])
    return "\n".join(out)


def _sealed_frame_annotation(path: Path, code: list[str], line: int) -> bool:
    """An immutable survey script can only be annotated beside its original bytes.

    This is narrower than the ordinary inline pragma. It covers only the positively
    weighted MEC frame, never a domain, a missing design field, or an unweighted fit.
    """
    annotation = path.with_suffix(path.suffix + ".guard")
    if (not annotation.is_file() or annotation.resolve() != annotation or line < 3
            or path.parent.name != "analysis" or path.parent.parent.parent.name != "studies"):
        return False
    try:
        parts = annotation.read_text(encoding="utf-8").splitlines()
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if len(parts) != 3 or parts[:2] != ["sha256=" + digest, "line=" + str(line)]:
            return False
        rule = EXEMPT_RE.fullmatch(parts[2])
        if not rule or rule["rules"] != "STAT001" or not rule["reason"].strip():
            return False
        seal_path = path.parent.parent / "workflow/discovery/seal.json"
        if seal_path.resolve() != seal_path:
            return False
        seal = json.loads(seal_path.read_text(encoding="utf-8"))
        binding = {"path": "analysis/" + path.name, "sha256": digest}
        if not any(item.get("code") == binding for item in seal["inputs"].values()):
            return False
    except (AttributeError, KeyError, OSError, TypeError, ValueError):
        return False
    mask, assertion, subset = (re.sub(r"\s+", "", s) for s in code[line-3:line])
    match = re.fullmatch(r"([\w.]+)<-with\(([\w.]+),RIDSTATR==2&WTMEC2YR>0\)", mask)
    if not match:
        return False
    indicator, source = match.groups()
    if assertion != (f"stopifnot(!anyNA({indicator}),any({indicator}),"
                     f"all(({source}$RIDSTATR==2)==({source}$WTMEC2YR>0)))"):
        return False
    if not re.fullmatch(r"[\w.]+<-" + re.escape(f"{source}[{indicator},]"), subset):
        return False
    # The full design must actually use the weight which defined the frame.
    frame = subset.partition("<-")[0]
    tail = "\n".join(code[line:])
    calls = [_extract_balanced_call(tail, m.end() - 1) for m in SVYDESIGN_CALL_RE.finditer(tail)]
    matching = [c for c in calls if re.search(r"\bdata\s*=\s*" + re.escape(frame) + r"\s*(?:,|$)", c)]
    return bool(matching) and all(re.search(r"\bweights\s*=\s*~\s*WTMEC2YR\s*(?:,|$)", c) for c in matching)


def check_stat001(root: Path) -> list[Violation]:
    """STAT001: R complex-survey contract static checks."""
    violations: list[Violation] = []
    r_files = _iter_track2_code_files(root, ".R")
    for path in r_files:
        rel = _rel_posix(root, path)
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        lines = text.splitlines()
        code_text = _strip_r_comments(lines)
        is_survey_file = bool(SURVEY_COL_RE.search(code_text))
        if not is_survey_file:
            continue
        has_strata_cols = bool(STRATA_HINT_RE.search(code_text))

        # 1) svydesign() must specify id(s)=, weights=, and strata= when stratified columns exist
        design_calls: list[tuple[int, str, str]] = []  # (lineno, design_var, data_arg)
        for m in SVYDESIGN_CALL_RE.finditer(code_text):
            lineno = code_text.count("\n", 0, m.start()) + 1
            if _line_is_exempt(lines, lineno, "STAT001"):
                continue
            body = _extract_balanced_call(code_text, m.end() - 1)
            has_ids = bool(re.search(r"\bids?\s*=", body))
            has_weights = bool(re.search(r"\bweights\s*=", body))
            has_strata = bool(re.search(r"\bstrata\s*=", body))
            if not (has_ids and has_weights) or (has_strata_cols and not has_strata):
                violations.append(
                    Violation(
                        "STAT001",
                        rel,
                        lineno,
                        "svydesign() must explicitly specify id(s)=, weights=, and strata= (when stratified)",
                    )
                )
            dm = re.search(r"\bdata\s*=\s*([A-Za-z_.][A-Za-z0-9_.]*)", body)
            if dm:
                design_calls.append((lineno, "", dm.group(1)))

        design_vars = {m.group(1) for m in DESIGN_CREATE_RE.finditer(code_text)}
        for m in DESIGN_CREATE_RE.finditer(code_text):
            lineno = code_text.count("\n", 0, m.start()) + 1
            body = _extract_balanced_call(code_text, m.end() - 1)
            dm = re.search(r"\bdata\s*=\s*([A-Za-z_.][A-Za-z0-9_.]*)", body)
            if dm:
                design_calls.append((lineno, m.group(1), dm.group(1)))
            else:
                first_arg = body.split(",", 1)[0].strip()
                if re.fullmatch(r"[A-Za-z_.][A-Za-z0-9_.]*", first_arg):
                    design_calls.append((lineno, m.group(1), first_arg))

        # 2) Pre-design filtering on a data frame passed to svydesign()/make_design()
        code_lines = code_text.splitlines()
        design_input_frames: dict[str, int] = {}
        for dline, _dvar, frame_name in design_calls:
            design_input_frames[frame_name] = max(design_input_frames.get(frame_name, 0), dline)

        if design_input_frames:
            for lineno, code_line in enumerate(code_lines, start=1):
                if not code_line.strip() or _line_is_exempt(lines, lineno, "STAT001"):
                    continue
                fm = R_PRE_FILTER_RE.search(code_line)
                if not fm:
                    continue
                lhs_m = re.match(r"^\s*([A-Za-z_.][A-Za-z0-9_.]*)\s*(?:<-|=)", code_line)
                lhs_var = lhs_m.group(1) if lhs_m else ""
                src_var = fm.group("sub_var") or fm.group("flt_var") or fm.group("nao_var") or fm.group("brk_var") or ""
                if src_var in design_vars or src_var in POP_FRAME_NAMES:
                    continue
                # Flag if filtered result is passed into svydesign/make_design at a later line
                target_var = lhs_var or src_var
                design_line = design_input_frames.get(target_var, 0)
                if design_line > lineno and not _sealed_frame_annotation(path, code_lines, lineno):
                    violations.append(
                        Violation(
                            "STAT001",
                            rel,
                            lineno,
                            f"Pre-design row filtering producing `{target_var}` before svydesign() at line {design_line}; "
                            "build full svydesign() first and use survey::subset() for domain estimation",
                        )
                    )

        # 3) Bare lm()/glm() on survey files (uses balanced multiline call extraction)
        for m in BARE_LM_GLM_RE.finditer(code_text):
            lineno = code_text.count("\n", 0, m.start()) + 1
            if _line_is_exempt(lines, lineno, "STAT001"):
                continue
            body = _extract_balanced_call(code_text, m.end() - 1)
            if re.search(r"\bdata\s*=\s*(?:pop|population|finite_pop)\b", body):
                continue
            violations.append(
                Violation(
                    "STAT001",
                    rel,
                    lineno,
                    f"Unweighted {m.group(1)}() inside survey-design R file; use survey::svyglm() "
                    "or annotate non-survey use with `# epistat-guard: allow(STAT001): <reason>`",
                )
            )
    return violations


def _check_result_file_exists(study: Path, anchor_dir: Path, result_file: str) -> bool:
    for base in (anchor_dir, study):
        cand = (base / result_file).resolve()
        if cand.is_relative_to(study.resolve()) and cand.is_file():
            return True
    return False


def _manifest_has_demo_or_unverified_binding(data: dict[str, Any]) -> str | None:
    """Check structured fields (never descriptive prose) for smoke/demo/unverified in formal exports."""
    for key in ("profile", "source_profile", "run_profile"):
        val = str(data.get(key) or "").strip().lower()
        if val in {"smoke", "demo"}:
            return f"{key}={val!r}"
    for key in ("verification_status", "scientific_review_status"):
        val = str(data.get(key) or "").strip().lower()
        if val in {"unverified", "planned", "provisional"}:
            return f"{key}={val!r}"
    run_id = str(data.get("run_id") or "").strip().lower()
    if any(tok in run_id for tok in ("_smoke", "_demo")):
        return f"run_id={run_id!r}"
    numbers = data.get("numbers")
    if isinstance(numbers, dict):
        for nid, entry in numbers.items():
            if isinstance(entry, dict):
                rid = str(entry.get("run_id") or "").lower()
                if any(tok in rid for tok in ("_smoke", "_demo")):
                    return f"numbers.{nid}.run_id={rid!r}"
    return None


def check_prov001(root: Path, baseline_paths: set[str]) -> list[Violation]:
    """PROV001: Provenance & verification-state integrity across Track 2 study artifacts."""
    violations: list[Violation] = []
    studies_dir = root / "studies"
    if not studies_dir.is_dir():
        return violations

    for study in sorted(studies_dir.iterdir()):
        if not study.is_dir() or study.is_symlink():
            continue

        # 1a) manuscript/claim_evidence.csv
        claim_csv = study / "manuscript" / "claim_evidence.csv"
        if claim_csv.is_file():
            rel = _rel_posix(root, claim_csv)
            if rel not in baseline_paths:
                try:
                    with claim_csv.open(encoding="utf-8-sig", newline="") as f:
                        reader = csv.DictReader(f)
                        seen_ids: set[str] = set()
                        for row_idx, row in enumerate(reader, start=2):
                            cid = (row.get("claim_id") or "").strip()
                            if not cid:
                                violations.append(Violation("PROV001", rel, row_idx, "Empty claim_id in claim_evidence.csv"))
                                continue
                            if cid in seen_ids:
                                violations.append(Violation("PROV001", rel, row_idx, f"Duplicate claim_id: {cid}"))
                            seen_ids.add(cid)
                            status = (row.get("verification_status") or "").strip().lower()
                            run_id = (row.get("run_id") or "").strip()
                            source_id = (row.get("source_id") or "").strip()
                            result_file = (row.get("result_file") or "").strip()
                            ev_class = (row.get("evidence_class") or "").strip().upper()
                            if status in {"approved", "formal_approved", "verified"}:
                                if not run_id and not source_id:
                                    violations.append(
                                        Violation("PROV001", rel, row_idx, f"Claim {cid} marked {status} without run_id or source_id")
                                    )
                                if run_id and any(tok in run_id.lower() for tok in ("smoke", "demo")) and ev_class == "FORMAL_REVIEWED_CONFIGURATION":
                                    violations.append(
                                        Violation("PROV001", rel, row_idx, f"Claim {cid} labels smoke/demo run {run_id} as formal")
                                    )
                            if result_file and not _check_result_file_exists(study, claim_csv.parent, result_file):
                                violations.append(
                                    Violation("PROV001", rel, row_idx, f"Claim {cid} points to missing/escaping result_file: {result_file}")
                                )
                except (OSError, csv.Error) as exc:
                    violations.append(Violation("PROV001", rel, 1, f"Unreadable claim_evidence.csv: {exc}"))

        # 1b) manuscript/claim_evidence*.json
        manuscript_dir = study / "manuscript"
        if manuscript_dir.is_dir():
            for cj in sorted(manuscript_dir.glob("claim_evidence*.json")):
                rel = _rel_posix(root, cj)
                if rel in baseline_paths:
                    continue
                try:
                    raw = json.loads(cj.read_text(encoding="utf-8-sig"))
                except (OSError, json.JSONDecodeError):
                    continue
                items = raw if isinstance(raw, list) else (raw.get("claims", []) if isinstance(raw, dict) else [])
                for idx_c, item in enumerate(items, start=1):
                    if not isinstance(item, dict):
                        continue
                    cid = str(item.get("claim_id") or f"#{idx_c}")
                    rf = str(item.get("result_file") or "").strip()
                    if rf and not _check_result_file_exists(study, cj.parent, rf):
                        violations.append(
                            Violation("PROV001", rel, idx_c, f"JSON claim {cid} points to missing/escaping result_file: {rf}")
                        )

        # 2) exports/*manifest*.json
        exports_dir = study / "exports"
        if exports_dir.is_dir():
            for mf in sorted(exports_dir.rglob("*manifest*.json")):
                if not mf.is_file() or mf.is_symlink():
                    continue
                rel = _rel_posix(root, mf)
                if rel in baseline_paths or "/runs/" in f"/{rel}":
                    continue
                try:
                    data = json.loads(mf.read_text(encoding="utf-8-sig"))
                except (OSError, json.JSONDecodeError):
                    continue
                if not isinstance(data, dict):
                    continue
                review = data.get("review")
                if isinstance(review, dict) and (review.get("status") == "accepted" or review.get("decision") == "accept"):
                    reviewer = str(review.get("reviewer") or "").strip().lower()
                    if not reviewer or reviewer.startswith(("auto", "generator", "self")):
                        violations.append(
                            Violation("PROV001", rel, 1, f"Export manifest has self-signed/generator reviewer: {reviewer!r}")
                        )
                    if review.get("context") != "independent":
                        violations.append(
                            Violation("PROV001", rel, 1, "Export manifest accepted without context='independent'")
                        )
                visual = data.get("visual_review")
                if isinstance(visual, dict) and visual.get("status") in {"accepted", "approved", "verified"}:
                    v_rev = str(visual.get("reviewer") or "").strip().lower()
                    pages = visual.get("pages_inspected")
                    if not v_rev or v_rev.startswith(("auto", "generator", "self")):
                        violations.append(
                            Violation("PROV001", rel, 1, "Export visual_review accepted without independent reviewer")
                        )
                    if isinstance(pages, int) and pages < 1:
                        violations.append(
                            Violation("PROV001", rel, 1, "Export visual_review accepted with pages_inspected < 1")
                        )
                if data.get("evidence_class") == "FORMAL_REVIEWED_CONFIGURATION":
                    bad = _manifest_has_demo_or_unverified_binding(data)
                    if bad is not None:
                        violations.append(
                            Violation(
                                "PROV001",
                                rel,
                                1,
                                f"Export manifest claims FORMAL_REVIEWED_CONFIGURATION with incompatible field: {bad}",
                            )
                        )

        # 3) config/*params*.json declaring verified status with null parameter entries
        config_dir = study / "config"
        if config_dir.is_dir():
            for cf in sorted(config_dir.glob("*params*.json")):
                rel = _rel_posix(root, cf)
                if rel in baseline_paths:
                    continue
                try:
                    data = json.loads(cf.read_text(encoding="utf-8-sig"))
                except (OSError, json.JSONDecodeError):
                    continue
                if isinstance(data, dict) and str(data.get("verification_status", "")).startswith("verified"):
                    null_paths: list[str] = []
                    for section_k, section_v in data.items():
                        if section_k.startswith("_") or not isinstance(section_v, dict):
                            continue
                        for k, v in section_v.items():
                            if k.startswith("_") or k in {"sources", "verification_checklist"}:
                                continue
                            if v is None:
                                null_paths.append(f"{section_k}.{k}")
                            elif isinstance(v, dict) and "point" in v and v["point"] is None:
                                null_paths.append(f"{section_k}.{k}.point")
                    if null_paths:
                        violations.append(
                            Violation(
                                "PROV001",
                                rel,
                                1,
                                f"Parameter file claims verified status with null entries: {', '.join(null_paths[:5])}",
                            )
                        )
    return violations


def load_baseline(path: Path | None) -> dict[str, set[str]]:
    if path is None or not path.is_file():
        return {r: set() for r in ALL_RULES}
    raw = json.loads(path.read_text(encoding="utf-8-sig"))
    rules = raw.get("rules", {}) if isinstance(raw, dict) else {}
    out: dict[str, set[str]] = {}
    for r in ALL_RULES:
        entries = rules.get(r, [])
        out[r] = {str(x) for x in entries if isinstance(x, str)}
    return out


def run_guards(
    root: Path = ROOT,
    *,
    rules: tuple[str, ...] = ALL_RULES,
    baseline_path: Path | None = DEFAULT_BASELINE,
) -> list[Violation]:
    baseline = load_baseline(baseline_path)
    violations: list[Violation] = []
    if "SEC001" in rules:
        violations.extend(v for v in check_sec001(root) if v.path not in baseline["SEC001"])
    if "NET001" in rules:
        violations.extend(v for v in check_net001(root) if v.path not in baseline["NET001"])
    if "RAW001" in rules:
        violations.extend(v for v in check_raw001(root) if v.path not in baseline["RAW001"])
    if "VER001" in rules:
        violations.extend(check_ver001(root, baseline["VER001"]))
    if "STAT001" in rules:
        violations.extend(v for v in check_stat001(root) if v.path not in baseline["STAT001"])
    if "PROV001" in rules:
        violations.extend(check_prov001(root, baseline["PROV001"]))
    violations.sort(key=lambda v: (v.rule_id, v.path, v.line))
    return violations


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run repository architecture and red-line guards.")
    parser.add_argument("--root", type=Path, default=ROOT, help="Repository root to inspect")
    parser.add_argument("--baseline", type=Path, default=DEFAULT_BASELINE, help="Baseline allowlist JSON")
    parser.add_argument("--no-baseline", action="store_true", help="Ignore baseline allowlist")
    parser.add_argument("--rules", help="Comma-separated subset of rules (SEC001,NET001,RAW001,VER001,STAT001,PROV001)")
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON output")
    args = parser.parse_args(argv)

    selected = (
        tuple(r.strip().upper() for r in args.rules.split(",") if r.strip())
        if args.rules
        else ALL_RULES
    )
    unknown = set(selected) - set(ALL_RULES)
    if unknown:
        print(f"ERROR: Unknown rule(s): {sorted(unknown)}", file=sys.stderr)
        return 2

    baseline = None if args.no_baseline else args.baseline
    violations = run_guards(args.root, rules=selected, baseline_path=baseline)
    if args.json:
        print(
            json.dumps(
                {
                    "status": "pass" if not violations else "fail",
                    "rules_checked": list(selected),
                    "violation_count": len(violations),
                    "violations": [v.to_dict() for v in violations],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        if not violations:
            print(f"repo_guard PASS ({', '.join(selected)}): 0 violations")
        else:
            print(f"repo_guard FAIL: {len(violations)} violation(s)")
            for v in violations:
                loc = f"{v.path}:{v.line}" if v.line > 0 else v.path
                print(f"  [{v.rule_id}] {loc} — {v.message}")
    return 0 if not violations else 1


if __name__ == "__main__":
    raise SystemExit(main())
