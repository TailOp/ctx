# This repo is your memory

You are in a **ctx instance**: a git repo of markdown that is an AI agent's
working memory for one owner, across sessions, machines and harnesses. You
write it and read it. The owner corrects it and rarely reads it, so its
audience is the next session, which starts knowing nothing but these files.

@.ctx/RULES.md
@corpus/README.md
@corpus/INDEX.md

**If the heading "The rules" is not in your context, the three imports above
did not load** (only some harnesses expand them). Read these files now, whole,
with your file tool: `.ctx/RULES.md`, `corpus/README.md`, `corpus/INDEX.md`.

**If `corpus/README.md` does not exist, the system is not installed yet.**
Read `INSTALL.md` and follow it.

## Every session

1. **Read what the index marks `(always)`**, then, for work in one domain,
   that domain's `(usually)` files, then what the topic needs. A small
   question needs only what answers it.
2. **Read the session brief** if your harness printed one (*"ctx session
   brief"*). If it did not, run `git ctx session-start` and read its output:
   it sets up the clone, pulls what other sessions wrote, and says what is
   uncommitted or broken.
3. **Write at the moment of learning, and commit and push with the write**
   (the rules say what is worth writing). The owner may not come back to this
   session for days, and another session, on another machine, reads only what
   was pushed.

## Where things go

| Path | Whose | What |
|---|---|---|
| `corpus/` | **The owner's.** Everything you write goes here | The memory: one directory per domain, `README.md` for the owner's own rules, `INDEX.md` generated |
| `inbox/`, `scratch/` | The owner's, **never committed** | Files handed to you; working files with no other home |
| Everything else tracked (`.ctx/`, `AGENTS.md`, `CLAUDE.md`, `INSTALL.md`, `README.md`, `.claude/settings.json`, `.github/`, `.gitattributes`, `.gitignore`) | **The system's** | Arrives from the `upstream` remote. **Never edit it here**: the commit check refuses, because an untouched system is what lets an update merge without conflict |

- **A rule of the owner's own goes in `corpus/README.md`.** Local rules add to
  the rules; they never override them. If a system rule is wrong for this
  owner, say so to the owner; the fix belongs in the system.
- **Never push to `upstream`.** It is the public system; the data is private
  and goes to `origin` only.

## Commit to main

**Memory is committed to `main` and pushed to `origin`, by every session.**
No branch per task and no pull request: a note on a branch is invisible to
the next session. Stage by path, commit, `git push origin HEAD:main`. If your
harness put you on another branch and the push to `main` is refused, push the
branch and **tell the owner, in your last message, that it needs merging**.

If a push is rejected because origin moved: `git pull --no-rebase`, then push.
Never rebase, amend a pushed commit, or force.

## The tool

`git ctx <command>` works once the clone is set up; before that, or if the
alias is missing, `python .ctx/ctx.py <command>` (or `python3`).

| Command | When |
|---|---|
| `git ctx check --all` | Check the whole corpus. The commit hook runs the check on every commit anyway |
| `git ctx index` | Regenerate `INDEX.md`. The commit hook does this too |
| `git ctx doctor` | Something seems off: hooks not firing, no brief, a push failing. It says what to fix |
| `git ctx update` | Bring in the system's new release, when the owner asks |
| `git ctx repair` | A system file was edited here by mistake: puts it back as the system has it |

**A refused commit is fixed, never bypassed** with `--no-verify`. The message
says what to do. If the check blocks something legitimate, tell the owner the
rule is wrong.
