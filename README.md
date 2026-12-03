# ctx

**Agents: to install this, read [`INSTALL.md`](INSTALL.md). In an installed
instance, read [`AGENTS.md`](AGENTS.md).**

A working memory for an AI agent, as markdown in git. The agent writes it and
reads it; you correct it. It works with any agent that reads `AGENTS.md` and
writes through git: Claude Code (terminal, desktop, cloud sessions), GitHub
Copilot, Codex, Cursor.

- **Your data is a private repo of your own.** Everything you and the agent
  write is under `corpus/`.
- **The system is this repo**: the rules the agent writes by
  ([`.ctx/RULES.md`](.ctx/RULES.md)), a commit check that enforces the
  mechanical ones (dead links, a generated index, secrets), a session brief,
  and an installer the agent runs itself.
- **Updates merge.** Your repo keeps this one as a fetch-only `upstream`
  remote. System files and your files never overlap, so `git ctx update`
  merges a new release without conflict, and a weekly CI job does it for you.

## Getting it

Open your agent and say: *"Install https://github.com/tailop/ctx for me."* It reads
`INSTALL.md`, asks you a few questions, and does the rest. What it needs from
you: a private, empty repo on your forge, and on your own machine git and
Python 3.8+.

Do not fork this repo: a fork of a public repo is public.

## Day to day

Start the agent in the repo's folder (or a cloud session on the repo) and
work. It reads the memory at the start, writes what it learns as it goes, and
commits and pushes to `main`. `git ctx doctor` says whether an install is
healthy.

## Layout

| Path | Whose |
|---|---|
| `corpus/` | Yours: the memory, your own rules in `corpus/README.md`, a generated `INDEX.md` |
| `inbox/`, `scratch/` | Yours, never committed |
| everything else | The system's, from `upstream`, never edited in your repo |

MIT licensed. Made by [Tailop](https://tailop.se).
