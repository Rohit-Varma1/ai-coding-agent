"""Pop-ups close on Back and on a tap anywhere outside (web/app.html POPS, 2026-11-23). Rohit: "back gesture closes
app" with the theme panel open, and "clicking in right pane closes it... but some other areas clicking doesn't close".
The behaviour itself was checked in a browser and on a phone (CASES.md, "The page: pop-ups close on Back and on any tap
outside"); these keep the wiring from being lost in a later edit."""
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
PAGE = (ROOT / "web" / "app.html").read_text()
POPS = PAGE[PAGE.index("const POPS = {"):PAGE.index("// Settings, Usage, Devices, Catch me up and a project's sheet fill")]


class Back(unittest.TestCase):
    def test_a_close_watcher_not_a_history_step(self):
        # the reviews (2026-11-23): a history step of their own raced the chat's and Settings' steps
        self.assertIn("new CloseWatcher()", POPS)
        self.assertIn("cw.destroy()", POPS)
        self.assertNotIn("history.back()", POPS)
        self.assertNotIn("popStep", PAGE)
        body = PAGE[PAGE.index('addEventListener("popstate", () => {'):]
        self.assertTrue(body.splitlines()[1].strip().startswith("if (resetBack()) return;"))

    def test_every_pop_up_counts(self):
        opened = re.search(r"open: \(\) => (.+),\n", POPS).group(1)
        for what in ('$("#themes").hidden', "#cloudpop", "#worksheet", "#rowmenu", "#remmenu"):
            self.assertIn(what, opened)

    def test_the_watcher_follows_what_is_open(self):
        for watched in ("document.body, {childList: true}", '$(".rail-top"), {childList: true}',
                        '$("#themes"), {attributes: true, attributeFilter: ["hidden"]}'):
            self.assertIn(watched, POPS)

    def test_a_layer_with_its_own_back_step_closes_them_first(self):
        self.assertIn("history.pushState = (...a) => { if (POPS.open()) POPS.close(); return push(...a); };", POPS)

    def test_a_page_update_waits_while_one_is_open(self):
        guard = PAGE[PAGE.index("function safeToReload(){"):PAGE.index("function pageCheck(")]
        for what in ('!$("#rowmenu")', '$("#themes").hidden', '!$("#cloudpop")', '!$("#remmenu")', '!$("#worksheet")'):
            self.assertIn(what, guard)


class OutsideTaps(unittest.TestCase):
    def test_a_click_in_a_page_inside_the_page_closes_them(self):
        self.assertIn('if (f?.tagName === "IFRAME" && (f === overFrame || f.matches(":hover")) && POPS.open()) POPS.close();',
                      POPS)

    def test_the_mac_windows_top_band(self):
        self.assertIn("window.aiStripTap = () => { if (POPS.open()) POPS.close(); };", POPS)
        swift = (ROOT / "macwindow" / "AiWindow.swift").read_text()
        self.assertIn('web?.evaluateJavaScript("window.aiStripTap && window.aiStripTap()"', swift)
        self.assertIn("drag.web = web", swift)

    def test_every_full_window_sheet_closes_from_its_sides(self):
        sheets = re.search(r"const SHEETS = \{(.+?)\};", PAGE, re.S).group(1)
        for sid in re.findall(r'<div class="usage[^"]*" id="([a-z]+)"', PAGE):
            self.assertIn(f"{sid}:", sheets, f"#{sid} fills the window like the others")

    def test_only_a_click_that_stayed_on_the_side(self):
        click = PAGE[PAGE.index("let sheetDown = null, sheetUp = null;"):]
        self.assertIn("sheetUp !== s", click)  # a selection dragged into the column doesn't close it
        self.assertIn("> 6) return;", click)
        self.assertIn(">= s.clientWidth) return;  // on its scroll bar", click)


if __name__ == "__main__":
    unittest.main()
