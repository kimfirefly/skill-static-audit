# skill-static-audit

An offline, zero-dependency static auditor for Skill directories. It checks structure, frontmatter metadata, local references, absolute local filesystem paths, common credential shapes, and Python/JSON syntax using only the Python standard library (Python 3.10+). It never calls an LLM and never executes the scripts inside audited skills.

## Features and rule catalog

Each finding has a stable rule ID and a default severity (`error` or `warning`).

| Rule ID | Default severity | Trigger condition |
|---|---|---|
| `SKILL_MD_MISSING` | error | The audited skill directory does not contain a regular file named `SKILL.md`. |
| `FRONTMATTER_INVALID` | error | `SKILL.md` does not open with a `---` line, lacks a closing `---` line, or contains an unsupported non-indented non-comment line inside the frontmatter block. |
| `NAME_MISSING` | error | Frontmatter field `name` is absent or empty after unquoting/whitespace stripping. |
| `NAME_DIR_MISMATCH` | error | Frontmatter `name` does not exactly equal the skill directory's basename. |
| `NAME_FORMAT` | warning | Frontmatter `name` is longer than 64 characters or does not match kebab-case (`^[a-z0-9]+(?:-[a-z0-9]+)*$`). |
| `DESCRIPTION_MISSING` | error | Frontmatter field `description` is absent or empty (blank or whitespace-only). |
| `LOCAL_REF_MISSING` | error | A local reference found in `SKILL.md` does not resolve to an existing filesystem entry relative to the skill directory. |
| `ABSOLUTE_LOCAL_PATH` | error | `SKILL.md` contains a Windows drive path, a Windows UNC share prefix, or a POSIX user-home path (`/Users/...`, `/home/...`). |
| `SECRET_LITERAL` | error | A text file inside the skill matches a built-in secret pattern: `sk-` / `sk-proj-` keys with a 20+ alphanumeric tail, GitHub tokens (`ghp_`, `gho_`, `ghu_`, `ghs_`, `ghr_`) with a 20+ alphanumeric tail, AWS access key IDs (`AKIA` + 16 uppercase alphanumeric characters), or a PEM private-key header. |
| `PYTHON_SYNTAX` | error | A `.py` file inside the skill fails in-memory `compile()` syntax checking (no bytecode is written and code is not executed). |
| `JSON_SYNTAX` | error | A `.json` file inside the skill fails `json.loads()`. |

### Scope details

- **Frontmatter parsing:** pure-stdlib parser supporting top-level `key: value` pairs (optionally quoted) and `|` / `>` block scalars. It is not a full YAML parser (no anchors, tags, or flow mappings). UTF-8 files with or without BOM and both LF and CRLF line endings are accepted.
- **Local references:** checks Markdown link/image targets `[label](target)` and bare `references/...` or `scripts/...` tokens in `SKILL.md` (matching non-ASCII/Unicode filenames too). URL schemes (`https:`, `mailto:`, etc.), `#fragment` links, and root-absolute targets starting with `/` or `\` are skipped; query strings and fragments are stripped; percent-encoded characters are decoded. Existence is checked with `Path.exists()`.
- **Secret privacy:** `SECRET_LITERAL` findings never include the matched credential. Each message contains only the pattern label and the first 12 hex characters of the match's SHA-256 digest for correlation. Text scanning skips common binary/media/archive extensions, files larger than 2 MiB, files with NUL bytes in the first 8 KiB, and directories named `.git`, `__pycache__`, `node_modules`, `.venv`, or `venv`.

## CLI usage

Run from this repository checkout (no installation required):

```bash
# Audit one or more skill directories directly
python skill_static_audit.py ./skills/my-skill ./skills/other-skill

# Audit each non-hidden immediate subdirectory of a parent directory
python skill_static_audit.py --scan ./skills

# Fail on warnings too (exit code 1)
python skill_static_audit.py --strict ./skills/my-skill

# Emit machine-readable JSON only on stdout (always UTF-8)
python skill_static_audit.py --scan --json ./skills
```

Options:

- `paths` (positional, one or more): skill directories by default; parent directories when `--scan` is set.
- `--scan`: treat each input path as a parent directory and audit every non-hidden immediate subdirectory (directories without `SKILL.md` are audited and flagged with `SKILL_MD_MISSING`). Overlapping resolved skill directories are deduplicated. Parent scanning errors with exit code 2 if a parent contains no non-hidden subdirectories.
- `--strict`: exit with code 1 when warnings exist (even if there are no errors).
- `--json`: print a single JSON document to stdout and nothing else on stdout. Stdout/stderr are explicitly configured to UTF-8 so non-ASCII paths parse cleanly on Windows regardless of locale.

## Exit codes

| Code | Meaning |
|---|---|
| `0` | Audit completed with no `error` findings (and no `warning` findings when `--strict` is set), and no input errors. |
| `1` | Audit completed and found at least one `error` finding (or any finding when `--strict` is set). |
| `2` | Input/usage error: an input path is missing or not a directory, `--scan` found no subdirectories, or invalid CLI arguments were given. With `--json`, input path errors are also reported in `input_errors` on stdout. |

## `--json` schema

Top-level object:

- `ok` (bool): overall pass status for the given `--strict` setting and input validity.
- `strict` (bool): whether `--strict` was enabled.
- `summary` (object):
  - `skills` (int), `findings` (int), `errors` (int), `warnings` (int)
  - `by_rule` (object mapping `rule_id` -> count)
- `input_errors` (array of string): input path errors (empty on normal runs).
- `skills` (array of skill result objects, sorted deterministically by finding position within each skill):
  - `path` (string): resolved absolute path of the skill directory.
  - `dir_name` (string): basename of the skill directory.
  - `name` (string | null): declared frontmatter `name` if parsed, else `null`.
  - `ok` (bool): `true` when this skill has no findings counted as failing under the current `--strict` setting.
  - `findings` (array of objects), each with:
    - `rule_id` (string)
    - `severity` (string: `"error"` or `"warning"`)
    - `file` (string): path relative to the skill directory (`SKILL.md` for entry checks).
    - `line` (int | null): 1-based line number where applicable.
    - `message` (string): human-readable explanation; never contains matched secret plaintext.

Minimal example shape (paths abbreviated):

```json
{
  "ok": true,
  "strict": false,
  "summary": {
    "skills": 1,
    "findings": 0,
    "errors": 0,
    "warnings": 0,
    "by_rule": {}
  },
  "input_errors": [],
  "skills": [
    {
      "path": "/abs/path/to/my-skill",
      "dir_name": "my-skill",
      "name": "my-skill",
      "ok": true,
      "findings": []
    }
  ]
}
```

## Tests

All fixtures are generated dynamically inside `tempfile.TemporaryDirectory()`; no network, credentials, or external packages are needed, and no test is skipped.

```bash
python -B -m unittest discover -s tests -v
```

## Continuous integration

A ready-to-use GitHub Actions workflow template is included at `ci/test.yml` (least-privilege `permissions: contents: read`, Python 3.10–3.13 matrix, offline unittest run). Copy it to `.github/workflows/test.yml` in your repository to enable it:

```bash
mkdir -p .github/workflows
cp ci/test.yml .github/workflows/test.yml
```

## Testing scope & limitations

- **Static text and structure checks only.** The tool never invokes a real LLM or agent runtime, never runs shell commands, and never executes Python code belonging to audited skills. `compile()` is used purely as an in-memory parser for syntax checking.
- **No third-party skill samples bundled.** The repository ships only the auditor and synthetic unit-test fixtures generated in temporary directories at test time.
- **Not a full YAML or Markdown validator.** Frontmatter support is limited to the top-level scalar and block-scalar subset described above; nested mappings, YAML anchors, and flow collections are not interpreted. Reference extraction uses targeted patterns rather than a full CommonMark AST, and checks only target existence (not whether referenced content is accurate or safe). Relative references that traverse above the skill root are checked against the resolved filesystem path and are not rejected solely for leaving the skill directory.
- **Pattern-based secret detection.** Built-in secret patterns catch common token formats, not every possible credential or custom secret format. Use a dedicated secret scanner alongside this tool for high-assurance release gates.
- **Path-based checks.** `ABSOLUTE_LOCAL_PATH` inspects `SKILL.md` for drive, UNC, and user-home prefixes; it does not flag every possible absolute path (such as `/usr/bin/...` shebangs or system config paths).
- **ZIP packaging checks are out of scope.** The CLI audits unpacked skill directories on disk and does not open, extract, or validate ZIP archives.

## License

MIT — see [LICENSE](LICENSE).
