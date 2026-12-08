#!/usr/bin/env python3
"""vibe-wrapped: your year with Claude, built 100 % locally.

Reads Claude Code session logs (~/.claude/projects), an optional claude.ai data
export, and optional GitHub stats (through your own `gh` CLI), then writes a
self-contained HTML page. Nothing is uploaded anywhere: the page loads no
external fonts, scripts or images.

Standard library only. Python 3.10+.

  python3 wrapped.py                                  # Claude Code only
  python3 wrapped.py --export ~/Downloads/export      # + claude.ai export (zips or unzipped)
  python3 wrapped.py --github                         # + GitHub via `gh`
  python3 wrapped.py --public                         # hide project/repo/connector names
  python3 wrapped.py collect-code > laptop2.json      # stats from another machine
  python3 wrapped.py --code-json laptop2.json         # ...merged in
"""
from __future__ import annotations

import argparse
import collections
import glob
import html
import json
import os
import re
import shutil
import subprocess
import sys
import zipfile
from datetime import date, datetime, timedelta

Counter = collections.Counter
VERSION = "0.1.0"


# ---------------------------------------------------------------- helpers ---

def parse_ts(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt
    return dt.astimezone()  # local time zone of this machine


def empty_bucket() -> dict:
    return {"daily": Counter(), "hourly": Counter(), "weekday": Counter()}


def bump(bucket: dict, dt: datetime, n: int = 1) -> None:
    bucket["daily"][dt.date().isoformat()] += n
    bucket["hourly"][dt.hour] += n
    bucket["weekday"][dt.weekday()] += n  # 0 = Monday


def project_name(cwd: str | None) -> str:
    if not cwd:
        return "?"
    for marker in ("/.claude/worktrees/", "/.worktrees/", "/worktrees/"):
        if marker in cwd:
            cwd = cwd.split(marker)[0]
            break
    return os.path.basename(cwd.rstrip("/")) or "?"


def counter_to_dict(c: Counter) -> dict:
    return {str(k): v for k, v in c.most_common()}


# ------------------------------------------------------------ Claude Code ---

def collect_claude_code(claude_dirs: list[str], year: int) -> dict:
    files: list[str] = []
    for d in claude_dirs:
        files += glob.glob(os.path.join(os.path.expanduser(d), "projects", "**", "*.jsonl"), recursive=True)

    prompts = empty_bucket()
    tools, mcps, models, projects = Counter(), Counter(), Counter(), Counter()
    seen_msg: set[str] = set()
    sessions: set[str] = set()
    session_cost: dict[str, float] = {}
    session_lines: dict[str, tuple[int, int]] = {}
    session_len: Counter = Counter()
    tok = Counter()
    thinking_ms = 0
    git_commits = prs_opened = subagent_runs = 0
    first = last = None

    for path in files:
        is_sub = f"{os.sep}subagents{os.sep}" in path
        if is_sub:
            subagent_runs += 1
        try:
            fh = open(path, encoding="utf-8", errors="replace")
        except OSError:
            continue
        with fh:
            for line in fh:
                try:
                    o = json.loads(line)
                except json.JSONDecodeError:
                    continue
                t = o.get("type")
                sid = o.get("sessionId")
                if t == "cost-state" and sid and not is_sub:
                    session_cost[sid] = max(session_cost.get(sid, 0.0), o.get("totalCostUSD") or 0.0)
                    a, r = o.get("totalLinesAdded") or 0, o.get("totalLinesRemoved") or 0
                    pa, pr = session_lines.get(sid, (0, 0))
                    session_lines[sid] = (max(pa, a), max(pr, r))
                    continue
                if t not in ("user", "assistant"):
                    continue
                dt = parse_ts(o.get("timestamp"))
                if not dt or dt.year != year:
                    continue
                msg = o.get("message") or {}
                content = msg.get("content")

                if t == "user":
                    if is_sub or o.get("isMeta") or o.get("isCompactSummary"):
                        continue
                    if isinstance(content, list):
                        if any(isinstance(b, dict) and b.get("type") == "tool_result" for b in content):
                            continue
                        if not any(isinstance(b, dict) and b.get("type") == "text" for b in content):
                            continue
                    elif not isinstance(content, str) or content.startswith("<"):
                        continue  # slash-command wrappers, hook output...
                    bump(prompts, dt)
                    if sid:
                        sessions.add(sid)
                        session_len[sid] += 1
                    projects[project_name(o.get("cwd"))] += 1
                    first = min(first, dt) if first else dt
                    last = max(last, dt) if last else dt
                    continue

                # assistant
                mid = msg.get("id") or o.get("uuid")
                new_msg = mid not in seen_msg
                if new_msg:
                    seen_msg.add(mid)
                    u = msg.get("usage") or {}
                    for k in ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"):
                        tok[k] += u.get(k) or 0
                    m = msg.get("model") or ""
                    if m and not m.startswith("<"):
                        models[model_family(m)] += 1
                    thinking_ms += o.get("thinkingDurationMs") or 0
                if not isinstance(content, list):
                    continue
                for b in content:
                    if not isinstance(b, dict) or b.get("type") != "tool_use":
                        continue
                    name = b.get("name") or "?"
                    if name.startswith("mcp__"):
                        mcps[name.split("__")[1]] += 1
                    else:
                        tools["Agent" if name == "Task" else name] += 1
                    if name == "Bash":
                        cmd = str((b.get("input") or {}).get("command", ""))
                        git_commits += len(re.findall(r"\bgit\b[^\n|;&]*\bcommit\b", cmd))
                        prs_opened += len(re.findall(r"\bgh\s+pr\s+create\b", cmd))

    in_year = sessions
    # Claude Code deletes old logs (cleanupPeriodDays). The surviving files' modification times tell
    # from when the logs are complete; ignore the oldest 1 % (sessions resumed long after they began).
    mtimes = sorted(os.path.getmtime(f) for f in files if f"{os.sep}subagents{os.sep}" not in f)
    complete_since = (datetime.fromtimestamp(mtimes[len(mtimes) // 100]).date().isoformat() if mtimes else None)
    first_use = first.date().isoformat() if first else None
    for d in claude_dirs:  # typed prompts survive longer in history.jsonl
        try:
            with open(os.path.join(os.path.expanduser(d), "history.jsonl"), encoding="utf-8") as fh:
                for line in fh:
                    t = json.loads(line).get("timestamp")
                    if isinstance(t, (int, float)):
                        day = datetime.fromtimestamp(t / 1000)
                        if day.year == year and (not first_use or day.date().isoformat() < first_use):
                            first_use = day.date().isoformat()
        except (OSError, json.JSONDecodeError):
            pass
        # Claude Code remembers the day of its very first answer in ~/.claude.json
        home = os.path.expanduser(d).rstrip(os.sep)
        for cfg in (home + ".json", os.path.join(home, ".claude.json")):
            try:
                with open(cfg, encoding="utf-8") as fh:
                    t = parse_ts(json.load(fh).get("claudeCodeFirstTokenDate"))
            except (OSError, json.JSONDecodeError, AttributeError):
                continue
            if t:
                day = max(t.date(), date(year, 1, 1)).isoformat()
                if not first_use or day < first_use:
                    first_use = day
    lines_add = sum(session_lines.get(s, (0, 0))[0] for s in in_year)
    lines_del = sum(session_lines.get(s, (0, 0))[1] for s in in_year)
    cost = sum(session_cost.get(s, 0.0) for s in in_year)
    return {
        "source": "claude_code",
        "machines": 1,
        "prompts": {k: counter_to_dict(v) for k, v in prompts.items()},
        "sessions": len(in_year),
        "longest_session_prompts": max(session_len.values(), default=0),
        "subagent_runs": subagent_runs,
        "tokens": dict(tok),
        "thinking_minutes": round(thinking_ms / 60000),
        "tools": counter_to_dict(tools),
        "mcps": counter_to_dict(mcps),
        "models": counter_to_dict(models),
        "projects": counter_to_dict(projects),
        "git_commits_by_claude": git_commits,
        "prs_opened_by_claude": prs_opened,
        "lines_added": lines_add,
        "lines_removed": lines_del,
        "cost_usd": round(cost, 2),
        "first": first.isoformat() if first else None,
        "last": last.isoformat() if last else None,
        "first_use": first_use,
        "complete_since": complete_since,
    }


# effort follows the days you work; output (commits, lines) follows your commits
DAY_SCALED = ("sessions", "subagent_runs", "thinking_minutes", "cost_usd")
COMMIT_SCALED = ("git_commits_by_claude", "prs_opened_by_claude", "lines_added", "lines_removed")


def fill_missing_months(code: dict, gh_: dict | None, ai: dict | None, year: int, ramp_from: float = 0.25) -> dict:
    """Claude Code deletes old logs, so usually only the last weeks are measured. Fill the gap between the
    first use of Claude Code and the start of the complete logs: every day you were active (GitHub or
    claude.ai) counts as a Claude Code day whose intensity grows linearly from `ramp_from` × today's level
    on the first day to 1 × on the day the complete logs start. Today's level = numbers per active day
    in the measured period."""
    start, since = code.get("first_use"), code.get("complete_since")
    if not (start and since and since > start):
        return code
    active = set()
    if gh_:
        active |= {d for d, v in gh_.get("daily", {}).items() if v}
    if ai:
        active |= set(ai.get("messages", {}).get("daily", {}))
    missing_days = sorted(d for d in active if start <= d < since)
    window_days = [d for d in code["prompts"]["daily"] if d >= since]
    if not missing_days or not window_days:
        return code
    d0, d1 = date.fromisoformat(start), date.fromisoformat(since)
    span = max(1, (d1 - d0).days)
    weight = sum(ramp_from + (1 - ramp_from) * (date.fromisoformat(d) - d0).days / span for d in missing_days)
    k = 1 + weight / len(window_days)
    kc = k
    if gh_ and gh_.get("daily"):
        covered = sum(v for d, v in gh_["daily"].items() if d >= since)
        missing = sum(v for d, v in gh_["daily"].items() if start <= d < since)
        if covered:
            kc = 1 + missing / covered
    out = dict(code)
    for key in DAY_SCALED + COMMIT_SCALED:
        v = code.get(key, 0) * (k if key in DAY_SCALED else kc)
        out[key] = round(v, 2) if key == "cost_usd" else int(round(v))
    if gh_:
        out["git_commits_by_claude"] = min(out["git_commits_by_claude"], gh_.get("commits", 0) or out["git_commits_by_claude"])
    for key in ("tokens", "tools", "mcps", "models"):
        out[key] = {n: int(round(v * k)) for n, v in code.get(key, {}).items()}
    out["prompt_total"] = int(round(sum(code["prompts"]["daily"].values()) * k))
    out["filled"] = {"factor": round(k, 3), "commit_factor": round(kc, 3), "from": start, "complete_since": since, "measured_days": len(window_days),
                     "filled_days": len(missing_days), "ramp_from": ramp_from}
    return out


def model_family(m: str) -> str:
    m = m.lower()
    for fam in ("fable", "opus", "sonnet", "haiku"):
        if fam in m:
            return fam.capitalize()
    return m


def merge_code(a: dict, b: dict) -> dict:
    out = dict(a)
    out["machines"] = a.get("machines", 1) + b.get("machines", 1)
    for k in ("sessions", "subagent_runs", "thinking_minutes", "git_commits_by_claude",
              "prs_opened_by_claude", "lines_added", "lines_removed"):
        out[k] = a.get(k, 0) + b.get(k, 0)
    out["cost_usd"] = round(a.get("cost_usd", 0) + b.get("cost_usd", 0), 2)
    out["longest_session_prompts"] = max(a.get("longest_session_prompts", 0), b.get("longest_session_prompts", 0))
    for k in ("tokens", "tools", "mcps", "models", "projects"):
        c = Counter(a.get(k, {}))
        c.update(b.get(k, {}))
        out[k] = counter_to_dict(c)
    out["prompts"] = {}
    for k in ("daily", "hourly", "weekday"):
        c = Counter(a["prompts"].get(k, {}))
        c.update(b["prompts"].get(k, {}))
        out["prompts"][k] = counter_to_dict(c)
    firsts = [x for x in (a.get("first"), b.get("first")) if x]
    lasts = [x for x in (a.get("last"), b.get("last")) if x]
    out["first"] = min(firsts) if firsts else None
    out["last"] = max(lasts) if lasts else None
    return out


# ------------------------------------------------------ claude.ai export ---

class ExportReader:
    """Reads a claude.ai export from folders and/or the original zip files."""

    def __init__(self, paths: list[str]):
        self.members: list[tuple[str, object]] = []  # (logical path, opener)
        for p in paths:
            p = os.path.expanduser(p)
            if os.path.isfile(p) and p.endswith(".zip"):
                self._add_zip(p)
            elif os.path.isdir(p):
                for root, _, names in os.walk(p):
                    for n in names:
                        full = os.path.join(root, n)
                        if n.endswith(".zip"):
                            self._add_zip(full)
                        elif n.endswith(".json"):
                            self.members.append((full, full))

    def _add_zip(self, p: str) -> None:
        z = zipfile.ZipFile(p)
        for n in z.namelist():
            if n.endswith(".json"):
                self.members.append((n, (z, n)))

    def load(self, suffix_re: str) -> list:
        out = []
        for logical, src in self.members:
            if re.search(suffix_re, logical.replace(os.sep, "/")):
                if isinstance(src, tuple):
                    with src[0].open(src[1]) as fh:
                        out.append(json.load(fh))
                else:
                    with open(src, encoding="utf-8") as fh:
                        out.append(json.load(fh))
        return out


def unwrap(o):
    if isinstance(o, dict) and len(o) == 1:
        return next(iter(o.values()))
    return o


def collect_export(paths: list[str], year: int) -> dict:
    r = ExportReader(paths)
    msgs = empty_bucket()
    conv_count = human = words_me = words_claude = longest = attachments = 0
    tools, connectors = Counter(), Counter()
    first = None

    for convs in r.load(r"(^|/)conversations\.json$"):
        for c in convs:
            cdt = parse_ts(c.get("created_at"))
            if not cdt or cdt.year != year:
                continue
            conv_count += 1
            first = min(first, cdt) if first else cdt
            longest = max(longest, len(c.get("chat_messages", [])))
            for m in c.get("chat_messages", []):
                text = m.get("text") or ""
                if m.get("sender") == "human":
                    human += 1
                    words_me += len(text.split())
                    attachments += len(m.get("attachments") or []) + len(m.get("files") or [])
                    dt = parse_ts(m.get("created_at"))
                    if dt:
                        bump(msgs, dt)
                else:
                    words_claude += len(text.split())
                for b in m.get("content") or []:
                    if b.get("type") != "tool_use":
                        continue
                    n = b.get("name") or "?"
                    if n.startswith("mcp__"):
                        connectors[n.split("__")[1]] += 1
                    else:
                        tools[normalize_web_tool(n)] += 1

    artifacts = [a for blob in r.load(r"artifacts/artifacts\.json$") for a in unwrap(blob)
                 if (parse_ts(a.get("created_at")) or datetime(1, 1, 1)).year == year]
    projects = [p for p in r.load(r"(^|/)projects/[^/]+\.json$")
                if (parse_ts(p.get("created_at")) or datetime(1, 1, 1)).year == year]
    design = [d for d in r.load(r"design_chats/[^/]+\.json$")]

    cloud_sessions = set()
    for blob in r.load(r"channel_session_transcripts\.json$"):
        for t in unwrap(blob):
            dt = parse_ts(t.get("created_at"))
            if dt and dt.year == year:
                cloud_sessions.add(t.get("session_id"))
    agents = sum(len(unwrap(b)) for b in r.load(r"claude_code_cloud/agents\.json$"))
    routines = sum(len(unwrap(b)) for b in r.load(r"claude_code_cloud/routines\.json$"))
    routine_runs = sum(len(unwrap(b)) for b in r.load(r"claude_code_cloud/routine_runs\.json$"))

    return {
        "source": "claude_ai",
        "conversations": conv_count,
        "messages": {k: counter_to_dict(v) for k, v in msgs.items()},
        "my_messages": human,
        "words_me": words_me,
        "words_claude": words_claude,
        "longest_conversation": longest,
        "attachments": attachments,
        "tools": counter_to_dict(tools),
        "connectors": counter_to_dict(connectors),
        "artifacts": len(artifacts),
        "artifacts_public": sum(1 for a in artifacts if a.get("visibility") == "public"),
        "projects": len(projects),
        "design_chats": len(design),
        "cloud_sessions": len(cloud_sessions),
        "cloud_agents": agents,
        "routines": routines,
        "routine_runs": routine_runs,
        "first": first.isoformat() if first else None,
    }


def normalize_web_tool(n: str) -> str:
    low = n.lower().replace("_", "")
    if low in ("websearch",):
        return "Web search"
    if low in ("webfetch",):
        return "Web fetch"
    if low in ("bashtool", "bash"):
        return "Bash"
    return n


# ----------------------------------------------------------------- GitHub ---

def gh(*args: str) -> str:
    import time
    for attempt in range(4):
        r = subprocess.run(["gh", *args], capture_output=True, text=True)
        if r.returncode == 0:
            return r.stdout
        err = (r.stderr or r.stdout).strip()
        if attempt == 3 or "auth" in err.lower() and "rate" not in err.lower():
            raise RuntimeError(f"gh {args[0]} {args[1] if len(args) > 1 else ''}: {err[:300]}")
        wait = 30 if "rate limit" in err.lower() else 5 * (attempt + 1)
        print(f"  GitHub: {err[:120]} – retry in {wait} s", file=sys.stderr)
        time.sleep(wait)
    return ""


def gh_count(q: str, kind: str = "issues") -> int:
    return int(gh("api", "-X", "GET", f"search/{kind}", "-f", f"q={q}", "--jq", ".total_count").strip() or 0)


def collect_github(year: int) -> dict:
    if not shutil.which("gh"):
        raise RuntimeError("GitHub CLI `gh` not found")
    login = gh("api", "user", "--jq", ".login").strip()
    rng = f"{year}-01-01..{year}-12-31"
    cal_q = """query($from:DateTime!,$to:DateTime!){viewer{contributionsCollection(from:$from,to:$to){
      contributionCalendar{totalContributions weeks{contributionDays{date contributionCount}}}}}}"""
    cal = json.loads(gh("api", "graphql", "-f", f"query={cal_q}",
                        "-f", f"from={year}-01-01T00:00:00Z", "-f", f"to={year}-12-31T23:59:59Z"))
    cc = cal["data"]["viewer"]["contributionsCollection"]["contributionCalendar"]
    daily = {d["date"]: d["contributionCount"] for w in cc["weeks"] for d in w["contributionDays"] if d["contributionCount"]}

    pr_q = """query($q:String!,$endCursor:String){search(query:$q,type:ISSUE,first:100,after:$endCursor){
      pageInfo{hasNextPage endCursor} nodes{... on PullRequest{createdAt mergedAt additions deletions
      repository{nameWithOwner isPrivate}}}}}"""
    raw = gh("api", "graphql", "--paginate", "-f", f"query={pr_q}",
             "-f", f"q=type:pr author:{login} created:{rng}", "--jq", ".data.search.nodes[]")
    prs = [json.loads(l) for l in raw.splitlines() if l.strip()]
    repos = Counter(p["repository"]["nameWithOwner"] for p in prs)
    private = {p["repository"]["nameWithOwner"] for p in prs if p["repository"]["isPrivate"]}
    monthly = Counter(p["createdAt"][:7] for p in prs)

    return {
        "source": "github",
        "login": login,
        "contributions": cc["totalContributions"],
        "daily": daily,
        "commits": gh_count(f"author:{login} committer-date:{rng}", "commits"),
        "prs": gh_count(f"type:pr author:{login} created:{rng}"),
        "prs_merged": gh_count(f"type:pr author:{login} is:merged merged:{rng}"),
        "reviews": gh_count(f"type:pr reviewed-by:{login} -author:{login} created:{rng}"),
        "issues": gh_count(f"type:issue author:{login} created:{rng}"),
        "pr_additions": sum(p["additions"] for p in prs),
        "pr_deletions": sum(p["deletions"] for p in prs),
        "prs_sampled": len(prs),
        "repos": [{"name": n, "prs": c, "private": n in private} for n, c in repos.most_common()],
        "monthly_prs": dict(sorted(monthly.items())),
    }


# ------------------------------------------------------------- combining ---

def streaks(days: set[str], today: date) -> tuple[int, int]:
    ds = sorted(date.fromisoformat(d) for d in days)
    longest = run = 0
    prev = None
    for d in ds:
        run = run + 1 if prev and d - prev == timedelta(days=1) else 1
        longest = max(longest, run)
        prev = d
    cur = 0
    d = today if today.isoformat() in days else today - timedelta(days=1)
    while d.isoformat() in days:
        cur += 1
        d -= timedelta(days=1)
    return longest, cur


def combine(year: int, code: dict | None, ai: dict | None, gh_: dict | None) -> dict:
    daily, hourly, weekday = Counter(), Counter(), Counter()
    for src in (code and code["prompts"], ai and ai["messages"]):
        if src:
            daily.update(src["daily"])
            hourly.update({int(k): v for k, v in src["hourly"].items()})
            weekday.update({int(k): v for k, v in src["weekday"].items()})
    active = set(daily)
    if gh_:
        active |= set(gh_["daily"])
    today = date.today()
    longest, current = streaks(active, today if today.year == year else date(year, 12, 31))
    total_prompts = 0
    if code and code.get("sessions"):
        total_prompts = code.get("prompt_total") or sum(code["prompts"]["daily"].values())
    total_prompts += (ai or {}).get("my_messages", 0)
    night = sum(v for h, v in hourly.items() if h >= 22 or h < 5)
    busiest = max(daily.items(), key=lambda kv: kv[1]) if daily else None
    return {
        "year": year,
        "generated": datetime.now().astimezone().isoformat(timespec="minutes"),
        "total_prompts": total_prompts,
        "active_days": len(active),
        "claude_days": len(daily),
        "streak_longest": longest,
        "streak_current": current,
        "daily": dict(sorted(daily.items())),
        "hourly": [hourly.get(h, 0) for h in range(24)],
        "weekday": [weekday.get(d, 0) for d in range(7)],
        "peak_hour": max(range(24), key=lambda h: hourly.get(h, 0)) if hourly else None,
        "night_share": round(100 * night / max(1, sum(hourly.values()))),
        "busiest_day": busiest,
    }


def archetype(c: dict, code: dict | None, ai: dict | None, gh_: dict | None, lang: str) -> tuple[str, str, str]:
    T = ARCHETYPES[lang]
    tools = Counter((code or {}).get("tools", {}))
    total_tools = sum(tools.values()) or 1
    if code and tools.get("Agent", 0) + tools.get("SendMessage", 0) > 0.08 * total_tools:
        return T["orchestrator"]
    if gh_ and (gh_["commits"] >= 5000 or gh_["prs_merged"] >= 300):
        return T["shipper"]
    if c["night_share"] >= 30:
        return T["night_owl"]
    if c["streak_longest"] >= 21:
        return T["marathoner"]
    if ai and ai["conversations"] > (code or {}).get("sessions", 0):
        return T["thinker"]
    return T["builder"]


ARCHETYPES = {
    "cs": {
        "orchestrator": ("🎼", "Dirigent agentů", "Nepíšeš kód. Řídíš orchestr agentů, kteří ho píšou za tebe."),
        "shipper": ("🚀", "Shipper", "Tisíce commitů. Hotovo je lepší než dokonalé."),
        "night_owl": ("🦉", "Noční sova", "Nejlepší nápady přicházejí, když ostatní spí."),
        "marathoner": ("🏃", "Maratonec", "Týdny bez přestávky. Konzistence porazí talent."),
        "thinker": ("🧠", "Myslitel", "Víc přemýšlíš, než píšeš. A je to znát."),
        "builder": ("🛠️", "Stavitel", "Nápad → prompt → hotová věc."),
    },
    "en": {
        "orchestrator": ("🎼", "Agent Conductor", "You don't write code. You conduct an orchestra of agents that do."),
        "shipper": ("🚀", "Shipper", "Thousands of commits. Done beats perfect."),
        "night_owl": ("🦉", "Night Owl", "The best ideas arrive while everyone else sleeps."),
        "marathoner": ("🏃", "Marathoner", "Weeks without a break. Consistency beats talent."),
        "thinker": ("🧠", "Thinker", "You think more than you type, and it shows."),
        "builder": ("🛠️", "Builder", "Idea → prompt → shipped."),
    },
}


# ------------------------------------------------------------- rendering ---

L10N = {
    "cs": {
        "title": "{name} · rok {year} s Claude",
        "intro_kicker": "Wrapped {year}",
        "intro_sub": "Rok práce s AI v číslech. Spočítáno lokálně, nic neopustilo můj počítač.",
        "prompts": "promptů a zpráv Claude",
        "days": "aktivních dní",
        "streak": "dní v řadě",
        "tokens": "tokenů zpracováno",
        "big_kicker": "Celkově",
        "rhythm_kicker": "Rytmus",
        "rhythm_title": "Nejvíc to jede v {hour}:00",
        "rhythm_night": "{pct} % zpráv mezi 22. a 5. hodinou",
        "weekdays": ["Po", "Út", "St", "Čt", "Pá", "So", "Ne"],
        "heat_kicker": "Kalendář",
        "claude_days": "dní s Claude", "gh_days": "dní na GitHubu",
        "heat_title": "{days} aktivních dní",
        "heat_sub": "Nejsilnější den: {day} ({n} zpráv)",
        "code_kicker": "Claude Code",
        "code_sessions": "sessions",
        "code_lines": "řádků napsal Claude",
        "code_commits": "commitů přes Claude",
        "code_subagents": "spuštěných subagentů",
        "code_thinking": "hodin přemýšlení modelu",
        "code_tools": "Nejpoužívanější nástroje",
        "code_value": "API hodnota {v} $",
        "api_value": "API hodnota Claude Code",
        "gh_kicker": "GitHub",
        "gh_commits": "commitů",
        "gh_prs": "pull requestů",
        "gh_merged": "mergnuto",
        "gh_reviews": "review",
        "gh_contrib": "kontribucí",
        "heat_less": "méně", "heat_more": "více",
        "gh_lines": "řádků v PR",
        "gh_repos": "repozitářů",
        "gh_growth": "PR po měsících",
        "ai_kicker": "claude.ai",
        "ai_convs": "konverzací",
        "ai_msgs": "mých zpráv",
        "ai_words": "slov od Claude",
        "ai_artifacts": "artefaktů",
        "ai_projects": "projektů",
        "ai_cloud": "cloud sessions",
        "ai_connectors": "Konektory",
        "ai_tools": "Nástroje",
        "projects_kicker": "Projekty",
        "projects_title": "Kde jsem trávil čas",
        "arch_kicker": "Můj typ",
        "share_kicker": "{year} v kostce",
        "footer": "vibe-wrapped · spočítáno lokálně",
        "months": ["led", "úno", "bře", "dub", "kvě", "čvn", "čvc", "srp", "zář", "říj", "lis", "pro"],
        "other": "ostatní",
    },
    "en": {
        "title": "{name} · {year} with Claude",
        "intro_kicker": "Wrapped {year}",
        "intro_sub": "A year of working with AI, in numbers. Computed locally, nothing left my machine.",
        "prompts": "prompts & messages to Claude",
        "days": "active days",
        "streak": "day streak",
        "tokens": "tokens processed",
        "big_kicker": "Overall",
        "rhythm_kicker": "Rhythm",
        "rhythm_title": "Peak hour: {hour}:00",
        "rhythm_night": "{pct}% of messages between 10 pm and 5 am",
        "weekdays": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
        "heat_kicker": "Calendar",
        "claude_days": "days with Claude", "gh_days": "days on GitHub",
        "heat_title": "{days} active days",
        "heat_sub": "Busiest day: {day} ({n} messages)",
        "code_kicker": "Claude Code",
        "code_sessions": "sessions",
        "code_lines": "lines written by Claude",
        "code_commits": "commits via Claude",
        "code_subagents": "subagents spawned",
        "code_thinking": "hours of model thinking",
        "code_tools": "Top tools",
        "code_value": "API value ${v}",
        "api_value": "Claude Code API value",
        "gh_kicker": "GitHub",
        "gh_commits": "commits",
        "gh_prs": "pull requests",
        "gh_merged": "merged",
        "gh_reviews": "reviews",
        "gh_contrib": "contributions",
        "heat_less": "less", "heat_more": "more",
        "gh_lines": "lines in PRs",
        "gh_repos": "repositories",
        "gh_growth": "PRs per month",
        "ai_kicker": "claude.ai",
        "ai_convs": "conversations",
        "ai_msgs": "my messages",
        "ai_words": "words from Claude",
        "ai_artifacts": "artifacts",
        "ai_projects": "projects",
        "ai_cloud": "cloud sessions",
        "ai_connectors": "Connectors",
        "ai_tools": "Tools",
        "projects_kicker": "Projects",
        "projects_title": "Where the time went",
        "arch_kicker": "My type",
        "share_kicker": "{year} at a glance",
        "footer": "vibe-wrapped · computed locally",
        "months": ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"],
        "other": "other",
    },
}

PUBLIC_MCPS = {"playwright", "github", "context7", "filesystem", "memory", "sequential-thinking",
               "Claude_Docs", "claude_ai_Claude_Docs", "Gmail", "claude_ai_Gmail", "Slack", "claude_ai_Slack",
               "Google_Calendar", "claude_ai_Google_Calendar", "Google_Drive", "claude_ai_Google_Drive",
               "Google_Docs", "claude_ai_Google_Docs", "Google_Sheets", "claude_ai_Google_Sheets",
               "n8n", "claude_ai_n8n", "Freelo", "claude_ai_Freelo", "dataforseo", "easel"}


def fmt(n: float, lang: str) -> str:
    if n is None:
        return "–"
    sep = " " if lang == "cs" else ","
    if abs(n) >= 1e9:
        s = f"{n / 1e9:.1f}".rstrip("0").rstrip(".")
        return (s.replace(".", ",") if lang == "cs" else s) + ("\u00a0mld." if lang == "cs" else "B")
    if abs(n) >= 1e6:
        s = f"{n / 1e6:.1f}".rstrip("0").rstrip(".")
        return (s.replace(".", ",") if lang == "cs" else s) + ("\u00a0mil." if lang == "cs" else "M")
    return f"{int(round(n)):,}".replace(",", sep)


def money(usd: float, lang: str) -> str:
    n = fmt(round(usd), lang)
    return f"{n}\u00a0$" if lang == "cs" else f"${n}"


def clean_mcp(name: str) -> str:
    return re.sub(r"^claude_ai_", "", name).replace("_", " ")


def redact(items: list[tuple[str, int]], public: bool, allowed: set[str] | None, other: str) -> list[tuple[str, int]]:
    if not public:
        return items
    out, rest = [], 0
    for n, v in items:
        if allowed is not None and n in allowed:
            out.append((n, v))
        else:
            rest += v
    if rest:
        out.append((other, rest))
    return out


def bars(items: list[tuple[str, int]], lang: str, max_items: int = 8) -> str:
    items = items[:max_items]
    top = max((v for _, v in items), default=1) or 1
    rows = []
    for n, v in items:
        w = max(2, round(100 * v / top))
        rows.append(f'<div class="bar"><span class="bl">{html.escape(n)}</span>'
                    f'<span class="bt"><i style="width:{w}%"></i></span><span class="bv">{fmt(v, lang)}</span></div>')
    return '<div class="bars">' + "".join(rows) + "</div>"


def column_chart(values: list[int], labels: list[str], highlight: int | None = None, h: int = 260) -> str:
    n = len(values)
    top = max(values, default=1) or 1
    W, gap = 900, 6
    bw = (W - gap * (n - 1)) / n
    parts = []
    for i, v in enumerate(values):
        bh = max(3, (h - 40) * v / top)
        x = i * (bw + gap)
        cls = "hi" if i == highlight else ""
        parts.append(f'<rect class="{cls}" x="{x:.1f}" y="{h - 30 - bh:.1f}" width="{bw:.1f}" height="{bh:.1f}" rx="4"/>')
        if labels[i]:
            parts.append(f'<text x="{x + bw / 2:.1f}" y="{h - 6}" text-anchor="middle">{html.escape(labels[i])}</text>')
    return f'<svg class="cols" viewBox="0 0 {W} {h}" preserveAspectRatio="none">{"".join(parts)}</svg>'


def heatmap(daily: dict, gh_daily: dict, year: int, lang: str) -> str:
    start = date(year, 1, 1)
    start -= timedelta(days=start.weekday())
    end = date(year, 12, 31)
    vals = {d: daily.get(d, 0) for d in daily}
    for d, v in gh_daily.items():
        vals[d] = vals.get(d, 0) + v
    nz = sorted(v for v in vals.values() if v)
    q = [nz[int(len(nz) * f)] for f in (0.25, 0.5, 0.75)] if nz else [1, 2, 3]
    cell, gap = 16, 3
    parts, d, col = [], start, 0
    month_seen = set()
    while d <= end:
        row = d.weekday()
        if row == 0 and d.month not in month_seen and d.year == year:
            month_seen.add(d.month)
            parts.append(f'<text x="{col * (cell + gap)}" y="10">{L10N[lang]["months"][d.month - 1]}</text>')
        v = vals.get(d.isoformat(), 0)
        lvl = 0 if not v or d.year != year else 1 + sum(v > t for t in q)
        parts.append(f'<rect class="l{lvl}" x="{col * (cell + gap)}" y="{18 + row * (cell + gap)}" '
                     f'width="{cell}" height="{cell}" rx="3"/>')
        if row == 6:
            col += 1
        d += timedelta(days=1)
    w = (col + 1) * (cell + gap)
    return f'<svg class="heat" viewBox="0 0 {w} {18 + 7 * (cell + gap)}">{"".join(parts)}</svg>'


def stat(value: str, label: str, cls: str = "") -> str:
    long = " class=\"long\"" if len(value) >= 7 else ""
    return f'<div class="stat {cls}"><b{long}>{value}</b><span>{html.escape(label)}</span></div>'


def card(kicker: str, body: str, idx: int, theme: str = "") -> str:
    return (f'<section class="card {theme}" id="card-{idx}"><div class="kicker">{html.escape(kicker)}</div>'
            f'{body}<footer>{{FOOTER}}</footer></section>')


def render(data: dict, name: str, lang: str, public: bool, theme: str | None = None) -> str:
    T = L10N[lang]
    c, code, ai, ghd = data["combined"], data.get("claude_code"), data.get("claude_ai"), data.get("github")
    y = c["year"]
    cards: list[str] = []
    i = 0

    # 1 · intro
    toks = sum((code or {}).get("tokens", {}).values())
    intro = (f'<h1>{html.escape(name)}<br><em>{y}</em></h1><p class="lead">{html.escape(T["intro_sub"])}</p>'
             '<div class="grid g2">'
             + stat(fmt(c["total_prompts"], lang), T["prompts"], "xl")
             + stat(fmt(c["active_days"], lang), T["days"], "xl")
             + "</div>")
    cards.append(card(T["intro_kicker"].format(year=y), intro, i, "t-intro")); i += 1

    # 2 · big numbers
    big = ['<div class="grid g2">']
    if code and code.get("cost_usd"):
        big.append(stat(money(code["cost_usd"], lang), T["api_value"], "xl wide"))
    big.append(stat(fmt(c["streak_longest"], lang), T["streak"], "xl"))
    if ghd:
        big.append(stat(fmt(ghd["commits"], lang), T["gh_commits"], "xl"))
    if toks:
        big.append(stat(fmt(toks, lang), T["tokens"], "xl wide" if ghd else "xl"))
    elif code:
        big.append(stat(fmt(code["lines_added"], lang), T["code_lines"], "xl"))
    big.append("</div>")
    cards.append(card(T["big_kicker"], "".join(big), i, "t-big")); i += 1

    # 3 · heatmap
    if c["daily"] or ghd:
        bd = c["busiest_day"]
        sub = T["heat_sub"].format(day=fmt_date(bd[0], lang), n=fmt(bd[1], lang)) if bd else ""
        body = (f'<h2>{T["heat_title"].format(days=c["active_days"])}</h2><p class="lead">{sub}</p>'
                + heatmap(c["daily"], (ghd or {}).get("daily", {}), y, lang)
                + f'<div class="legend">{T["heat_less"]} <i class="l0"></i><i class="l1"></i><i class="l2"></i>'
                  f'<i class="l3"></i><i class="l4"></i> {T["heat_more"]}</div>'
                + '<div class="grid g3">'
                + stat(fmt(c["streak_longest"], lang), T["streak"])
                + stat(fmt(c["claude_days"], lang), T["claude_days"])
                + (stat(fmt(len(ghd["daily"]), lang), T["gh_days"]) if ghd else "")
                + "</div>")
        cards.append(card(T["heat_kicker"], body, i, "t-heat")); i += 1

    # 4 · rhythm
    if any(c["hourly"]):
        hl = [str(h) if h % 3 == 0 else "" for h in range(24)]
        body = (f'<h2>{T["rhythm_title"].format(hour=c["peak_hour"])}</h2>'
                f'<p class="lead">{T["rhythm_night"].format(pct=c["night_share"])}</p>'
                + column_chart(c["hourly"], hl, c["peak_hour"])
                + column_chart(c["weekday"], T["weekdays"], max(range(7), key=lambda d: c["weekday"][d]), 200))
        cards.append(card(T["rhythm_kicker"], body, i, "t-rhythm")); i += 1

    # 5 · Claude Code
    if code and code["sessions"]:
        tools = list(Counter(code["tools"]).most_common(7))
        body = ('<div class="grid g3">'
                + stat(fmt(code["sessions"], lang), T["code_sessions"])
                + stat(fmt(code["lines_added"], lang), T["code_lines"])
                + stat(fmt(code["git_commits_by_claude"], lang), T["code_commits"])
                + stat(fmt(code["subagent_runs"], lang), T["code_subagents"])
                + stat(fmt(round(code["thinking_minutes"] / 60), lang), T["code_thinking"])
                + stat(fmt(sum(code["tokens"].values()), lang), T["tokens"])
                + "</div>"
                + f'<h3>{T["code_tools"]}</h3>' + bars(tools, lang, 7))
        if code.get("cost_usd"):
            body += f'<p class="note">{T["code_value"].format(v=fmt(round(code["cost_usd"]), lang))}</p>'
        cards.append(card(T["code_kicker"], body, i, "t-code")); i += 1

    # 6 · GitHub
    if ghd:
        months = ghd["monthly_prs"]
        vals = [months.get(f"{y}-{m:02d}", 0) for m in range(1, 13)]
        body = ('<div class="grid g3">'
                + stat(fmt(ghd["commits"], lang), T["gh_commits"])
                + stat(fmt(ghd["prs"], lang), T["gh_prs"])
                + stat(fmt(ghd["prs_merged"], lang), T["gh_merged"])
                + (stat(fmt(ghd["reviews"], lang), T["gh_reviews"]) if ghd["reviews"] >= 20
                   else stat(fmt(ghd["contributions"], lang), T["gh_contrib"]))
                + stat("+" + fmt(ghd["pr_additions"], lang), T["gh_lines"])
                + stat(fmt(len(ghd["repos"]), lang), T["gh_repos"])
                + "</div>"
                + f'<h3>{T["gh_growth"]}</h3>'
                + column_chart(vals, T["months"], max(range(12), key=lambda m: vals[m]), 240))
        cards.append(card(T["gh_kicker"], body, i, "t-gh")); i += 1

    # 7 · claude.ai
    if ai and ai["conversations"]:
        conns = [(clean_mcp(n), v) for n, v in redact(list(Counter(ai["connectors"]).most_common()), public,
                                                       PUBLIC_MCPS, T["other"])]
        body = ('<div class="grid g3">'
                + stat(fmt(ai["conversations"], lang), T["ai_convs"])
                + stat(fmt(ai["my_messages"], lang), T["ai_msgs"])
                + stat(fmt(ai["words_claude"], lang), T["ai_words"])
                + stat(fmt(ai["artifacts"], lang), T["ai_artifacts"])
                + stat(fmt(ai["projects"], lang), T["ai_projects"])
                + stat(fmt(ai["cloud_sessions"], lang), T["ai_cloud"])
                + "</div>")
        if conns:
            body += f'<h3>{T["ai_connectors"]}</h3>' + bars(conns, lang, 6)
        cards.append(card(T["ai_kicker"], body, i, "t-ai")); i += 1

    # 8 · projects (private view only)
    if not public:
        proj = Counter((code or {}).get("projects", {}))
        if ghd:
            for r in ghd["repos"]:
                proj.setdefault(r["name"].split("/")[-1], 0)
        items = [(n, v) for n, v in proj.most_common(10) if v]
        if items:
            mcps = [(clean_mcp(n), v) for n, v in Counter((code or {}).get("mcps", {})).most_common(6)]
            body = f'<h2>{T["projects_title"]}</h2>' + bars(items, lang, 10)
            if mcps:
                body += "<h3>MCP</h3>" + bars(mcps, lang, 6)
            cards.append(card(T["projects_kicker"], body, i, "t-proj")); i += 1

    # 9 · archetype + share
    emoji, title, desc = archetype(c, code, ai, ghd, lang)
    share = [stat(fmt(c["total_prompts"], lang), T["prompts"]), stat(fmt(c["active_days"], lang), T["days"]),
             stat(fmt(c["streak_longest"], lang), T["streak"])]
    if ghd:
        share.append(stat(fmt(ghd["commits"], lang), T["gh_commits"]))
    if code:
        share.append(stat(fmt(code["lines_added"], lang), T["code_lines"]))
        if code.get("cost_usd"):
            share.append(stat(money(code["cost_usd"], lang), T["api_value"]))
    body = (f'<div class="emoji">{emoji}</div><h1 class="arch">{html.escape(title)}</h1>'
            f'<p class="lead">{html.escape(desc)}</p><div class="grid g3 small">{"".join(share[:6])}</div>')
    cards.append(card(T["arch_kicker"], body, i, "t-arch")); i += 1

    footer = html.escape(f'{name} · {T["footer"]}')
    page = PAGE.replace("{TITLE}", html.escape(T["title"].format(name=name, year=y)))
    page = page.replace("{THEME}", load_theme(theme))
    page = page.replace("{LANG}", lang).replace("{CARDS}", "\n".join(cards)).replace("{FOOTER}", footer)
    return page


THEMES_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "themes")
MIME = {".woff2": "font/woff2", ".woff": "font/woff", ".svg": "image/svg+xml", ".webp": "image/webp",
        ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}


def load_theme(theme: str | None) -> str:
    """A theme is a folder with theme.css; files it references with url("…") are inlined as data URIs,
    so the page still makes no network requests."""
    if not theme:
        return ""
    import base64
    folder = theme if os.path.isdir(theme) else os.path.join(THEMES_DIR, theme)
    css_path = os.path.join(folder, "theme.css")
    if not os.path.isfile(css_path):
        raise SystemExit(f"theme not found: {theme} (looked for {css_path})")
    css = open(css_path, encoding="utf-8").read()

    def inline(m: re.Match) -> str:
        ref = m.group(2)
        if ref.startswith(("data:", "http:", "https:", "//")):
            return "url()"  # remote assets are dropped on purpose
        f = os.path.join(folder, ref)
        mime = MIME.get(os.path.splitext(f)[1].lower())
        if not mime or not os.path.isfile(f):
            raise SystemExit(f"theme asset missing: {f}")
        data = base64.b64encode(open(f, "rb").read()).decode()
        return f'url("data:{mime};base64,{data}")'

    css = re.sub(r"""url\((['"]?)([^'")]+)\1\)""", inline, css)
    return f"<style>{css}</style>"


def fmt_date(iso: str, lang: str) -> str:
    d = date.fromisoformat(iso)
    return f"{d.day}. {d.month}. {d.year}" if lang == "cs" else d.strftime("%b %-d, %Y")


PAGE = """<!DOCTYPE html>
<html lang="{LANG}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; img-src data:; font-src data:">
<title>{TITLE}</title>
<style>
:root{--bg:#0d0c0b;--ink:#f6f1e7;--mute:#a59d8f;--line:#2b2824;--acc:#ff7a45;--acc2:#ffd166;--acc3:#7bdff2}
*{box-sizing:border-box;margin:0}
body{background:#050505;color:var(--ink);font:400 28px/1.35 ui-sans-serif,-apple-system,"SF Pro Display","Segoe UI",Inter,system-ui,sans-serif;
  display:flex;flex-direction:column;align-items:center;gap:48px;padding:48px 0;-webkit-font-smoothing:antialiased}
.card{width:1080px;height:1350px;position:relative;overflow:hidden;padding:96px 88px 120px;background:var(--bg);
  border-radius:28px;display:flex;flex-direction:column;justify-content:center;gap:36px;zoom:var(--z,1)}
@media (max-width:1140px){.card{--z:calc((100vw - 24px)/1080px)}}
.card::before{content:"";position:absolute;inset:-30% -30% auto auto;width:900px;height:900px;border-radius:50%;
  background:radial-gradient(circle,var(--glow,#ff7a4533),transparent 65%);pointer-events:none}
.kicker{font:600 26px/1 ui-monospace,"SF Mono",Menlo,monospace;letter-spacing:.14em;text-transform:uppercase;color:var(--acc)}
h1{font-size:132px;line-height:.95;font-weight:800;letter-spacing:-.04em}
h1 em{font-style:normal;color:var(--acc)}
h2{font-size:76px;line-height:1;font-weight:800;letter-spacing:-.03em}
h3{font:600 24px/1 ui-monospace,"SF Mono",Menlo,monospace;letter-spacing:.12em;text-transform:uppercase;color:var(--mute);margin-top:8px}
.lead{font-size:34px;color:var(--mute);max-width:820px}
.grid{display:grid;gap:28px 36px}.g2{grid-template-columns:1fr 1fr}.g3{grid-template-columns:1fr 1fr 1fr}
.stat{border-top:2px solid var(--line);padding-top:18px;display:flex;flex-direction:column;gap:6px}
.stat b{font-size:68px;line-height:1;font-weight:800;letter-spacing:-.03em;font-variant-numeric:tabular-nums}
.stat b{white-space:nowrap}.stat.xl b{font-size:120px;color:var(--acc2)}.stat.xl b.long{font-size:92px}.stat b.long{font-size:58px}
.stat span{font-size:24px;color:var(--mute)}
.small .stat b{font-size:58px}
.stat.wide{grid-column:1/-1}
.bars{display:flex;flex-direction:column;gap:14px}
.bar{display:grid;grid-template-columns:260px 1fr 130px;align-items:center;gap:20px;font-size:26px}
.bl{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.bt{height:22px;background:var(--line);border-radius:11px;overflow:hidden}
.bt i{display:block;height:100%;background:linear-gradient(90deg,var(--acc),var(--acc2));border-radius:11px}
.bv{text-align:right;color:var(--mute);font-variant-numeric:tabular-nums}
svg{width:100%;height:auto;display:block}
.cols rect{fill:#3a352f}.cols rect.hi{fill:var(--acc)}.cols text{fill:var(--mute);font-size:20px;font-family:ui-monospace,Menlo,monospace}
.heat text{fill:var(--mute);font-size:11px;font-family:ui-monospace,Menlo,monospace}
.heat .l0{fill:#1d1b18}.heat .l1{fill:#5a2e1c}.heat .l2{fill:#a3471f}.heat .l3{fill:#ff7a45}.heat .l4{fill:#ffd166}
.legend{display:flex;align-items:center;gap:8px;font:20px ui-monospace,Menlo,monospace;color:var(--mute);justify-content:flex-end}
.legend i{width:20px;height:20px;border-radius:4px;display:inline-block}
.legend .l0{background:#1d1b18}.legend .l1{background:#5a2e1c}.legend .l2{background:#a3471f}.legend .l3{background:#ff7a45}.legend .l4{background:#ffd166}
.note{font-size:22px;color:var(--mute)}
.emoji{font-size:180px;line-height:1}
.arch{font-size:120px;color:var(--acc2)}
footer{position:absolute;left:88px;right:88px;bottom:56px;font:500 20px/1 ui-monospace,"SF Mono",Menlo,monospace;color:#6d665b;letter-spacing:.06em}
.t-intro{--glow:#ff7a4555;justify-content:center}.t-intro .grid{margin-top:40px}
.t-big{justify-content:center}.t-gh{--glow:#7bdff233}.t-ai{--glow:#ffd16633}.t-arch{--glow:#ffd16644;justify-content:center}
.t-heat{justify-content:center}
</style>{THEME}</head><body>
{CARDS}
</body></html>
"""


# ------------------------------------------------------------------- main ---

def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    year_default = date.today().year
    if argv and argv[0] == "collect-code":
        p = argparse.ArgumentParser(prog="wrapped.py collect-code")
        p.add_argument("--year", type=int, default=year_default)
        p.add_argument("--claude-dir", action="append")
        a = p.parse_args(argv[1:])
        json.dump(collect_claude_code(a.claude_dir or ["~/.claude"], a.year), sys.stdout, ensure_ascii=False)
        return 0

    p = argparse.ArgumentParser(description="Your year with Claude, built 100 % locally.")
    p.add_argument("--year", type=int, default=year_default)
    p.add_argument("--name", help="name shown on the cards")
    p.add_argument("--lang", choices=["cs", "en"], default="cs")
    p.add_argument("--claude-dir", action="append", help="Claude Code config dir (default ~/.claude)")
    p.add_argument("--no-code", action="store_true", help="skip local Claude Code logs")
    p.add_argument("--code-json", action="append", default=[], help="merge `collect-code` output from another machine")
    p.add_argument("--export", action="append", default=[], help="claude.ai export: folder or zip (repeatable)")
    p.add_argument("--github", action="store_true", help="add GitHub stats through your `gh` CLI")
    p.add_argument("--public", action="store_true", help="hide project, repo and internal connector names")
    p.add_argument("--out", default="out", help="output folder")
    p.add_argument("--no-fill", action="store_true",
                   help="don't fill months whose Claude Code logs were deleted")
    p.add_argument("--ramp-from", type=float, default=0.25,
                   help="intensity on your first Claude Code day relative to today, for filled months (default 0.25)")
    p.add_argument("--theme", help="theme name from themes/ or a path to a theme folder")
    p.add_argument("--png", action="store_true", help="also save each card as PNG (needs Python playwright)")
    a = p.parse_args(argv)

    data: dict = {"version": VERSION}
    code = None
    if not a.no_code:
        print("· Claude Code logs…", file=sys.stderr)
        code = collect_claude_code(a.claude_dir or ["~/.claude"], a.year)
    for f in a.code_json:
        other = json.load(open(f))
        code = merge_code(code, other) if code else other
    ai = None
    if a.export:
        print("· claude.ai export…", file=sys.stderr)
        ai = collect_export(a.export, a.year)
    ghd = None
    if a.github:
        print("· GitHub…", file=sys.stderr)
        cache = os.path.join(a.out, f".github-cache-{a.year}.json")
        if os.path.isfile(cache) and (datetime.now().timestamp() - os.path.getmtime(cache)) < 6 * 3600:
            ghd = json.load(open(cache))
            print("  (cached, < 6 h old; delete it to refresh)", file=sys.stderr)
        else:
            try:
                ghd = collect_github(a.year)
                os.makedirs(a.out, exist_ok=True)
                json.dump(ghd, open(cache, "w"))
            except RuntimeError as e:
                print(f"  GitHub skipped: {e}", file=sys.stderr)
    data.update({k: v for k, v in (("claude_code", code), ("claude_ai", ai), ("github", ghd)) if v})
    if code and (ghd or ai) and not a.no_fill:
        code = fill_missing_months(code, ghd, ai, a.year, a.ramp_from)
        data["claude_code"] = code
    data["combined"] = combine(a.year, code, ai, ghd)

    name = a.name or (ghd or {}).get("login") or os.environ.get("USER", "me")
    os.makedirs(a.out, exist_ok=True)
    suffix = "-public" if a.public else ""
    if a.theme:
        suffix += "-" + os.path.basename(a.theme.rstrip("/"))
    html_path = os.path.join(a.out, f"wrapped-{a.year}{suffix}.html")
    with open(html_path, "w", encoding="utf-8") as fh:
        fh.write(render(data, name, a.lang, a.public, a.theme))
    if not a.public:
        with open(os.path.join(a.out, f"stats-{a.year}.json"), "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=1)
    print(html_path)
    if a.png:
        export_png(html_path)
    return 0


def export_png(html_path: str) -> None:
    """Screenshot every card as a 1080×1350 PNG (LinkedIn/Instagram portrait)."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("  --png needs: pip install playwright && playwright install chromium", file=sys.stderr)
        return
    out_dir = os.path.splitext(html_path)[0] + "-png"
    os.makedirs(out_dir, exist_ok=True)
    with sync_playwright() as p:
        b = p.chromium.launch()
        page = b.new_page(viewport={"width": 1180, "height": 1450})
        page.route("**/*", lambda r: r.continue_() if r.request.url.startswith("file:") else r.abort())
        page.goto("file://" + os.path.abspath(html_path))
        cards = page.locator("section.card")
        for i in range(cards.count()):
            cards.nth(i).screenshot(path=os.path.join(out_dir, f"card-{i + 1:02d}.png"))
        b.close()
    print(out_dir)


if __name__ == "__main__":
    sys.exit(main())
