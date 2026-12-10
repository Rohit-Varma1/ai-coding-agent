"""The draft board: drafts shown from ai's own server, with Build / Maybe / Skip and a comment on each (2026-11-20).

Jobs kept making their own preview servers (71 hand-made serve.py files in GestureControl in three weeks, 17 leftover
preview services running on the Mac), and the links died: "you stopped the preview server so I can't verify against
draft", "I don't see any link", "yes I did mark… I am not redoing or marking". Now a job calls show_drafts with the
folder its drafts are in and one entry per draft; ai copies the folder (so it outlives the job and its clean-up),
serves it at /d/<board> through ai's own signed-in server (the Mac, Tailscale, the phone, ai cloud), and the chat
shows a 🎨 card. On the board each draft has Build / Maybe / Skip and a comment; his marks are saved as he taps (a
reload keeps them), and Send picks posts them to the chat as his message.

runs/boards/<id>.json: {"id", "title", "chat", "folder", "root", "items": [{"name", "file", "note"}],
"picks": {name: {"verdict", "comment"}}, "sent": time}; runs/boards/<id>/ holds the copy.
"""

from __future__ import annotations

import hashlib
import json
import mimetypes
import re
import shutil
import time
from pathlib import Path

TOOL = "show_drafts"
CLAUDE_TOOL = "mcp__ai__" + TOOL
MAX_COPY = 300 * 1024 * 1024  # bytes: a bigger folder is served where it is instead of copied
MAX_ITEMS = 24
VERDICTS = ("build", "maybe", "skip")
MADE_RE = re.compile(r"^Board ready: (\S+) \(board ([0-9a-f]{16}), (\d+) drafts?\)")

DESCRIPTION = (
    "Show Rohit drafts to judge (looks, animations, layouts, any options he picks between) on ai's draft board, instead "
    "of starting your own preview server. Put the drafts in one folder (HTML pages that run on their own, pictures or "
    "videos; HTML may load files beside it), then call this once with that folder and one entry per draft. Each draft "
    "runs sealed off in a frame (no site of its own): load pictures with crossOrigin='anonymous' if you draw them with "
    "WebGL or read a canvas, and don't rely on localStorage or cookies. ai copies "
    "the folder, serves it from its own server (it works on his phone and stays up after your run ends) and shows him "
    "a card; on the board he marks each draft Build, Maybe or Skip with a comment, and his picks come back to this chat "
    "as his message. Make drafts interactive where it helps (touch, sliders), with motion paused by default. After "
    "calling it, end your turn with a short note on what to look at; don't also ask a question card about the same "
    "drafts.")
SCHEMA = {"type": "object", "properties": {
    "title": {"type": "string", "description": "What these drafts are, a few words: \"Unlock looks, round 3\"."},
    "folder": {"type": "string", "description": "The folder the drafts are in (absolute, or relative to the project)."},
    "drafts": {"type": "array", "minItems": 1, "maxItems": MAX_ITEMS, "description": "One per draft, in the order to show.",
               "items": {"type": "object", "properties": {
                   "name": {"type": "string", "description": "Its short name: \"Eclipse\"."},
                   "file": {"type": "string", "description": "Its file, relative to the folder: \"eclipse.html\"."},
                   "note": {"type": "string", "description": "One plain line: what it is and how it differs."}},
                   "required": ["name", "file"]}}},
    "required": ["title", "folder", "drafts"]}


def boards_dir(runs: Path) -> Path:
    return runs / "boards"


def _path(runs: Path, bid: str) -> Path:
    return boards_dir(runs) / f"{bid}.json"


def load(runs: Path, bid: str) -> dict | None:
    if not re.fullmatch(r"[0-9a-f]{16}", bid or ""):
        return None
    try:
        return json.loads(_path(runs, bid).read_text())
    except (OSError, ValueError):
        return None


def _size(folder: Path) -> int:
    total = 0
    for p in folder.rglob("*"):
        if p.is_file() and not p.is_symlink():
            total += p.stat().st_size
            if total > MAX_COPY:
                break
    return total


def make(runs: Path, project: Path, chat: str, data: dict, now: float | None = None) -> tuple[bool, str, dict]:
    """show_drafts: (ok, what the job is told, the board)."""
    now = now or time.time()
    title = " ".join(str(data.get("title") or "Drafts").split())[:80]
    folder = Path(str(data.get("folder") or ""))
    folder = (folder if folder.is_absolute() else project / folder).resolve()
    if not folder.is_dir():
        return False, f"There's no folder at {folder}. Put the drafts in one folder and give its path.", {}
    items, missing = [], []
    for d in (data.get("drafts") or [])[:MAX_ITEMS]:
        if isinstance(d, str):  # a plain file name is a draft too (it crashed the tool, 2026-11-21 review)
            d = {"file": d}
        if not isinstance(d, dict):
            continue
        f = str(d.get("file") or "").lstrip("/")
        target = (folder / f).resolve()
        if not f or folder not in target.parents or not target.is_file():
            missing.append(f or "(no file)")
            continue
        items.append({"name": " ".join(str(d.get("name") or Path(f).stem).split())[:40], "file": f,
                      "note": " ".join(str(d.get("note") or "").split())[:240]})
    if missing:
        return False, f"These drafts aren't files inside {folder}: {', '.join(missing)}. Fix the paths and call it again.", {}
    if not items:
        return False, "Give at least one draft.", {}
    bid = hashlib.sha1(f"{chat}|{folder}|{now}".encode()).hexdigest()[:16]
    root = folder
    boards_dir(runs).mkdir(parents=True, exist_ok=True)
    if _size(folder) <= MAX_COPY:  # a copy outlives the job's clean-up and later edits to the folder
        root = boards_dir(runs) / bid
        # never secrets (the files are served to anyone with the board's id) and never a broken link (it failed the copy)
        shutil.copytree(folder, root, symlinks=False, ignore_dangling_symlinks=True,
                        ignore=shutil.ignore_patterns(".git", "node_modules", "*.apk", ".env*", "*.pem", "*.key", "*.jks",
                                                      "*.keystore", "local.properties", "*.p12", "secrets*", "*.token"))
    board = {"id": bid, "title": title, "chat": chat, "folder": str(project), "root": str(root), "items": items,
             "picks": {}, "made": now, "sent": None}
    _path(runs, bid).write_text(json.dumps(board, indent=1))
    url = link(bid)
    return True, (f"Board ready: {url} (board {bid}, {len(items)} draft{'s' if len(items) != 1 else ''}). Rohit sees a card "
                  f"in the chat that opens it; his picks come back as his message. If you give a link, give exactly "
                  f"this one, never another address. End your turn now with a short note "
                  f"on what to look at."), board


def link(bid: str) -> str:
    """The board's full address for a job to give: the https one his phone is signed in on. A job given only /d/<id>
    put the plain http://100.x:47615 address in front, which can't keep a sign-in, and his phone showed "not signed
    in" for every draft (2026-11-21)."""
    try:
        import remote
        import settings
        base = remote.https_url(settings.load()) or ""
    except Exception:  # noqa: BLE001 (no address known: the card still opens it)
        base = ""
    return f"{base}/d/{bid}"


def pick(runs: Path, bid: str, name: str, verdict: str | None = None, comment: str | None = None) -> dict | None:
    """His mark on one draft, saved as he taps (verdict "" clears it)."""
    import safefile
    out = {}

    def change(b):
        if not b or name not in {i["name"] for i in b.get("items", [])}:
            return
        p = b.setdefault("picks", {}).setdefault(name, {"verdict": "", "comment": ""})
        if verdict is not None:
            p["verdict"] = verdict if verdict in VERDICTS else ""
        if comment is not None:
            p["comment"] = " ".join(str(comment).split())[:500]
        out.update(b)
    if not load(runs, bid):
        return None
    safefile.update_json(_path(runs, bid), change, indent=1)
    return out or None


def picks_message(board: dict) -> str:
    """What Send picks posts to the chat, as his message."""
    by = {v: [] for v in VERDICTS}
    unmarked = []
    for it in board["items"]:
        p = board.get("picks", {}).get(it["name"]) or {}
        line = it["name"] + (f" ({p['comment']})" if p.get("comment") else "")
        (by[p["verdict"]] if p.get("verdict") in by else unmarked).append(line)
    parts = [f"My picks from the board «{board['title']}»:"]
    for v, label in (("build", "Build"), ("maybe", "Maybe"), ("skip", "Skip")):
        if by[v]:
            parts.append(f"- {label}: " + "; ".join(by[v]))
    if unmarked:
        parts.append("- Not marked: " + "; ".join(unmarked))
    return "\n".join(parts)


def file_of(runs: Path, bid: str, rel: str) -> Path | None:
    """A file of the board, never outside its folder."""
    b = load(runs, bid)
    if not b:
        return None
    try:  # a NUL or an odd name in the address: not a file (it left an empty reply, 2026-11-21 review)
        root = Path(b["root"]).resolve()
        target = (root / rel.lstrip("/")).resolve()
        return target if (root == target.parent or root in target.parents) and target.is_file() else None
    except (ValueError, OSError):
        return None


# Every draft runs sealed off in its frame (no access to ai's page or sign-in), so the browser gives it no site of its
# own ("null"). Then the board's own pictures count as another site's: a draft that draws them with WebGL or reads a
# canvas failed ("Could not start the draft: The operation is insecure", Safari; Chromium: "The image element contains
# cross-origin data"), and localStorage throws. 2026-11-21: all six drafts of a keyboard-lights board failed so; the
# job had checked them opened on their own, where none of this applies. So each draft page is served with this first:
# pictures and videos from the board's own server are asked for with CORS (the files carry Access-Control-Allow-Origin),
# which the browser trusts, and storage falls back to memory.
SHIM = (
    "<script>/* ai's draft board: runs this draft's pictures and storage inside its sealed frame */(()=>{try{"
    "const here=location.host,same=v=>{try{const u=new URL(v,location.href);return u.host===here&&/^https?:$/.test(u.protocol)}catch(e){return false}};"
    "for(const P of [HTMLImageElement.prototype,HTMLMediaElement.prototype]){const d=Object.getOwnPropertyDescriptor(P,'src');"
    "if(d&&d.set)Object.defineProperty(P,'src',{configurable:true,enumerable:d.enumerable,get:d.get,"
    "set(v){if(this.crossOrigin==null&&same(v))this.crossOrigin='anonymous';d.set.call(this,v)}})}"
    "const tag=e=>{if((e.tagName==='IMG'||e.tagName==='VIDEO'||e.tagName==='AUDIO')&&e.crossOrigin==null&&same(e.getAttribute('src')||''))e.crossOrigin='anonymous'};"
    "new MutationObserver(m=>m.forEach(r=>r.addedNodes.forEach(n=>{if(n.nodeType===1){tag(n);n.querySelectorAll&&n.querySelectorAll('img,video,audio').forEach(tag)}})))"
    ".observe(document.documentElement,{childList:true,subtree:true});"
    "const mem=()=>{const m=new Map();return{get length(){return m.size},key:i=>[...m.keys()][i]??null,getItem:k=>m.has(String(k))?m.get(String(k)):null,"
    "setItem:(k,v)=>{m.set(String(k),String(v))},removeItem:k=>{m.delete(String(k))},clear:()=>m.clear()}};"
    "for(const n of ['localStorage','sessionStorage']){try{window[n].length}catch(e){try{Object.defineProperty(window,n,{value:mem(),configurable:true})}catch(e2){}}}"
    "}catch(e){}})();</script>")


def served(f: Path) -> bytes:
    """A board file as sent: a draft page gets SHIM first, before any of its own scripts."""
    data = f.read_bytes()
    if f.suffix.lower() not in (".html", ".htm"):
        return data
    shim = SHIM.encode()
    m = re.search(rb"<head[^>]*>", data[:4096], re.I)
    if m:
        return data[:m.end()] + shim + data[m.end():]
    m = re.search(rb"<!doctype[^>]*>", data[:1024], re.I)
    return data[:m.end()] + shim + data[m.end():] if m else shim + data


def kind_of(file: str) -> str:
    t = mimetypes.guess_type(file)[0] or ""
    return "image" if t.startswith("image/") else "video" if t.startswith("video/") else "page"


def page(board: dict, token_q: str = "") -> str:
    """The board itself: a self-contained page (ai's dark look), every draft with Build / Maybe / Skip and a comment."""
    data = json.dumps({"board": {k: board[k] for k in ("id", "title", "items", "picks", "sent")},
                       "kinds": {i["name"]: kind_of(i["file"]) for i in board["items"]}, "q": token_q})
    return BOARD_HTML.replace("__DATA__", data.replace("</", "<\\/")).replace("__TITLE__", _esc(board["title"]))


def _esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


BOARD_HTML = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>__TITLE__ · drafts</title>
<style>
:root{--bg:#141621;--card:#1d2030;--line:#2c3046;--text:#ecebf5;--dim:#a9a8bd;--faint:#7c7b92;--teal:#5fd4c4;
  --ok:#7fdc8f;--warn:#f0c46a;--no:#ef8a8a}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:15px/1.45 -apple-system,system-ui,sans-serif}
header{position:sticky;top:0;z-index:5;background:rgba(20,22,33,.92);backdrop-filter:blur(10px);padding:12px 16px;
  border-bottom:1px solid var(--line);display:flex;gap:10px;align-items:center}
header h1{flex:1;margin:0;font-size:17px;font-weight:650;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
header .n{color:var(--faint);font-size:13px;white-space:nowrap}
main{max-width:1180px;margin:0 auto;padding:14px 16px 120px;display:grid;gap:16px;grid-template-columns:repeat(auto-fill,minmax(320px,1fr))}
.d{background:var(--card);border:1px solid var(--line);border-radius:18px;overflow:hidden;display:flex;flex-direction:column}
.d.build{border-color:var(--ok)}.d.maybe{border-color:var(--warn)}.d.skip{opacity:.62}
.view{position:relative;aspect-ratio:9/16;max-height:62vh;background:#0c0d14}
.view iframe,.view img,.view video{position:absolute;inset:0;width:100%;height:100%;border:0;object-fit:contain;background:#0c0d14}
.view .full{position:absolute;right:8px;top:8px;z-index:2;border:0;border-radius:999px;padding:6px 11px;background:rgba(0,0,0,.55);
  color:#fff;font-size:13px}
.meta{padding:11px 13px 0}.meta b{font-size:16px}.meta p{margin:4px 0 0;color:var(--dim);font-size:13.5px}
.acts{display:flex;gap:8px;padding:11px 13px 0}
.acts button{flex:1;border:1px solid var(--line);background:#252940;color:var(--text);border-radius:999px;padding:9px 0;font:inherit;font-size:14px}
.acts button.on[data-v=build]{background:color-mix(in srgb,var(--ok) 30%,#252940);border-color:var(--ok)}
.acts button.on[data-v=maybe]{background:color-mix(in srgb,var(--warn) 28%,#252940);border-color:var(--warn)}
.acts button.on[data-v=skip]{background:color-mix(in srgb,var(--no) 24%,#252940);border-color:var(--no)}
textarea{margin:10px 13px 13px;width:calc(100% - 26px);min-height:44px;resize:vertical;border:1px solid var(--line);border-radius:12px;
  background:#161827;color:var(--text);font:inherit;font-size:16px;padding:8px 10px}
footer{position:fixed;left:0;right:0;bottom:0;padding:12px 16px calc(12px + env(safe-area-inset-bottom));background:rgba(20,22,33,.94);
  border-top:1px solid var(--line);display:flex;gap:12px;align-items:center;justify-content:center}
footer span{color:var(--dim);font-size:13.5px}
footer button{border:0;border-radius:999px;padding:11px 22px;background:var(--teal);color:#06231f;font:600 15px system-ui}
footer button[disabled]{opacity:.5}
.saved{color:var(--faint);font-size:12px;padding:0 13px 10px;margin-top:-6px}
.fs{position:fixed;inset:0;z-index:20;background:#000}.fs iframe,.fs img,.fs video{width:100%;height:100%;border:0;object-fit:contain}
.fs button{position:absolute;right:12px;top:calc(12px + env(safe-area-inset-top));z-index:2;border:0;border-radius:999px;padding:8px 14px;
  background:rgba(0,0,0,.6);color:#fff;font-size:14px}
</style></head><body>
<header><h1>__TITLE__</h1><span class="n" id="count"></span></header>
<main id="m"></main>
<footer><span id="sum"></span><button id="send">Send picks</button></footer>
<script>
const D = __DATA__, B = D.board, q = D.q ? "?" + D.q : "";
const esc = s => String(s).replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const src = it => `/d/${B.id}/f/${it.file.split("/").map(encodeURIComponent).join("/")}`;
function media(it, full){
  const k = D.kinds[it.name];
  if (k === "image") return `<img src="${src(it)}" alt="${esc(it.name)}" loading="lazy">`;
  if (k === "video") return `<video src="${src(it)}" controls playsinline muted loop preload="metadata"></video>`;
  // its own sandbox: a draft's scripts can't reach ai's page or its sign-in (the files are served without it)
  return `<iframe src="${src(it)}" sandbox="allow-scripts allow-pointer-lock" loading="${full ? "eager" : "lazy"}" title="${esc(it.name)}"></iframe>`;
}
function draw(){
  const P = B.picks || {};
  document.getElementById("m").innerHTML = B.items.map(it => { const p = P[it.name] || {};
    return `<section class="d ${esc(p.verdict || "")}" data-n="${esc(it.name)}"><div class="view">${media(it)}<button class="full" data-full>⤢ Full screen</button></div>` +
      `<div class="meta"><b>${esc(it.name)}</b>${it.note ? `<p>${esc(it.note)}</p>` : ""}</div>` +
      `<div class="acts">${["build","maybe","skip"].map(v => `<button data-v="${v}" class="${p.verdict === v ? "on" : ""}">${{build:"Build",maybe:"Maybe",skip:"Skip"}[v]}</button>`).join("")}</div>` +
      `<textarea placeholder="A comment (optional)">${esc(p.comment || "")}</textarea><div class="saved"></div></section>`; }).join("");
  sum();
}
function sum(){
  const P = B.picks || {}, n = v => B.items.filter(i => (P[i.name] || {}).verdict === v).length;
  const marked = n("build") + n("maybe") + n("skip");
  document.getElementById("count").textContent = `${B.items.length} draft${B.items.length === 1 ? "" : "s"}`;
  document.getElementById("sum").textContent = B.sent ? `Sent ${new Date(B.sent * 1000).toLocaleTimeString([], {hour: "numeric", minute: "2-digit"})} · marks still saved` :
    `${n("build")} build · ${n("maybe")} maybe · ${n("skip")} skip · ${B.items.length - marked} not marked`;
  document.getElementById("send").disabled = !marked;
}
async function save(name, body, card){
  const r = await fetch(`/api/board/${B.id}/pick${q}`, {method: "POST", body: JSON.stringify({name, ...body})}).catch(() => null);
  const ok = r && r.ok; if (ok) { const j = await r.json(); B.picks = j.picks || B.picks; }
  const s = card.querySelector(".saved"); s.textContent = ok ? "Saved" : "Not saved: the Mac didn't answer. Try again.";
  if (ok) setTimeout(() => { s.textContent = ""; }, 1500);
  sum();
}
document.addEventListener("click", async e => {
  const card = e.target.closest(".d"), v = e.target.closest("[data-v]");
  if (v && card) { const name = card.dataset.n, cur = (B.picks[name] || {}).verdict;
    const verdict = cur === v.dataset.v ? "" : v.dataset.v;
    card.className = "d " + verdict; card.querySelectorAll("[data-v]").forEach(b => b.classList.toggle("on", b.dataset.v === verdict));
    B.picks[name] = {...(B.picks[name] || {}), verdict}; sum(); save(name, {verdict}, card); return; }
  if (e.target.closest("[data-full]") && card) { const it = B.items.find(i => i.name === card.dataset.n);
    const fs = document.createElement("div"); fs.className = "fs"; fs.innerHTML = media(it, true) + `<button data-close>✕ Close</button>`;
    document.body.appendChild(fs); return; }
  if (e.target.closest("[data-close]")) { e.target.closest(".fs").remove(); return; }
  if (e.target.id === "send") { const b = e.target; b.disabled = true; b.textContent = "Sending…";
    const r = await fetch(`/api/board/${B.id}/send${q}`, {method: "POST", body: "{}"}).catch(() => null);
    const j = r ? await r.json().catch(() => ({})) : {};
    if (r && r.ok) { B.sent = j.sent; b.textContent = "Sent ✓"; } else { b.textContent = "Send picks"; b.disabled = false; alert(j.msg || "The Mac didn't answer. Your marks are saved; try again."); }
    sum(); }
});
let typing = {};
document.addEventListener("input", e => { if (e.target.tagName !== "TEXTAREA") return; const card = e.target.closest(".d"), name = card.dataset.n;
  B.picks[name] = {...(B.picks[name] || {}), comment: e.target.value};
  clearTimeout(typing[name]); typing[name] = setTimeout(() => save(name, {comment: e.target.value}, card), 700); });
draw();
</script></body></html>
"""
