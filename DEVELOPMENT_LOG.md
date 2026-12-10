# Development log

Written during development in the private repository this copy comes from. Links to its CI runs and releases point there and are not public.

## Claude Agent: the `ai` command

Hand any of your projects a job from the terminal and let Claude work on it in the background:
read the code, edit it, build, install on your phone, take screenshots and check them. It runs
on the Claude Agent SDK. A new chat runs on your Claude plan; switch one to your Claude API credits
(the Plan/Credits chip, `/credits`, `--credits`) to leave your plan's limits untouched.

    ai myapp "the settings screen crashes on rotate, find out why and fix it"

A notification tells you when it's done and what it cost.

### Install (Mac)

Needs Python 3.10 or newer (`brew install python`) and an Anthropic API key.

1. Unzip the download and run `./install.sh` in that folder.
2. It asks where your projects are, what to call you, your phone's adb address (optional) and your
   API key. Get a key at platform.claude.com › Settings › API keys. On a Max plan, first link a
   Console organization under claude.ai › Settings › Billing › API credits so the monthly credits
   land there.
3. `ai help`

Running `./install.sh` again updates it and keeps your settings and key. Files go to
`~/.local/share/claude-agent`; `ai` and `claude-agent` go in `~/.local/bin`.

### Use

    ai myapp                                              the window: watch & steer, read & reply, or start
                                                          (live bar: activity, model, context %, cost)
    ai myapp "any ideas to make the home screen nicer?"   start a job in the background
    ai myapp + "build 1 and 3"                            follow-up, remembering everything
    ai myapp say "use teal, not violet"                   steer a job; it reads it after its current step
    ai myapp say! "go ahead"                              urgent: stops the current step and reads it now
    ai log myapp                                          watch it live, with an input box: Enter steers or replies,
                                                          pasting never sends, Esc pauses it until you write
    ai chat myapp                                         back and forth in this window
                                                          (type / for a menu: /effort, /model, /cap …)
    ai myapp --full                                       the window full screen: bar pinned, log scrolls above
    ai show myapp                                         its answer and honesty check
    ai report myapp                                       its page: answer, check, screenshots side by side, steps
    ai undo myapp   ·   ai redo myapp                     put the files back as before the job · and forward again
    ai undo myapp steps   ·   ai undo myapp 3             the files before each step · back to just before step 3
    ai search glass rim                                   find any past job across projects
    ai queue myapp "next idea"                            line up jobs that start by themselves (overnight)
    ai myapp "bolder idea" -w                             in a side copy on its own branch; ai merge / ai drop
    ai stop myapp                                         stop it
    ai remote                                             the phone remote's link
    ai history FILE [LINES]                               which chat made each recent change to a file
    ai theme   ·   ai theme Dusk                          pick a Ghostty theme with a live preview, or switch directly
    ai menubar                                            AiMenu in the menu bar: jobs live, credit meter, open/stop
    ai digest   ·   ai digest --schedule 08:00            what every job did since last time; a morning digest daily
    ai                                                    every chat, as in Claude's apps: Needs you · Running ·
                                                          Today · Yesterday · This week · Older (the Claude app's
                                                          recent chats too); Space peeks and replies, x x archives
    ← (empty line, in a window)                           the same screen; ← or Esc goes back
    Ctrl+B (in a window)                                  the chats list as a Ghostty split on the left; click a
                                                          chat to see its whole conversation here and carry it on
                                                          (a Claude app chat as a copy: the original is untouched)
    ai + "..."   ·   ai "a sentence"                      follow up / start a job in your last project

Options after the message: `-r` read only, `-q` quick (Sonnet), `-b 50` cap for this run
(`-b 0` none), `-f` run in this window, `-m` model, `-e` effort. Project names match loosely:
`gc` finds GestureControl.

Defaults (all settings): Opus 5.5 at high effort, edits plus shell commands (builds, adb), a $25 cap per run.

After every job that did any work, a second model compares the answer's claims of doing, testing,
measuring or comparing with what the job actually ran, and flags what it can't back up. Claude's jobs are checked by
Claude Sonnet and GPT-6.1 Sol together once an OpenAI API key is in `~/.config/claude-agent/openai-key` (each catches
claims the other misses; the card says who caught each one); ChatGPT's jobs are checked by Claude.
Notifications go to the Ghostty tab a job was started from (click returns there), else the Mac's.
In Ghostty (or kitty) the screenshots a job looks at are drawn inline in its log.

### ChatGPT (Codex) as a second engine

Pick a GPT model (GPT-6 Astra, GPT-6.1 Sol…) in the window's model picker, or `-m astra` / `-m sol` on the command
line, and that chat runs on ChatGPT through OpenAI's Codex, on your **ChatGPT plan** (never API credits). The engine
follows the model; a chat stays on the engine it began on. Everything else works the same: steering, urgent, pause,
question cards, replies to your messages, blocked commands, undo, the honesty check (by Claude), the report page.

- **Sign in once:** the window's *Sign in to ChatGPT* chip, or `ai chatgpt login` (`--code` to use your phone).
  ai has its own Codex profile (`~/.config/claude-agent/codex-home`) with its own sign-in, so the Codex app's
  sign-in, saved "always allow" rules and plugins never apply to ai's jobs (those rules would let commands skip
  `blocks.py`). `ai chatgpt` shows the sign-in and how much of the plan's Codex use is gone.
- It drives the Codex in the ChatGPT app (`/Applications/ChatGPT.app`), else `codex` from Homebrew.
- No ChatGPT connectors or plugins (Gmail, Calendar, Drive…), and no commands that wait for typed input (`sh` on its own,
  `adb shell` with no command, a Python prompt): Codex could type into those without ai seeing it, so each command
  runs directly instead.
- Every command and file edit comes to ai for approval first and is checked by `blocks.py`, as a Claude job's are.
  Once approved, Codex runs a command outside its sandbox (tested 2026-11-07: a write to /Users/Shared went through),
  so ai's checks are the protection, not the sandbox. Codex runs a few of its own read-only commands without asking.
- **⚡ Fast** under the message box runs a ChatGPT chat on Codex's priority tier: 2x speed on GPT-6 Astra and
  GPT-6.1 Sol, 1.5x on the others, for more of the plan per turn. Kept on the chat; a change while it works applies
  from its next turn. On a Claude Opus chat it turns on Claude Code's fast mode (the same model, faster output), paid
  from the Claude account's usage credits, so it needs them turned on; the header says "⚡ Fast", or "⚡ Fast off" and why.
- Cost shows as "≈ $ of ChatGPT plan use" (what it would cost on the API) and the plan's weekly use.
- The ChatGPT Pro API credit can't pay for Codex: claiming it switches Codex off for that organisation's API keys.

### Team mode: Claude and ChatGPT together

Tap **🤝 Team** under the message box (or add `--team`). The chat's model leads and does the work; the other engine
is its teammate. When the lead finishes a job that changed something, the teammate checks it (reads the project, runs
builds and tests, never edits) and says APPROVED or what must change; its review goes back to the lead as the next
message, and they go round until it approves (3 rounds at most, setting `team_rounds`). An approval shows as a card
under the answer; a review asking for changes shows as the teammate's card in the chat.

- `@chatgpt …` or `@claude …` at the start of a message asks the other engine directly; the lead gets its answer.
- The lead can ask its teammate mid-task itself (its `ask_teammate` tool).
- The teammate remembers the chat between rounds. It runs on its own plan (ChatGPT's or Claude's), so Team mode uses
  both; a turn that only read and answered isn't reviewed.
- The teammate picker (the 🤝 chip beside Team, shown while it's on) chooses the teammate's model and effort for that
  chat; the last one picked is what chats that never picked get (`runs/team-picks.json`). Before any pick: settings
  `team_chatgpt_model` (GPT-6 Astra), `team_claude_model` (Opus 5.5), effort `team_effort` (extra high).
- Each review point is tagged with how bad it is, how often you'd hit it and how the teammate knows; only confirmed
  problems you'd actually hit go back to the lead, the rest come to you as FYI. A job that ends with a question card
  is reviewed too: its points wait and go to the lead with your answer.
- The teammate reviews as thoroughly as a chat opened only to check the work: it reads each changed file in full
  and the code around it, runs the build and unit tests where the change touches code, holds what the lead says it
  verified against what it ran and its screenshots, and checks a suspicion before reporting it. Every review and plan
  critique ends with what it read in full, only skimmed, ran and didn't look at, folded on its card as **What it
  checked**.

#### Plan first

With Team on, **🧭 Plan first** under the message box makes your next message a planning round: the lead writes a
plan without changing anything, the teammate critiques it (up to 2 rounds, setting `plan_rounds`), and the final plan
comes to you as a card with what the teammate pushed back on. **Build it** starts the work in normal mode; while it
plans, the 🧭 Planning chip stops it.

#### Both review

**🔍 Both review** under the message box (any ai chat, Team on or off) sends your next message to Claude and ChatGPT
at the same time, read only, for code reviews. Neither sees the other's work until both are done, and each says what
it read in full and what it only searched. Then the teammate checks the lead's findings, the lead checks the
teammate's, and you get one merged review: each finding marked who found it (both, Claude, ChatGPT), disagreements
called out, false ones under "Dropped", and what neither read under "Not covered". The teammate's own review shows as
a 🔍 card with its check folded under it. The teammate is the chat's Team pick (Settings → Team mode). While it
works, a line under the lead's working line shows its own review going: how many steps, how long, and what it's
reading or running.

### Workers: one model leads, other models build

Tap **👥 Workers** under the message box of any ai chat (or on the new-chat screen). One panel sets all of it:

- **Lead:** the chat's own model and effort (the same pickers as under the message box). It plans the job, hands
  pieces to workers, checks each one, builds, uses the phone and installs.
- **Workers at once:** Off, or 1 to 5.
- **They may:** *Only read* (they search and report: the old Helpers) or *Edit files*.
- **Models the lead can give work to:** tick any Claude, ChatGPT or Gemini model, each with its effort. The lead picks
  one per piece (or name a model in your message). Only ticked models do pieces (tick only ChatGPT or Gemini and no
  Claude worker runs); nothing ticked: workers run on the lead's own model.

Everything happens inside the lead's own turn: no extra chats. Each worker shows as a card ("Worker 2 · GPT-6.2 Sol ·
what"), working with its latest step, then done with its steps, time, the files it changed and its report folded.

- Every worker that edits comes through the lead's `give_task` tool, whatever the lead is, so a message of yours
  never stops it. A Claude lead's Claude workers run on what the chat runs on (your plan or its credits) and count
  in the chat's cost; under a ChatGPT or Gemini lead a Claude worker runs on your Claude plan. Helpers that only
  read are still Claude Code's own sub-agents under a Claude lead, and an urgent message restarts those. A ChatGPT conversation begun before 2026-11-22 can't be given that tool: start a new chat. ChatGPT and Gemini
  workers run on those plans (the lead's `give_task` tool); what ChatGPT workers used of your ChatGPT week shows on
  the chat's 🧮 chip.
- A worker edits files and runs checks of its own work. ai refuses its Gradle builds, adb and phone steps, git
  commands that change anything, releases, installers and other agents: the lead does those once, after the reports.
  These are caught on the command line and in a shell script the worker wrote; it is not a sandbox, and a worker's
  shell command can still write a file, so the lead reads the diff. ai's other checks (`blocks.py`, secrets, a copy
  run's paths) apply to workers as to the lead, and undo covers their edits.
- Two workers never change the same file with their edit tools: the second one's edit is refused and it says so in
  its report. In a git project, a file a worker's shell command wrote also becomes its own (for a Claude worker when
  the command ends; for a ChatGPT or Gemini worker at its next step).
- A piece that falls short goes back to a worker with the lead's points (a ChatGPT or Gemini worker carries on in its
  own conversation), or the lead fixes it.
- Stop ends the job and every worker at once. A read-only chat's workers only read. A new chat starts with workers
  off, unless **Settings › New chats › Workers** says otherwise: that row opens the same panel for what new chats
  start on (a chat you set keeps its own).
- Each worker's card says about what its piece cost (≈ $ at API prices: your plans aren't billed in dollars), and
  the run's last line sums the workers' cost by model.
- Worth it when workers are cheaper than the lead (Fable leading, Sonnet, ChatGPT or Gemini building) or the job
  splits into separate files; each worker reads the project afresh, so a small job is cheaper done by the lead alone.
- **The contract board.** Before two or more pieces work at the same time, the lead writes a contract board: each
  piece's worker, the files it owns and what it exposes to the others (function names and signatures, data shapes),
  plus the conventions they share. Every worker gets it with its task, and ai keeps each piece's files to its own
  worker. A second piece handed out while another works with no board is held once until the lead writes one. A worker
  asks another piece's owner, or the lead, with its own board command; the owner answers while it works, a question
  for the lead comes back as the result of its give_task wait, and every answer reaches the asker as a note. A file a
  finished worker changed may be changed by a task the lead gives after it (a fix), not by a worker already running.
- **Plan court.** Before workers build pieces at the same time, the lead puts its plan to two critics from the other
  AI families; each questions it once, and the lead answers every objection (takes it into the plan, or says why
  not). Points it keeps its way on come to you as one card with a button for each side; the lead carries on its way
  meanwhile and follows your pick. Settings key `plan_court: false` turns it off.
- **Did the workers pay off?** Under the answer and in the run's last lines: faster or slower, cheaper or dearer than
  the lead doing the job alone, with both figures. "Alone" is an estimate from the run's own numbers (the lead's time
  and cost, less the time it only waited for workers and the calls it made just to wait, its briefs and their
  reports, plus writing the workers' code at its own measured speed and prices). It assumes the lead would have
  written about what the workers wrote: close for Fable (checked at 0.94–1.4× the real alone runs of one small job), far too high for
  GPT-6.2 Astra, which alone writes much less (up to 3.4×). So a yes or a no is said only beyond that range, the gap
  reads "at least", and anything inside reads "Can't tell"; a part ai can't know reads "not measured". Each run's
  numbers are kept in `runs/workers/payoff.jsonl`.

### Two chats in one project

Two chats can work in the same project at once. Each is told about the other (what it was asked, what it's doing,
the files it edited), they can send each other short messages (`message_other_chat`, shown as 🔀 cards), and ai gives
each device (by adb serial; emulators are free) and each project's Gradle builds to one chat at a time: a step that
needs one waits ("Waiting for «chat» to finish with the phone"), up to 15 minutes. A chat keeps a device 5 minutes
after its last step on it, unless another chat has waited a minute. A chat can also message a chat working in another project, naming it (or its project) in `to`; at the start it's told which chats are working elsewhere. Test runs (`AI_QUIET=1`) and real chats never see each other.

- A message a chat has but hasn't read yet shows as a waiting 🔀 card with **⚡ Make urgent** (it stops the current
  step and reads it now).
- A message to a chat that's waiting for you is saved: it shows as a "Saved" card and the chat reads it when you next
  reply. A chat never starts another chat's work.
- Every message from another chat gets a one-line acknowledgement ("Got it: …"), marked as one so it's never
  answered back. A chat about to finish without answering one is reminded once. A chat that does what another asked
  tells it, and you, in one line.
- **Separate copies:** a run that starts while another chat works in the same project gets its own copy of it (a git
  worktree with the project's current files, the window says "📂 Own copy"). When it ends its changes come back: the
  tracked files all together or not at all, each merged three ways, never forced and never with conflict markers; what
  doesn't fit stays in the copy ("📂 Changes waiting") and the chat's next run redoes it. A copy run can't commit or
  push. Runs asked to commit, push or release, read-only runs and projects inside a bigger repository work in the
  project as before.
- **Phone ledger:** each install records which chat put which build on which device, and every phone job is told the
  last one.

### Memory (compaction)

When a Claude chat's memory fills up it's compacted: the earlier part is summarised, as in Claude Code (`/compact` in
the message box does it by hand). As in Claude Code, a big Claude chat you leave alone is compacted just before its
1-hour prompt cache runs out (at least 150k tokens, in the last 10 minutes of the hour; checked every minute, one chat at
a time), so the summary reads the warm cache and your next message after the hour starts small instead of rereading the
whole chat at full price. Not while you're in the chat, while it runs, or while it waits for a wake (away mode, another
chat's reply); a chat on the 5-minute cache isn't compacted while idle. It keeps its place, its last answer and its
card, shows "🧠 compacting", and then "Compacted while idle, before the prompt cache expired". A message sent meanwhile
starts as soon as it ends. After any compaction the chat shows a folded **🧠 What this chat remembers** card with the
summary. Settings (also on the Settings page, under Jobs): `background_compact` (on), `background_compact_tokens`
(150000), `background_compact_before_minutes` (10).

### Safety

- It follows your project's `CLAUDE.md`/`AGENTS.md`.
- Some commands are always refused, whatever it decides (`blocks.py`): force-stop, monkey,
  uninstall, pm clear, uiautomator, reboot, `adb kill-server`, `settings reset`, changing
  accessibility services, and `git push` unless `allow_push` is on. These catch slips, not a determined workaround.
- On device jobs it checks what's on the phone's screen before every tap or key, and stays out of
  alarm and call screens.
- It runs commands without asking. Use `-r` when you only want answers.
- **Loop breaker** (`loops.py`): when the same failure comes back a third time (the same error lines, whatever the
  line numbers, paths or hashes), ai tells the job to step back and try another way; the fifth time it stops the job,
  refuses every further tool, and the job writes you what it tried. The chat says "stopped by ai" and the push says
  why; reply to carry on. Setting `loop_stop_after` (5; 0: never).

### Rules from your corrections

When you correct how a chat works ("don't ask before installing", "test it on my phone") and the same point comes up
again, in another chat or later, ai drafts a one-line rule. It shows as a **Suggested rule** card at the top of the
chats list, with your own words behind it: **Add** writes it to `~/AndroidStudioProjects/AGENTS.md` (or the project's
own `AGENTS.md`/`CLAUDE.md`), with Undo; **Edit** changes the words first; **Not this** puts it away for good. Nothing
is written without your tap. The server reads new messages every 20 minutes (`lessons.py`, on your Claude plan);
`ai lessons` lists the suggestions, `ai lessons scan` reads now. Off: setting `suggest_rules`.

### Chats that know each other's work

ai knows which chat made each change in a project: it reads each conversation's `git commit` steps and links every
commit to the chat whose commit was running when git made it, checked against the commit's subject (`history.py`, from
your existing chats too). So when one chat fixes the Fold's keyboard one night and the Pixel's skin flashes the next
morning, the new chat can find the chat that changed that code, ask it, and tell it.

- **Told at the start:** a job hears the other chats' recent changes in its project (last 3 days), and the first time
  it opens or edits a file another chat changed in the last 7 days, a 🔗 note says which chat, when and the commit (the
  chat's name opens it).
- **who_changed:** a file's recent commits, or the commits behind some of its lines, each with its chat.
- **ask_earlier_chat:** asks that chat why it made the change and what it tested. It answers from a copy of its own
  conversation, read only (no edits, commits or phone), after checking the code as it is now; its own chat never
  changes. The question and its answer show as a 🔗 card.
- **share_with_earlier_chat:** a 🔗 card with the job's note for that chat, **Send** or **Not now**. Only Send passes it
  on: the chat reads it when you next message it (at once if it's working), shown there as a 🔗 card.

`ai history FILE [LINES]` shows the same from the terminal. Setting `chat_links` (on) turns the notes off; asking and
sharing work either way. ChatGPT chats begun before this have the notes but not the tools.

### Settings and files

The ⚙ Settings page in the window (top of the chats list) changes the common ones with a tap: review rounds,
the teammates' models and effort, the checks, new chats' defaults, job timings and `allow_push`.

- `~/.config/claude-agent/config.json`: `name`, `phone` (adb serial or address), `projects`
  (folder), `model` and `effort` (defaults for new jobs: "opus", "high"), `budget` (default cap per
  run, 0 = none), `credits` and `credits_reset_day` (the meter),
  `allow_push` (let jobs `git push`; off), `phone_remote` and `ntfy_topic` (the phone remote; off),
  `billing` (what a new chat runs on: "plan" or "credits"; "plan"), `honesty_checker` (who checks Claude's jobs:
  "both", "claude" or "gpt"; "both") and `honesty_gpt_model` ("gpt-6.1-sol").
- `~/.config/claude-agent/openai-key`: an OpenAI API key for GPT's honesty checks, paid from the ChatGPT Pro API credit
  (that credit can't pay for Codex). Each check's cost goes in `runs/openai-usage.jsonl`, about 1.5 cents.

### Phone remote (optional)

With `"phone_remote": true` and an ntfy topic, a finished background job sends a notification to
your phone; tapping it (or **Open**) opens a page served from this Mac on its
Tailscale address only, with a secret token in every link: the live log, the report, a box to reply,
send something urgent, or stop the job. It needs Tailscale on the Mac and the phone. The
notification's text goes through ntfy.sh; nothing else leaves your tailnet.

Reminders: **⏰ Remind me** on a chat brings it back later. To be reminded of one line, select it in the
chat (with a mouse or trackpad for now) and tap **⏰ Remind me about this**: in 1 hour, 3 hours, tonight or tomorrow.
It goes off with that line, even if the chat carried on, and tapping it opens the chat with the line lit. Reminders
still to come sit at the chat's end, each with ✕ to turn it off.
- `~/.config/claude-agent/api-key`: your key, readable only by you. It never goes in your shell's
  environment, so Claude Code keeps using your plan.
- `~/.config/claude-agent/runs/`: each project's job, log and answer.

Spending: platform.claude.com/cost. Max plan credits refill each billing cycle and don't roll over.

### Developing

`./agent` runs `agent.py` from this checkout with its `.venv`
(`python3 -m venv .venv && .venv/bin/pip install -r requirements.txt`).

Before committing a change to the safety rules, undo, the honesty check or Team mode, run the offline checks (no API
calls, no devices, a second or two): `.venv/bin/python -m unittest discover -s tests -v`.

Test jobs run with `AI_QUIET=1` in their environment (and the jobs they carry on into) notify neither the Mac nor the
phone; `AI_QUIET_PHONE=1` keeps only the phone quiet.
