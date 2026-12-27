"""The same historical evidence must be available in both languages and in the zipapp."""

import json
import unittest
import zipfile
from pathlib import Path

from winharbor import compatibility
from winharbor.common import search_key

ROOT = Path(__file__).resolve().parents[1]


class CompatibilityTests(unittest.TestCase):
    def test_packaged_records_match_the_website(self):
        path = "winharbor/assets/compatibility.json"
        with zipfile.ZipFile(ROOT / "dist/winharbor") as package:
            self.assertEqual(package.read(path), (ROOT / path).read_bytes())
            self.assertEqual(package.read("winharbor/compatibility.py"), (ROOT / "winharbor/compatibility.py").read_bytes())

    def test_tasks_and_translations(self):
        data = json.loads((ROOT / "winharbor/assets/compatibility.json").read_bytes())
        tasks = {"install", "launch", "login", "use", "save", "update"}
        self.assertEqual(set(data["tasks"]), tasks)
        for entry in data["apps"]:
            self.assertTrue(set(entry["results"]) <= tasks)
            for result in entry["results"].values():
                self.assertIn(result["status"], data["statuses"])
                self.assertTrue(result["ja"] and result["en"])
        for language in ("ja", "en"):
            records = compatibility.catalog(language)
            self.assertEqual(len({app["name"] for app in records["apps"]}), len(data["apps"]))
            for app in records["apps"]:
                self.assertTrue(app["name"] and app["environment"])
                self.assertRegex(app["source"], r"^https://github\.com/AtsukiMC/WinHarbor/blob/v[\d.]+/docs/[^/]+\.md\?plain=1#L\d+(-L\d+)?$")
                self.assertEqual(len(app["results"]), len(tasks))
                for result in app["results"]:
                    self.assertTrue(result["label"] and result["task"])
                    if result["status"] != "untested":
                        self.assertTrue(result["note"])

    def test_missing_results_and_failed_launch_are_not_success(self):
        apps = {app["name"]: app for app in compatibility.catalog("en")["apps"]}

        def statuses(name):
            return {result["task"]: result["status"] for result in apps[name]["results"]}

        self.assertEqual(statuses("Discord")["Launch"], "verified")
        self.assertEqual(statuses("Discord")["Sign in"], "untested")
        self.assertEqual(statuses("Claude")["Automatic updates"], "untested")
        self.assertEqual(statuses("LINE")["Launch"], "failed")
        self.assertEqual(statuses("VLC")["Basic tasks"], "partial")
        self.assertEqual(statuses("Xbox PC / PC Game Pass")["Launch"], "unsupported")
        self.assertEqual(statuses("LibreOffice")["Save or export"], "verified")
        self.assertIn("サクラエディタ", apps["Sakura Editor"]["keywords"])

    def test_search_matches_tested_extensions_with_or_without_dot(self):
        for language in ("ja", "en"):
            apps = compatibility.catalog(language)["apps"]
            for extension, name in (("pdf", "SumatraPDF"), ("xlsx", "LibreOffice")):
                with self.subTest(language=language, extension=extension):
                    plain, dotted = (
                        [app["name"] for app in apps if term in search_key(app["keywords"])]
                        for term in (extension, f".{extension}")
                    )
                    self.assertIn(name, plain)
                    self.assertEqual(dotted, plain)

    def test_windows_games_have_separate_historical_records(self):
        data = json.loads((ROOT / "winharbor/assets/compatibility.json").read_bytes())
        for language in ("ja", "en"):
            apps = compatibility.catalog(language)["apps"]
            by_name = {app["name"]: app for app in apps}
            for name, version, saved in (
                ("SuperTux", "0.7.0.1", "untested"),
                ("OpenTTD", "15.3", "verified"),
            ):
                with self.subTest(language=language, name=name):
                    app = by_name[name]
                    self.assertEqual(app["version"], version)
                    self.assertIn(search_key(name), search_key(app["keywords"]))
                    self.assertTrue(app["source"].endswith("#L785-L787"))
                    statuses = {result["task"]: result["status"] for result in app["results"]}
                    for task, expected in (
                        ("launch", "verified"), ("use", "verified"), ("save", saved),
                        ("login", "untested"), ("update", "untested"),
                    ):
                        self.assertEqual(statuses[data["tasks"][task][language]], expected)
            self.assertIn("Heroic", by_name)
