#!/usr/bin/env python3
# @tool vendor=any kind=upstream purpose=the local PR viewer: every PR we sent upstream, by repo and group, with its state, CI, reviews, what it waits on and what needs us now
"""pr-view.py -- a page of every PR we sent upstream, and what needs us.

Reads every send folder under thingino/records/upstream-reviews/ that has a
send-state.tsv (id and PR URL; send.sh writes it), with its manifest.tsv
(repo, draft, depends), board.tsv (group, waits_on) and, when present,
pending.tsv (id, state, what, public, note: a result still to post as a
comment; state is waiting, in or posted; public is the shared page's
wording). thingino/records/upstream/landed.tsv (pr, commit, note) names the PRs a
maintainer landed as commits of his own and then closed (gtxaspec's way for
raptor): such a PR shows as landed, with its commit, and counts as merged for
the counts and for what depends on it. no-reply.tsv beside it (pr, until, why)
names a comment that asks nothing of us: nothing said up to that day counts as
unanswered. A PR of a documentation repository (DOC_REPOS) is in the section
"Documentation" whatever its board.tsv says, and that section has a table for
each repository; a documentation PR of another repository gets there with that
group in board.tsv. What a PR waits on is its manifest depends plus every PR
named in board.tsv's waits_on (one that names no PR is shown as it is); a
merged one drops off the page by itself, and a PR of someone else's named there
is read from GitHub too. "Merge first" is worked out
from the same: the open PRs that wait on nothing, by how many open PRs wait on them.
One read-only GraphQL query per run reads each PR's state, draft, mergeability, CI,
reviews and comments.

"Act now" is: a reply from someone else after our last word, changes
requested, an unresolved review thread, CI failing, a merge conflict, a
dependency closed unmerged, a draft that waits on nothing still open,
and a result that is in but not yet posted.

    python3 pr-view.py                  the local page: OUT/index.html, OUT/pr-view.json,
                                        and the session-start lines in CACHE/pr-view-report.txt
    python3 pr-view.py --offline        re-render the local page from the last pr-view.json
    python3 pr-view.py --export FILE    write the shared page's input (public wording only), no fetch
    python3 pr-view.py --data FILE --public --out DIR
                                        the shared page from that input (what the GitHub Pages
                                        workflow runs)
OUT is --out, or CACHE/pr-view; CACHE is the CACHE or DEV_CACHE environment
variable. PR_VIEW_URL, when set, is printed in the report. Read-only on GitHub.
"""
import argparse
import csv
import datetime as dt
import glob
import html
import json
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.normpath(os.path.join(HERE, "../../.."))
SENDS = os.path.join(REPO, "thingino/records/upstream-reviews")
NOREPLY = os.path.join(REPO, "thingino/records/upstream/no-reply.tsv")
LANDED = os.path.join(REPO, "thingino/records/upstream/landed.tsv")
CACHE = os.environ.get("CACHE") or os.environ.get("DEV_CACHE") or ""
US = {"andylee77"}
BOARD = "https://github.com/users/andylee77/projects/2"
PUBLIC_TITLE = "SigmaStar Infinity6C: the upstream PRs"
PUBLIC_INTRO = ("The pull requests that bring the SigmaStar Infinity6C port (SSC377, SSC378) to Thingino and raptor, "
                "and the author's other open ones there, by topic. Waits on names only what is still open.")
WORDS = {"local": {"title": "Upstream PRs", "need": "need us", "act": "Act now", "last": "our last word",
                   "lastcol": "Last from them", "postcol": "Still to post", "refresh": "refreshed every 15 minutes",
                   "none": "Nothing needs us: no replies waiting, CI green or not run, no conflicts."},
         "public": {"title": PUBLIC_TITLE, "need": "next steps", "act": "Next steps", "last": "the author's last reply",
                    "lastcol": "Last reply", "postcol": "To follow", "refresh": "rebuilt every 30 minutes",
                    "none": "Nothing waits on the author: no replies waiting, CI green or not run, no conflicts."}}
W = WORDS["local"]
SHORT = {"gtxaspec/raptor-hal": "raptor-hal", "gtxaspec/raptor": "raptor",
         "thingino/firmware": "thingino-firmware", "themactep/thingino-onvif": "thingino-onvif"}
# a repository that moved: the send folders keep the links as sent, and GitHub's GraphQL finds no pull request by an old one
MOVED = {"themactep/thingino-firmware": "thingino/firmware"}

DOCS = "Documentation"
DOC_REPOS = {"gtxaspec/raptor-docs"}

BATCH = 40  # pull requests asked for in one query

FRAG = """fragment F on PullRequest {
  number title url state isDraft merged mergedAt closedAt createdAt updatedAt mergeable reviewDecision
  author { login }
  commits(last: 1) { nodes { commit { oid committedDate statusCheckRollup { state
    contexts(first: 40) { nodes { __typename
      ... on CheckRun { name conclusion status }
      ... on StatusContext { context state } } } } } } }
  comments(last: 20) { totalCount nodes { author { login __typename } createdAt url } }
  reviews(last: 20) { totalCount nodes { author { login __typename } state submittedAt url } }
  reviewThreads(first: 60) { nodes { isResolved } }
}"""


def tsv(path):
    if not os.path.exists(path):
        return []
    with open(path, newline="") as f:
        return list(csv.DictReader(f, delimiter="\t"))


def moved(s):
    """s with the links and references of a repository that moved under its name of today."""
    for old, new in MOVED.items():
        s = s.replace(old + "/pull/", new + "/pull/").replace(old + "#", new + "#")
    return s


def load_sends():
    prs = []
    landed = {moved(r["pr"]): r["commit"] for r in tsv(LANDED)}
    quiet = {moved(r["pr"]): r["until"] for r in tsv(NOREPLY)}
    for st in sorted(glob.glob(os.path.join(SENDS, "*/send-state.tsv"))):
        d = os.path.dirname(st)
        man = {r["id"]: r for r in tsv(os.path.join(d, "manifest.tsv"))}
        board = {r["id"]: r for r in tsv(os.path.join(d, "board.tsv"))}
        pend = {}
        for r in tsv(os.path.join(d, "pending.tsv")):
            pend.setdefault(r["id"], []).append(r)
        with open(st) as f:
            for line in f:
                p = line.rstrip("\n").split("\t")
                if len(p) < 2 or not p[1].startswith("https://github.com/"):
                    continue
                i, url = p[0], moved(p[1])
                m = man.get(i, {})
                b = board.get(i, {})
                dep = m.get("depends", "-")
                waits = b.get("waits_on", "-")
                repo = url.split("github.com/")[1].rsplit("/pull/", 1)[0]
                prs.append({"id": i, "url": url, "send": os.path.basename(d),
                            "repo": repo,
                            "number": int(url.rsplit("/", 1)[1]),
                            "group": DOCS if repo in DOC_REPOS else b.get("group", "-"),
                            "depends": [] if dep in ("-", "") else dep.split(","),
                            "waits": "" if waits in ("-", "") else moved(re.sub(r"\{PR:([^}]+)\}", r"\1", waits)),
                            "pending": pend.get(i, []),
                            "quiet": quiet.get(url.split("github.com/")[1].replace("/pull/", "#"), ""),
                            "landed": landed.get(url.split("github.com/")[1].replace("/pull/", "#"), "")})
    return prs


def export(prs, path):
    out = []
    for p in prs:
        q = {k: p[k] for k in ("id", "url", "repo", "number", "group", "depends", "waits", "landed", "quiet")}
        q["pending"] = [{"state": r["state"], "what": r.get("public") or "a camera result, to follow as a comment"}
                        for r in p["pending"] if r["state"] != "posted"]
        out.append(q)
    with open(path, "w") as f:
        json.dump(out, f, indent=1)
        f.write("\n")


def ask(parts):
    """The answers to these query parts. One query for every PR runs into GitHub's
    resource limit, which blanks fields at random (rc 1, the rest of the data beside
    it), so they go in batches; a batch it still cuts short is asked again in halves."""
    q = "query {\n" + "\n".join(parts) + "\n}\n" + (FRAG if any("...F" in x for x in parts) else "")
    why = ""
    for wait in (0, 3, 10):
        time.sleep(wait)
        try:
            r = subprocess.run(["gh", "api", "graphql", "-f", f"query={q}"], capture_output=True, text=True, timeout=60)
        except subprocess.TimeoutExpired:
            why = "no answer in 60 s"
            continue
        try:
            d = json.loads(r.stdout)
        except ValueError:
            why = (r.stderr.strip() or r.stdout.strip() or "an empty answer")[:400]
            continue
        # A PR that is gone or private stays empty, as "not read"; anything else is a cut answer.
        bad = [e for e in d.get("errors") or [] if e.get("type") not in ("NOT_FOUND", "FORBIDDEN")]
        if d.get("data") and not bad:
            return d["data"]
        why = (bad[0].get("message") if bad else d.get("message") or "no data")[:400]
        if len(parts) > 1 and any(e.get("type") == "RESOURCE_LIMITS_EXCEEDED" for e in bad):
            h = len(parts) // 2
            return {**ask(parts[:h]), **ask(parts[h:])}
    sys.exit(f"gh api graphql failed: {why}")


def fetch(prs):
    parts = []
    for k, p in enumerate(prs):
        parts.append(f'p{k}: resource(url: "{p["url"]}") {{ ... on PullRequest {{ ...F }} }}')
    # PRs of others that ours wait on
    known = {ref(p) for p in prs}
    others = sorted({x for p in prs for x in REF.findall(p["waits"])} - known)
    for k, x in enumerate(others):
        parts.append(f'x{k}: resource(url: "https://github.com/{x.replace("#", "/pull/")}") {{ ... on PullRequest '
                     '{ title url state isDraft merged reviewDecision author { login } } }')
    data = {}
    for i in range(0, len(parts), BATCH):
        data.update(ask(parts[i:i + BATCH]))
    for k, p in enumerate(prs):
        p["gh"] = data.get(f"p{k}") or {}
    return {x: data.get(f"x{k}") or {} for k, x in enumerate(others)}


REF = re.compile(r"[\w.-]+/[\w.-]+#\d+")


def ref(p):
    return f"{p['repo']}#{p['number']}"


def short(x):
    repo, n = x.split("#")
    return f"{SHORT.get(repo, repo.split('/')[1])}#{n}"


def is_bot(a):
    return not a or a.get("__typename") == "Bot" or a.get("login", "").endswith("[bot]")


def ci(g):
    nodes = (g.get("commits") or {}).get("nodes") or []
    roll = (nodes[0]["commit"].get("statusCheckRollup") if nodes else None) or {}
    st = roll.get("state")
    ctx = ((roll.get("contexts") or {}).get("nodes")) or []
    failed = [c.get("name") or c.get("context") for c in ctx
              if (c.get("conclusion") or c.get("state")) in ("FAILURE", "ERROR", "TIMED_OUT", "STARTUP_FAILURE")]
    waiting = [c.get("name") for c in ctx if c.get("conclusion") == "ACTION_REQUIRED"]
    if not st:
        return "none", "no checks reported", failed
    if waiting and st != "FAILURE":
        return "approval", "a run waits on a maintainer's approval", failed
    return st.lower(), {"success": "passing", "failure": "failing", "error": "error",
                        "pending": "running", "expected": "expected"}.get(st.lower(), st.lower()), failed


def is_in(p):
    """Merged, or closed after its commits landed (landed.tsv)."""
    g = p["gh"]
    return bool(g.get("merged") or (g.get("state") == "CLOSED" and p.get("landed")))


def graph(prs, others):
    """p["on"]: the still open PRs p waits on; returns {ref: info} and {ref: the open PRs
    that wait on it, directly or through another}."""
    by_id = {p["id"]: p for p in prs}
    info = {ref(p): {"title": p["gh"].get("title", ""), "url": p["url"], "state": p["state"], "by": ""} for p in prs}
    for x, g in others.items():
        info[x] = {"title": g.get("title", ""), "url": "https://github.com/" + x.replace("#", "/pull/"),
                   "state": "merged" if g.get("merged") else "closed" if g.get("state") == "CLOSED"
                   else "draft" if g.get("isDraft") else "ready" if g else "unknown",
                   "by": (g.get("author") or {}).get("login", "")}
    for p in prs:
        refs = [ref(by_id[d]) for d in p["depends"] if d in by_id] + REF.findall(p["waits"])
        p["refs"] = list(dict.fromkeys(refs))
        # words, where waits_on names no PR
        p["note"] = p["waits"] if p["waits"] and not REF.search(p["waits"]) else ""
        p["on"] = [x for x in p["refs"] if info[x]["state"] not in ("merged", "landed")] if p["state"] in ("ready", "draft") else []
    after = {}
    for p in prs:
        todo, seen = list(p["on"]), set()
        while todo:
            x = todo.pop()
            if x in seen:
                continue
            seen.add(x)
            after.setdefault(x, []).append(ref(p))
            todo += next((q["on"] for q in prs if ref(q) == x), [])
    return info, after


def analyse(prs, others):
    now = dt.datetime.now(dt.timezone.utc)
    for p in prs:
        g = p["gh"]
        p["title"] = g.get("title", "(not read)")
        if g.get("merged"):
            p["state"] = "merged"
        elif g.get("state") == "CLOSED" and p.get("landed"):
            p["state"] = "landed"
        elif g.get("state") == "CLOSED":
            p["state"] = "closed"
        elif g.get("isDraft"):
            p["state"] = "draft"
        elif g:
            p["state"] = "ready"
        else:
            p["state"] = "unknown"
        p["ci"], p["ci_text"], p["ci_failed"] = ci(g) if g else ("none", "not read", [])
        events = []
        for c in (g.get("comments") or {}).get("nodes") or []:
            events.append((c["createdAt"], (c.get("author") or {}).get("login", "?"), "comment", c["url"], is_bot(c.get("author"))))
        for r in (g.get("reviews") or {}).get("nodes") or []:
            events.append((r["submittedAt"] or "", (r.get("author") or {}).get("login", "?"), "review " + r["state"].lower().replace("_", " "), r["url"], is_bot(r.get("author"))))
        events.sort()
        ours = [e[0] for e in events if e[1] in US]
        # a push answers too: the head commit's date counts as our last word
        heads = (g.get("commits") or {}).get("nodes") or []
        pushed = (heads[0]["commit"].get("committedDate") or "") if heads else ""
        last_us = max(ours + [g.get("createdAt", ""), pushed]) if g else ""
        theirs = [e for e in events if e[1] not in US and not e[4]]
        # an approval asks nothing of us; a change request is the review rule's
        to_answer = [e for e in theirs if e[2] not in ("review approved", "review changes requested")]
        asked = [e[0] for e in theirs if e[2] == "review changes requested"]
        p["last_them"] = theirs[-1] if theirs else None
        p["comments"] = (g.get("comments") or {}).get("totalCount", 0) + (g.get("reviews") or {}).get("totalCount", 0)
        p["unresolved"] = sum(1 for t in ((g.get("reviewThreads") or {}).get("nodes") or []) if not t["isResolved"])
        upd = g.get("updatedAt")
        p["idle_days"] = (now - dt.datetime.fromisoformat(upd.replace("Z", "+00:00"))).days if upd else None
        p["updated"] = upd or ""
        act = []
        if p["state"] in ("ready", "draft"):
            unanswered = [e for e in to_answer if e[0] > last_us and e[0][:10] > p.get("quiet", "")]
            if unanswered:
                e = unanswered[-1]
                act.append(("reply", f"{e[1]} ({e[2]}) after {W['last']}", e[3]))
            if g.get("reviewDecision") == "CHANGES_REQUESTED" and (not asked or max(asked) > last_us):
                act.append(("review", "changes requested", p["url"]))
            if p["unresolved"]:
                act.append(("review", f"{p['unresolved']} unresolved review thread(s)", p["url"] + "/files"))
            if p["ci"] in ("failure", "error"):
                act.append(("ci", "CI failing" + (": " + ", ".join(p["ci_failed"][:4]) if p["ci_failed"] else ""), p["url"] + "/checks"))
            if g.get("mergeable") == "CONFLICTING":
                act.append(("conflict", "merge conflict with its base", p["url"]))
        for r in p["pending"]:
            if r["state"] == "in" and p["state"] in ("ready", "draft"):
                act.append(("result", f"result in, not yet posted: {r['what']}", p["url"]))
        p["act"] = act
    info, after = graph(prs, others)
    for p in prs:
        dead = [short(x) for x in p["on"] if info[x]["state"] == "closed"]
        if dead:
            p["act"].append(("dep", "waits on closed, unmerged " + ", ".join(dead), p["url"]))
        if p["state"] == "draft" and not p["on"] and not p["note"]:
            p["act"].append(("ready", "a draft that waits on nothing still open: mark ready?", p["url"]))
    return info, after


def esc(s):
    return html.escape(str(s), quote=True)


CSS = """
:root{--bg:#f7f7f5;--fg:#1d1d1b;--mute:#6b6b66;--line:#e2e1dc;--card:#fff;--act:#fff4e5;--actb:#e8a33d;
--ok:#1f7a4d;--bad:#b3261e;--warn:#9a6700;--draft:#6b6b66;--ready:#1f5fbf;--merged:#7a3fbf}
@media (prefers-color-scheme:dark){:root{--bg:#161615;--fg:#ecebe6;--mute:#9c9b95;--line:#2e2e2b;--card:#1f1f1d;
--act:#2b2212;--actb:#b97f22;--ok:#5bc48c;--bad:#f2867e;--warn:#e0b450;--draft:#9c9b95;--ready:#7fb0ff;--merged:#c39bf2}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:14px/1.45 system-ui,-apple-system,Segoe UI,sans-serif}
main{max-width:1280px;margin:0 auto;padding:20px 24px 48px}
h1{font-size:20px;margin:0 0 4px}h2{font-size:16px;margin:28px 0 8px}h3{font-size:13px;margin:16px 0 6px;color:var(--mute);font-weight:600;text-transform:uppercase;letter-spacing:.04em}
a{color:inherit}a:hover{color:var(--ready)}.mute{color:var(--mute)}
.stats{display:flex;gap:10px;flex-wrap:wrap;margin:12px 0 4px}.stat{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:8px 14px}
.stat b{font-size:18px;display:block}.stat span{color:var(--mute);font-size:12px}
.act{background:var(--act);border:1px solid var(--actb);border-radius:8px;padding:10px 14px}.act ul{margin:4px 0;padding-left:18px}.act li{margin:3px 0}
table{width:100%;min-width:1040px;table-layout:fixed;border-collapse:collapse;background:var(--card);border:1px solid var(--line);border-radius:8px;overflow:hidden}
.tw{overflow-x:auto}@media(max-width:1200px){td.num{white-space:normal}}
th,td{text-align:left;padding:7px 10px;border-bottom:1px solid var(--line);vertical-align:top;overflow-wrap:anywhere}th{font-size:12px;color:var(--mute);font-weight:600}
tr:last-child td{border-bottom:0}tr.flag td:first-child{box-shadow:inset 3px 0 var(--actb)}
.pill{display:inline-block;border-radius:999px;padding:1px 8px;font-size:12px;border:1px solid currentColor;white-space:nowrap}
.s-ready{color:var(--ready)}.s-draft{color:var(--draft)}.s-merged{color:var(--merged)}.s-landed{color:var(--merged)}.s-closed{color:var(--bad)}
.c-success{color:var(--ok)}.c-failure,.c-error{color:var(--bad)}.c-pending,.c-approval,.c-expected{color:var(--warn)}.c-none{color:var(--mute)}
details{margin:6px 0 0}summary{cursor:pointer;color:var(--mute);font-size:12px}details ul{margin:6px 0;padding-left:18px;font-size:13px}details li{margin:2px 0}
.small{font-size:12px}.num{overflow-wrap:normal;white-space:nowrap;font-variant-numeric:tabular-nums}
"""


# The sections, in reading order; a group not named here follows them.
ORDER = ["SigmaStar: build, U-Boot and sysupgrade", "SigmaStar: camera profiles", "SigmaStar: the raptor-hal backend",
         "SigmaStar: PTZ lens boards", "On-camera detection", "Recording", "WebUI: image, stream and access pages",
         "ONVIF", "PTZ motors", "Other fixes", DOCS]


def cols(*w):
    return "<colgroup>" + "".join(f"<col style='width:{x}%'>" for x in w) + "</colgroup>"


def breakable(x):
    """repo#n, allowed to break before the number on a narrow screen."""
    return esc(short(x)).replace("#", "<wbr>#")


def pill(x, info, repo):
    """x as a link; its number alone when it is in the row's own repo."""
    s = info[x]["state"]
    name = "#" + x.split("#")[1] if x.split("#")[0] == repo else short(x)
    return f"<a class='pill s-{esc(s)}' href='{esc(info[x]['url'])}' title='{esc(s)}: {esc(info[x]['title'])}'>{esc(name)}</a>"


def by_repo(refs):
    """'thingino-firmware #1, #2; raptor #3'."""
    d = {}
    for x in refs:
        d.setdefault(short(x).split("#")[0], []).append(int(x.split("#")[1]))
    return "; ".join(f"{k} " + ", ".join(f"#{n}" for n in sorted(v)) for k, v in d.items())


def review(p):
    rd = (p["gh"].get("reviewDecision") or "").lower().replace("_", " ")
    rev = esc(rd) if rd else "<span class=mute>none yet</span>"
    return rev + (f"<br><span class=small>{p['unresolved']} unresolved</span>" if p["unresolved"] else "")


def merge_first(prs, info, after):
    """The open PRs that wait on nothing and that at least two open PRs wait on."""
    by = {ref(p): p for p in prs}
    rows = [x for x in after if len(after[x]) > 1 and info[x]["state"] in ("ready", "draft") and not (x in by and (by[x]["on"] or by[x]["note"]))]
    rows.sort(key=lambda x: (-len(after[x]), x))
    if not rows:
        return []
    h = ["<h2>Merge first</h2><p class='mute small'>Open, waiting on nothing, and holding up at least two other open PRs, "
         "directly or through another. Several PRs wait on more than one of these.</p>",
         f"<div class=tw><table>{cols(16, 34, 9, 41)}<tr><th>PR</th><th>Title</th><th>State</th><th>PRs waiting on it</th></tr>"]
    for x in rows:
        by_line = f"<div class='small mute'>by {esc(info[x]['by'])}</div>" if info[x]["by"] else ""
        h.append(f"<tr><td class=num><a href='{esc(info[x]['url'])}'>{breakable(x)}</a>{by_line}</td><td>{esc(info[x]['title'])}</td>"
                 f"<td><span class='pill s-{esc(info[x]['state'])}'>{esc(info[x]['state'])}</span></td>"
                 f"<td><b>{len(after[x])}</b> <span class='mute small'>{esc(by_repo(after[x]))}</span></td></tr>")
    return h + ["</table></div>"]


def table(live, done, info, public):
    """The open PRs as a table, the finished ones folded into one line below it."""
    h = []
    live = sorted(live, key=lambda p: (bool(p["on"] or p["note"]), p["state"] != "ready", p["repo"], p["number"]))
    if live:
        h.append(f"<div class=tw><table>{cols(15, 32, 8, 8, 10, 14, 13)}<tr><th>PR</th><th>Title</th><th>State</th><th>CI</th>"
                 f"<th>Reviews</th><th>Waits on</th><th>{W['lastcol']}</th></tr>")
        for p in live:
            lt = p["last_them"]
            last = (f"<a href='{esc(lt[3])}'>{esc(lt[1])}</a> <span class='mute small'>{esc(lt[2])}, {esc(lt[0][:10])}</span>"
                    if lt else "<span class=mute>&mdash;</span>")
            waits = " ".join(pill(x, info, p["repo"]) for x in p["on"])
            waits += f"<div class=small>{esc(p['note'])}</div>" if p["note"] else ""
            waits += "".join(f"<div class=small>{W['postcol'].lower()}: {esc(r['what'])}</div>"
                             for r in p["pending"] if r["state"] != "posted")
            h.append(f"<tr class='{'flag' if p['act'] else ''}'><td class=num><a href='{esc(p['url'])}'>{breakable(ref(p))}</a>"
                     + ("" if public else f"<div class='small mute'>{esc(p['id'])}</div>")
                     + f"</td><td>{esc(p['title'])}</td><td><span class='pill s-{esc(p['state'])}'>{esc(p['state'])}</span></td>"
                     f"<td><a class='c-{esc(p['ci'])}' href='{esc(p['url'])}/checks'>{esc(p['ci_text'])}</a></td>"
                     f"<td>{review(p)}</td><td>{waits or '<span class=mute>&mdash;</span>'}</td><td>{last}</td></tr>")
        h.append("</table></div>")
    if done:
        h.append(f"<details><summary>{len(done)} finished</summary><ul>")
        for p in done:
            state = (f"<a href='https://github.com/{esc(p['repo'])}/commit/{esc(p['landed'])}'>landed as {esc(p['landed'][:7])}</a>"
                     if p["state"] == "landed" else esc(p["state"]))
            h.append(f"<li><a href='{esc(p['url'])}'>{esc(short(ref(p)))}</a> {esc(p['title'])} "
                     f"<span class=mute>({state})</span></li>")
        h.append("</ul></details>")
    return h


def render(prs, when, graphs, public=False):
    info, after = graphs
    cnt = {s: sum(1 for p in prs if p["state"] == s) for s in ("ready", "draft", "merged", "closed")}
    cnt["merged"] += sum(1 for p in prs if p["state"] == "landed")
    acts = [(p, a) for p in prs for a in p["act"]]
    h = ["<!doctype html><html lang=en><head><meta charset=utf-8>",
         "<meta name=viewport content='width=device-width,initial-scale=1'><meta http-equiv=refresh content=300>",
         f"<title>{esc(W['title'])}" + (f" ({len({id(p) for p, _ in acts})} {W['need']})" if acts else "") + "</title>",
         f"<style>{CSS}</style></head><body><main>",
         f"<h1>{esc(W['title'])}</h1>",
         (f"<p>{esc(PUBLIC_INTRO)}</p>" if public else ""),
         f"<div class='mute small'>Read from GitHub {esc(when)} &middot; {W['refresh']} &middot; "
         f"<a href='{BOARD}'>the project board</a></div>",
         "<div class=stats>"]
    for k, lab in [("ready", "ready for review"), ("draft", "drafts"), ("merged", "merged or landed"), ("closed", "closed")]:
        h.append(f"<div class=stat><b>{cnt[k]}</b><span>{lab}</span></div>")
    h.append(f"<div class=stat><b>{len(acts)}</b><span>{W['need']}</span></div></div>")
    h += merge_first(prs, info, after)
    h.append(f"<h2>{W['act']}</h2>")
    if acts:
        h.append("<div class=act><ul>")
        for p, (kind, text, link) in acts:
            h.append(f"<li><a href='{esc(link)}'><b>{esc(short(ref(p)))}</b></a> "
                     f"<span class=mute>{esc(p['title'])}</span> &mdash; {esc(text)}</li>")
        h.append("</ul></div>")
    else:
        h.append(f"<p class=mute>{W['none']}</p>")
    # A section shows its open PRs; its finished ones fold into one line. A section with none
    # open is named at the end.
    groups = sorted(dict.fromkeys(p["group"] for p in prs), key=lambda g: ORDER.index(g) if g in ORDER else len(ORDER))
    done_groups = []
    for grp in groups:
        rows = [p for p in prs if p["group"] == grp]
        live = [p for p in rows if p["state"] in ("ready", "draft", "unknown")]
        done = [p for p in rows if p not in live]
        if not live:
            done_groups.append(grp)
            continue
        h.append(f"<h2>{esc(grp if grp != '-' else 'Not grouped yet')} <span class='mute small'>{len(live)} open</span></h2>")
        if grp != DOCS:
            h += table(live, done, info, public)
            continue
        for repo in sorted({p["repo"] for p in rows}):
            mine = [p for p in live if p["repo"] == repo]
            h.append(f"<h3>{esc(SHORT.get(repo, repo.split('/')[1]))} ({len(mine)})</h3>")
            h += table(mine, [p for p in done if p["repo"] == repo], info, public)
    if done_groups:
        h.append(f"<h2>Complete</h2><p class='mute small'>Nothing open: {esc('; '.join(done_groups))}.</p>")
    if public:
        h.append("<p class='mute small' style='margin-top:28px'>Generated by <code>pr-view.py</code> from the PRs' "
                 "public data on GitHub.</p>")
    h.append("</main></body></html>")
    return "\n".join(h)


def report(prs):
    acts = [(p, a) for p in prs for a in p["act"]]
    opn = sum(1 for p in prs if p["state"] in ("ready", "draft"))
    mer = sum(1 for p in prs if p["state"] in ("merged", "landed"))
    url = os.environ.get("PR_VIEW_URL", "")
    lines = [f"- Upstream PRs (pr-view{', ' + url if url else ''}): {opn} open, {mer} merged, "
             f"{len({id(p) for p, _ in acts})} need us"]
    for p, (kind, text, link) in acts:
        lines.append(f"    {SHORT.get(p['repo'], p['repo'])}#{p['number']} {p['id']}: {text}")
    lines.append(f"SUMMARY: {len({id(p) for p, _ in acts})} PRs need us" if acts else "SUMMARY: ")
    return "\n".join(lines) + "\n"


def main():
    global W
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--offline", action="store_true", help="re-render from the last pr-view.json")
    ap.add_argument("--export", metavar="FILE", help="write the shared page's input and stop")
    ap.add_argument("--data", metavar="FILE", help="read the PR list from this input, not the send folders")
    ap.add_argument("--public", action="store_true", help="the shared page's wording; no report")
    ap.add_argument("--out", metavar="DIR", help="where the page goes (default CACHE/pr-view)")
    a = ap.parse_args()
    if a.export:
        export(load_sends(), a.export)
        return
    if a.public:
        W = WORDS["public"]
    if not a.out and not CACHE:
        sys.exit("set CACHE (or DEV_CACHE), or give --out")
    out = a.out or os.path.join(CACHE, "pr-view")
    os.makedirs(out, exist_ok=True)
    jp = os.path.join(out, "pr-view.json")
    if a.offline:
        with open(jp) as f:
            saved = json.load(f)
        prs, when, others = saved["prs"], saved["when"], saved.get("others", {})
    else:
        if a.data:
            with open(a.data) as f:
                prs = json.load(f)
        else:
            prs = load_sends()
        others = fetch(prs)
        now = dt.datetime.now(dt.timezone.utc) if a.public else dt.datetime.now().astimezone()
        when = now.strftime("%Y-%m-%d %H:%M %Z")
    graphs = analyse(prs, others)
    for name, text in [("pr-view.json", json.dumps({"when": when, "prs": prs, "others": others}, indent=1)),
                       ("index.html", render(prs, when, graphs, a.public))]:
        with open(os.path.join(out, name + ".new"), "w") as f:
            f.write(text)
        os.replace(os.path.join(out, name + ".new"), os.path.join(out, name))
    if a.public:
        return
    if CACHE:
        with open(os.path.join(CACHE, "pr-view-report.txt"), "w") as f:
            f.write(report(prs))
    print(report(prs), end="")


if __name__ == "__main__":
    main()
