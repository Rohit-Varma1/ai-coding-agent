// node pageshots.js <W> <H> <clear 0|1> <tag> : the live page with each new theme picked; chats list, a chat, the theme panel
const { chromium } = require('playwright-core'); const fs = require('fs');
const token = fs.readFileSync(process.env.HOME + '/.config/claude-agent/remote-token', 'utf8').trim();
const [,, W, H, clear, tag] = process.argv; const phone = +W < 600;
(async () => { const b = await chromium.launch({ executablePath: process.env.HOME + '/Library/Caches/ms-playwright/chromium-1254/chrome-mac-arm64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing', args: ['--use-angle=metal', '--enable-gpu'] });
for (const th of (process.env.THEMES || 'Ice Cavern,Liquid Chrome,Moon Dunes').split(',')) {
  const ctx = await b.newContext({ viewport: { width: +W, height: +H }, deviceScaleFactor: 2, isMobile: phone, hasTouch: phone });
  await ctx.addInitScript(([t, c]) => { localStorage.setItem('ai.theme', t); localStorage.setItem('ai.themeClear', c); localStorage.setItem('ai.themeBright', '0.65'); localStorage.setItem('ai.themeReadable', '0.05'); }, [th, clear]);
  const p = await ctx.newPage(); const errs = [];
  p.on('pageerror', e => errs.push(e.message)); p.on('console', m => { if (m.type() === 'error' || m.type() === 'warning') errs.push(m.text()); });
  await p.goto(`http://127.0.0.1:47615/?t=${token}`); await p.waitForTimeout(3500);
  const n = th.replace(' ', '');
  const info = await p.evaluate(() => ({ cls: document.documentElement.className, moves: localStorage.getItem('ai.themeMoves'), canvas: [document.getElementById('glow').width, document.getElementById('glow').height] }));
  await p.screenshot({ path: `page/${tag}-list-${n}.png` });
  await p.click('.chat >> nth=1').catch(e => errs.push('no chat to click')); await p.waitForTimeout(3000);
  await p.screenshot({ path: `page/${tag}-chat-${n}.png` });
  console.log(th, JSON.stringify({ cls: info.cls, moving: JSON.parse(info.moves || '{}')[th], canvas: info.canvas, errs }));
  await ctx.close(); }
await b.close(); })();
