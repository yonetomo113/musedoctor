"""Tests for the musedoctor 2.0.0 changes: the rename, the
reference-hygiene checks (general broken links, index drift,
orphan detail files), the Claude Code memory layout, and the
HTML widget report.

The rename contract under test: user-facing names say musedoctor,
but every on-disk data format string (the reference and block ID
markers, the plan's "tool" field, the lock and history file
names) still says memory-doctor, so memories maintained with
1.x keep working unchanged.
"""

import contextlib
import importlib.util
import io
import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path


MODULE_PATH = Path(__file__).resolve().parents[1] / "memory_doctor.py"
SPEC = importlib.util.spec_from_file_location("memory_doctor", MODULE_PATH)
assert SPEC is not None and SPEC.loader is not None
memory_doctor = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = memory_doctor
SPEC.loader.exec_module(memory_doctor)

TODAY = date(2026, 12, 20)


class RenameTests(unittest.TestCase):
    def test_tool_identity(self):
        self.assertEqual(memory_doctor.TOOL_VERSION, "2.0.0")
        self.assertEqual(
            memory_doctor.UPDATE_REPO, "yonetomo113/musedoctor"
        )

    def test_version_flag_names_musedoctor(self):
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            with self.assertRaises(SystemExit) as caught:
                memory_doctor.main(["--version"])
        self.assertEqual(caught.exception.code, 0)
        self.assertIn("musedoctor 2.0.0", buffer.getvalue())

    def test_data_format_strings_keep_the_old_name(self):
        # Memories and plans written by 1.x must stay readable:
        # these strings are data formats, not branding.
        self.assertEqual(memory_doctor.REF_MARKER, "memory-doctor-ref:")
        self.assertEqual(memory_doctor.ID_MARKER, "memory-doctor-id:")
        self.assertEqual(
            memory_doctor.REHASH_HISTORY_NAME,
            ".memory-doctor-rehash-history.json",
        )


class LinkExtractionTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_kinds_and_exclusions(self):
        source = self.root / "MEMORY.md"
        text = (
            "# MEMORY\n"
            "- [doc](docs/guide.md) and [[project-notes]]\n"
            "- path ~/notes/todo.md and plain sub/plan.md here\n"
            "- [web](https://example.com/x.md) [anchor](#part) "
            "[mail](mailto:a@example.com)\n"
            "```\n"
            "- [fenced](should-not-appear.md)\n"
            "```\n"
            "- again [doc](docs/guide.md)\n"
        )
        mentions = memory_doctor.extract_link_mentions(text, source)
        pairs = {(m.kind, m.target) for m in mentions}
        self.assertIn(("markdown", "docs/guide.md"), pairs)
        self.assertIn(("wiki", "project-notes"), pairs)
        self.assertIn(("path", "~/notes/todo.md"), pairs)
        self.assertIn(("path", "sub/plan.md"), pairs)
        # URLs, pure anchors and mailto links are not references.
        self.assertFalse(any("example.com" in t for _, t in pairs))
        self.assertFalse(any(t.startswith("#") for _, t in pairs))
        self.assertFalse(any("mailto" in t for _, t in pairs))
        # Fenced code is not scanned; duplicates collapse.
        self.assertFalse(any("should-not-appear" in t for _, t in pairs))
        self.assertEqual(
            len([m for m in mentions if m.target == "docs/guide.md"]), 1
        )

    def test_home_path_is_not_rematched_as_absolute(self):
        # The relative-path pattern must not re-match the tail of
        # a ~/ path ("/workspace/x.md" rooted at the filesystem
        # root) as a second, broken reference.
        source = self.root / "MEMORY.md"
        mentions = memory_doctor.extract_link_mentions(
            "- see ~/workspace/some-detail.md for details\n", source
        )
        self.assertEqual(len(mentions), 1)
        self.assertEqual(mentions[0].target, "~/workspace/some-detail.md")
        self.assertEqual(
            mentions[0].resolved,
            Path.home() / "workspace" / "some-detail.md",
        )

    def test_broken_link_details(self):
        (self.root / "real.md").write_text("x", encoding="utf-8")
        source = self.root / "MEMORY.md"
        text = (
            "- [ok](real.md)\n"
            "- [gone](missing.md)\n"
            "- [home](~/musedoctor-v2-no-such-file.md)\n"
        )
        details = memory_doctor.broken_link_details(text, source)
        joined = "\n".join(details)
        self.assertIn("missing.md", joined)
        self.assertIn("musedoctor-v2-no-such-file.md", joined)
        self.assertNotIn("real.md", joined)
        self.assertEqual(len(details), 2)


class IndexDriftTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        for name in ("a.md", "b.md", "c.md"):
            (self.root / name).write_text("x", encoding="utf-8")
        self.index = self.root / "INDEX.md"

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_both_directions(self):
        self.index.write_text(
            "# Index\n- [A](a.md)\n- ghost.md\n- [B](b.md)\n",
            encoding="utf-8",
        )
        details = memory_doctor.index_drift_details(self.index)
        joined = "\n".join(details)
        self.assertIn("file not listed in the index: c.md", joined)
        self.assertIn(
            "index entry whose file is missing: ghost.md", joined
        )
        self.assertNotIn("a.md", joined)
        self.assertNotIn("b.md", joined)

    def test_clean_index(self):
        self.index.write_text(
            "# Index\n- [A](a.md)\n- [B](b.md)\n- [C](c.md)\n",
            encoding="utf-8",
        )
        self.assertEqual(memory_doctor.index_drift_details(self.index), [])


class OrphanClassificationTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)

    def tearDown(self):
        self.temp_dir.cleanup()

    def _file(self, name, text="body"):
        path = self.root / name
        path.write_text(text, encoding="utf-8")
        return path

    def test_classification(self):
        orphan_block = self._file(
            "orphan-block.md",
            "# d\n<!-- memory-doctor-id: aaaa -->\nblock\n",
        )
        kept_block = self._file(
            "kept-block.md",
            "# d\n<!-- memory-doctor-id: bbbb -->\nblock\n",
        )
        plain_named = self._file("plain-named.md")
        plain_cross = self._file("plain-cross.md")
        plain_lonely = self._file("plain-lonely.md")
        self._file(
            "indexer.md", "see plain-cross.md for details"
        )
        blocks = {
            orphan_block: {"aaaa"},
            kept_block: {"bbbb"},
            plain_named: set(),
            plain_cross: set(),
            plain_lonely: set(),
        }
        files = [
            orphan_block,
            kept_block,
            plain_named,
            plain_cross,
            plain_lonely,
            self.root / "indexer.md",
        ]
        blocks[self.root / "indexer.md"] = set()
        orphans, unreferenced = memory_doctor.classify_detail_files(
            files,
            blocks,
            recorded_ids=set(),
            referenced_ids={"bbbb"},
            memory_text=(
                "the index mentions plain-named.md and indexer.md here"
            ),
        )
        self.assertEqual(orphans, [orphan_block])
        self.assertEqual(unreferenced, [plain_lonely])


class ReferenceCheckGateTests(unittest.TestCase):
    def test_no_sections_no_results(self):
        # A bare config dict (as pre-2.0 callers pass) must not gain
        # the new checks implicitly.
        results = memory_doctor.run_reference_checks(
            {}, Path("/nonexistent"), Path("/nonexistent/MEMORY.md"),
            None, [], {}, set(), set(),
        )
        self.assertEqual(results, [])

    def test_links_settings_type_errors(self):
        with self.assertRaises(ValueError):
            memory_doctor.links_settings({"links": "yes"})
        with self.assertRaises(ValueError):
            memory_doctor.links_settings(
                {"links": {"general_references": "yes"}}
            )
        self.assertIsNone(memory_doctor.links_settings({}))
        settings = memory_doctor.links_settings({"links": {}})
        self.assertTrue(settings["general_references"])
        self.assertTrue(settings["index_drift"])
        self.assertTrue(settings["orphan_files"])

    def test_check_cli_reports_broken_link(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "MEMORY.md").write_text(
                "# M\n- [gone](missing-doc.md)\n", encoding="utf-8"
            )
            (root / "logs").mkdir()
            config = {
                "memory_file": "MEMORY.md",
                "files": [
                    {
                        "name": "MEMORY.md",
                        "path": "MEMORY.md",
                        "budget_bytes": 100000,
                    }
                ],
                "daily_logs": {"directory": "logs", "glob": "*.md"},
            }
            config_path = root / "config.json"
            config_path.write_text(
                json.dumps(config), encoding="utf-8"
            )
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                code = memory_doctor.main(
                    [
                        "--config",
                        str(config_path),
                        "check",
                        "--json",
                    ]
                )
            payload = json.loads(buffer.getvalue())
            statuses = [
                (r["status"], r.get("details") or [])
                for r in payload["results"]
            ]
            self.assertTrue(
                any(
                    status == "BROKEN_LINK"
                    and any("missing-doc.md" in d for d in details)
                    for status, details in statuses
                )
            )
            self.assertEqual(code, memory_doctor.EXIT_WARNING)


class ClaudeCodeTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.memory_dir = (
            self.root / "projects" / "-tmp-proj" / "memory"
        )
        self.memory_dir.mkdir(parents=True)

    def tearDown(self):
        self.temp_dir.cleanup()

    def _note(self, name, text):
        path = self.memory_dir / name
        path.write_text(text, encoding="utf-8")
        return path

    def test_parse_frontmatter(self):
        data = memory_doctor.parse_frontmatter(
            "---\nname: user-prefs\ndescription: 'Prefs: x'\n"
            "type: user\n---\nbody\n"
        )
        self.assertEqual(data["name"], "user-prefs")
        self.assertEqual(data["description"], "Prefs: x")
        self.assertEqual(data["type"], "user")
        self.assertEqual(memory_doctor.parse_frontmatter("plain\n"), {})

    def test_wiki_link_resolves_by_frontmatter_name(self):
        self._note(
            "MEMORY.md", "# Memory Index\n- [Prefs](pref-file.md)\n"
        )
        self._note(
            "pref-file.md",
            "---\nname: user-prefs\n---\nbody\n",
        )
        scan = memory_doctor.scan_claude_code_memory(self.memory_dir)
        mentions = memory_doctor.extract_link_mentions(
            "see [[user-prefs]]\n", self.memory_dir / "pref-file.md",
            wiki_names=scan.names,
        )
        self.assertEqual(len(mentions), 1)
        self.assertEqual(
            mentions[0].resolved, self.memory_dir / "pref-file.md"
        )

    def test_full_check_results(self):
        self._note(
            "MEMORY.md",
            "# Memory Index\n"
            "- [Notes](project-notes.md) — x\n"
            "- [Ghost](ghost-note.md) — gone\n",
        )
        self._note(
            "project-notes.md",
            "---\nname: project-notes\n---\n"
            "See [[user-prefs]] and [[missing-note]].\n",
        )
        self._note(
            "user-prefs.md", "---\nname: user-prefs\n---\nbody\n"
        )
        self._note("unnamed.md", "no frontmatter\n")
        config = {
            "claude_code": {
                "projects_dir": "projects",
                "memory_dirs": [],
            }
        }
        results = memory_doctor.claude_code_check_results(
            config, self.root
        )
        by_status = {}
        for result in results:
            by_status.setdefault(result.status, []).append(result)
        self.assertIn("INDEX_DRIFT", by_status)
        self.assertIn("BROKEN_LINK", by_status)
        self.assertIn("NOTICE", by_status)
        drift = "\n".join(
            d for r in by_status["INDEX_DRIFT"] for d in r.details
        )
        self.assertIn("unnamed.md", drift)
        self.assertIn("ghost-note.md", drift)
        broken = "\n".join(
            d for r in by_status["BROKEN_LINK"] for d in r.details
        )
        self.assertIn("missing-note", broken)
        notice = "\n".join(
            d for r in by_status["NOTICE"] for d in r.details
        )
        self.assertIn("unnamed.md", notice)

    def test_clean_directory_is_ok(self):
        self._note("MEMORY.md", "# Memory Index\n- [A](a.md)\n")
        self._note("a.md", "---\nname: a\n---\nbody\n")
        config = {
            "claude_code": {
                "projects_dir": "projects",
                "memory_dirs": [],
            }
        }
        results = memory_doctor.claude_code_check_results(
            config, self.root
        )
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].status, "OK")

    def test_missing_explicit_dir_is_reported(self):
        config = {
            "claude_code": {
                "projects_dir": "projects",
                "memory_dirs": ["no-such/memory"],
            }
        }
        results = memory_doctor.claude_code_check_results(
            config, self.root
        )
        self.assertTrue(
            any(r.status == "MISSING" for r in results)
        )

    def test_claude_code_settings_type_errors(self):
        with self.assertRaises(ValueError):
            memory_doctor.discover_claude_code_memories(
                {"claude_code": {"memory_dirs": "x"}}, self.root
            )
        # No "claude_code" section at all: the checks stay off.
        self.assertEqual(
            memory_doctor.claude_code_check_results({}, self.root), []
        )


def _report_item(item_id, bytes_, latest, locked=False):
    return {
        "item_id": item_id,
        "section": "S",
        "title": item_id,
        "preview": item_id,
        "bytes": bytes_,
        "latest": latest,
        "locked": locked,
        "lock_reason": "protected section" if locked else "",
    }


class WidgetCandidateTests(unittest.TestCase):
    def test_priority_and_ranking(self):
        items = [
            _report_item("locked-old", 500, "2025-01-01", locked=True),
            _report_item("newest", 300, "2026-06-01"),
            _report_item("old-mid", 400, "2025-06-01"),
            _report_item("older-small", 100, "2025-03-01"),
            _report_item("dateless", 200, None),
        ]
        # Budget 1000: locked (500) + dateless counts as newest
        # (200) + newest (300) exactly fill it.
        candidates = memory_doctor.widget_candidates(items, 1000)
        self.assertEqual(
            [c["item_id"] for c in candidates],
            ["older-small", "old-mid"],  # oldest first
        )
        self.assertEqual([c["rank"] for c in candidates], [1, 2])

    def test_locked_never_a_candidate(self):
        items = [_report_item("locked", 5000, "2025-01-01", locked=True)]
        self.assertEqual(memory_doctor.widget_candidates(items, 10), [])


REPORT_MEMORY = """# MEMORY.md

## 絶対ルール
- 守るべきルール (2026-01-05) これは保護セクションの項目です。

## 記録
- 新しい記録 (2026-12-01) 最近の項目です。参照 [gone](missing-report.md) を含みます。
- 古い記録その1 (2025-02-01) 古い項目です。ああああああああああああああああああああああああああああああああああああああああ
- 古い記録その2 (2025-03-01) 古い項目です。いいいいいいいいいいいいいいいいいいいいいいいいいいいいいいいいいいいいい
"""


class ReportTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        (self.root / "MEMORY.md").write_text(
            REPORT_MEMORY, encoding="utf-8"
        )
        (self.root / "overflow").mkdir()
        self.config = {
            "memory_file": "MEMORY.md",
            "overflow_directory": "overflow",
            "overflow_plan": {
                "protected_sections": ["絶対ルール"],
                "exclude_keywords": [],
            },
        }

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_budget_precedence(self):
        self.assertEqual(
            memory_doctor.report_budget(self.config, None), 20000
        )
        configured = dict(self.config, report={"budget_bytes": 9000})
        self.assertEqual(memory_doctor.report_budget(configured, None), 9000)
        self.assertEqual(memory_doctor.report_budget(configured, 1234), 1234)
        with self.assertRaises(ValueError):
            memory_doctor.report_budget(self.config, 0)
        with self.assertRaises(ValueError):
            memory_doctor.report_budget(
                dict(self.config, report={"budget_bytes": "x"}), None
            )

    def test_build_report_data(self):
        data = memory_doctor.build_report_data(
            self.config, self.root, 260, TODAY
        )
        self.assertEqual(data["tool_version"], "2.0.0")
        self.assertEqual(data["default_budget"], 260)
        self.assertEqual(len(data["items"]), 4)
        self.assertTrue(data["items"][0]["locked"])
        self.assertGreaterEqual(data["candidate_count"], 1)
        self.assertTrue(
            any("missing-report.md" in d for d in data["dead_refs"])
        )

    def test_rendered_html_is_self_contained_widget(self):
        html, data = memory_doctor.build_report(
            self.config, self.root, None, TODAY
        )
        self.assertIn("お任せクリア", html)
        self.assertIn("musedoctor_plan.json", html)
        self.assertIn("移す推奨", html)
        self.assertNotIn("http://", html.replace("http://www.w3.org", ""))
        payload = html.split("const DATA = ", 1)[1].split(";", 1)[0]
        embedded = json.loads(payload)
        self.assertEqual(embedded["tool"], "musedoctor")
        self.assertEqual(embedded["total_bytes"], data["total_bytes"])

    def test_report_cli_writes_file(self):
        config_path = self.root / "config.json"
        config_path.write_text(
            json.dumps(self.config, ensure_ascii=False),
            encoding="utf-8",
        )
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = memory_doctor.main(
                [
                    "--config",
                    str(config_path),
                    "--today",
                    "2026-12-20",
                    "report",
                    "--json",
                ]
            )
        payload = json.loads(buffer.getvalue())
        output = Path(payload["output"])
        self.assertTrue(output.is_file())
        self.assertIn("musedoctor-report-2026-12-20.html", output.name)
        self.assertEqual(payload["tool_version"], "2.0.0")
        # The fixture memory is under the default budget but has a
        # broken reference, so the command warns.
        self.assertEqual(code, memory_doctor.EXIT_WARNING)

    def test_report_refuses_to_overwrite_the_memory_file(self):
        config_path = self.root / "config.json"
        config_path.write_text(
            json.dumps(self.config, ensure_ascii=False),
            encoding="utf-8",
        )
        before = (self.root / "MEMORY.md").read_bytes()
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = memory_doctor.main(
                [
                    "--config",
                    str(config_path),
                    "report",
                    "--output",
                    "MEMORY.md",
                ]
            )
        self.assertEqual(code, memory_doctor.EXIT_ABORTED)
        self.assertEqual((self.root / "MEMORY.md").read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
