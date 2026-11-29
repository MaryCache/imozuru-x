"""文書と CLI・スキル構造の整合性を確認する契約テスト。"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SKILL_ROOT = REPO_ROOT / "skills" / "imozuru-x"
SCRIPTS_DIR = SKILL_ROOT / "scripts"
X_SEARCH = SCRIPTS_DIR / "x_search.py"
X_VERIFY = SCRIPTS_DIR / "x_verify.py"

SKILL_MD = SKILL_ROOT / "SKILL.md"
REF_STRATEGY = SKILL_ROOT / "references" / "search-strategy.md"
REF_BACKENDS = SKILL_ROOT / "references" / "backends-and-verify.md"
README_JA = REPO_ROOT / "README.md"
README_EN = REPO_ROOT / "README.en.md"

DOC_FILES = (SKILL_MD, REF_STRATEGY, REF_BACKENDS, README_JA, README_EN)
PUBLIC_TEXT_FILES = (
    SKILL_MD,
    REF_STRATEGY,
    REF_BACKENDS,
    README_JA,
    README_EN,
    X_SEARCH,
    X_VERIFY,
    REPO_ROOT / ".claude-plugin" / "plugin.json",
    REPO_ROOT / ".claude-plugin" / "marketplace.json",
)

CODEX_SKILL_MD_MAX_BYTES = 8000
_BIDI_RE = re.compile(r"[\u202a-\u202e\u2066-\u2069\u200b-\u200f\ufeff]")
_LOCAL_HOME_PATH_RE = re.compile(r"(?:/home/[A-Za-z0-9._-]+/|/Users/[A-Za-z0-9._-]+/|[A-Za-z]:\\Users\\)")
_MD_LINK_RE = re.compile(r"\[[^\]]+\]\(([^)#]+)(?:#[^)]*)?\)")
_CLI_INVOCATION_RE = re.compile(
    r"(x_search\.py|x_verify\.py)\s+(check-auth|search|verify|save|check-report)\b([^\n`]*)"
)
_FLAG_RE = re.compile(r"--[a-z][a-z0-9-]*")


def _run_help(script: Path, subcommand: str | None = None) -> str:
    cmd = [sys.executable, str(script)]
    if subcommand is not None:
        cmd.append(subcommand)
    cmd.append("--help")
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", check=True)
    return proc.stdout + proc.stderr


def _collect_broken_links(doc_paths: tuple[Path, ...]) -> list[str]:
    broken: list[str] = []
    for doc in doc_paths:
        text = doc.read_text(encoding="utf-8")
        for target in _MD_LINK_RE.findall(text):
            if target.startswith(("http://", "https://", "mailto:")):
                continue
            resolved = (doc.parent / target).resolve()
            if not resolved.exists():
                broken.append(f"{doc.relative_to(REPO_ROOT)} -> {target}")
            elif not resolved.is_relative_to(REPO_ROOT):
                broken.append(f"{doc.relative_to(REPO_ROOT)} -> {target} (outside repo)")
    return broken


def _collect_cli_mismatches(doc_paths: tuple[Path, ...]) -> list[str]:
    help_cache: dict[tuple[str, str], str] = {
        ("x_search.py", "check-auth"): _run_help(X_SEARCH, "check-auth"),
        ("x_search.py", "search"): _run_help(X_SEARCH, "search"),
        ("x_verify.py", "verify"): _run_help(X_VERIFY, "verify"),
        ("x_verify.py", "save"): _run_help(X_VERIFY, "save"),
        ("x_verify.py", "check-report"): _run_help(X_VERIFY, "check-report"),
    }
    mismatches: list[str] = []
    for doc in doc_paths:
        raw = doc.read_text(encoding="utf-8")
        # バックスラッシュ行継続を 1 行へ結合して複数行コマンドのフラグも検査する。
        joined = re.sub(r"\\\n\s*", " ", raw)
        for script_name, subcmd, rest in _CLI_INVOCATION_RE.findall(joined):
            help_text = help_cache[(script_name, subcmd)]
            for flag in _FLAG_RE.findall(rest):
                if flag not in help_text:
                    mismatches.append(f"{doc.name}: {script_name} {subcmd} unknown flag {flag}")
    return mismatches


def _collect_hygiene_violations(paths: tuple[Path, ...]) -> list[str]:
    violations: list[str] = []
    for path in paths:
        text = path.read_text(encoding="utf-8")
        if _BIDI_RE.search(text):
            violations.append(f"{path.relative_to(REPO_ROOT)}: raw bidi or zero-width control char")
        if _LOCAL_HOME_PATH_RE.search(text):
            violations.append(f"{path.relative_to(REPO_ROOT)}: local user home path")
    return violations


class DocsContractTest(unittest.TestCase):
    """SKILL.md・参照文書・README・設定の整合性を検証する。"""

    def test_skill_md_within_codex_byte_budget(self) -> None:
        size = len(SKILL_MD.read_bytes())
        self.assertGreater(size, 500)
        self.assertLessEqual(size, CODEX_SKILL_MD_MAX_BYTES)

    def test_all_markdown_links_resolve_inside_repo(self) -> None:
        self.assertEqual(_collect_broken_links(DOC_FILES), [])

    def test_documented_cli_flags_match_help(self) -> None:
        self.assertEqual(_collect_cli_mismatches(DOC_FILES), [])

    def test_public_files_have_no_bidi_or_local_home_paths(self) -> None:
        self.assertEqual(_collect_hygiene_violations(PUBLIC_TEXT_FILES), [])

    def test_plugin_and_marketplace_manifests_match(self) -> None:
        plugin = json.loads((REPO_ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
        market = json.loads((REPO_ROOT / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))
        self.assertEqual(plugin["name"], "imozuru-x")
        self.assertIn("./skills/imozuru-x", plugin["skills"])
        self.assertEqual(market["plugins"][0]["name"], "imozuru-x")
        self.assertNotIn("version", market["plugins"][0])


if __name__ == "__main__":
    unittest.main()
