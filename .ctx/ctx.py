#!/usr/bin/env python3
"""ctx - a markdown memory in git, and its mechanical rules as code.

  ctx check             what a commit would hold (the git index); exit 1 on a
                        violation. The pre-commit hook runs this.
  ctx check --all       the working tree, every tracked file. Add --json for a
                        machine reader, --range A..B to also check that no
                        commit in the range edited a system file (CI).
  ctx index             regenerate every INDEX.md (--staged: from the git index,
                        staging the result; --settle: after a partial commit).
  ctx brief             the session brief: generated state, not memory.
  ctx session-start     setup, sync with origin, then the brief. What a
                        harness's session-start hook calls (--json: as
                        {"additionalContext": ...}, for Copilot). Always exits 0.
  ctx setup             what a clone does not carry: the hooks path, the
                        `git ctx` alias, the merge driver. Idempotent.
  ctx init              turn a fresh clone of the system into an instance:
                        remotes, corpus/, first commit.
  ctx doctor            is this instance installed right? Says what to fix.
  ctx update            merge the system's new release from upstream.
  ctx repair            put system files edited here back as the system has
                        them, in one commit.
  ctx version

Layout: the owner's data is everything under corpus/. Every other tracked
path listed in SYSTEM is the system's, arrives from the `upstream` remote, and
is never edited in an instance. That is what keeps an update free of conflicts.

Standard library only, Python 3.8+, runs on Linux, macOS and native Windows.
An internal error never blocks a commit: the hook fails open.
"""
import fnmatch
import json
import os
import posixpath
import re
import subprocess
import sys
import time

DATA = "corpus"          # the owner's data; everything the check and the index look at
SYSTEM = (".ctx/", ".claude/settings.json", ".github/workflows/ctx.yml", ".github/hooks/ctx.json",
          "AGENTS.md", "CLAUDE.md", "INSTALL.md", "README.md", "LICENSE", ".gitattributes", ".gitignore")
TIERS = ("always", "usually", "on-demand")
ABOUT_CAP = 300          # characters; a row that restates findings is a second home
ROOT_CAP = 200           # the same, for a line shown in the root index: every session loads that one
READ_CAP = 60000         # bytes; past it a file no longer fits one read
GROW_LINES = 60          # net lines one commit adds to an existing file: always said
GROW_SOME = 15           # said from this many when the file also grew GROW_30D
GROW_30D = 20 * 1024     # bytes a file grew in 30 days
BRIEF_CAP = 9000         # characters; Claude Code cuts a hook's output at 10,000
BRIEF_DAYS = 7
BRIEF_COMMITS = 15
FETCH_TIMEOUT = 10       # seconds the session start waits for origin
SIZE_MARKERS = re.compile(r"split pending:|accepted at two read calls", re.I)
BYTES_PER_TOKEN = 3.0    # a rough figure for prose; measure your own

SECRETS = [
    ("private key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("Anthropic key", re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}")),
    ("OpenAI-style key", re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_-]{32,}")),
    ("GitHub token", re.compile(r"\b(?:ghp|gho|ghs|ghu|github_pat)_[A-Za-z0-9_]{30,}")),
    ("AWS key id", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("Slack token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}")),
    ("JWT", re.compile(r"\beyJ[A-Za-z0-9_-]{15,}\.eyJ[A-Za-z0-9_-]{15,}\.[A-Za-z0-9_-]{10,}")),
    ("credential assignment", re.compile(
        r"(?i)\b(?:password|passwd|secret|token|api[_-]?key)\b\s*[:=]\s*[\"']?"
        r"(?=[A-Za-z0-9+/_-]*[0-9])(?=[A-Za-z0-9+/_-]*[a-z])(?=[A-Za-z0-9+/_-]*[A-Z])"
        r"[A-Za-z0-9+/_-]{24,}")),
]


def git(*args, check=True, timeout=None, env=None):
    r = subprocess.run(("git",) + args, capture_output=True, timeout=timeout, env=env)
    if check and r.returncode:
        raise RuntimeError(f"git {' '.join(args)}: {r.stderr.decode(errors='replace').strip()}")
    return r.stdout


def gits(*args, **kw):
    """git, as stripped text; empty on failure."""
    try:
        return git(*args, check=False, **kw).decode("utf-8", errors="replace").strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def ok(*args, **kw):
    try:
        return subprocess.run(("git",) + args, capture_output=True, **kw).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def toplevel():
    root = git("rev-parse", "--show-toplevel").decode().strip()
    os.chdir(root)
    return root


def write(path, text):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def version():
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "VERSION"), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return "unknown"


def is_system(path):
    return any(path == s or (s.endswith("/") and path.startswith(s)) for s in SYSTEM)


def in_data(path):
    return path.startswith(DATA + "/")


class Tree:
    """The tracked files, read from the working tree or from the git index."""

    def __init__(self, staged):
        self.staged = staged
        self.root = toplevel()
        self.blobs = {}
        for line in git("ls-files", "-s", "-z").decode("utf-8", errors="replace").split("\0"):
            if line:
                meta, path = line.split("\t", 1)
                self.blobs[path] = meta.split()[1]
        self.paths = sorted(self.blobs)
        self.data = [p for p in self.paths if in_data(p)]
        self.instance = bool(self.data)
        self.dirs = set()
        for p in self.paths:
            d = posixpath.dirname(p)
            while d:
                self.dirs.add(d)
                d = posixpath.dirname(d)
        self._cache = {}

    def read(self, path):
        if path not in self._cache:
            if self.staged:
                data = git("cat-file", "blob", self.blobs[path])
            else:
                try:
                    with open(path, "rb") as f:
                        data = f.read()
                except OSError:       # deleted in the working tree, not yet staged
                    data = b""
            self._cache[path] = data.replace(b"\r\n", b"\n")
        return self._cache[path]

    def text(self, path):
        return self.read(path).decode("utf-8", errors="replace")

    def size(self, path):
        return len(self.read(path))


def generated(path):
    return posixpath.basename(path) == "INDEX.md"


def frontmatter(text):
    """The leading --- block as a dict; `file <glob>` keys kept as they are."""
    if not text.startswith("---\n"):
        return None
    end = text.find("\n---\n", 3)
    if end < 0:
        return None
    fm = {}
    for line in text[4:end].split("\n"):
        if ": " in line and not line[:1].isspace():
            k, v = line.split(": ", 1)
            fm[k.strip()] = v.strip()
    return fm


# ---------------------------------------------------------------- the index

class Entry:
    def __init__(self, path, tier, about, kb):
        self.path, self.tier, self.about, self.kb = path, tier, about, kb


def rel(path):
    """A data path as the index shows it: without the corpus/ prefix."""
    return path[len(DATA) + 1:] if in_data(path) else path


def collect(tree):
    """Every index entry, the subject folders, and what is wrong with either."""
    problems, entries, folders, declared = [], {}, {}, {}
    fms = {}
    for p in tree.data:
        if p.endswith(".md") and not generated(p):
            fms[p] = frontmatter(tree.text(p))
    for p, fm in fms.items():
        if fm is None or "tier" not in fm or "about" not in fm:
            problems.append(f"{p}: no index entry - open the file with\n"
                            f"      ---\n      tier: on-demand\n      about: <one line: what is in it and when to open it>\n      ---")
            continue
        if fm["tier"] not in TIERS:
            problems.append(f"{p}: tier is '{fm['tier']}', not one of {', '.join(TIERS)}")
        for key in ("about", "folder"):
            if "](" in fm.get(key, ""):
                problems.append(f"{p}: `{key}:` holds a link - the line is shown in an INDEX.md in another "
                                f"directory, where a relative link breaks; name the path in backticks")
        if not fm["about"]:
            problems.append(f"{p}: `about:` is empty")
        entries[p] = Entry(p, fm["tier"], fm["about"], tree.size(p) / 1024)
        if posixpath.basename(p) == "README.md":
            d = posixpath.dirname(p)
            if "folder" in fm and d != DATA:
                folders[d] = fm["folder"]
            for k, v in fm.items():
                if k.startswith("file "):
                    tier, _, about = v.partition(" | ")
                    declared[posixpath.join(d, k[5:].strip())] = (tier.strip(), about.strip(), p)
    used = set()
    for p in tree.data:
        if p.endswith(".md") or posixpath.basename(p).startswith("."):
            continue
        hit = next((g for g in declared if fnmatch.fnmatchcase(p, g)), None)
        if hit is None:
            problems.append(f"{p}: no index entry - declare it in the frontmatter of the README.md above it: "
                            f"`file <path from that README>: on-demand | <one line>`")
            continue
        used.add(hit)
        tier, about, _ = declared[hit]
        if tier not in TIERS:
            problems.append(f"{declared[hit][2]}: `file {hit}` has tier '{tier}'")
        entries[p] = Entry(p, tier, about, tree.size(p) / 1024)
    for g in set(declared) - used:
        problems.append(f"{declared[g][2]}: declares `file` {g}, which matches no tracked file")
    for p, fm in fms.items():
        if fm is None:
            continue
        for key in ("about", "folder"):
            n = len(fm.get(key, ""))
            root = key == "folder" or folder_of(p, folders) is None
            cap = ROOT_CAP if root else ABOUT_CAP
            if n > cap:
                where = "the root index, which every session loads" if root else "its folder's index"
                problems.append(f"{p}: `{key}:` is {n} characters, the cap is {cap} for a line shown in {where} - "
                                f"say what the file holds and when to open it; findings and history stay in the file")
    return entries, folders, problems


def folder_of(path, folders):
    d = posixpath.dirname(path)
    while d:
        if d in folders:
            return d
        d = posixpath.dirname(d)
    return None


def row(e, base):
    r = posixpath.relpath(e.path, base)
    mark = "" if e.tier == "on-demand" else f" ({e.tier})"
    return f"| `{r}`{mark} | {e.kb:.0f} | {e.about} |"


def order(e):
    return (TIERS.index(e.tier) if e.tier in TIERS else 9, e.path.count("/"), e.path)


def domain_of(path):
    parts = rel(path).split("/")
    return parts[0] if len(parts) > 1 else ""


def render(tree, entries, folders):
    """{path: text} for corpus/INDEX.md and one INDEX.md per subject folder."""
    if not tree.instance:
        return {}
    out = {}
    by_folder = {d: [] for d in folders}
    top = {}
    for e in entries.values():
        d = folder_of(e.path, folders)
        if d:
            by_folder[d].append(e)
        else:
            top.setdefault(domain_of(e.path), []).append(e)

    for d, es in by_folder.items():
        lines = [f"# Index of `{rel(d)}/`", "",
                 "**Generated by `ctx index` from each file's frontmatter; never edited by hand.** "
                 "To change a row, change the `about:` line at the top of the file. "
                 "`README.md` is the folder's parent file: read it first. "
                 "A file is `on-demand` unless marked.", "",
                 "| File | KB | What is in it |", "|---|---|---|"]
        lines += [row(e, d) for e in sorted(es, key=lambda e: (posixpath.basename(e.path) != "README.md", order(e)))]
        out[posixpath.join(d, "INDEX.md")] = "\n".join(lines) + "\n"

    md = [e for e in entries.values() if e.path.endswith(".md")]
    total = sum(e.kb for e in md)
    always = sum(e.kb for e in md if e.tier == "always")
    tok = lambda kb: f"{kb * 1024 / BYTES_PER_TOKEN / 1000:.0f}k"
    usually = {}
    for e in md:
        if e.tier == "usually":
            usually[domain_of(e.path) or "root"] = usually.get(domain_of(e.path) or "root", 0) + e.kb
    lines = [
        "# Index: every file, its tier, what is in it", "",
        "**Generated by `ctx index` from each file's frontmatter; never edited by hand.** "
        "To change a row, change the `about:` line at the top of the file; the commit regenerates this. "
        "A subject folder is one row here and has its own generated `INDEX.md`.", "",
        "| Tier | Meaning |", "|---|---|",
        "| `always` | Read at the start of every session, whatever the topic |",
        "| `usually` | Read at the start of every session *in that domain* |",
        "| `on-demand` | Read when the topic needs it; the row says which topic |", "",
        "**A file is `on-demand` unless its row is marked. Paths are relative to this file's directory; "
        "under a domain's heading, to that domain.**", "",
        f"Sizes are KB on disk, computed at each commit: **{total:.0f} KB of markdown in {len(md)} files, "
        f"about {tok(total)} tokens**. A file of 60 KB or more is due a split. "
        "**Working set:** `always` is @@ALWAYS@@"
        + ("; `usually` adds " + ", ".join(f"{d} {kb:.0f} KB" for d, kb in sorted(usually.items())) if usually else "")
        + ".", "",
    ]
    for dom in sorted(set(top) | {d[len(DATA) + 1:].split("/")[0] for d in folders} | {""}, key=lambda d: (d != "", d)):
        base = posixpath.join(DATA, dom) if dom else DATA
        lines += [f"## `{dom}/`" if dom else "## Root", "",
                  "| File | KB | What is in it |", "|---|---|---|"]
        rows = [(order(e), row(e, base)) for e in top.get(dom, [])]
        if dom == "":
            rows.append(((0, 0, "INDEX.md"), "| `INDEX.md` (always, this file) | | The map, generated |"))
        for d in sorted(folders):
            if domain_of(d + "/x") == dom:
                es = by_folder[d]
                rows.append(((3, 0, d), f"| `{posixpath.relpath(d, base)}/` (folder, {len(es)} files, its own `INDEX.md`) | "
                                        f"{sum(e.kb for e in es):.0f} | {folders[d]} |"))
        lines += [r for _, r in sorted(rows)] + [""]
    text = "\n".join(lines)
    own = len(text.encode()) / 1024     # the root index is itself in the always tier
    out[posixpath.join(DATA, "INDEX.md")] = text.replace(
        "@@ALWAYS@@", f"{always + own:.0f} KB, about {tok(always + own)} tokens, this index's {own:.0f} KB included")
    return out


def index_cmd(args):
    if "--settle" in args:
        # After `git commit <paths>` the INDEX the hook staged went into the
        # commit through git's temporary index; the real index still holds the
        # old one and shows it as a staged revert. Restage what HEAD has.
        toplevel()
        stale = [p for p in git("diff", "--cached", "--name-only", "-z").decode().split("\0")
                 if p and generated(p)]
        fresh = [p for p in stale if not git("diff", "--name-only", "HEAD", "--", p).strip()]
        if fresh:
            git("add", "--", *fresh)
        return 0
    staged = "--staged" in args
    tree = Tree(staged)
    entries, folders, _ = collect(tree)
    want = render(tree, entries, folders)
    changed = []
    for p in [p for p in tree.data if generated(p) and p not in want]:
        if staged:
            git("rm", "-q", "-f", "--", p)
        elif os.path.exists(p):
            os.remove(p)
        changed.append(p)
    for p, text in want.items():
        old = tree.text(p) if p in tree.blobs else None
        if old == text:
            if staged and (not os.path.exists(p) or open(p, encoding="utf-8").read() != text):
                write(p, text)
            continue
        rows = lambda x: re.sub(r"\d+", "", x)   # sizes move with every commit; a row's words do not
        if (staged and old is not None and rows(old) != rows(text)
                and git("diff", "--cached", "--name-only", "--", p).strip()):
            print(f"ctx: {p} is generated - the edit staged for it was replaced. "
                  f"Change the `about:` line in the file the row is for.", file=sys.stderr)
        write(p, text)
        if staged:
            git("add", "--", p)
        changed.append(p)
    if not staged and changed:
        print("regenerated: " + ", ".join(changed))
    return 0


# ---------------------------------------------------------------- the check

FENCE = re.compile(r"^(```|~~~)")
LINK = re.compile(r"\[(?:[^\[\]]|\[[^\[\]]*\])*\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)")
HEADING = re.compile(r"^#{1,6}\s+(.*?)\s*#*\s*$")
WORD = re.compile(r"[^\W_][\w@&'’./:-]*")


def prose(text):
    """The text with fenced and indented code blanked, line structure kept, so
    links and § inside code are not read as references."""
    out, fence = [], False
    for line in text.split("\n"):
        if FENCE.match(line.lstrip()):
            fence = not fence
            out.append("")
        elif fence or line.startswith("    "):
            out.append("")
        else:
            out.append(line)
    return "\n".join(out)


def words(s):
    s = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", s)       # a link reads as its text
    s = re.sub(r"[*`_~\\]", "", s)
    return [w.strip(".,:;'’-").lower() for w in WORD.findall(s) if w.strip(".,:;'’-")]


BOLD_LEAD = re.compile(r"(?:^|\n)[ \t]*(?:[-*>][ \t]+|\d+\.[ \t]+)?\*\*(.{1,300}?)\*\*", re.S)


def headings(tree, path, cache={}):
    """What a § may cite: the # headings, and the bold run-in that opens a
    paragraph or a list item."""
    if path not in cache:
        hs, fence, body = [], False, []
        for line in tree.text(path).split("\n"):
            if FENCE.match(line.lstrip()):
                fence = not fence
            elif not fence:
                m = HEADING.match(line)
                if m:
                    hs.append(words(m.group(1)))
                body.append(line)
        hs += [words(m.group(1)) for m in BOLD_LEAD.finditer("\n".join(body))]
        cache[path] = hs
    return cache[path]


STOP = ("the", "a", "an", "what", "how", "why", "where", "when", "who", "on", "in", "of", "and", "to", "for")
CITE_END = re.compile(r"[)\];|]|\*\*|[.,:](?=\s)|\s[—–-]\s|\n\s*\n")


def section_ok(cite, hs):
    """Does the text after § name a heading? A citation is a run of a heading's
    words, usually its opening ones, and it often runs on into the sentence
    with nothing to mark its end. So: the longest opening run of the citation
    that appears, in order, inside some heading has to be two words or more -
    or one word, when the citation ends there or the word is not a filler.
    Lenient on purpose: this blocks a commit, so it only fires when nothing in
    the target resembles the cite."""
    end = CITE_END.search(cite)
    short = words(cite[:end.start()] if end else cite)
    c = words(cite)[:8]
    if not c:
        return True
    for h in hs:
        for k in range(len(c), 0, -1):
            run = c[:k]
            if any(h[i:i + k] == run for i in range(len(h) - k + 1)):
                if k >= 2 or len(short) <= 1 or c[0] not in STOP:
                    return True
                break
        if h and c[0].isdigit() and h[0] == c[0]:     # `§ 7` against `## 7. A numbered heading`
            return True
    return False


def resolve(src, target):
    """A link target as a repo path; None when it is not ours to check."""
    if re.match(r"^[a-z][a-z0-9+.-]*:", target, re.I) or target.startswith(("/", "#", "~")):
        return None
    target = target.split("#", 1)[0].split("?", 1)[0]
    if not target:
        return None
    p = posixpath.normpath(posixpath.join(posixpath.dirname(src), target))
    if p.startswith(".."):
        return None          # outside the repo
    return p


def nearest(tree, missing):
    """Where a dead link's file may have gone: a tracked file of the same name."""
    name = posixpath.basename(missing)
    hits = [p for p in tree.paths if posixpath.basename(p) == name]
    return f"; a file of that name is at {', '.join(hits[:3])}" if hits else ""


def check_refs(tree, problems):
    for src in tree.data:
        if not src.endswith(".md") or generated(src):
            continue
        flat = prose(tree.text(src))
        for m in LINK.finditer(flat):
            # a link written inside an inline code span is an example, not a link
            before = flat[flat.rfind("\n\n", 0, m.start()) + 1:m.start()]
            if before.count("`") % 2 == 1 and "`" not in m.group(0)[:2]:
                continue
            p = resolve(src, m.group(1))
            if p is None:
                continue
            line = flat.count("\n", 0, m.start()) + 1
            if p in tree.blobs:
                if p.endswith(".md") and not generated(p):
                    tail = flat[m.end():m.end() + 160]
                    s = re.match(r"\s*,?\s*§\s*(?!§)", tail)
                    if s:
                        cite = re.split(r"\n\s*\n", tail[s.end():])[0]
                        if not section_ok(cite, headings(tree, p)):
                            shown = " ".join(cite.split())[:50]
                            problems.append(f"{src}:{line}: § {shown}… - no heading or bold paragraph lead in {p} "
                                            f"starts that way; cite the heading's opening words")
            elif p not in tree.dirs and p != ".":
                problems.append(f"{src}:{line}: dead link ({m.group(1)}) - {p} is not a tracked file"
                                f"{nearest(tree, p)}; fix the link, or `git add` the file in this commit")


def staged_changes():
    """[(status, path)] of what the commit would change."""
    out = []
    for line in gits("diff", "--cached", "--name-status", "--no-renames").split("\n"):
        if "\t" in line:
            st, p = line.split("\t", 1)
            out.append((st, p))
    return out


SYSTEM_HELP = ("is a system file: it arrives from the `upstream` remote and is never edited here, so that an "
               "update merges without conflict. Unstage it (`git restore --staged --worktree <path>`). A rule of "
               f"the owner's own goes in {DATA}/README.md; a change to the system goes to the system's repo; "
               "a new release arrives with `git ctx update`; a system file edited here by mistake is put "
               "back with `git ctx repair`")


def system_base():
    """The newest system commit this instance holds: where its history and the
    last fetched upstream meet. Empty when upstream was never fetched here."""
    if not ok("rev-parse", "--verify", "-q", "refs/remotes/upstream/main"):
        return ""
    return gits("merge-base", "HEAD", "refs/remotes/upstream/main")


def system_drift(base):
    """System paths whose content in HEAD is not the system's own."""
    if not base:
        return []
    return [p for p in gits("diff", "--name-only", "--no-renames", base, "HEAD").split("\n") if p and is_system(p)]


def check_system(tree, problems):
    """In an instance, a commit that is not a merge leaves the system's files
    alone - except to put one back as the system has it (`ctx repair`)."""
    if not tree.instance or os.path.exists(os.path.join(gits("rev-parse", "--git-dir"), "MERGE_HEAD")):
        return
    base = system_base()
    for st, p in staged_changes():
        if not is_system(p):
            continue
        theirs = gits("rev-parse", "-q", "--verify", f"{base}:{p}") if base else ""
        if base and (theirs == tree.blobs.get(p, "") if st != "D" else not theirs):
            continue
        problems.append(f"{p} {SYSTEM_HELP}")


def check_range(tree, rng, problems):
    """CI: the same, over pushed commits. First-parent only: an update's merge
    brings the system's own commits in on its second parent."""
    if not tree.instance or re.match(r"^0+\.\.", rng) or ".." not in rng:
        return
    if not ok("rev-parse", "--verify", "-q", rng.split("..")[0] + "^{commit}"):
        return
    for c in gits("rev-list", "--first-parent", "--no-merges", rng).split():
        for p in gits("diff-tree", "--no-commit-id", "--name-only", "--no-renames", "-r", c).split("\n"):
            if p and is_system(p):
                problems.append(f"commit {c[:8]}: {p} {SYSTEM_HELP}")


def check_secrets(tree, all_files, problems):
    if all_files:
        chunks = [(p, tree.text(p)) for p in tree.paths
                  if not p.endswith((".pdf", ".png", ".jpg", ".jpeg", ".gif", ".zip")) and not is_system(p)]
    else:
        diff = git("diff", "--cached", "-U0", "--no-color").decode("utf-8", errors="replace")
        chunks, cur, buf = [], None, []
        for line in diff.split("\n"):
            if line.startswith("+++ "):
                if cur:
                    chunks.append((cur, "\n".join(buf)))
                cur, buf = line[6:], []
            elif line.startswith("+") and cur:
                buf.append(line[1:])
        if cur:
            chunks.append((cur, "\n".join(buf)))
        if os.path.exists(os.path.join(gits("rev-parse", "--git-dir"), "MERGE_HEAD")):
            chunks = [(p, t) for p, t in chunks if not is_system(p)]
        for st, p in staged_changes():
            if st == "A" and (posixpath.basename(p) == ".env" or p.endswith(".env")):
                problems.append(f"{p}: an .env file - credentials never enter the repo; keep it outside and "
                                f"write down only where it is")
    for p, text in chunks:
        for name, rx in SECRETS:
            m = rx.search(text)
            if m:
                problems.append(f"{p}: looks like a secret ({name}: {m.group(0)[:12]}…) - credentials never enter "
                                f"the repo, and git history is permanent. Keep it outside the repo and write down "
                                f"only where it is")
                break


def check_size(tree, warnings, only=None, pending=None):
    for p in tree.data:
        if not p.endswith(".md") or generated(p) or (only is not None and p not in only):
            continue
        n = tree.size(p)
        if n <= READ_CAP:
            continue
        mark = SIZE_MARKERS.search("\n".join(tree.text(p).split("\n")[:40]))
        if mark and pending is not None and mark.group(0).lower().startswith("split"):
            pending.append(p)
        if not mark:
            warnings.append(f"{p} is {n / 1024:.0f} KB, past one read - split it by subject, or write "
                            f"'Split pending: <the parts>' in its first 40 lines (RULES § Structure and size)")


def check_growth(tree, warnings):
    stat = gits("diff", "--cached", "--numstat", "--diff-filter=M").split("\n")
    base = gits("rev-list", "-1", "--before=30 days ago", "HEAD")
    for line in stat:
        parts = line.split("\t")
        if len(parts) != 3 or not parts[2].endswith(".md") or generated(parts[2]) or parts[0] == "-" \
                or not in_data(parts[2]):
            continue
        net, p = int(parts[0]) - int(parts[1]), parts[2]
        notes = []
        if net >= GROW_SOME:
            notes.append(f"+{net} lines in this commit")
        if base and net >= GROW_SOME:
            r = subprocess.run(["git", "cat-file", "-s", f"{base}:{p}"], capture_output=True)
            if r.returncode == 0:
                was, now = int(r.stdout), tree.size(p)
                if now - was >= GROW_30D:
                    notes.append(f"{was / 1024:.0f} to {now / 1024:.0f} KB in 30 days")
        if net >= GROW_LINES or len(notes) == 2:
            warnings.append(f"{p}: {', '.join(notes)} - a finding replaces what it supersedes; "
                            f"a dated section per session is how files grow (RULES § Pruning)")


def run_check(all_files, rng=None):
    tree = Tree(staged=not all_files)
    problems, warnings, pending = [], [], []
    entries, folders, p1 = collect(tree)
    problems += p1
    check_refs(tree, problems)
    check_secrets(tree, all_files, problems)
    stale = []
    if all_files:
        check_size(tree, warnings, pending=pending)
        for p, text in render(tree, entries, folders).items():
            if p not in tree.blobs or tree.text(p) != text:
                stale.append(p)
        if rng:
            check_range(tree, rng, problems)
    else:
        check_system(tree, problems)
        changed = {p for st, p in staged_changes() if st in ("A", "M")}
        check_size(tree, warnings, changed)
        check_growth(tree, warnings)
    return tree, problems, warnings, pending, stale


def check_cmd(args):
    all_files = "--all" in args
    rng = args[args.index("--range") + 1] if "--range" in args and args.index("--range") + 1 < len(args) else None
    tree, problems, warnings, pending, stale = run_check(all_files or bool(rng), rng)
    problems += [f"{p} is not what `ctx index` generates - run `git ctx index` and commit it" for p in stale]
    if "--json" in args:
        print(json.dumps({"ok": not problems, "problems": problems, "warnings": warnings}, ensure_ascii=False, indent=1))
        return 1 if problems else 0
    out = sys.stderr
    if warnings:
        print("ctx check, warnings (the commit goes through):", file=out)
        for w in warnings:
            print(f"  {w}", file=out)
    if problems:
        what = "are wrong in the tree" if all_files or rng else "block this commit"
        print(f"ctx check: {len(problems)} thing(s) {what}. Fix them and commit again; never bypass with "
              f"--no-verify - if a rule blocks something legitimate, tell the owner the rule is wrong.", file=out)
        for p in problems:
            print(f"  {p}", file=out)
        return 1
    if all_files or rng:
        print(f"ctx check: clean ({len(tree.data)} files under {DATA}/)")
    return 0


# ---------------------------------------------------------------- setup, init, doctor, update

HOOKS = ".ctx/hooks"
NO_PUSH = "no-push://data-never-goes-upstream"


def upstream_url():
    try:
        with open(".ctx/UPSTREAM", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#"):
                    return line
    except OSError:
        pass
    return ""


def setup(quiet=False):
    """What a clone does not carry. Safe to run at every session start."""
    toplevel()
    want = [("core.hooksPath", HOOKS),
            ("alias.ctx", "!sh .ctx/ctx"),
            ("merge.ctx-index.name", "INDEX.md is generated: keep ours, the next commit regenerates it"),
            ("merge.ctx-index.driver", "true")]
    did = []
    for k, v in want:
        if gits("config", "--local", "--get", k) != v:
            git("config", "--local", k, v)
            did.append(k)
    if gits("remote", "get-url", "upstream") and gits("remote", "get-url", "--push", "upstream") != NO_PUSH:
        git("remote", "set-url", "--push", "upstream", NO_PUSH)
        did.append("upstream is fetch-only")
    if os.name == "posix":
        for name in os.listdir(HOOKS) + ["../ctx"]:
            p = os.path.join(HOOKS, name)
            if os.path.isfile(p) and not os.access(p, os.X_OK):
                os.chmod(p, 0o755)
    if not quiet:
        print("ctx setup: " + (", ".join(did) + " set" if did else "nothing to do"))
    return 0


def setup_cmd(args):
    return setup(quiet="--quiet" in args)


LOCAL_RULES = DATA + "/README.md"


def init_cmd(args):
    toplevel()
    if os.path.exists(LOCAL_RULES):
        print(f"ctx init: {LOCAL_RULES} exists, so this is already an instance. Run `git ctx doctor`.")
        return 0
    origin = args[args.index("--origin") + 1] if "--origin" in args and args.index("--origin") + 1 < len(args) else ""
    remotes = gits("remote").split()
    if "upstream" not in remotes:
        if "origin" in remotes:
            git("remote", "rename", "origin", "upstream")       # a fresh clone of the system
        elif upstream_url():
            git("remote", "add", "upstream", upstream_url())
    if origin and "origin" not in gits("remote").split():
        git("remote", "add", "origin", origin)
    branch = gits("symbolic-ref", "--short", "-q", "HEAD")
    if branch != "main":
        git("checkout", "-q", "-B", "main")
    setup(quiet=True)
    with open(".ctx/templates/README.md", encoding="utf-8") as f:
        write(LOCAL_RULES, f.read())
    git("add", "--", LOCAL_RULES)
    index_cmd(["--staged"])
    r = subprocess.run(["git", "commit", "-q", "-m",
                        f"ctx: a new instance on ctx {version()}\n\ncorpus/ is the owner's; everything else "
                        f"arrives from upstream."])
    if r.returncode:
        print("ctx init: the first commit failed (see above). Usually `git config user.name` and "
              "`user.email` are not set. Set them, then `git commit` again.", file=sys.stderr)
        return 1
    print(f"ctx init: instance created on ctx {version()}. {LOCAL_RULES} holds the owner's own rules.")
    if "origin" not in gits("remote").split():
        print("  No `origin` yet: create a PRIVATE repo for the data and `git remote add origin <url>`, "
              "then `git push -u origin main`.")
    print("  Next: `git ctx doctor`.")
    return 0


def claude_md_above():
    """A CLAUDE.md beside or above the repo switches AGENTS.md off in Claude
    Code. The repo's own CLAUDE.md is the system's and only imports AGENTS.md."""
    found, d = [], os.getcwd()
    own = os.path.join(d, "CLAUDE.md")
    while True:
        for name in ("CLAUDE.md", "CLAUDE.local.md", os.path.join(".claude", "CLAUDE.md")):
            if os.path.exists(os.path.join(d, name)) and os.path.join(d, name) != own:
                found.append(os.path.join(d, name))
        up = os.path.dirname(d)
        if up == d:
            return found
        d = up


def doctor_cmd(args):
    toplevel()
    res = []   # (level, text): ok, warn, FAIL
    add = lambda lvl, text: res.append((lvl, text))
    v = sys.version_info
    add("ok" if v >= (3, 8) else "FAIL", f"Python {v.major}.{v.minor}" + ("" if v >= (3, 8) else " - 3.8 or newer is needed"))
    add("ok", gits("--version"))
    add("ok", f"ctx {version()}")
    if not os.path.exists(LOCAL_RULES):
        add("FAIL", f"{LOCAL_RULES} is missing: this is not an instance yet. Run `python .ctx/ctx.py init`")
    hp = gits("config", "--get", "core.hooksPath")
    if hp == HOOKS and gits("config", "--get", "alias.ctx"):
        add("ok", "git hooks and the `git ctx` alias are set")
    else:
        add("FAIL", "the git hooks are not active in this clone, so commits are not checked. Run `python .ctx/ctx.py setup`")
    if not ((gits("config", "user.name") or os.environ.get("GIT_AUTHOR_NAME"))
            and (gits("config", "user.email") or os.environ.get("GIT_AUTHOR_EMAIL"))):
        add("FAIL", "git has no user.name or user.email, so no commit can be made. Ask the owner for both and "
                    "`git config --global user.name ...`, `git config --global user.email ...`")
    up, orig = gits("remote", "get-url", "upstream"), gits("remote", "get-url", "origin")
    if up:
        add("ok", f"upstream (the system, fetch-only): {up}")
    else:
        add("warn", "no `upstream` remote: `git ctx update` will use the address in .ctx/UPSTREAM"
                    + ("" if upstream_url() else ", which is empty - `git remote add upstream <the system repo's URL>`"))
    if not orig:
        add("FAIL", "no `origin` remote: the data exists only in this clone. The owner creates a PRIVATE, empty repo "
                    "on their forge; then `git remote add origin <url>` and `git push -u origin main`")
    elif up and orig == up:
        add("FAIL", "`origin` is the system's repo. The data needs a PRIVATE repo of the owner's own: "
                    "`git remote set-url origin <url>`")
    else:
        add("ok", f"origin (the owner's data): {orig}")
        branch = gits("symbolic-ref", "--short", "-q", "HEAD")
        if not ok("rev-parse", "--verify", "-q", f"origin/{branch}"):
            add("warn", f"`{branch}` has never been pushed: `git push -u origin {branch}`")
        else:
            ahead = gits("rev-list", "--count", f"origin/{branch}..HEAD")
            if ahead not in ("", "0"):
                add("warn", f"{ahead} commit(s) not pushed: `git push`")
    branch = gits("symbolic-ref", "--short", "-q", "HEAD")
    if branch != "main":
        add("warn", f"on branch `{branch or 'detached HEAD'}`, not `main`: memory is committed to main, so that every "
                    f"session on every machine reads the same state")
    if not os.path.exists(".claude/settings.json"):
        add("warn", ".claude/settings.json is missing, so Claude Code prints no session brief")
    for p in claude_md_above():
        add("warn", f"{p} exists: in Claude Code a CLAUDE.md beside or above the repo switches AGENTS.md off, "
                    f"so a session started here may not load the rules. Move its content into {LOCAL_RULES} "
                    f"and remove it (ask the owner first if it is theirs)")
    drift = system_drift(system_base())
    if drift:
        add("FAIL", f"system files were edited in this instance ({', '.join(drift[:5])}), so the next update will "
                    f"conflict. Run `git ctx repair`; a rule of the owner's own belongs in {LOCAL_RULES}")
    if os.path.exists(LOCAL_RULES):
        try:
            _, problems, warnings, _, stale = run_check(True)
            if problems:
                add("FAIL", f"`ctx check --all` finds {len(problems)} problem(s); run `git ctx check --all` and fix them")
            elif stale:
                add("warn", "INDEX.md is stale; the next commit regenerates it (or `git ctx index`)")
            else:
                add("ok", "ctx check --all: clean")
        except Exception as e:
            add("warn", f"the check could not run: {e!r}")
        if "<!-- to fill" in open(LOCAL_RULES, encoding="utf-8").read():
            add("warn", f"{LOCAL_RULES} still has unfilled parts (search it for `to fill`): ask the owner and fill them")
    for lvl, text in res:
        print(f"{lvl:>4}  {text}")
    fails = sum(1 for lvl, _ in res if lvl == "FAIL")
    warns = sum(1 for lvl, _ in res if lvl == "warn")
    print(f"ctx doctor: {'not installed right - fix each FAIL above and run it again' if fails else 'installed'}"
          f"{f', {warns} warning(s)' if warns else ''}.")
    return 1 if fails else 0


def ensure_upstream():
    if not gits("remote", "get-url", "upstream"):
        if not upstream_url():
            return False
        git("remote", "add", "upstream", upstream_url())
    if gits("remote", "get-url", "--push", "upstream") != NO_PUSH:
        git("remote", "set-url", "--push", "upstream", NO_PUSH)
    return True


NO_UPSTREAM = ("no `upstream` remote and no address in .ctx/UPSTREAM. "
               "`git remote add upstream <the system repo's URL>`, then run this again.")


def repair_cmd(args):
    """Put every system file back as the system has it, in one commit."""
    toplevel()
    if not os.path.exists(LOCAL_RULES):
        print("ctx repair: this is the system's own repo (no corpus/), nothing to repair.")
        return 0
    if not ensure_upstream():
        print("ctx repair: " + NO_UPSTREAM, file=sys.stderr)
        return 1
    git("fetch", "--quiet", "--no-tags", "upstream", "main", timeout=120)
    base = system_base()
    drift = system_drift(base)
    if not drift:
        print("ctx repair: every system file is as the system has it.")
        return 0
    if gits("status", "--porcelain", "--untracked-files=no"):
        print("ctx repair: the working tree has uncommitted changes. Commit them first.", file=sys.stderr)
        return 1
    for p in drift:
        if ok("cat-file", "-e", f"{base}:{p}"):
            git("checkout", base, "--", p)
        else:
            git("rm", "-q", "-f", "--", p)
    r = subprocess.run(["git", "commit", "-q", "-m", "ctx: system files restored to the system's version\n\n"
                        + "\n".join(drift)], capture_output=True)
    if r.returncode:
        print("ctx repair: the commit failed:\n" + (r.stderr or r.stdout).decode(errors="replace"), file=sys.stderr)
        return 1
    print(f"ctx repair: restored {', '.join(drift)}. What was in them is in `git log -p`; a rule of the owner's "
          f"own belongs in {LOCAL_RULES}. Run `git push`.")
    return 0


def update_cmd(args):
    toplevel()
    if not os.path.exists(LOCAL_RULES):
        print("ctx update: this is the system's own repo (no corpus/), nothing to update.")
        return 0
    ref = args[args.index("--ref") + 1] if "--ref" in args and args.index("--ref") + 1 < len(args) else "main"
    if not ensure_upstream():
        print("ctx update: " + NO_UPSTREAM, file=sys.stderr)
        return 1
    src = "upstream"
    if gits("status", "--porcelain", "--untracked-files=no"):
        print("ctx update: the working tree has uncommitted changes. Commit them first, then update.", file=sys.stderr)
        return 1
    try:
        git("fetch", "--quiet", "--no-tags", src, ref, timeout=120)
    except Exception as e:
        print(f"ctx update: could not fetch {ref} from {src}: {e}", file=sys.stderr)
        return 1
    new = gits("rev-parse", "FETCH_HEAD")
    if ok("merge-base", "--is-ancestor", new, "HEAD"):
        print(f"ctx update: up to date (ctx {version()}).")
        return 0
    was = version()
    newv = gits("show", f"{new}:.ctx/VERSION") or "?"
    r = subprocess.run(["git", "merge", "--no-ff", "--no-edit", "-m",
                        f"ctx: update the system {was} -> {newv}" if was != newv
                        else f"ctx: update the system to {new[:7]} ({newv})", new], capture_output=True)
    if r.returncode:
        conflicted = gits("diff", "--name-only", "--diff-filter=U")
        subprocess.run(["git", "merge", "--abort"], capture_output=True)
        print("ctx update: the merge did not go through and was aborted; nothing changed.\n"
              + (f"  Conflicts in: {conflicted}\n  A conflict means a system file was edited in this instance. "
                 f"Run `git ctx repair` (it puts the system's files back; the local edit stays in `git log -p` "
                 f"and belongs in {LOCAL_RULES}), then `git ctx update` again.\n" if conflicted else "")
              + (r.stderr or r.stdout).decode(errors="replace").strip(), file=sys.stderr)
        return 1
    setup(quiet=True)
    moved = f"{was} -> {newv}" if was != newv else f"{newv}, system commit {new[:7]}"
    print(f"ctx update: {moved}, merged as {gits('rev-parse', '--short', 'HEAD')}.")
    notes = gits("show", f"{new}:.ctx/CHANGES.md")
    if notes:
        print("  What changed is in .ctx/CHANGES.md; read its top entry.")
    if "--push" in args:
        r = subprocess.run(["git", "push", "origin", "HEAD"], capture_output=True)
        if r.returncode:
            print("ctx update: merged, but the push was refused:\n  "
                  + (r.stderr or r.stdout).decode(errors="replace").strip()
                  + "\n  If the refusal names a workflow file, this release changes .github/workflows/ and an "
                    "automated token may not push that: run `git ctx update` and `git push` from a session "
                    "under the owner's own login instead.", file=sys.stderr)
            return 1
        print("  pushed.")
    else:
        print("  Run `git push`.")
    return 0


# ---------------------------------------------------------------- the brief

def hook_payload():
    """A harness hands the hook a JSON payload on stdin; a terminal does not."""
    try:
        if sys.stdin is None or sys.stdin.isatty():
            return {}
        data = sys.stdin.read()
        return json.loads(data) if data.strip() else {}
    except Exception:
        return {}


COMPACT = """## After compaction

AGENTS.md and what it imports are back in context. What is not: every other
file read before the compaction. Re-read whole any file you are about to rely
on or edit; a summary of a memory file drops its corrections.

Before continuing: `git status --short` for edits of your own that are not
committed yet, and commit what is coherent. If the owner gave a go for a
specific act before the compaction and the act is not done, confirm it is
still wanted before acting on the summary's word for it."""


def sync(lines):
    """Bring the clone level with origin when that is safe; say so when it is not."""
    branch = gits("symbolic-ref", "--short", "-q", "HEAD")
    if not gits("remote", "get-url", "origin"):
        lines.append("No `origin` remote: the data exists only in this clone. `git ctx doctor` says what to do.")
        return
    if not branch:
        lines.append("Detached HEAD: check out `main` before writing.")
        return
    if not ok("fetch", "--quiet", "origin", timeout=FETCH_TIMEOUT):
        lines.append("Could not reach origin (offline?): working from the local copy, which may be behind.")
    if branch != "main":
        lines.append(f"On branch `{branch}`, not `main`. Memory goes to main (AGENTS.md § Commit to main): if this "
                     f"harness cannot push to main, say so to the owner at the end, so the branch gets merged.")
    remote = f"origin/{branch}" if ok("rev-parse", "--verify", "-q", f"origin/{branch}") else (
        "origin/main" if ok("rev-parse", "--verify", "-q", "origin/main") else "")
    if not remote:
        lines.append("Nothing has been pushed to origin yet: `git push -u origin main`.")
        return
    counts = gits("rev-list", "--left-right", "--count", f"HEAD...{remote}").split()
    ahead, behind = (int(counts[0]), int(counts[1])) if len(counts) == 2 else (0, 0)
    dirty = bool(gits("status", "--porcelain", "--untracked-files=no"))
    if behind and not ahead and not dirty:
        if ok("merge", "--ff-only", "-q", remote):
            lines.append(f"Pulled {behind} commit(s) from {remote}: another session wrote since this clone last synced.")
        else:
            lines.append(f"{behind} commit(s) behind {remote} and the fast-forward failed: `git pull` before writing.")
    elif behind:
        lines.append(f"{behind} commit(s) behind {remote}, with {'uncommitted changes' if dirty else f'{ahead} local commit(s)'} "
                     f"here: commit, then `git pull --no-rebase` (a merge; never a rebase or a force) before writing more.")
    elif ahead:
        lines.append(f"{ahead} commit(s) here are not on {remote}: `git push`.")


def brief_text(source="startup", do_sync=False):
    toplevel()
    if source == "compact":
        return COMPACT
    lines = [f"## ctx session brief ({source}) - generated state, not memory", ""]
    if not os.path.exists(LOCAL_RULES):
        lines.append("This clone is not an instance yet (no corpus/). Read INSTALL.md and install it.")
        return "\n".join(lines)
    if do_sync:
        sync(lines)
    lines.append(f"ctx {version()}. HEAD: {gits('log', '-1', '--format=%h %ad %s', '--date=short')[:140]}")
    dirty = gits("status", "--porcelain")
    if dirty:
        lines.append("Uncommitted:")
        now = time.time()
        for row_ in dirty.split("\n")[:20]:
            st, f = row_[:2], row_[3:].strip('"')
            try:
                age = f"  (last written {int((now - os.path.getmtime(f)) / 60)} min ago)"
            except OSError:
                age = ""
            lines.append(f"  {st} {f}{age}")
        lines.append("  ^ Recent: another session may be mid-edit - stage only files you edited, by path. "
                     "Old: left by a session that never wrapped up - commit it as found, saying so.")
    else:
        lines.append("Working tree: clean")
    try:
        _, problems, warnings, pending, stale = run_check(True)
        found = problems + warnings + [f"{p} is stale; the next commit regenerates it" for p in stale]
        if pending:
            found.append("split pending, named in the header: " + " ".join(pending))
        if found:
            lines.append("The check over the whole corpus finds:")
            lines += [f"  {x}" for x in found[:15]]
            if len(found) > 15:
                lines.append(f"  ... and {len(found) - 15} more: `git ctx check --all`")
    except Exception as e:
        lines.append(f"(the check could not run: {e!r})")
    log = gits("log", f"--since={BRIEF_DAYS} days ago", "--no-merges", "--format=%h %ad %s", "--date=short", "--", DATA)
    if log:
        rows = [r[:150] for r in log.split("\n")]
        lines += ["", f"Committed to the corpus in the last {BRIEF_DAYS} days (newest first):"]
        lines += [f"  {r}" for r in rows[:BRIEF_COMMITS]]
        if len(rows) > BRIEF_COMMITS:
            lines.append(f"  ... and {len(rows) - BRIEF_COMMITS} older: `git log --since='{BRIEF_DAYS} days ago' --oneline`")
    text = "\n".join(lines)
    return text if len(text) <= BRIEF_CAP else text[:BRIEF_CAP] + "\n... (cut: the brief has a size budget)"


def brief_cmd(args):
    source = args[args.index("--source") + 1] if "--source" in args and args.index("--source") + 1 < len(args) else "startup"
    print(brief_text(source))
    return 0


def session_start_cmd(args):
    payload = hook_payload()
    source = str(payload.get("source") or payload.get("trigger") or "startup")
    try:
        if source != "compact":
            setup(quiet=True)
        text = brief_text(source, do_sync=source != "compact")
    except Exception as e:
        text = (f"ctx session-start: could not build the brief ({e!r}). Read AGENTS.md and carry on; "
                f"`python .ctx/ctx.py doctor` says what is wrong.")
    # Claude Code adds a hook's plain stdout to the context; Copilot reads only this JSON key.
    print(json.dumps({"additionalContext": text}) if "--json" in args else text)
    return 0


COMMANDS = {"check": check_cmd, "index": index_cmd, "brief": brief_cmd, "session-start": session_start_cmd,
            "setup": setup_cmd, "init": init_cmd, "doctor": doctor_cmd, "update": update_cmd, "repair": repair_cmd}
FAIL_OPEN = ("check", "index", "brief", "session-start")


def main():
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    args = sys.argv[1:]
    if args and args[0] in ("version", "--version"):
        print(version())
        return 0
    if not args or args[0] not in COMMANDS:
        print(__doc__.split("\n\nLayout:")[0])
        return 0 if not args or args[0] in ("help", "-h", "--help") else 2
    try:
        return COMMANDS[args[0]](args[1:])
    except Exception as e:
        if args[0] in FAIL_OPEN:   # a broken checker must never cost a session its commit or its start
            print(f"ctx {args[0]}: internal error, not blocking: {e!r}", file=sys.stderr)
            return 0
        print(f"ctx {args[0]}: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
