# Tools for making and checking a moving theme

A moving theme is a Ghostty theme file plus a shader in `~/.config/ghostty/{themes,shaders}`. These are the tools the
2026-11-17 themes (Ice Cavern, Liquid Chrome, Moon Dunes: their sources are the `*.body.glsl` here) were made and
checked with; the 2026-11-22 themes (Night City, Lumen Falls, Light Meadow) have their sources here too. So do the 2026-12-05 ones (Neon Rain, Veil, Glowwood, Afterglow, Starfall): their `scene()` gives the colour wanted on the page at his Brightness, and `mainImage` takes the page's lift back out (`LIFT`, 0.65 * (tone - bg) / 2.4 for that theme's background), so dark parts stay dark. They need `npm i playwright-core pngjs` in this folder and Playwright's Chrome. CASES.md, "Clear scene on
moving themes", lists what a new theme must pass.

- `build.sh name "// comment" "r, g, b"`: joins `common.glsl` and `name.body.glsl` into `name.glsl`. The r, g, b must be
  the theme file's background exactly.
- `render.js shader.glsl bghex out t1,t2,...`: draws it as the page does with Clear scene at his Brightness (65%), phone
  size (or `W=1440 H=860`), and prints the average brightness. Molten Opal reads 0.28 here, Afterhours 0.22.
- `sheet.js prefix w h cols t1,t2,...`: a contact sheet of those renders, to see the whole hour at once.
- `perf.js shader.glsl bghex x 1`: milliseconds a frame on the Mac's GPU. Compare with Molten Opal (2.1) and Fireworks
  (3.4): the phone's GPU is much weaker, so a theme several times dearer than those will stutter there.
- `meandiff.js a.png b.png`: how much the picture changes between two renders a second apart (Molten Opal 17).
- `blockcmp.js a.png b.png`: the worst 16-pixel block between two renders. For the hourly wrap compare 3599.95 with 0,
  against the steps just before and after it in the same view (another moment's steps can differ by 3x).
- `pageshots.js W H clear tag` (THEMES=a,b): the live page with each theme picked, the chats list and a chat.
- `audit.js "Theme" ...`: every piece of text on the list and in a chat, measured against what is behind it. The
  browser is in light mode unless `SCHEME=dark`: his devices are dark, so run both.
