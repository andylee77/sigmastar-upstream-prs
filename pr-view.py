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
the counts and for what depends on it. One read-only GraphQL query per run
reads each PR's state, draft, mergeability, CI, reviews and comments.

"Act now" is: a reply from someone else after our last word, changes
requested, an unresolved review thread, CI failing, a merge conflict, a
dependency closed unmerged, a draft whose dependencies have all merged,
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

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.normpath(os.path.join(HERE, "../../.."))
SENDS = os.path.join(REPO, "thingino/records/upstream-reviews")
LANDED = os.path.join(REPO, "thingino/records/upstream/landed.tsv")
CACHE = os.environ.get("CACHE") or os.environ.get("DEV_CACHE") or ""
US = {"andylee77"}
BOARD = "https://github.com/users/andylee77/projects/2"
PUBLIC_TITLE = "SigmaStar Infinity6C: the upstream PRs"
PUBLIC_INTRO = ("The pull requests that bring the SigmaStar Infinity6C port (SSC377, SSC378) to raptor-hal, "
                "raptor, thingino-firmware and thingino-onvif, with the state of each. A draft waits on the "
                "PRs named under Waits on; a camera result still to come follows as a comment on its PR.")
WORDS = {"local": {"title": "Upstream PRs", "need": "need us", "act": "Act now", "last": "our last word",
                   "lastcol": "Last from them", "postcol": "Still to post", "refresh": "refreshed every 15 minutes",
                   "none": "Nothing needs us: no replies waiting, CI green or not run, no conflicts."},
         "public": {"title": PUBLIC_TITLE, "need": "next steps", "act": "Next steps", "last": "the author's last reply",
                    "lastcol": "Last reply", "postcol": "To follow", "refresh": "rebuilt every 30 minutes",
                    "none": "Nothing waits on the author: no replies waiting, CI green or not run, no conflicts."}}
W = WORDS["local"]
SHORT = {"gtxaspec/raptor-hal": "raptor-hal", "gtxaspec/raptor": "raptor",
         "themactep/thingino-firmware": "thingino-firmware", "themactep/thingino-onvif": "thingino-onvif"}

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


def load_sends():
    prs = []
    landed = {r["pr"]: r["commit"] for r in tsv(LANDED)}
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
                i, url = p[0], p[1]
                m = man.get(i, {})
                b = board.get(i, {})
                dep = m.get("depends", "-")
                waits = b.get("waits_on", "-")
                prs.append({"id": i, "url": url, "send": os.path.basename(d),
                            "repo": url.split("github.com/")[1].rsplit("/pull/", 1)[0],
                            "number": int(url.rsplit("/", 1)[1]),
                            "group": b.get("group", "-"),
                            "depends": [] if dep in ("-", "") else dep.split(","),
                            "waits": "" if waits in ("-", "") else re.sub(r"\{PR:([^}]+)\}", r"\1", waits),
                            "pending": pend.get(i, []),
                            "landed": landed.get(url.split("github.com/")[1].replace("/pull/", "#"), "")})
    return prs


def export(prs, path):
    out = []
    for p in prs:
        q = {k: p[k] for k in ("id", "url", "repo", "number", "group", "depends", "waits", "landed")}
        q["pending"] = [{"state": r["state"], "what": r.get("public") or "a camera result, to follow as a comment"}
                        for r in p["pending"] if r["state"] != "posted"]
        out.append(q)
    with open(path, "w") as f:
        json.dump(out, f, indent=1)
        f.write("\n")


def fetch(prs):
    parts = []
    for k, p in enumerate(prs):
        parts.append(f'p{k}: resource(url: "{p["url"]}") {{ ... on PullRequest {{ ...F }} }}')
    q = "query {\n" + "\n".join(parts) + "\n}\n" + FRAG
    r = subprocess.run(["gh", "api", "graphql", "-f", f"query={q}"], capture_output=True, text=True, timeout=60)
    if r.returncode != 0 and not r.stdout.strip():
        sys.exit(f"gh api graphql failed: {r.stderr.strip()[:400]}")
    data = json.loads(r.stdout).get("data") or {}
    for k, p in enumerate(prs):
        p["gh"] = data.get(f"p{k}") or {}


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


def analyse(prs):
    by_id = {p["id"]: p for p in prs}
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
            unanswered = [e for e in to_answer if e[0] > last_us]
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
            deps = [by_id.get(d) for d in p["depends"]]
            dead = [d for d, q in zip(p["depends"], deps) if q and q["gh"].get("state") == "CLOSED" and not is_in(q)]
            if dead:
                act.append(("dep", "depends on closed, unmerged " + ", ".join(dead), p["url"]))
            if p["state"] == "draft" and p["depends"] and all(q and is_in(q) for q in deps):
                act.append(("ready", "every PR it depends on has merged: mark ready?"
                            + (f" (it also waits on: {p['waits']})" if p["waits"] else ""), p["url"]))
        for r in p["pending"]:
            if r["state"] == "in" and p["state"] in ("ready", "draft"):
                act.append(("result", f"result in, not yet posted: {r['what']}", p["url"]))
        p["act"] = act
    for p in prs:
        p["dep_view"] = [(d, by_id[d]["state"] if d in by_id else "?") for d in p["depends"]]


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
table{width:100%;min-width:960px;table-layout:fixed;border-collapse:collapse;background:var(--card);border:1px solid var(--line);border-radius:8px;overflow:hidden}
.tw{overflow-x:auto}
th,td{text-align:left;padding:7px 10px;border-bottom:1px solid var(--line);vertical-align:top;overflow-wrap:anywhere}th{font-size:12px;color:var(--mute);font-weight:600}
tr:last-child td{border-bottom:0}tr.flag td:first-child{box-shadow:inset 3px 0 var(--actb)}
.pill{display:inline-block;border-radius:999px;padding:1px 8px;font-size:12px;border:1px solid currentColor;white-space:nowrap}
.s-ready{color:var(--ready)}.s-draft{color:var(--draft)}.s-merged{color:var(--merged)}.s-landed{color:var(--merged)}.s-closed{color:var(--bad)}
.c-success{color:var(--ok)}.c-failure,.c-error{color:var(--bad)}.c-pending,.c-approval,.c-expected{color:var(--warn)}.c-none{color:var(--mute)}
.small{font-size:12px}.num{overflow-wrap:normal;white-space:nowrap;font-variant-numeric:tabular-nums}
"""


# One set of column widths for every table, so the sections line up (PR, ID, Title, State, CI,
# Reviews, last reply, Waits on, to follow).
COLS = "<colgroup>" + "".join(f"<col style='width:{w}%'>" for w in (6, 9, 21, 7, 9, 9, 14, 11, 14)) + "</colgroup>"


def render(prs, when, public=False):
    order = list(dict.fromkeys(["gtxaspec/raptor-hal", "gtxaspec/raptor", "themactep/thingino-firmware",
                                "themactep/thingino-onvif"] + [p["repo"] for p in prs]))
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
    h.append(f"<h2>{W['act']}</h2>")
    if acts:
        h.append("<div class=act><ul>")
        for p, (kind, text, link) in acts:
            h.append(f"<li><a href='{esc(link)}'><b>{esc(SHORT.get(p['repo'], p['repo']))}#{p['number']}</b></a> "
                     f"<span class=mute>{esc(p['id'])}</span> &mdash; {esc(text)}</li>")
        h.append("</ul></div>")
    else:
        h.append(f"<p class=mute>{W['none']}</p>")
    # A group whose every PR is merged, landed or closed is complete: it is left off the
    # page (the counts above still include it) and named in one line at the end.
    done_groups = []
    for repo in order:
        rows = [p for p in prs if p["repo"] == repo]
        if not rows:
            continue
        live = [g for g in dict.fromkeys(p["group"] for p in rows)
                if any(q["state"] in ("ready", "draft") for q in rows if q["group"] == g)]
        done_groups += [f"{SHORT.get(repo, repo)}: {g}" for g in dict.fromkeys(p["group"] for p in rows) if g not in live]
        rows = [p for p in rows if p["group"] in live]
        if not rows:
            continue
        h.append(f"<h2><a href='https://github.com/{esc(repo)}/pulls'>{esc(repo)}</a> "
                 f"<span class='mute small'>{len(rows)} PRs</span></h2>")
        for grp in live:
            h.append(f"<h3>{esc(grp)}</h3><div class=tw><table>{COLS}<tr><th>PR</th><th>ID</th><th>Title</th><th>State</th><th>CI</th>"
                     f"<th>Reviews</th><th>{W['lastcol']}</th><th>Waits on</th><th>{W['postcol']}</th></tr>")
            for p in [q for q in rows if q["group"] == grp]:
                g = p["gh"]
                rd = (g.get("reviewDecision") or "").lower().replace("_", " ")
                rev = esc(rd) if rd else "<span class=mute>none yet</span>"
                if p["unresolved"]:
                    rev += f"<br><span class=small>{p['unresolved']} unresolved</span>"
                lt = p["last_them"]
                last = (f"<a href='{esc(lt[3])}'>{esc(lt[1])}</a> <span class='mute small'>{esc(lt[2])}, {esc(lt[0][:10])}</span>"
                        if lt else "<span class=mute>&mdash;</span>")
                deps = " ".join(f"<span class='pill s-{esc(s)}' title='{esc(s)}'>{esc(d)}</span>" for d, s in p["dep_view"])
                waits = deps + (f"<div class='small mute'>{esc(p['waits'])}</div>" if p["waits"] else "")
                pend = "".join(f"<div class=small><b>{esc(r['state'])}</b>: {esc(r['what'])}</div>"
                               for r in p["pending"] if r["state"] != "posted")
                h.append(f"<tr class='{'flag' if p['act'] else ''}'><td class=num><a href='{esc(p['url'])}'>#{p['number']}</a></td>"
                         f"<td>{esc(p['id'])}</td><td>{esc(p['title'])}"
                         + (f"<div class='small mute'>idle {p['idle_days']} d</div>" if p["idle_days"] else "")
                         + f"</td><td><span class='pill s-{esc(p['state'])}'>{esc(p['state'])}</span>"
                         + (f"<div class=small><a href='https://github.com/{esc(p['repo'])}/commit/{esc(p['landed'])}'>"
                            f"as {esc(p['landed'][:7])}</a></div>" if p["state"] == "landed" else "")
                         + "</td>"
                         f"<td><a class='c-{esc(p['ci'])}' href='{esc(p['url'])}/checks'>{esc(p['ci_text'])}</a></td>"
                         f"<td>{rev}</td><td>{last}</td><td>{waits or '<span class=mute>&mdash;</span>'}</td>"
                         f"<td>{pend or '<span class=mute>&mdash;</span>'}</td></tr>")
            h.append("</table></div>")
    if done_groups:
        h.append(f"<h2>Complete</h2><p class='mute small'>Every PR merged, landed or closed, so not listed: "
                 f"{esc('; '.join(done_groups))}.</p>")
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
        prs, when = saved["prs"], saved["when"]
    else:
        if a.data:
            with open(a.data) as f:
                prs = json.load(f)
        else:
            prs = load_sends()
        fetch(prs)
        now = dt.datetime.now(dt.timezone.utc) if a.public else dt.datetime.now().astimezone()
        when = now.strftime("%Y-%m-%d %H:%M %Z")
    analyse(prs)
    for name, text in [("pr-view.json", json.dumps({"when": when, "prs": prs}, indent=1)),
                       ("index.html", render(prs, when, a.public))]:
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
