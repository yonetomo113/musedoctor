"""Tests for the musedoctor 2.1.x-2.2.0 changes: the home-screen
widget commands.

* widget-status writes the memory state as JSON.  The contract
  under test: every number in it is the number `report` computes
  for the same memory and budget (the two commands share
  build_report_data and widget_candidates), and candidate entries
  carry no memory text (no title, no preview) because the JSON is
  meant to be published at a URL.
* widget-script generates the Scriptable (iPhone) script with the
  configured data/signal URLs baked in.  The contract under test:
  both URLs are embedded, the two button actions exist with the
  documented ids ("detail" toggles the in-widget detail view via
  a FileManager state file; "clear" POSTs the clear request),
  and the URL resolution rules (CLI over config, fail-closed on
  wrong types and non-URL values, data URL required) hold.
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
UPDATED = "2026-12-20T14:00:00+09:00"

WIDGET_MEMORY = """# MEMORY.md

## 絶対ルール
- 守るべきルール (2026-01-05) これは保護セクションの項目です。

## 記録
- 新しい記録 (2026-12-01) 最近の項目です。参照 [gone](missing-widget.md) を含みます。
- 古い記録その1 (2025-02-01) 古い項目です。ああああああああああああああああああああああああああああああああああああああああ
- 古い記録その2 (2025-03-01) 古い項目です。いいいいいいいいいいいいいいいいいいいいいいいいいいいいいいいいいいいいい
"""


class WidgetFixture(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        (self.root / "MEMORY.md").write_text(
            WIDGET_MEMORY, encoding="utf-8"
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

    def write_config(self, extra=None):
        config = dict(self.config)
        if extra:
            config.update(extra)
        config_path = self.root / "config.json"
        config_path.write_text(
            json.dumps(config, ensure_ascii=False), encoding="utf-8"
        )
        return config_path


class WidgetStatusTests(WidgetFixture):
    def test_version_is_2_1_0(self):
        self.assertEqual(memory_doctor.TOOL_VERSION, "2.2.1")

    def test_status_shape(self):
        status = memory_doctor.build_widget_status(
            self.config, self.root, None, TODAY, UPDATED
        )
        self.assertEqual(status["tool"], "musedoctor")
        self.assertEqual(status["version"], "2.2.1")
        self.assertEqual(status["tool_version"], "2.2.1")
        text = (self.root / "MEMORY.md").read_text(encoding="utf-8")
        self.assertEqual(
            status["total_bytes"], memory_doctor.byte_len(text)
        )
        self.assertEqual(status["budget_bytes"], 20000)
        self.assertEqual(
            status["percent"],
            int(status["total_bytes"] * 100 / 20000 + 0.5),
        )
        candidates = status["candidates"]
        self.assertEqual(candidates["count"], len(candidates["items"]))
        self.assertEqual(
            status["candidate_bytes"],
            sum(item["bytes"] for item in candidates["items"]),
        )
        # The status JSON is published at a URL: candidate entries
        # carry aggregate fields only, never memory text.
        for item in candidates["items"]:
            self.assertEqual(
                set(item), {"rank", "section", "bytes", "latest"}
            )
        self.assertEqual(status["dead_refs"], 1)
        self.assertIsInstance(status["orphans"], int)
        self.assertEqual(status["updated"], UPDATED)

    def test_status_matches_report_numbers(self):
        status = memory_doctor.build_widget_status(
            self.config, self.root, 260, TODAY, UPDATED
        )
        data = memory_doctor.build_report_data(
            self.config, self.root, 260, TODAY
        )
        self.assertEqual(status["total_bytes"], data["total_bytes"])
        self.assertEqual(status["budget_bytes"], data["default_budget"])
        self.assertEqual(
            status["candidates"]["count"], data["candidate_count"]
        )
        self.assertEqual(
            status["candidate_bytes"], data["candidate_bytes"]
        )
        self.assertEqual(status["dead_refs"], len(data["dead_refs"]))
        self.assertEqual(status["orphans"], data["orphan_count"])
        expected = memory_doctor.widget_candidates(
            data["items"], data["default_budget"]
        )
        self.assertEqual(
            [
                (c["rank"], c["section"], c["bytes"], c["latest"])
                for c in status["candidates"]["items"]
            ],
            [
                (c["rank"], c["section"], c["bytes"], c["latest"])
                for c in expected
            ],
        )

    def test_status_budget_resolution_matches_report(self):
        # report.budget_bytes in the configuration is honored...
        configured = dict(self.config, report={"budget_bytes": 9000})
        status = memory_doctor.build_widget_status(
            configured, self.root, None, TODAY, UPDATED
        )
        self.assertEqual(status["budget_bytes"], 9000)
        # ...and --budget wins over it, exactly as in report.
        status = memory_doctor.build_widget_status(
            configured, self.root, 1234, TODAY, UPDATED
        )
        self.assertEqual(status["budget_bytes"], 1234)
        with self.assertRaises(ValueError):
            memory_doctor.build_widget_status(
                self.config, self.root, 0, TODAY, UPDATED
            )

    def test_status_cli_stdout_is_json(self):
        config_path = self.write_config()
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = memory_doctor.main(
                [
                    "--config",
                    str(config_path),
                    "--today",
                    "2026-12-20",
                    "widget-status",
                ]
            )
        payload = json.loads(buffer.getvalue())
        self.assertEqual(payload["tool"], "musedoctor")
        self.assertEqual(payload["version"], "2.2.1")
        self.assertIn("T", payload["updated"])
        # The fixture memory has a broken reference, so the
        # command warns, like report does.
        self.assertEqual(code, memory_doctor.EXIT_WARNING)

    def test_status_cli_writes_file(self):
        config_path = self.write_config()
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = memory_doctor.main(
                [
                    "--config",
                    str(config_path),
                    "widget-status",
                    "--output",
                    "status.json",
                ]
            )
        output = self.root / "status.json"
        self.assertTrue(output.is_file())
        payload = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(payload["budget_bytes"], 20000)
        self.assertEqual(code, memory_doctor.EXIT_WARNING)

    def test_status_refuses_to_overwrite_the_memory_file(self):
        config_path = self.write_config()
        before = (self.root / "MEMORY.md").read_bytes()
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = memory_doctor.main(
                [
                    "--config",
                    str(config_path),
                    "widget-status",
                    "--output",
                    "MEMORY.md",
                ]
            )
        self.assertEqual(code, memory_doctor.EXIT_ABORTED)
        self.assertEqual((self.root / "MEMORY.md").read_bytes(), before)


class WidgetScriptTests(WidgetFixture):
    def test_settings_from_config_and_cli_precedence(self):
        config = dict(
            self.config,
            widget={
                "data_url": "https://example.com/status.json",
                "signal_url": "https://example.com/signal",
            },
        )
        settings = memory_doctor.widget_settings(config)
        self.assertEqual(
            settings["data_url"], "https://example.com/status.json"
        )
        self.assertEqual(
            settings["signal_url"], "https://example.com/signal"
        )
        settings = memory_doctor.widget_settings(
            config, data_url="https://other.example/s.json"
        )
        self.assertEqual(
            settings["data_url"], "https://other.example/s.json"
        )
        self.assertEqual(
            settings["signal_url"], "https://example.com/signal"
        )

    def test_settings_require_a_data_url(self):
        with self.assertRaises(ValueError):
            memory_doctor.widget_settings(self.config)
        with self.assertRaises(ValueError):
            memory_doctor.widget_settings(
                dict(self.config, widget={"data_url": ""})
            )
        # A signal URL alone does not satisfy the requirement.
        with self.assertRaises(ValueError):
            memory_doctor.widget_settings(
                dict(
                    self.config,
                    widget={"signal_url": "https://example.com/s"},
                )
            )

    def test_settings_reject_bad_values(self):
        with self.assertRaises(ValueError):
            memory_doctor.widget_settings(
                dict(self.config, widget={"data_url": 42})
            )
        with self.assertRaises(ValueError):
            memory_doctor.widget_settings(
                dict(self.config, widget="not-an-object")
            )
        with self.assertRaises(ValueError):
            memory_doctor.widget_settings(
                dict(
                    self.config,
                    widget={"data_url": "ftp://example.com/s.json"},
                )
            )

    def test_script_embeds_urls_buttons_and_state(self):
        script = memory_doctor.render_widget_script(
            "https://example.com/status.json",
            "https://example.com/signal",
        )
        self.assertIn(
            'const DATA_URL = "https://example.com/status.json";',
            script,
        )
        self.assertIn(
            'const SIGNAL_URL = "https://example.com/signal";',
            script,
        )
        self.assertIn("musedoctor 2.2.1", script)
        # The face matches the HTML report: title, meter with the
        # percentage on top, byte counts, and the status band.
        self.assertIn("musedoctor 診断書", script)
        self.assertIn("addProgress", script)
        self.assertIn("メモリ使用量", script)
        self.assertIn("移す候補はありません", script)
        # Both buttons, with the documented action ids.  Since
        # 2.1.1 the buttons are stacks carrying setAction (the
        # stock addButton renders as a blue text link, which
        # clashed with the report design); the tap still arrives
        # as args.widgetAction with the same ids.
        self.assertNotIn("addButton(", script)
        self.assertIn("setAction(title, { id: id })", script)
        self.assertIn('addActionButton(row, "お任せクリア", "clear"', script)
        self.assertIn('"detail", true)', script)
        self.assertIn("args.widgetAction", script)
        # The detail view is a toggle persisted in a state file.
        self.assertIn("FileManager.local()", script)
        self.assertIn("showDetail", script)
        # The clear action POSTs the documented payload shape.
        self.assertIn('request: "clear"', script)
        self.assertIn('req.method = "POST"', script)
        # Fetch failure is an error view, never stale numbers.
        self.assertIn("データを取得できませんでした", script)
        # No template placeholders survive rendering.
        self.assertNotIn("__DATA_URL__", script)
        self.assertNotIn("__SIGNAL_URL__", script)
        self.assertNotIn("__TOOL_VERSION__", script)

    def test_script_fits_the_medium_widget_height(self):
        # 2.1.1: the 2.1.0 face overflowed the medium widget
        # (about 170pt tall) and the title row was clipped at the
        # top edge.  The generated script now pins the compact
        # dimensions: slim widget padding, a 72pt gauge, a 20pt
        # headline number, 30pt button stacks, and a one-line
        # footnote -- about 145pt of content in total.  Since
        # 2.2.0 the gauge and the buttons take their dimensions
        # as parameters (the small face passes smaller ones), so
        # the medium dimensions are pinned at the call sites and
        # the parameter defaults instead of literal Size calls.
        script = memory_doctor.render_widget_script(
            "https://example.com/status.json",
            "https://example.com/signal",
        )
        self.assertIn("setPadding(8, 14, 8, 14)", script)
        self.assertIn("addGauge(row, pct, 72, 16, 8, 30, 8)", script)
        self.assertIn("? dims.width : 158", script)
        self.assertIn("? dims.height : 30", script)
        self.assertIn("Font.boldSystemFont(20)", script)
        self.assertIn("Font.systemFont(9)", script)
        # The oversized 2.1.0 dimensions are gone.
        self.assertNotIn("new Size(100, 100)", script)
        self.assertNotIn("Font.boldSystemFont(24)", script)

    def test_script_with_empty_signal_url(self):
        script = memory_doctor.render_widget_script(
            "https://example.com/status.json", ""
        )
        self.assertIn('const SIGNAL_URL = "";', script)
        # The script still tells the reader the destination is
        # unset instead of pretending the request went out.
        self.assertIn("signal_url", script)

    def test_script_cli_writes_file(self):
        config_path = self.write_config(
            {
                "widget": {
                    "data_url": "https://example.com/status.json",
                    "signal_url": "https://example.com/signal",
                }
            }
        )
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = memory_doctor.main(
                [
                    "--config",
                    str(config_path),
                    "widget-script",
                    "--output",
                    "widget.js",
                ]
            )
        self.assertEqual(code, memory_doctor.EXIT_OK)
        script = (self.root / "widget.js").read_text(encoding="utf-8")
        self.assertIn("https://example.com/status.json", script)
        self.assertIn("setAction", script)
        self.assertIn('"clear"', script)

    def test_script_cli_requires_a_data_url(self):
        config_path = self.write_config()
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = memory_doctor.main(
                ["--config", str(config_path), "widget-script"]
            )
        self.assertEqual(code, memory_doctor.EXIT_ERROR)


class WidgetScriptSmallLayoutTests(WidgetFixture):
    """2.2.0: the small (systemSmall) home-screen layout.

    The owner keeps the widget at the small square size, where
    the medium two-column face was clipped.  The contract under
    test: the generated script branches on config.widgetFamily,
    the small face is a centered single column that fits about
    158x158pt (slim padding, a 60pt gauge, one usage line, the
    status band, two 64x24pt buttons, no footnote), the small
    detail view caps the candidate list at three, and the
    button actions keep the same ids and meanings as the medium
    face (only the drawing branches).
    """

    def render(self):
        return memory_doctor.render_widget_script(
            "https://example.com/status.json",
            "https://example.com/signal",
        )

    @staticmethod
    def section(script, start_marker, end_marker):
        start = script.index(start_marker)
        end = script.index(end_marker, start)
        return script[start:end]

    def test_script_branches_on_widget_family(self):
        script = self.render()
        self.assertIn(
            'const isSmall = config.widgetFamily === "small" || config.widgetFamily === "systemSmall";',
            script,
        )
        self.assertIn("function buildFaceSmall", script)
        self.assertIn("function buildDetailSmall", script)
        self.assertIn(
            "if (isSmall) buildFaceSmall(widget, data, state);", script
        )
        self.assertIn(
            "if (isSmall) buildDetailSmall(widget, data, state);",
            script,
        )
        # The medium builders stay the default for other sizes.
        self.assertIn("else buildFace(widget, data, state);", script)
        self.assertIn("else buildDetail(widget, data, state);", script)

    def test_small_layout_dimensions(self):
        # Height budget: padding 6 top/bottom leaves about
        # 146pt of room in the 158pt widget; the face stacks
        # title 15 + 3 + gauge 60 + 3 + usage 14 + 3 + band 17
        # + 4 + buttons 24 = about 143pt.
        script = self.render()
        self.assertIn("setPadding(6, 12, 6, 12)", script)
        self.assertIn(
            "addGauge(gaugeRow, percentOf(d), 60, 14, 7, 25, 7)",
            script,
        )
        self.assertIn(
            "const dims = { width: 64, height: 24, fontSize: 10 };",
            script,
        )
        self.assertIn("new Size(64, 24)", script)
        face = self.section(
            script, "function buildFaceSmall", "function buildDetailSmall"
        )
        # One usage line, total against budget, as specified.
        self.assertIn(
            'fmt(d.total_bytes) + " / " + fmt(d.budget_bytes) + " バイト"',
            face,
        )
        self.assertIn("addStatusBand(bandRow, d, 10)", face)
        # The small title is the bare tool name (no version or
        # date line, which the size cannot afford).
        title = self.section(
            script, "function addTitleSmall", "function addButtonsSmall"
        )
        self.assertIn('addText("musedoctor")', title)
        self.assertNotIn("診断書", title)

    def test_small_layout_omits_the_footnote(self):
        script = self.render()
        face = self.section(
            script, "function buildFaceSmall", "function buildDetailSmall"
        )
        self.assertNotIn("addFootnotes", face)
        self.assertNotIn("対象", face)
        detail = self.section(
            script,
            "function buildDetailSmall",
            "// ----- main -----",
        )
        self.assertNotIn("addFootnotes", detail)
        self.assertNotIn("対象", detail)

    def test_small_detail_caps_candidates_and_shrinks_findings(self):
        script = self.render()
        detail = self.section(
            script,
            "function buildDetailSmall",
            "// ----- main -----",
        )
        self.assertIn("items.slice(0, 3)", detail)
        self.assertIn("items.length - 3", detail)
        # Findings shrink to bare counts at this size.
        self.assertIn(
            '"参照切れ " + d.dead_refs + " 件 ／ 孤児 " + d.orphans + " 件"',
            detail,
        )

    def test_small_buttons_keep_the_action_contract(self):
        script = self.render()
        buttons = self.section(
            script, "function addButtonsSmall", "function buildFaceSmall"
        )
        # Same stacks-plus-setAction construction and the same
        # ids as the medium face; the clear button exists only
        # when candidates exist, a disabled band otherwise.
        self.assertIn('"clear", false, dims, labelColor', buttons)
        self.assertIn('"detail", true, dims', buttons)
        self.assertIn("new Size(64, 24)", buttons)
        # The small face has no footnote, so the clear-request
        # record and a send error ride on the clear label.
        self.assertIn("依頼済み", buttons)
        self.assertIn("送信エラー", buttons)


if __name__ == "__main__":
    unittest.main()
