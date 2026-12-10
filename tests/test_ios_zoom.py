"""On an iPhone, tapping a box or picker never leaves the page zoomed in (Rohit, 2026-11-30: "once you click in text box
area becomes weird kinda like zooms in and then I have to zoom out to send"): iOS zooms a page to 16 px when a smaller
box is tapped and never zooms back. The page's own script runs here in node with a stand-in page. CASES.md, "The page:
iPhone never zooms in on a box". Run: .venv/bin/python -m unittest tests.test_ios_zoom -v   (from the claude-agent folder)"""

import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

PAGE = (Path(__file__).resolve().parent.parent / "web" / "app.html").read_text()
SCRIPT = next(s for s in re.findall(r"<script>(.*?)</script>", PAGE, re.S) if "maximum-scale=1" in s)
IPHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_7 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148 Safari/604.1"
IPAD = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 Version/27.0 Safari/605.1.15"
ANDROID = "Mozilla/5.0 (Linux; Android 17; Pixel 11 Pro) AppleWebKit/537.36 Chrome/158.0.0.0 Mobile Safari/537.36"
OPEN = "width=device-width,initial-scale=1,viewport-fit=cover"
SHUT = OPEN + ",maximum-scale=1"


@unittest.skipUnless(shutil.which("node"), "node isn't installed")
class Zoom(unittest.TestCase):
    def run_js(self, ua, touch, steps, platform="iPhone"):
        js = f"""
const on = {{}}, meta = {{content: {json.dumps(OPEN)}}};
const box = {{closest: () => box}}, plain = {{closest: () => null}};
globalThis.document = {{querySelector: () => meta, activeElement: plain}};
Object.defineProperty(globalThis, "navigator", {{value: {{userAgent: {json.dumps(ua)}, maxTouchPoints: {touch}, platform: {json.dumps(platform)}}}, configurable: true}});
globalThis.addEventListener = (k, f) => (on[k] ||= []).push(f);
const fire = (k, t) => (on[k] || []).forEach(f => f({{target: t}})), seen = [], see = () => seen.push(meta.content);
const wait = ms => new Promise(r => setTimeout(r, ms));
{SCRIPT}
(async () => {{ see(); {steps}; console.log(JSON.stringify(seen)); }})();"""
        p = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=20)
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout)

    TAP = ("fire('touchstart', box); see(); document.activeElement = box; fire('focusin', box); fire('touchend', box);"
           "await wait(800); see(); document.activeElement = plain; fire('focusout', box); await wait(800); see()")

    def test_held_while_a_box_is_used_and_lifted_after(self):  # his pinch works again once the keyboard is closed
        self.assertEqual(self.run_js(IPHONE, 5, self.TAP), [OPEN, SHUT, SHUT, OPEN])

    def test_an_ipad_that_says_it_is_a_mac(self):
        self.assertEqual(self.run_js(IPAD, 5, self.TAP, "MacIntel"), [OPEN, SHUT, SHUT, OPEN])

    def test_focus_from_code(self):  # Edit puts your message back in the box
        self.assertEqual(self.run_js(IPHONE, 5, "document.activeElement = box; fire('focusin', box); see()"), [OPEN, SHUT])

    def test_a_scroll_that_began_on_a_box_lifts_it_again(self):
        self.assertEqual(self.run_js(IPHONE, 5, "fire('touchstart', box); fire('touchcancel', box); await wait(800); see()"),
                         [OPEN, OPEN])

    def test_a_tap_elsewhere_changes_nothing(self):
        self.assertEqual(self.run_js(IPHONE, 5, "fire('touchstart', plain); see()"), [OPEN, OPEN])

    def test_android_and_the_mac_never_get_it(self):
        for ua, touch, plat in ((ANDROID, 5, "Linux armv8l"), (ANDROID, 5, "MacIntel"), (IPAD, 0, "MacIntel")):
            self.assertEqual(set(self.run_js(ua, touch, self.TAP, plat)), {OPEN}, (ua, touch))

    def test_the_drafts_pages_comment_box_is_16_px(self):
        src = (Path(__file__).resolve().parent.parent / "drafts.py").read_text()
        self.assertRegex(src, r"textarea\{[^}]*font-size:16px")

    def test_the_page_itself_starts_open(self):
        self.assertIn(f'<meta name="viewport" content="{OPEN}">', PAGE)


if __name__ == "__main__":
    unittest.main()
