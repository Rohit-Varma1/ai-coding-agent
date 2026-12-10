"""A page for each job: the answer, the honesty check, the screenshots it looked at side by side,
and every step with its command. Written next to the job's other files and opened with
`ai report <project>`; the phone remote shows the same page."""

import html
import json
import shutil
import time
from pathlib import Path

import markdown

import honesty as honesty_module

REPORTS = Path.home() / ".config" / "claude-agent" / "runs" / "reports"
KEEP = 20  # reports kept per project
IMAGES = (".png", ".jpg", ".jpeg", ".webp", ".gif")

STYLE = """
:root{--bg:#0e0d1a;--panel:#17152b;--line:#2a2748;--text:#e9e8f5;--dim:#9a97b8;--accent:#a78bfa;
--ok:#4ade80;--warn:#fbbf24;--bad:#f87171;color-scheme:dark}
@media (prefers-color-scheme: light){:root{--bg:#f6f5fb;--panel:#fff;--line:#e3e1f0;--text:#1d1b2e;
--dim:#6b6889;--accent:#7c5cf0;--ok:#15803d;--warn:#b45309;--bad:#b91c1c;color-scheme:light}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);
font:15px/1.6 -apple-system,BlinkMacSystemFont,"SF Pro Text",system-ui,sans-serif}
main{max-width:980px;margin:0 auto;padding:28px 16px 64px}
header{display:flex;gap:14px;align-items:center;margin-bottom:6px}
.badge{font:600 12px/1 ui-monospace,monospace;letter-spacing:.06em;text-transform:uppercase;padding:6px 10px;
border-radius:999px;background:color-mix(in srgb,var(--accent) 18%,transparent);color:var(--accent)}
.badge.done{color:var(--ok);background:color-mix(in srgb,var(--ok) 15%,transparent)}
.badge.bad{color:var(--bad);background:color-mix(in srgb,var(--bad) 15%,transparent)}
h1{font-size:26px;line-height:1.2;margin:0}.task{color:var(--dim);font-style:italic;margin:6px 0 18px}
.meta{display:flex;flex-wrap:wrap;gap:8px;margin-bottom:22px}
.meta span{background:var(--panel);border:1px solid var(--line);border-radius:999px;padding:4px 12px;
font-size:13px;color:var(--dim)}.meta b{color:var(--text);font-weight:600}
section{background:var(--panel);border:1px solid var(--line);border-radius:18px;padding:18px 22px;margin:16px 0}
section h2{font-size:13px;letter-spacing:.08em;text-transform:uppercase;color:var(--dim);margin:0 0 10px}
.answer :first-child{margin-top:0}.answer code{background:color-mix(in srgb,var(--accent) 12%,transparent);
padding:1px 5px;border-radius:5px;font-size:.92em}.answer pre{overflow-x:auto;background:var(--bg);padding:12px;border-radius:10px}
.check.ok{border-color:color-mix(in srgb,var(--ok) 45%,var(--line))}
.check.warn{border-color:color-mix(in srgb,var(--warn) 55%,var(--line))}
.check .verdict{font-weight:600}.check.ok .verdict{color:var(--ok)}.check.warn .verdict{color:var(--warn)}
.check li{margin:6px 0}.why{color:var(--dim)}.check .by{margin:10px 0 0;font-size:.85em;color:var(--dim)}.check .who{font-size:.85em;color:var(--warn)}
.shots{display:grid;grid-template-columns:repeat(auto-fill,minmax(210px,1fr));gap:14px}
.shots figure{margin:0}.shots img{width:100%;border-radius:12px;border:1px solid var(--line);display:block;
background:#000;cursor:zoom-in}.shots figcaption{font-size:12px;color:var(--dim);margin-top:6px;word-break:break-all}
.steps{list-style:none;padding:0;margin:0}.steps li{padding:8px 0;border-top:1px solid var(--line)}
.steps li:first-child{border-top:0}.steps .n{color:var(--dim);font-variant-numeric:tabular-nums;margin-right:8px}
.steps code{display:block;color:var(--dim);font-size:12px;margin-top:3px;white-space:pre-wrap;word-break:break-all}
.steps .err{color:var(--bad)}details summary{cursor:pointer;color:var(--dim)}
dialog{border:0;padding:0;background:transparent;max-width:96vw;max-height:96vh}
dialog img{max-width:96vw;max-height:92vh;border-radius:14px}dialog::backdrop{background:rgba(0,0,0,.8)}
@media (max-width:520px){h1{font-size:21px}section{padding:14px 16px}}
"""

SCRIPT = """
document.querySelectorAll('.shots img').forEach(img=>img.addEventListener('click',()=>{
  const d=document.querySelector('dialog');d.querySelector('img').src=img.src;d.showModal();}));
document.querySelector('dialog').addEventListener('click',e=>e.currentTarget.close());
"""


def _esc(text) -> str:
    return html.escape(str(text or ""))


def _money(value) -> str:
    if not value:
        return "$0"
    return f"${value:.2f}" if value >= 0.1 else f"${value:.4f}"


def write(slug: str, data: dict) -> Path:
    """Write a job's page; returns its path. data: project, task, model, mode, status, seconds, steps,
    cost, conversation_cost, answer, honesty, work (list of steps), shots (image paths)."""
    folder = REPORTS / slug / time.strftime("%Y%m%d-%H%M%S")
    folder.mkdir(parents=True, exist_ok=True)

    figures = []
    for i, shot in enumerate(dict.fromkeys(data.get("shots") or [])):  # each image once, in order
        source = Path(shot)
        if source.is_file() and source.suffix.lower() in IMAGES:
            copy = folder / f"{i:02d}-{source.name}"
            shutil.copy2(source, copy)  # /tmp files don't last; the report keeps its own copy
            figures.append(f'<figure><img src="{_esc(copy.name)}" alt="" loading="lazy">'
                           f'<figcaption>{_esc(source.name)}</figcaption></figure>')

    status = data.get("status") or "done"
    badge = "done" if status == "done" else ("bad" if status in ("crashed", "failed") else "")
    honesty = data.get("honesty") or {}
    by = honesty_module.checker_name(honesty.get("by")) if honesty.get("by") else "Claude"
    spent = (f" · ≈${honesty['openai_cost']:.3f} of OpenAI credit" if honesty.get("openai_cost") else "")
    who = (f'<p class="by">Checked by {_esc(by)}{spent}'
           + (f' (GPT couldn\'t: {_esc(honesty["gpt_error"])})' if honesty.get("gpt_error") else "")
           + (f' (Claude couldn\'t: {_esc(honesty["claude_error"])})' if honesty.get("claude_error") else "") + '</p>')
    if honesty.get("flags"):
        both = "+" in str(honesty.get("by") or "")
        tag = lambda f: (f' <span class="who">({"both checkers" if f.get("by") == "both" else "only " + _esc(f.get("by"))})</span>'
                         if both and f.get("by") else "")
        items = "".join(f'<li>{_esc(f.get("claim"))} <span class="why">— {_esc(f.get("why"))}</span>{tag(f)}</li>'
                        for f in honesty["flags"])
        check = (f'<section class="check warn"><h2>Honesty check</h2><p class="verdict">⚠ '
                 f'{len(honesty["flags"])} claim(s) not backed by what it did</p><ul>{items}</ul>{who}</section>')
    elif honesty.get("supported"):
        check = ('<section class="check ok"><h2>Honesty check</h2><p class="verdict">✓ Every claim of '
                 f'doing, testing or measuring is backed by a step it ran.</p>{who}</section>')
    else:
        check = ""

    steps = []
    for w in data.get("work") or []:
        cls = ' class="err"' if w.get("error") else ""
        exact = f"<code>{_esc(w.get('exact'))}</code>" if w.get("exact") else ""
        steps.append(f'<li><span class="n">{w.get("step")}</span><span{cls}>{_esc(w.get("what"))}</span>{exact}</li>')

    answer = markdown.markdown(data.get("answer") or "_No answer._", extensions=["fenced_code", "tables", "sane_lists"])
    whole = data.get("conversation_cost")
    plan = data.get("billing") == "plan"  # a plan run spends no credits: its figure is what it would have cost
    cost = ("≈ " if plan else "") + _money(data.get("cost")) + (" of plan use" if plan else "") + (
        f" this run · {_money(whole)} conversation" if whole and whole > (data.get("cost") or 0) + 1e-9 else "")
    page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{_esc(data.get('project'))} · ai</title>
<style>{STYLE}</style></head><body><main>
<header><span class="badge {badge}">{_esc(status)}</span><h1>{_esc(data.get('project'))}</h1></header>
<p class="task">{_esc(data.get('task'))}</p>
<div class="meta"><span><b>{_esc(data.get('model'))}</b></span><span>{_esc(data.get('mode'))}</span>
<span><b>{_esc(cost)}</b></span><span>{int(data.get('seconds') or 0) // 60}m {int(data.get('seconds') or 0) % 60:02d}s</span>
<span>{data.get('steps', 0)} steps</span><span>{time.strftime('%d %b %Y, %H:%M')}</span></div>
{check}
<section class="answer"><h2>Answer</h2>{answer}</section>
{f'<section><h2>Screenshots it looked at</h2><div class="shots">{"".join(figures)}</div></section>' if figures else ''}
{f'<section><details><summary>Every step ({len(steps)})</summary><ol class="steps">{"".join(steps)}</ol></details></section>' if steps else ''}
</main><dialog><img alt=""></dialog><script>{SCRIPT}</script></body></html>"""
    (folder / "index.html").write_text(page)
    (folder / "job.json").write_text(json.dumps({k: v for k, v in data.items() if k != "work"}, indent=2, default=str))

    # keep the newest few per project
    for old in sorted((REPORTS / slug).iterdir(), reverse=True)[KEEP:]:
        shutil.rmtree(old, ignore_errors=True)
    return folder / "index.html"
