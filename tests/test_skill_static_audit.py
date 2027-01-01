from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "skill_static_audit.py"
sys.path.insert(0, str(REPO_ROOT))

import skill_static_audit  # noqa: E402


def write_skill(
    parent: Path,
    dirname: str = "demo-skill",
    description: str = "A minimal demonstration skill.",
    extra_body: str = "",
    extra_fm: str = "",
) -> Path:
    skill_dir = parent / dirname
    skill_dir.mkdir(parents=True, exist_ok=True)
    fm = f"---\nname: {dirname}\n"
    if description is not None:
        fm += f"description: {description}\n"
    fm += extra_fm
    fm += "---\n\n# Demo\n\nBody text.\n" + extra_body
    (skill_dir / "SKILL.md").write_text(fm, encoding="utf-8", newline="\n")
    return skill_dir


def run_cli(*args: str | Path) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return subprocess.run(
        [sys.executable, "-B", str(SCRIPT), *(str(a) for a in args)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        timeout=30,
    )


def rule_ids(payload: dict, skill_index: int = 0) -> set[str]:
    return {f["rule_id"] for f in payload["skills"][skill_index]["findings"]}


class StaticAuditCliTests(unittest.TestCase):
    def test_valid_minimal_skill_passes(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            skill_dir = write_skill(
                root,
                extra_body="See [guide](references/guide.md) and `scripts/run.py`.\n",
            )
            (skill_dir / "references").mkdir()
            (skill_dir / "references" / "guide.md").write_text("# Guide\n", encoding="utf-8")
            (skill_dir / "scripts").mkdir()
            (skill_dir / "scripts" / "run.py").write_text("print('ok')\n", encoding="utf-8")
            (skill_dir / "config.json").write_text('{"enabled": true}\n', encoding="utf-8")

            proc = run_cli(skill_dir)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("errors=0", proc.stdout)

            jproc = run_cli("--json", skill_dir)
            self.assertEqual(jproc.returncode, 0, jproc.stderr)
            payload = json.loads(jproc.stdout)
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["summary"]["errors"], 0)
            self.assertEqual(payload["summary"]["warnings"], 0)
            self.assertEqual(payload["summary"]["findings"], 0)
            self.assertEqual(payload["summary"]["skills"], 1)
            self.assertEqual(payload["skills"][0]["name"], "demo-skill")
            self.assertEqual(payload["skills"][0]["findings"], [])
            self.assertFalse((skill_dir / "scripts" / "__pycache__").exists())

    def test_missing_skill_md(self):
        with tempfile.TemporaryDirectory() as td:
            skill_dir = Path(td) / "empty-skill"
            skill_dir.mkdir()
            proc = run_cli("--json", skill_dir)
            self.assertNotEqual(proc.returncode, 0)
            payload = json.loads(proc.stdout)
            self.assertIn("SKILL_MD_MISSING", rule_ids(payload))
            self.assertEqual(
                payload["summary"]["by_rule"]["SKILL_MD_MISSING"], 1
            )

    def test_missing_description(self):
        with tempfile.TemporaryDirectory() as td:
            skill_dir = write_skill(Path(td), description=None)
            proc = run_cli("--json", skill_dir)
            self.assertNotEqual(proc.returncode, 0)
            payload = json.loads(proc.stdout)
            self.assertIn("DESCRIPTION_MISSING", rule_ids(payload))

    def test_empty_description_and_frontmatter_invalid(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            s1 = write_skill(root, "empty-desc", description='""')
            s2 = root / "broken-fm"
            s2.mkdir()
            (s2 / "SKILL.md").write_text("# No frontmatter at all\n", encoding="utf-8")
            proc = run_cli("--json", s1, s2)
            self.assertNotEqual(proc.returncode, 0)
            payload = json.loads(proc.stdout)
            self.assertIn("DESCRIPTION_MISSING", rule_ids(payload, 0))
            self.assertIn("FRONTMATTER_INVALID", rule_ids(payload, 1))

    def test_name_directory_mismatch(self):
        with tempfile.TemporaryDirectory() as td:
            skill_dir = Path(td) / "folder-name"
            skill_dir.mkdir()
            (skill_dir / "SKILL.md").write_text(
                "---\nname: other-name\ndescription: Valid description.\n---\n",
                encoding="utf-8",
            )
            proc = run_cli("--json", skill_dir)
            self.assertEqual(proc.returncode, 1)
            payload = json.loads(proc.stdout)
            self.assertIn("NAME_DIR_MISMATCH", rule_ids(payload))

    def test_name_format_warning_and_strict_flag(self):
        with tempfile.TemporaryDirectory() as td:
            skill_dir = Path(td) / "Bad_Name"
            skill_dir.mkdir()
            (skill_dir / "SKILL.md").write_text(
                "---\nname: Bad_Name\ndescription: Quoted desc.\n---\n",
                encoding="utf-8",
            )
            default_proc = run_cli("--json", skill_dir)
            self.assertEqual(default_proc.returncode, 0, default_proc.stdout)
            payload = json.loads(default_proc.stdout)
            self.assertIn("NAME_FORMAT", rule_ids(payload))
            self.assertEqual(payload["summary"]["warnings"], 1)
            self.assertEqual(payload["summary"]["errors"], 0)

            strict_proc = run_cli("--strict", "--json", skill_dir)
            self.assertEqual(strict_proc.returncode, 1)
            self.assertFalse(json.loads(strict_proc.stdout)["ok"])

    def test_missing_local_references(self):
        with tempfile.TemporaryDirectory() as td:
            skill_dir = write_skill(
                Path(td),
                extra_body="Missing doc references/foo.md and [script](scripts/run.py).\n",
            )
            proc = run_cli("--json", skill_dir)
            self.assertEqual(proc.returncode, 1)
            payload = json.loads(proc.stdout)
            self.assertIn("LOCAL_REF_MISSING", rule_ids(payload))
            missing_refs = [
                f["message"] for f in payload["skills"][0]["findings"]
                if f["rule_id"] == "LOCAL_REF_MISSING"
            ]
            self.assertEqual(len(missing_refs), 2, missing_refs)

            (skill_dir / "references").mkdir()
            (skill_dir / "references" / "foo.md").write_text("ok\n", encoding="utf-8")
            (skill_dir / "scripts").mkdir()
            (skill_dir / "scripts" / "run.py").write_text("pass\n", encoding="utf-8")
            fixed_proc = run_cli(skill_dir)
            self.assertEqual(fixed_proc.returncode, 0, fixed_proc.stdout)

    def test_absolute_windows_path_detected(self):
        with tempfile.TemporaryDirectory() as td:
            win_path = "C:" + "/Users/test/x"
            skill_dir = write_skill(
                Path(td), extra_body=f"Run from {win_path} before continuing.\n"
            )
            proc = run_cli("--json", skill_dir)
            self.assertEqual(proc.returncode, 1)
            payload = json.loads(proc.stdout)
            self.assertIn("ABSOLUTE_LOCAL_PATH", rule_ids(payload))

    def test_secret_detected_without_plaintext_echo(self):
        with tempfile.TemporaryDirectory() as td:
            fake_key = "sk-" + "a" * 24
            fake_gh = "gh" + "p_" + "B" * 24
            skill_dir = write_skill(
                Path(td),
                extra_body=f'api_key = "{fake_key}"\ntoken = "{fake_gh}"\n',
            )
            (skill_dir / "scripts").mkdir()
            (skill_dir / "scripts" / "helper.py").write_text(
                f'KEY = "{fake_key}"\n', encoding="utf-8"
            )
            for args in [(), ("--json",)]:
                proc = run_cli(*args, skill_dir)
                self.assertEqual(proc.returncode, 1)
                combined = proc.stdout + proc.stderr
                self.assertNotIn(fake_key, combined)
                self.assertNotIn(fake_gh, combined)

            payload = json.loads(proc.stdout)
            self.assertIn("SECRET_LITERAL", payload["summary"]["by_rule"])
            self.assertEqual(payload["summary"]["by_rule"]["SECRET_LITERAL"], 3)
            expected_fp = hashlib.sha256(fake_key.encode("utf-8")).hexdigest()[:12]
            self.assertIn(expected_fp, proc.stdout)

    def test_python_and_json_syntax_checks_offline(self):
        with tempfile.TemporaryDirectory() as td:
            skill_dir = write_skill(Path(td))
            (skill_dir / "scripts").mkdir()
            (skill_dir / "scripts" / "broken.py").write_text(
                "def broken(:\n    pass\n", encoding="utf-8"
            )
            (skill_dir / "broken.json").write_text('{"a": }\n', encoding="utf-8")
            proc = run_cli("--json", skill_dir)
            self.assertEqual(proc.returncode, 1)
            payload = json.loads(proc.stdout)
            ids = rule_ids(payload)
            self.assertIn("PYTHON_SYNTAX", ids)
            self.assertIn("JSON_SYNTAX", ids)
            self.assertFalse((skill_dir / "scripts" / "__pycache__").exists())

    def test_parent_scan_json_schema_and_hidden_skip(self):
        with tempfile.TemporaryDirectory() as td:
            parent = Path(td) / "skills"
            parent.mkdir()
            write_skill(parent, "good-one")
            bad = write_skill(parent, "bad-one", description=None)
            hidden = parent / ".hidden-skill"
            hidden.mkdir()
            (hidden / "SKILL.md").write_text("no frontmatter\n", encoding="utf-8")
            (parent / "plain-file.txt").write_text("ignore me\n", encoding="utf-8")

            proc = run_cli("--scan", "--json", parent)
            self.assertEqual(proc.returncode, 1)
            payload = json.loads(proc.stdout)
            self.assertEqual(set(payload), {"ok", "strict", "summary", "input_errors", "skills"})
            self.assertEqual(payload["summary"]["skills"], 2)
            self.assertEqual(payload["summary"]["errors"], 1)
            self.assertFalse(payload["ok"])
            self.assertEqual(payload["input_errors"], [])
            self.assertEqual(
                {Path(s["path"]).name for s in payload["skills"]},
                {"good-one", "bad-one"},
            )
            for finding in payload["skills"][1]["findings"]:
                self.assertEqual(
                    set(finding), {"rule_id", "severity", "file", "line", "message"}
                )
            self.assertTrue((bad / "SKILL.md").is_file())

    def test_unicode_and_space_paths(self):
        with tempfile.TemporaryDirectory() as td:
            parent = Path(td) / "中文 目录" / "space parent"
            parent.mkdir(parents=True)
            skill_dir = write_skill(parent, "zh-path-skill")
            proc = run_cli("--json", skill_dir)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            payload = json.loads(proc.stdout)
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["skills"][0]["path"], str(skill_dir.resolve()))

            scan_proc = run_cli("--scan", "--json", parent)
            self.assertEqual(scan_proc.returncode, 0, scan_proc.stdout)
            self.assertEqual(json.loads(scan_proc.stdout)["summary"]["skills"], 1)

            human_proc = run_cli(skill_dir)
            self.assertEqual(human_proc.returncode, 0, human_proc.stdout)
            self.assertIn("Summary:", human_proc.stdout)

    def test_nonexistent_input_exit_code_2(self):
        with tempfile.TemporaryDirectory() as td:
            missing = Path(td) / "does-not-exist"
            proc = run_cli("--json", missing)
            self.assertEqual(proc.returncode, 2)
            payload = json.loads(proc.stdout)
            self.assertFalse(payload["ok"])
            self.assertEqual(len(payload["input_errors"]), 1)

    def test_crlf_and_block_scalar_description_supported(self):
        with tempfile.TemporaryDirectory() as td:
            skill_dir = Path(td) / "crlf-skill"
            skill_dir.mkdir()
            raw = (
                "---\r\n"
                'name: "crlf-skill"\r\n'
                "description: >-\r\n"
                "  A folded description\r\n"
                "  across two lines.\r\n"
                "---\r\n\r\n# CRLF\r\n"
            )
            (skill_dir / "SKILL.md").write_bytes(raw.encode("utf-8"))
            fields, err = skill_static_audit.parse_frontmatter(
                (skill_dir / "SKILL.md").read_text(encoding="utf-8").replace("\r\n", "\n")
            )
            self.assertIsNone(err)
            self.assertEqual(fields["name"][0], "crlf-skill")
            proc = run_cli("--json", skill_dir)
            self.assertEqual(proc.returncode, 0, proc.stdout)
            self.assertTrue(json.loads(proc.stdout)["ok"])


if __name__ == "__main__":
    unittest.main()
