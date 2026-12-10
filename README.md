# ai: multi-agent development platform

A platform for running AI coding agents on real projects. Give a project a task in plain language and an agent works on it in the background: it reads and edits the code, builds, installs on test devices, captures and inspects screenshots, and reports what it verified and what it did not. It runs as a macOS window, a mobile web app and an `ai` command-line tool.

## Capabilities

- **Several model families.** Each task runs on Claude (Claude Agent SDK), ChatGPT (OpenAI Codex) or Gemini. In **team mode** a second model reviews the first model's work, argues with its findings, and both are reported side by side.
- **Workers.** A lead model can split a task into pieces for up to five worker models, through a contract board that records which worker owns which file.
- **Device safety.** Every input sent to a phone is preceded by a check of the foreground app. Destructive commands (force-stop, uninstall, reboot, resetting settings) are refused outright, and a loop breaker stops an agent that keeps repeating the same failure.
- **Shared resources.** Builds, emulators and simulators are queued across concurrent tasks so one Mac stays usable. Preview links are hosted as their own services and outlive the task. Agents can schedule their own follow-up checks.
- **Learning from corrections.** When the same correction comes up repeatedly across chats, the platform drafts a standing rule and asks before adding it to the project's instructions.
- **Phone access.** A mobile web app and an Android share-sheet app (`share-app`) send tasks and answer an agent's questions from a phone.

## Engineering highlights

- **Honest reporting enforced in code.** Hooks refuse to let an agent finish with unverified claims or a missing case table, hold question cards that point to steps the user can't see, and check that every review point gets an answer.
- **Concurrency.** Multiple chats can work in the same project; they see each other's changes, message each other and hand devices over without conflict.
- **Plan and cost awareness.** Usage limits are tracked per engine; when one model's quota runs out, its teammate takes the task over.

## Tests

| Suite | Command |
|---|---|
| Unit tests (3,300+, no network or devices needed) | `python -m unittest discover -s tests` |

## Development process

Built with AI coding agents (much of it by the platform itself) working from my specifications, reviewed by a second model and verified in real runs. The development log is in [DEVELOPMENT_LOG.md](DEVELOPMENT_LOG.md).

**Stack:** Python, Claude Agent SDK, OpenAI Codex app server, Gemini (Antigravity CLI), Swift (macOS window), JavaScript (web app), Java (Android share app).
