#!/usr/bin/env python3
"""Offline static auditor for Skill directories (Python standard library only)."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import unquote

RULE_SEVERITY = {
    "SKILL_MD_MISSING": "error",
    "FRONTMATTER_INVALID": "error",
    "NAME_MISSING": "error",
    "NAME_DIR_MISMATCH": "error",
    "DESCRIPTION_MISSING": "error",
    "LOCAL_REF_MISSING": "error",
    "ABSOLUTE_LOCAL_PATH": "error",
    "SECRET_LITERAL": "error",
    "PYTHON_SYNTAX": "error",
    "JSON_SYNTAX": "error",
    "NAME_FORMAT": "warning",
}

SKIP_DIRS = {".git", "__pycache__", "node_modules", ".venv", "venv"}
BINARY_SUFFIXES = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".ico", ".svgz",
    ".zip", ".tar", ".gz", ".bz2", ".xz", ".7z", ".whl",
    ".pdf", ".docx", ".xlsx", ".pptx", ".mp3", ".mp4", ".wav", ".mov",
    ".pyc", ".pyo", ".so", ".dll", ".dylib", ".exe", ".bin", ".onnx",
    ".pt", ".pth", ".safetensors", ".woff", ".woff2", ".ttf", ".otf",
}
MAX_TEXT_BYTES = 2 * 1024 * 1024

NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
KEY_LINE_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_-]*)\s*:\s*(.*)$")
MD_LINK_RE = re.compile(r"!?\[[^\]\n]*\]\(\s*([^)\s]+)")
BARE_REF_RE = re.compile(r"(?<![\w/])((?:references|scripts)/[\w.\-/\u4e00-\u9fff]+)")
SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")

ABS_PATH_PATTERNS = [
    re.compile(r"(?<![\w])[A-Za-z]:[\\/][^\s\"'<>)\]]+"),
    re.compile(r"\\\\[A-Za-z0-9._-]+\\[A-Za-z0-9._$-]+"),
    re.compile(r"(?<![\w/])/(?:Users|home)/[^\s\"'<>)\]]+"),
]

SECRET_PATTERNS = [
    ("openai-style-key", re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9]{20,}\b")),
    ("github-token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b")),
    ("aws-access-key-id", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("private-key-header", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
]


def line_of(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def make_finding(rule_id: str, file: str, line: int | None, message: str) -> dict:
    return {
        "rule_id": rule_id,
        "severity": RULE_SEVERITY[rule_id],
        "file": file,
        "line": line,
        "message": message,
    }


def unquote_scalar(raw: str) -> str:
    value = raw.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
        return value[1:-1].strip()
    return value


def parse_frontmatter(text: str) -> tuple[dict[str, tuple[str, int]] | None, str | None]:
    """Parse a practical top-level YAML frontmatter subset without PyYAML.

    Supports top-level ``key: value`` scalars (optionally quoted) and ``|`` / ``>``
    block scalars. Returns (fields mapping key -> (value, line), error message).
    """
    lines = text.split("\n")
    if not lines or lines[0].strip() != "---":
        return None, "SKILL.md must start with a YAML frontmatter block (--- line)"

    end_idx = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
    if end_idx is None:
        return None, "Frontmatter block is not closed with a --- line"

    fields: dict[str, tuple[str, int]] = {}
    idx = 1
    while idx < end_idx:
        raw = lines[idx]
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            idx += 1
            continue
        if raw[0] in (" ", "\t"):
            idx += 1
            continue
        match = KEY_LINE_RE.match(raw)
        if not match:
            return None, f"Unsupported frontmatter line {idx + 1}: expected key: value"
        key, raw_value = match.group(1), match.group(2).strip()
        line_no = idx + 1
        if raw_value.startswith(("|", ">")) and re.fullmatch(r"[|>][+-]?[1-9]?", raw_value):
            block_lines: list[str] = []
            idx += 1
            while idx < end_idx:
                nxt = lines[idx]
                if nxt.strip() == "" or nxt.startswith((" ", "\t")):
                    block_lines.append(nxt.strip())
                    idx += 1
                else:
                    break
            sep = " " if raw_value.startswith(">") else "\n"
            fields[key] = (sep.join(x for x in block_lines if x).strip(), line_no)
            continue
        fields[key] = (unquote_scalar(raw_value), line_no)
        idx += 1

    return fields, None


def extract_local_refs(text: str) -> list[tuple[str, int]]:
    """Return unique local reference targets with their first line number."""
    found: list[tuple[str, int]] = []
    seen: set[str] = set()

    def add(raw_ref: str, pos: int) -> None:
        ref = raw_ref.strip().strip("<>")
        if not ref or ref.startswith(("#", "/", "\\")) or SCHEME_RE.match(ref):
            return
        ref = re.split(r"[#?]", ref, maxsplit=1)[0]
        ref = unquote(ref).strip()
        if not ref or ref in seen:
            return
        seen.add(ref)
        found.append((ref, line_of(text, pos)))

    for m in MD_LINK_RE.finditer(text):
        add(m.group(1), m.start(1))

    for m in BARE_REF_RE.finditer(text):
        ref = m.group(1).rstrip(".,;:")
        if ref:
            add(ref, m.start(1))

    found.sort(key=lambda item: item[1])
    return found


def iter_skill_files(skill_dir: Path):
    paths: list[Path] = []
    for root, dirs, files in os.walk(skill_dir):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for name in sorted(files):
            paths.append(Path(root) / name)
    for path in sorted(paths):
        try:
            if path.stat().st_size > MAX_TEXT_BYTES:
                continue
            if path.suffix.lower() in BINARY_SUFFIXES:
                continue
            data = path.read_bytes()
        except OSError:
            continue
        if b"\x00" in data[:8192]:
            continue
        yield path


def audit_skill(skill_dir: Path) -> dict:
    resolved_dir = skill_dir.resolve()
    findings: list[dict] = []

    skill_md = resolved_dir / "SKILL.md"
    if not skill_md.is_file():
        findings.append(make_finding(
            "SKILL_MD_MISSING", "SKILL.md", None,
            "Required SKILL.md entry file is missing",
        ))
        return {
            "path": str(resolved_dir),
            "dir_name": resolved_dir.name,
            "name": None,
            "ok": False,
            "findings": findings,
        }

    text = skill_md.read_bytes().decode("utf-8-sig", errors="replace")
    text = text.replace("\r\n", "\n").replace("\r", "\n")

    fields, fm_error = parse_frontmatter(text)
    declared_name: str | None = None
    if fm_error is not None or fields is None:
        findings.append(make_finding(
            "FRONTMATTER_INVALID", "SKILL.md", 1,
            fm_error or "Invalid frontmatter",
        ))
    else:
        name_val, name_line = fields.get("name", ("", 1))
        if not name_val:
            findings.append(make_finding(
                "NAME_MISSING", "SKILL.md", name_line,
                "Frontmatter field 'name' is required and must be non-empty",
            ))
        else:
            declared_name = name_val
            if name_val != resolved_dir.name:
                findings.append(make_finding(
                    "NAME_DIR_MISMATCH", "SKILL.md", name_line,
                    f"Frontmatter name '{name_val}' does not match directory name '{resolved_dir.name}'",
                ))
            if len(name_val) > 64 or not NAME_RE.match(name_val):
                findings.append(make_finding(
                    "NAME_FORMAT", "SKILL.md", name_line,
                    "Frontmatter name should be kebab-case (a-z, 0-9, hyphens, max 64 chars)",
                ))

        desc_val, desc_line = fields.get("description", ("", 1))
        if not desc_val.strip():
            findings.append(make_finding(
                "DESCRIPTION_MISSING", "SKILL.md", desc_line,
                "Frontmatter field 'description' is required and must be non-empty",
            ))

    for ref, line_no in extract_local_refs(text):
        target = (resolved_dir / ref).resolve()
        try:
            exists = target.exists()
        except OSError:
            exists = False
        if not exists:
            findings.append(make_finding(
                "LOCAL_REF_MISSING", "SKILL.md", line_no,
                f"Referenced local path does not exist: {ref}",
            ))

    for pattern in ABS_PATH_PATTERNS:
        for m in pattern.finditer(text):
            findings.append(make_finding(
                "ABSOLUTE_LOCAL_PATH", "SKILL.md", line_of(text, m.start()),
                "Absolute local filesystem path found in SKILL.md",
            ))

    for file_path in iter_skill_files(resolved_dir):
        rel = file_path.relative_to(resolved_dir).as_posix()
        raw = file_path.read_bytes().decode("utf-8-sig", errors="replace")
        norm = raw.replace("\r\n", "\n").replace("\r", "\n")

        for label, pattern in SECRET_PATTERNS:
            for m in pattern.finditer(norm):
                digest = hashlib.sha256(m.group(0).encode("utf-8")).hexdigest()[:12]
                findings.append(make_finding(
                    "SECRET_LITERAL", rel, line_of(norm, m.start()),
                    f"Potential hardcoded secret ({label}, sha256_prefix={digest})",
                ))

        if file_path.suffix.lower() == ".py":
            try:
                compile(norm, rel, "exec")
            except SyntaxError as exc:
                findings.append(make_finding(
                    "PYTHON_SYNTAX", rel, exc.lineno or line_of(norm, 0),
                    f"Python syntax error: {exc.msg}",
                ))
            except (ValueError, TypeError) as exc:
                findings.append(make_finding(
                    "PYTHON_SYNTAX", rel, None,
                    f"Python compile error: {exc}",
                ))
        elif file_path.suffix.lower() == ".json":
            try:
                json.loads(norm)
            except json.JSONDecodeError as exc:
                findings.append(make_finding(
                    "JSON_SYNTAX", rel, exc.lineno,
                    f"JSON syntax error: {exc.msg}",
                ))

    findings.sort(key=lambda f: (f["file"], f["line"] or 0, f["rule_id"]))
    errors = sum(1 for f in findings if f["severity"] == "error")
    return {
        "path": str(resolved_dir),
        "dir_name": resolved_dir.name,
        "name": declared_name,
        "ok": errors == 0,
        "findings": findings,
    }


def discover_skills(inputs: list[Path], scan: bool) -> tuple[list[Path], list[str]]:
    skills: list[Path] = []
    seen: set[Path] = set()
    input_errors: list[str] = []

    def add(path: Path) -> None:
        key = path.resolve()
        if key not in seen:
            seen.add(key)
            skills.append(path)

    for raw in inputs:
        if not raw.exists():
            input_errors.append(f"Input path does not exist: {raw}")
            continue
        if not raw.is_dir():
            input_errors.append(f"Input path is not a directory: {raw}")
            continue
        if not scan:
            add(raw)
            continue
        children = sorted(
            (p for p in raw.iterdir() if p.is_dir() and not p.name.startswith(".")),
            key=lambda p: p.name,
        )
        if not children:
            input_errors.append(f"No skill subdirectories found in parent directory: {raw}")
            continue
        for child in children:
            add(child)

    return skills, input_errors


def build_report(skills: list[dict], input_errors: list[str], strict: bool) -> dict:
    all_findings = [f for s in skills for f in s["findings"]]
    errors = sum(1 for f in all_findings if f["severity"] == "error")
    warnings = sum(1 for f in all_findings if f["severity"] == "warning")
    by_rule: dict[str, int] = {}
    for f in all_findings:
        by_rule[f["rule_id"]] = by_rule.get(f["rule_id"], 0) + 1

    ok = not input_errors and errors == 0 and (not strict or warnings == 0)
    for s in skills:
        s["ok"] = not any(
            f["severity"] == "error" or (strict and f["severity"] == "warning")
            for f in s["findings"]
        )

    return {
        "ok": ok,
        "strict": strict,
        "summary": {
            "skills": len(skills),
            "findings": len(all_findings),
            "errors": errors,
            "warnings": warnings,
            "by_rule": dict(sorted(by_rule.items())),
        },
        "input_errors": input_errors,
        "skills": skills,
    }


def format_human(report: dict) -> str:
    lines: list[str] = []
    for err in report["input_errors"]:
        lines.append(f"[INPUT ERROR] {err}")
    for skill in report["skills"]:
        lines.append(f"Skill: {skill['path']}")
        if not skill["findings"]:
            lines.append("  OK (no findings)")
        for f in skill["findings"]:
            loc = f["file"] if f["line"] is None else f"{f['file']}:{f['line']}"
            lines.append(f"  [{f['severity'].upper()}] {f['rule_id']} {loc} - {f['message']}")
    s = report["summary"]
    lines.append(
        f"Summary: skills={s['skills']} errors={s['errors']} "
        f"warnings={s['warnings']} strict={report['strict']} ok={report['ok']}"
    )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(
        description="Offline static audit for Skill directories (no LLM or script execution)."
    )
    parser.add_argument("paths", nargs="+", type=Path, help="Skill directories (or parent directories with --scan)")
    parser.add_argument("--scan", action="store_true", help="Audit each non-hidden immediate subdirectory of each path")
    parser.add_argument("--strict", action="store_true", help="Exit with code 1 on warnings as well as errors")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit only JSON on stdout")
    args = parser.parse_args(argv)

    skill_dirs, input_errors = discover_skills(args.paths, args.scan)
    results = [audit_skill(d) for d in skill_dirs]
    report = build_report(results, input_errors, args.strict)

    if args.as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(format_human(report))

    if input_errors:
        return 2
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
