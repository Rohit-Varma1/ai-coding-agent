"""Your settings, from ~/.config/claude-agent/config.json (written by install.sh).

  name      what the agent calls you in its rules ("Rohit")
  phone     your phone's adb serial or address ("100.64.0.10:5555"); empty: none named
  projects  the folder your projects live in ("~/AndroidStudioProjects")
  model     default model: opus, sonnet, haiku or a model id ("opus" = Opus 5.5)
  effort    default effort: default (each model's recommended level), low, medium, high, xhigh or max ("default")
  helpers   helper agents a new Claude chat may run at once, 0 to 5 (0, off); helper_model, helper_effort ("": the lead's
            model, its recommended level)
  budget    default spending cap per run in dollars (25); 0 = no cap
  credits   your monthly Claude API spend limit in dollars, for the meter (0 = no meter); it resets on the 1st, as
            Anthropic's does. With an Admin API key in anthropic-admin-key, the meter shows Anthropic's own figures
            (apicredits.py)
  credits_balance, credits_balance_at  the credits left as last read in the Claude Console, and when (a Unix time);
            the meter takes off what was spent since
  allow_push  let jobs run `git push` (false: always refused, so you push yourself)
  phone_remote  notify your phone through ntfy and serve the reply page over Tailscale (false)
  inline_images  draw screenshots inside the terminal in Ghostty/kitty (true)
  ntfy_topic    your private ntfy topic (empty: ~/.config/rohit-downloads/ntfy-topic if present)
  phone_when_at_mac  push to the phone even while you're using the Mac (false: only the Mac's notification then)
  compact_at         carrying on a chat this full (percent of Claude's context), ai compacts it first (100: never)
  loop_stop_after    stop a job that hits the same failure this many times (5); told to step back two before (0: never)
  chat_links         tell jobs which earlier chat made the recent changes in their project (true)
  billing   what a new chat runs on: "plan" (your Claude plan) or "credits" (your API credits); a chat you carry on
            keeps its own, and /plan, /credits or the Plan/Credits chip switch it
  honesty_checker  who checks Claude's jobs: "both" (Claude and GPT, with an OpenAI key), "claude" or "gpt"
  honesty_gpt_model  the GPT model for those checks ("gpt-6.1-sol")
  notify_via    phone notifications from "app" (ai itself, webpush.py; ntfy until a phone turns them on), "ntfy" or "both"
  notify_style  "clean" (the chat's name, the project's icon, no emoji) or "classic"
  reset_alarms  true: an Alarmy alarm on his phone two days before a plan's free reset or API credit expires (alarmy.py)
  limit_alarms  true: an Alarmy alarm when a weekly limit (Claude week, Claude Fable, ChatGPT week) has 3% left
  recap, recap_after_minutes  a recap card when he opens a chat that ran while he was away that long (recap.py)
  fresh_hint_tokens  the chip offering to start a big chat fresh from a summary, from this many tokens (0: never)
  second_opinion  true: in Team mode, once the teammate approves, the third AI family reviews the same work once
            (team.SECOND_ASK); each chat's teammate picker can change it (false)
  limit_handover  true: in Team mode, a job a plan limit stopped is carried on at once by the teammate's engine in a
            new chat, when that engine has room (webapp.limit_takeover); false: it waits for the reset
  review_beside  true: in Team mode, when the lead's turn ends on a question card, the teammate's review runs beside
            his answer: the answer starts the lead at once and the review's points reach it mid-run (ai.review_beside);
            false: his answer waits for the review, as before
  web_in_projects  true: project chats' Claude and ChatGPT (lead and teammate) can search the web and read pages
            mid-task (ai.web_on, team.consult); false: only Ask both chats have the web. Gemini's agy searches either way
"""

import json
from pathlib import Path

STATE = Path.home() / ".config" / "claude-agent"
CONFIG_FILE = STATE / "config.json"
DEFAULTS = {"name": "the user", "phone": "", "projects": "~/AndroidStudioProjects", "model": "opus", "effort": "default", "budget": 25.0, "credits": 0, "allow_push": False, "phone_remote": False, "ntfy_topic": "", "phone_when_at_mac": False, "compact_at": 85, "billing": "plan",
            # background compaction (ai.compact_idle): an idle Claude chat this full is compacted while it waits
            "background_compact": True, "background_compact_tokens": 150000, "background_compact_before_minutes": 10,
            # helper agents in a Claude chat (helpers.py): how many at once (0 off), their model ("" the lead's own)
            # and effort ("" that model's recommended level); each chat's Helpers chip overrides these
            "helpers": 0, "helper_model": "", "helper_effort": "",
            # workers (2026-11-22): whether they may edit, the ticked models ([{"model", "effort"}]) and the longest
            # one ChatGPT or Gemini task may take
            "helper_edit": False, "helper_workers": [], "worker_minutes": 30,
            # phone notifications (remote.send_out): ai's own (falls back to ntfy) in the clean look
            "notify_via": "app", "notify_style": "clean", "reset_alarms": True, "limit_alarms": True,
            # project chats search the web (2026-11-24, gap G16): on, the best value out of the box
            "web_in_projects": True,
            # a recap when he comes back to a chat that ran while he was away (recap.py), and the big-chat chip's size
            # (webapp.start_fresh), 2026-11-24
            "recap": True, "recap_after_minutes": 20, "fresh_hint_tokens": 300000,
            # Team's second opinion at the end (team.SECOND_ASK, 2026-11-24): off until he has tried it
            "second_opinion": False,
            # a plan limit stops the lead: the teammate carries the work on in a new chat (limitwait.hand_to), 2026-11-25
            "limit_handover": True,
            # a card's review runs beside his answer instead of holding it (ai.review_beside), 2026-11-25
            "review_beside": True}


def load() -> dict:
    try:
        saved = json.loads(CONFIG_FILE.read_text())
    except (OSError, ValueError):
        saved = {}
    merged = {**DEFAULTS, **{k: v for k, v in saved.items() if v is not None}}
    merged["projects_path"] = Path(merged["projects"]).expanduser()
    return merged


def save(updates: dict) -> dict:
    """Merge settings into config.json (the window's Settings page), keeping every other key; written to a new file and
    moved into place, so a half-written file is never read. None removes a key (back to its default)."""
    try:
        saved = json.loads(CONFIG_FILE.read_text())
    except (OSError, ValueError):
        saved = {}
    for k, v in updates.items():
        if v is None:
            saved.pop(k, None)
        else:
            saved[k] = v
    STATE.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG_FILE.with_suffix(".json.new")
    tmp.write_text(json.dumps(saved, indent=2) + "\n")
    try:
        tmp.chmod(CONFIG_FILE.stat().st_mode & 0o777)
    except OSError:
        tmp.chmod(0o600)
    tmp.replace(CONFIG_FILE)
    return load()
