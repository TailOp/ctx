#!/usr/bin/env python3
"""End-to-end test of ctx: builds a system repo from this checkout's files, an
instance from it, and a second clone, all under a temp directory, and walks
install, the commit check, update and sync. Standard library only.

    python3 .ctx/tests/test_ctx.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.dirname(os.path.dirname(HERE))
PY = sys.executable
ENV = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid",
           GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.invalid",
           GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull, GIT_TERMINAL_PROMPT="0")
passed = 0


def sh(cwd, *cmd, expect=0, stdin=None):
    r = subprocess.run(cmd, cwd=cwd, env=ENV, capture_output=True, text=True, input=stdin, encoding="utf-8")
    out = r.stdout + r.stderr
    if expect is not None and r.returncode != expect:
        raise AssertionError(f"{' '.join(cmd)} in {cwd}: exit {r.returncode}, wanted {expect}\n{out}")
    return out


def git(cwd, *a, **kw):
    return sh(cwd, "git", *a, **kw)


def ctx(cwd, *a, **kw):
    return sh(cwd, PY, ".ctx/ctx.py", *a, **kw)


def put(cwd, path, text):
    full = os.path.join(cwd, path)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def ok(name, cond, detail=""):
    global passed
    if not cond:
        raise AssertionError(f"FAILED: {name}\n{detail}")
    passed += 1
    print(f"  ok  {name}")


def note(about="A test note; open when testing", body="Body.\n", tier="on-demand"):
    return f"---\ntier: {tier}\nabout: {about}\n---\n# Note\n\n{body}"


def commit_refused(inst, path, text, needle, name):
    put(inst, path, text)
    git(inst, "add", "--", path)
    out = git(inst, "commit", "-m", "x", expect=1)
    ok(name, needle in out, out)
    git(inst, "restore", "--staged", "--", path)
    if os.path.exists(os.path.join(inst, path)) and git(inst, "ls-files", "--", path).strip() == "":
        os.remove(os.path.join(inst, path))
    else:
        git(inst, "checkout", "--", path)


def main():
    tmp = tempfile.mkdtemp(prefix="ctx-test-")
    system, inst, bare, other = (os.path.join(tmp, n) for n in ("system", "inst", "data.git", "other"))
    try:
        # the system repo, from this checkout's files (tracked or not, minus caches)
        files = subprocess.run(["git", "ls-files", "-co", "--exclude-standard"], cwd=SRC, capture_output=True,
                               text=True).stdout.split("\n")
        for f in [f for f in files if f and not f.startswith("corpus/")]:
            os.makedirs(os.path.dirname(os.path.join(system, f)) or system, exist_ok=True)
            shutil.copy2(os.path.join(SRC, f), os.path.join(system, f))
        git(system, "init", "-q", "-b", "main")
        git(system, "add", "-A")
        git(system, "commit", "-q", "-m", "system 1")
        ok("the system repo's own check is clean", "clean" in ctx(system, "check", "--all"))
        ok("update in the system repo is a no-op", "nothing to update" in ctx(system, "update"))

        # install, path A
        git(tmp, "init", "-q", "--bare", "-b", "main", bare)
        git(tmp, "clone", "-q", system, inst)
        out = ctx(inst, "doctor", expect=1)
        ok("doctor fails before init and says how", "ctx.py init" in out, out)
        ctx(inst, "init", "--origin", bare)
        ok("init: upstream is the system, fetch-only",
           git(inst, "remote", "get-url", "upstream").strip() == system
           and "no-push" in git(inst, "remote", "get-url", "--push", "upstream"))
        ok("init: origin is the data repo", git(inst, "remote", "get-url", "origin").strip() == bare)
        ok("init: hooks path set", git(inst, "config", "core.hooksPath").strip() == ".ctx/hooks")
        ok("init: corpus/README.md and INDEX.md committed",
           {"corpus/README.md", "corpus/INDEX.md"} <= set(git(inst, "ls-files").split()))
        ok("init: tree clean", git(inst, "status", "--porcelain").strip() == "")
        git(inst, "push", "-q", "-u", "origin", "main")
        out = ctx(inst, "doctor")
        ok("doctor passes after init, warning on unfilled parts", "installed" in out and "to fill" in out, out)
        ok("the `git ctx` alias works", "clean" in git(inst, "ctx", "check", "--all"))
        ok("init twice is harmless", "already an instance" in ctx(inst, "init"))

        # the commit check
        put(inst, "corpus/it/README.md", note("IT, the domain's parent file", tier="usually"))
        put(inst, "corpus/it/firewall.md", note(body="See [`README.md`](README.md) § Note.\n"))
        git(inst, "add", "--", "corpus/it")
        git(inst, "commit", "-q", "-m", "it: the firewall")
        idx = open(os.path.join(inst, "corpus/INDEX.md"), encoding="utf-8").read()
        ok("a good commit passes and the index gets its rows",
           "`firewall.md`" in idx and "`README.md` (usually)" in idx and "## `it/`" in idx, idx)
        ok("the index went into the commit, tree clean", git(inst, "status", "--porcelain").strip() == "")

        commit_refused(inst, "corpus/it/a.md", note(body="[x](gone.md)\n"), "dead link", "a dead link is refused")
        commit_refused(inst, "corpus/it/a.md", note(body="[`f`](firewall.md) § Nothing like this here\n"),
                       "no heading", "a dead § reference is refused")
        commit_refused(inst, "corpus/it/a.md", "# No frontmatter\n", "no index entry", "a file with no frontmatter is refused")
        commit_refused(inst, "corpus/it/a.md", note(tier="sometimes"), "tier is", "a bad tier is refused")
        commit_refused(inst, "corpus/it/a.md", note(about="x" * 301), "the cap is", "an over-long about: is refused")
        commit_refused(inst, "corpus/it/a.md", note(body="key: sk-ant-" + "a1B2" * 8 + "\n"), "secret", "a secret is refused")
        commit_refused(inst, "corpus/it/data.csv", "a,b\n", "declare it", "an undeclared non-markdown file is refused")
        commit_refused(inst, "AGENTS.md", "# mine now\n", "system file", "an edit to a system file is refused")
        commit_refused(inst, "corpus/INDEX.md", "# hand-edited\n", "nothing is left to commit",
                       "a hand edit to INDEX.md alone is refused")
        ok("after the refusals the tree is clean", git(inst, "status", "--porcelain").strip() == "",
           git(inst, "status", "--porcelain"))

        # a partial commit (git commit -- <path>) leaves no staged INDEX behind
        put(inst, "corpus/it/backup.md", note("Backups; open before any restore"))
        git(inst, "add", "--", "corpus/it/backup.md")
        git(inst, "commit", "-q", "-m", "it: backups", "--", "corpus/it/backup.md")
        ok("a commit by path settles the index", git(inst, "status", "--porcelain").strip() == "",
           git(inst, "status", "--porcelain"))
        ok("check --json", json.loads(ctx(inst, "check", "--all", "--json"))["ok"] is True)
        base = git(inst, "rev-parse", "origin/main").strip()
        git(inst, "push", "-q", "origin", "main")

        # update: a release reaches the instance by a merge, no conflict
        put(system, ".ctx/VERSION", "0.1.1\n")
        put(system, "AGENTS.md", open(os.path.join(system, "AGENTS.md"), encoding="utf-8").read() + "\nA new line.\n")
        git(system, "commit", "-q", "-am", "system 2")
        out = ctx(inst, "update")
        ok("update merges the release", "-> 0.1.1" in out and ctx(inst, "version").strip() == "0.1.1", out)
        ok("the merge is a real merge", len(git(inst, "rev-list", "--parents", "-1", "HEAD").split()) == 3)
        ok("update twice: up to date", "up to date" in ctx(inst, "update"))
        head = git(inst, "rev-parse", "HEAD").strip()
        ok("CI's range check passes over an update", "clean" in ctx(inst, "check", "--all", "--range", f"{base}..{head}"))
        put(inst, "INSTALL.md", "edited here\n")
        git(inst, "commit", "-q", "--no-verify", "-am", "bypassed")
        out = ctx(inst, "check", "--all", "--range", f"{base}..HEAD", expect=1)
        ok("CI's range check catches a bypassed system edit", "INSTALL.md is a system file" in out, out)
        ok("doctor fails on an edited system file", "ctx repair" in ctx(inst, "doctor", expect=1))
        put(system, "INSTALL.md", "changed upstream\n")
        git(system, "commit", "-q", "-am", "system 3")
        out = ctx(inst, "update", expect=1)
        ok("an update that conflicts aborts, changes nothing, and names the repair",
           "ctx repair" in out and git(inst, "status", "--porcelain").strip() == "", out)
        out = ctx(inst, "repair")
        ok("repair restores the system's file through the commit check", "restored INSTALL.md" in out, out)
        ctx(inst, "update")
        ok("the update merges after the repair", "changed upstream" in open(os.path.join(inst, "INSTALL.md")).read())
        ok("doctor is content again", "installed" in ctx(inst, "doctor"))
        git(inst, "push", "-q", "origin", "main")

        # a second machine: clone, setup, and sync at session start
        git(tmp, "clone", "-q", bare, other)
        ok("a fresh clone has no hooks until setup", "not active" in ctx(other, "doctor", expect=1))
        out = ctx(other, "session-start", stdin='{"source": "startup"}')
        ok("session-start sets the clone up and prints the brief",
           "ctx session brief (startup)" in out and git(other, "config", "core.hooksPath").strip() == ".ctx/hooks", out)
        ok("the brief lists recent corpus commits", "it: backups" in out, out)
        put(other, "corpus/it/vpn.md", note("The VPN; open before any remote-access question"))
        git(other, "add", "--", "corpus/it/vpn.md")
        git(other, "commit", "-q", "-m", "it: the vpn")
        git(other, "push", "-q", "origin", "main")
        out = ctx(inst, "session-start", stdin='{"source": "startup"}')
        ok("session-start pulls what another machine pushed",
           "Pulled 1 commit" in out and os.path.exists(os.path.join(inst, "corpus/it/vpn.md")), out)
        out = ctx(inst, "session-start", "--json", stdin='{"source": "new"}')
        ok("session-start --json is Copilot's shape", "ctx session brief" in json.loads(out)["additionalContext"])
        ok("compact prints the reminder only", "After compaction" in ctx(inst, "session-start", stdin='{"source": "compact"}'))

        # both sides write: the generated index does not conflict
        put(other, "corpus/it/dns.md", note("DNS"))
        git(other, "add", "--", "corpus/it/dns.md")
        git(other, "commit", "-q", "-m", "it: dns")
        git(other, "push", "-q", "origin", "main")
        put(inst, "corpus/it/mail.md", note("Mail"))
        git(inst, "add", "--", "corpus/it/mail.md")
        git(inst, "commit", "-q", "-m", "it: mail")
        out = ctx(inst, "session-start", stdin="{}")
        ok("the brief says when the clones have diverged", "pull --no-rebase" in out, out)
        git(inst, "pull", "-q", "--no-rebase", "--no-edit", "origin", "main")
        ok("a two-sided merge does not conflict on INDEX.md", git(inst, "diff", "--name-only", "--diff-filter=U").strip() == "")
        idx = open(os.path.join(inst, "corpus/INDEX.md"), encoding="utf-8").read()
        ok("after the merge the index holds both sides' rows", "`dns.md`" in idx and "`mail.md`" in idx, idx)
        put(inst, "corpus/it/mail.md", note("Mail; open before any mail-flow question"))
        git(inst, "add", "--", "corpus/it/mail.md")
        git(inst, "commit", "-q", "-m", "it: mail, the about line")
        ok("the next commit leaves a clean tree and a clean check",
           git(inst, "status", "--porcelain").strip() == "" and "clean" in ctx(inst, "check", "--all"),
           git(inst, "status", "--porcelain") + ctx(inst, "check", "--all", expect=None))

        # install, path B: an existing private repo with a README, system merged in
        b = os.path.join(tmp, "cloud")
        git(tmp, "init", "-q", "-b", "main", b)
        put(b, "README.md", "# my repo\n")
        git(b, "add", "-A")
        git(b, "commit", "-q", "-m", "initial")
        git(b, "remote", "add", "origin", bare)
        git(b, "remote", "add", "upstream", system)
        git(b, "fetch", "-q", "upstream", "main")
        git(b, "merge", "--allow-unrelated-histories", "--no-edit", "upstream/main", expect=None)
        git(b, "checkout", "--theirs", "README.md")
        git(b, "add", "README.md")
        git(b, "commit", "-q", "--no-edit")
        ctx(b, "init")
        ok("path B: an instance on an existing repo", "installed" in ctx(b, "doctor", expect=None)
           and git(b, "remote", "get-url", "upstream").strip() == system)
        print(f"\n{passed} checks passed.")
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except AssertionError as e:
        print(e, file=sys.stderr)
        sys.exit(1)
