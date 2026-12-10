// node sheet.js <prefix> <w> <h> <cols> t1,t2,... : a contact sheet of <prefix>-<t>.png
const { chromium } = require('playwright-core');
(async () => { const [,, pre, w, h, cols, ts] = process.argv; const T = ts.split(',');
const b = await chromium.launch({ executablePath: process.env.HOME + '/Library/Caches/ms-playwright/chromium-1254/chrome-mac-arm64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing' });
const rows = Math.ceil(T.length / cols); const p = await b.newPage({ viewport: { width: w * cols, height: h * rows } }); await p.goto('file://about:blank');
await p.setContent(`<body style="margin:0;display:grid;grid-template-columns:repeat(${cols},${w}px);background:#000">${T.map(t => `<img src="file://${pre}-${t}.png" style="width:${w}px;height:${h}px">`).join('')}</body>`);
await p.waitForTimeout(600); await p.screenshot({ path: `${pre}-sheet.png` }); await b.close(); })();
