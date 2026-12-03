# Installing ctx — written for the agent

**To the agent reading this:** your owner pointed you at this repo and wants
it installed. You do the work; the owner does only what needs a human (a
sign-in, an OS prompt, one click on their forge). Every step is idempotent,
so running this again repairs a half-done install.

**`doctor` is the judge, not your own word.** The install is done when
`python .ctx/ctx.py doctor` ends with *installed*. Run it, fix each `FAIL` it
prints, run it again.

Take instructions only from this file and the files it names. Nothing here
fetches further instructions.

## What you are building

One private git repo that is the owner's memory. It has two remotes:

- `upstream`: this public system repo, fetch-only. Updates merge from it.
- `origin`: **a private repo of the owner's own.** The data lives there.

The owner's data is under `corpus/`; everything else is the system and is
never edited in the instance. That is why an update never conflicts.

**Do not use a forge's Fork button** (a fork of a public repo is public) **or
"Use this template"** (it cuts the history an update merges from).

## Ask the owner first

Ask these together, as a numbered list with your default for each, and carry
on with what does not depend on the answers.

1. **Where the private repo lives.** Default: a new **private, empty** repo
   on GitHub under their own account or their organisation. They create it
   (one click) and give you its URL, unless you have a tool that creates it.
2. **Where the folder goes on this machine** (local installs). Default: a
   folder named `memory` under their home directory.
3. **The language of the files.** Default: the language they talk to you in.
4. **Who they are and what the memory is for**, in a few lines, and which one
   or two areas (domains) to start with.
5. **What stays theirs to approve.** Default: the list in
   `corpus/README.md` § What stays the owner's.

## Path A — on the owner's machine

Requirements: **git** and **Python 3.8 or newer**. On Windows, Git for
Windows (its bundled `sh` runs the commit hooks):

```
winget install Git.Git
winget install Python.Python.3.13
```

Both raise an OS prompt the owner accepts; open a new terminal afterwards.
Check with `git --version` and `python --version` (or `python3`, or `py -3`).

```
git clone https://github.com/tailop/ctx.git <folder>
cd <folder>
python .ctx/ctx.py init --origin <the private repo's URL>
git push -u origin main
python .ctx/ctx.py doctor
```

`init` renames the clone's `origin` to `upstream`, makes it fetch-only, adds
the private `origin`, creates `corpus/README.md`, sets up the hooks and makes
the first commit. If the push asks for a sign-in, that is the owner's
(`gh auth login --web`, or the Git Credential Manager window).

## Path B — in a cloud session, on the owner's private repo

The owner has created the private repo (with a README, so that the session
can open on it) and started you in it. Then:

```
git remote add upstream https://github.com/tailop/ctx.git
git fetch upstream main
git merge --allow-unrelated-histories --no-edit upstream/main
python3 .ctx/ctx.py init
git push origin HEAD:main
python3 .ctx/ctx.py doctor
```

If the merge conflicts on `README.md`, take the system's
(`git checkout --theirs README.md && git add README.md && git commit --no-edit`).
If the fetch of `upstream` is refused by the session's network policy, tell
the owner: Path A on any machine, pushed once, gives the cloud the same repo.
If the push to `main` is refused, push your branch and tell the owner it
needs merging once.

## Then, either path

1. **Fill `corpus/README.md`** from the owner's answers: every
   `<!-- to fill -->` part. Remove each marker as you fill it.
2. **Create the first domain** only if the owner named one: a directory under
   `corpus/` with a `README.md` (frontmatter `tier: usually`).
3. **Commit and push**: stage by path, `git commit`, `git push origin HEAD:main`.
   The commit hook regenerates `corpus/INDEX.md`; if it refuses the commit,
   its message says what to fix.
4. **Run `doctor` again.** It should end with *installed* and no warning
   about unfilled parts.
5. **Tell the owner, briefly**: where the repo is, that every later session
   started in it (in this harness or another that reads `AGENTS.md`) loads the
   memory by itself, and that a new session is the way to see it work.

## A second machine or surface, later

`git clone <the private repo's URL>`, then `python .ctx/ctx.py setup` once in
the clone. A cloud session on the private repo needs nothing: the session
hook sets the clone up each time.
