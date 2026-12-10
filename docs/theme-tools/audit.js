// node audit.js <theme> ... : every piece of text on the chats list and in a chat, phone size, Clear scene, his settings.
// The scene is held still (Motion 0), then each word is measured as drawn against the same spot with the letters hidden
// (their dark edge kept): WCAG contrast, the worst ones listed.
const { chromium } = require('playwright-core'); const fs = require('fs'); const { PNG } = require('pngjs');
const token = fs.readFileSync(process.env.HOME + '/.config/claude-agent/remote-token', 'utf8').trim();
const lin = x => { x /= 255; return x <= .04045 ? x / 12.92 : ((x + .055) / 1.055) ** 2.4; };
const L = (r, g, b) => .2126 * lin(r) + .7152 * lin(g) + .0722 * lin(b);
(async () => { const b = await chromium.launch({ executablePath: process.env.HOME + '/Library/Caches/ms-playwright/chromium-1254/chrome-mac-arm64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing', args: ['--use-angle=metal', '--enable-gpu'] });
for (const th of process.argv.slice(2)) {
  const ctx = await b.newContext({ viewport: { width: 412, height: 915 }, deviceScaleFactor: 2, isMobile: true, hasTouch: true, colorScheme: process.env.SCHEME || 'light' });
  await ctx.addInitScript(([t]) => { localStorage.setItem('ai.theme', t); localStorage.setItem('ai.themeClear', '1'); localStorage.setItem('ai.themeBright', '0.65'); localStorage.setItem('ai.themeReadable', '0.05');
    localStorage.setItem('ai.themeMotion', JSON.stringify({ [t]: 0 })); }, [th]);
  const p = await ctx.newPage(); await p.goto(`http://127.0.0.1:47615/?t=${token}`); await p.waitForTimeout(3500);
  for (const screen of ['list', 'chat']) {
    if (screen === 'chat') { await p.click('.chat >> nth=1'); await p.waitForTimeout(3000); }
    await p.addStyleTag({ content: '*{animation:none !important;transition:none !important;caret-color:transparent !important}' }); await p.waitForTimeout(300);
    const boxes = await p.evaluate(() => { const out = []; const w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
      for (let n; (n = w.nextNode());) { if (!n.nodeValue.trim()) continue; const r = document.createRange(); r.selectNodeContents(n);
        for (const q of r.getClientRects()) { if (q.width < 6 || q.height < 6 || q.bottom < 0 || q.top > innerHeight || q.right < 0 || q.left > innerWidth) continue;
          const el = n.parentElement, cs = getComputedStyle(el); if (cs.visibility === 'hidden' || +cs.opacity === 0) continue;
          const top = document.elementFromPoint(q.left + q.width / 2, q.top + q.height / 2); if (!top || !(top === el || el.contains(top) || top.contains(el))) continue;
          out.push({ x: q.left, y: q.top, w: q.width, h: q.height, text: n.nodeValue.trim().slice(0, 28), cls: (el.className || el.tagName).toString().slice(0, 24) }); } }
      return out; });
    const A = PNG.sync.read(await p.screenshot());
    const st = await p.addStyleTag({ content: '*{-webkit-text-fill-color:transparent !important}' }); await p.waitForTimeout(250);
    const B = PNG.sync.read(await p.screenshot()); await st.evaluate(e => e.remove());
    const res = [];
    for (const bx of boxes) { const x0 = Math.max(0, Math.floor(bx.x * 2)), y0 = Math.max(0, Math.floor(bx.y * 2)), x1 = Math.min(A.width, Math.ceil((bx.x + bx.w) * 2)), y1 = Math.min(A.height, Math.ceil((bx.y + bx.h) * 2));
      const px = []; for (let y = y0; y < y1; y++) for (let x = x0; x < x1; x++) { const i = (y * A.width + x) * 4;
        const d = Math.abs(A.data[i] - B.data[i]) + Math.abs(A.data[i + 1] - B.data[i + 1]) + Math.abs(A.data[i + 2] - B.data[i + 2]); if (d > 24) px.push([d, i]); }
      if (px.length < 12) continue;
      px.sort((a, c) => c[0] - a[0]); const core = px.slice(0, Math.max(6, px.length * .3 | 0));   // the letters' solid middles, not their soft edges
      let la = 0, lb = 0; for (const [, i] of core) { la += L(A.data[i], A.data[i + 1], A.data[i + 2]); lb += L(B.data[i], B.data[i + 1], B.data[i + 2]); }
      la /= core.length; lb /= core.length; res.push({ ratio: (Math.max(la, lb) + .05) / (Math.min(la, lb) + .05), ...bx }); }
    res.sort((a, c) => a.ratio - c.ratio);
    const under = res.filter(r => r.ratio < 7);
    console.log(`${th} / ${screen}: ${res.length} pieces of text, lowest ${res[0].ratio.toFixed(1)}:1, under 7:1: ${under.length}`);
    for (const r of under.slice(0, 8)) console.log(`   ${r.ratio.toFixed(1)}:1  "${r.text}"  .${r.cls}`);
  }
  await ctx.close(); }
await b.close(); })().catch(e => { console.error(e); process.exit(1); });
