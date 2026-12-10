"""The morning digest: every job since the last digest (or the last day) on one page, with a few plain
lines on top written by a cheap model, and a notification to the Mac and, with the phone remote on, the
phone. `ai digest --schedule 08:00` runs it each morning (a LaunchAgent you add or remove yourself)."""

import html
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import markdown

STATE = Path.home() / ".config" / "claude-agent"
RUNS = STATE / "runs"
REPORTS = RUNS / "reports"
DIGESTS = RUNS / "digests"
LAST = STATE / "digest-last.json"
AGENT = Path.home() / "Library" / "LaunchAgents" / "com.rohitvarma.ai-digest.plist"


def since_default() -> float:
    try:
        return float(json.loads(LAST.read_text())["when"])
    except (OSError, ValueError, KeyError):
        return time.time() - 86400


def collect(since: float) -> list[dict]:
    """Each job finished since then, from the report each job leaves (newest last)."""
    jobs = []
    if not REPORTS.exists():
        return jobs
    for project in REPORTS.iterdir():
        for run in project.iterdir() if project.is_dir() else []:
            meta = run / "job.json"
            if not meta.is_file():
                continue
            when = meta.stat().st_mtime
            if when < since:
                continue
            try:
                data = json.loads(meta.read_text())
            except ValueError:
                continue
            data["when"] = when
            data["page"] = str(run / "index.html")
            jobs.append(data)
    return sorted(jobs, key=lambda j: j["when"])


def summary(jobs: list[dict]) -> str:
    """A few plain lines by Haiku over all the answers (cents); empty if that fails."""
    if not jobs:
        return ""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    try:
        import asyncio
        from claude_agent_sdk import ClaudeAgentOptions, ResultMessage, query
        import planauth
        on_plan, _ = planauth.signed_in(max_age=3600)  # on the Claude plan when signed in: no credits for the digest
        for name in list(os.environ):
            if name.startswith(("ANTHROPIC_", "CLAUDE")) or name in planauth.LEAKED_SETTINGS:
                del os.environ[name]
        if not on_plan:
            os.environ["ANTHROPIC_API_KEY"] = (STATE / "api-key").read_text().strip()
        os.environ["ENABLE_CLAUDEAI_MCP_SERVERS"] = "false"  # no claude.ai connectors (and no notice that the key outranks them)
        text = "\n\n".join(f"PROJECT {j.get('project')} ({j.get('status')}, "
                           + ((f"on the {'ChatGPT' if str(j.get('model') or '').startswith(('ChatGPT', 'GPT')) or j.get('engine') == 'chatgpt' else 'Google AI Pro' if str(j.get('model') or '').startswith('Gemini') or j.get('engine') == 'gemini' else 'Claude'} plan, no credits")
                              if j.get("billing") == "plan" else f"${j.get('cost') or 0:.2f}")
                           + ")\n"
                           f"ASKED: {j.get('task', '')[:300]}\nANSWER: {str(j.get('answer') or '')[:1500]}" for j in jobs)
        prompt = ("Summarise these coding-agent jobs for their owner, who reads this first thing in the morning. "
                  "Plain words, at most five short bullet lines, one per project or job: what got done, what's waiting "
                  "on him, and anything that failed. No preamble.\n\n" + text)
        out = {"text": ""}

        async def run():
            opts = ClaudeAgentOptions(model="claude-haiku-5-5", tools=[], allowed_tools=[], setting_sources=[],
                                      max_turns=1, max_budget_usd=0.2, system_prompt="You write short, plain summaries.")
            async for m in query(prompt=prompt, options=opts):
                if isinstance(m, ResultMessage):
                    out["text"] = (m.result or "").strip()
                    out["cost"] = m.total_cost_usd or 0
                    if not on_plan:  # on the API key: count it in the credit meter (apicredits)
                        import apicredits
                        apicredits.note(getattr(m, "total_cost_usd", None), "digest")
        asyncio.run(run())
        return out["text"]
    except Exception:
        return ""


def money(v) -> str:
    v = v or 0
    return f"${v:.2f}" if v >= 0.1 else f"${v:.4f}"


STYLE = """
:root{--bg:#0e0d1a;--panel:#17152b;--line:#2a2748;--text:#e9e8f5;--dim:#9a97b8;--accent:#a78bfa;--ok:#4ade80;--warn:#fbbf24;--bad:#f87171;color-scheme:dark}
@media (prefers-color-scheme: light){:root{--bg:#f6f5fb;--panel:#fff;--line:#e3e1f0;--text:#1d1b2e;--dim:#6b6889;--accent:#7c5cf0;--ok:#15803d;--warn:#b45309;--bad:#b91c1c;color-scheme:light}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:15px/1.6 -apple-system,BlinkMacSystemFont,system-ui,sans-serif}
main{max-width:860px;margin:0 auto;padding:28px 16px 64px}h1{font-size:28px;margin:0 0 4px}.dim{color:var(--dim)}
.sum{background:var(--panel);border:1px solid var(--line);border-radius:16px;padding:16px 20px;margin:18px 0}
.sum ul{margin:6px 0 0;padding-left:20px}.job{background:var(--panel);border:1px solid var(--line);border-radius:16px;padding:14px 18px;margin:12px 0}
.top{display:flex;gap:10px;align-items:baseline;flex-wrap:wrap}.top b{font-size:17px}.pill{font-size:12px;padding:2px 9px;border-radius:999px;background:color-mix(in srgb,var(--accent) 16%,transparent);color:var(--accent)}
.pill.done{color:var(--ok);background:color-mix(in srgb,var(--ok) 14%,transparent)}.pill.bad{color:var(--bad);background:color-mix(in srgb,var(--bad) 14%,transparent)}
.task{color:var(--dim);font-style:italic;margin:4px 0 8px}.flag{color:var(--warn);font-size:14px}.answer{font-size:14px}.answer p{margin:6px 0}
a{color:var(--accent)}
"""


def page(jobs: list[dict], lines: str, since: float, remote_base: str | None = None) -> str:
    total = sum(j.get("cost") or 0 for j in jobs if j.get("billing") != "plan")  # plan runs cost no credits
    cards = []
    for j in jobs:
        status = j.get("status") or "done"
        cls = "done" if status == "done" else ("bad" if status in ("failed", "crashed") else "")
        flags = (j.get("honesty") or {}).get("flags") or []
        flag = f'<p class="flag">⚠ {len(flags)} claim(s) the honesty check couldn\'t back up</p>' if flags else ""
        answer = markdown.markdown(str(j.get("answer") or "")[:2500], extensions=["fenced_code", "sane_lists"])
        link = f'<a href="file://{html.escape(j["page"])}">Full report</a>'
        cards.append(f'<section class="job"><div class="top"><b>{html.escape(str(j.get("project")))}</b>'
                     f'<span class="pill {cls}">{html.escape(status)}</span><span class="dim">{"on plan" if j.get("billing") == "plan" else money(j.get("cost"))} · '
                     f'{time.strftime("%a %H:%M", time.localtime(j["when"]))}</span></div>'
                     f'<p class="task">{html.escape(str(j.get("task") or "")[:300])}</p>{flag}'
                     f'<div class="answer">{answer}</div><p>{link}</p></section>')
    summary_html = markdown.markdown(lines) if lines else "<p class='dim'>No summary this time.</p>"
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,'
            f'initial-scale=1"><title>Morning digest · ai</title><style>{STYLE}</style></head><body><main>'
            f'<h1>Morning digest</h1><p class="dim">{len(jobs)} job(s) since {time.strftime("%a %d %b %H:%M", time.localtime(since))}'
            f' · {money(total)}</p><section class="sum">{summary_html}</section>{"".join(cards)}</main></body></html>')


def build(since: float | None = None) -> tuple[list[dict], str, Path | None]:
    since = since if since is not None else since_default()
    jobs = collect(since)
    if not jobs:
        return jobs, "", None
    lines = summary(jobs)
    DIGESTS.mkdir(parents=True, exist_ok=True)
    out = DIGESTS / f"{time.strftime('%Y%m%d-%H%M')}.html"
    out.write_text(page(jobs, lines, since))
    (DIGESTS / "latest.html").write_text(out.read_text())
    LAST.write_text(json.dumps({"when": time.time()}))
    return jobs, lines, out


def schedule(at: str) -> str:
    hour, minute = (int(x) for x in at.split(":"))
    ai = Path.home() / ".local" / "bin" / "ai"
    plist = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>Label</key><string>com.rohitvarma.ai-digest</string>
<key>ProgramArguments</key><array><string>{ai}</string><string>digest</string><string>--send</string></array>
<key>StartCalendarInterval</key><dict><key>Hour</key><integer>{hour}</integer><key>Minute</key><integer>{minute}</integer></dict>
<key>StandardOutPath</key><string>{RUNS}/digest.log</string><key>StandardErrorPath</key><string>{RUNS}/digest.log</string>
</dict></plist>
"""
    AGENT.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["launchctl", "bootout", f"gui/{os.getuid()}", str(AGENT)], capture_output=True)
    AGENT.write_text(plist)
    r = subprocess.run(["launchctl", "bootstrap", f"gui/{os.getuid()}", str(AGENT)], capture_output=True, text=True)
    return r.stderr.strip()


def unschedule() -> None:
    subprocess.run(["launchctl", "bootout", f"gui/{os.getuid()}", str(AGENT)], capture_output=True)
    AGENT.unlink(missing_ok=True)


def scheduled() -> str | None:
    try:
        text = AGENT.read_text()
        import re
        h = re.search(r"<key>Hour</key><integer>(\d+)</integer>", text).group(1)
        m = re.search(r"<key>Minute</key><integer>(\d+)</integer>", text).group(1)
        return f"{int(h):02d}:{int(m):02d}"
    except (OSError, AttributeError):
        return None
