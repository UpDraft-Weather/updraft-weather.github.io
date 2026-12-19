"""Health monitor and weekly report: tells you when Updraft needs you, so you can ignore it otherwise.

    python -m weather_post.health            check everything; open, update or close the alert issue
    python -m weather_post.health --weekly   post the weekly report (as an issue, closed right away)
    python -m weather_post.health --dry-run  print what it would say; touch nothing

Alerts arrive as GitHub issues in this repo. GitHub notifies the owner of new issues and comments
(GitHub mobile app push and/or email, per your GitHub notification settings), so a problem reaches
your phone without any extra service.

One issue titled "⚠️ Updraft needs attention" stays open while anything is wrong. A comment is added
when something new goes wrong, and it is closed with an "all clear" once everything is fine again.

Checks:
  - the 6 AM post went out today (after 7:30 AM)
  - the website was rebuilt in the last day
  - the latest run of each workflow did not fail, and the scheduled ones are still running
  - the Facebook page token works, and won't expire within two weeks
  - the OneSignal key (phone notifications) works
  - sponsorships ending within two weeks (renewal reminders) and broken sponsors.json entries
  - whether Updraft is paused
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

from . import control, sponsors

ROOT = Path(__file__).resolve().parent.parent
STATUS = ROOT / "status"
GROWTH = STATUS / "growth.json"
ISSUE_TITLE = "⚠️ Updraft needs attention"
MARK = "<!-- updraft-health:"
WORKFLOWS = {  # file: (friendly name, longest normal gap between runs in hours, or None if not scheduled to run often)
    "daily.yml": ("6 AM forecast", None),
    "extras.yml": ("Extra posts", 4),
    "alerts.yml": ("Storm alerts", 6),
}


def _graph(cfg: dict, path: str, **params) -> dict:
    v = cfg.get("graph_api_version", "v25.0")
    r = requests.get(f"https://graph.facebook.com/{v}/{path}",
                     params={**params, "access_token": os.environ["FB_PAGE_TOKEN"]}, timeout=30)
    j = r.json()
    if r.status_code != 200 or "error" in j:
        e = j.get("error", {})
        raise RuntimeError(f"{e.get('message', 'HTTP ' + str(r.status_code))} (code {e.get('code')})")
    return j


class Report:
    def __init__(self) -> None:
        self.fix: list[tuple[str, str]] = []    # (key, text): needs you now
        self.soon: list[tuple[str, str]] = []   # (key, text): reminders
        self.ok: list[str] = []
        self.info: list[str] = []

    def add_fix(self, key: str, text: str) -> None:
        self.fix.append((key, text))

    def add_soon(self, key: str, text: str) -> None:
        self.soon.append((key, text))


# ================================================================ checks
def check_daily(cfg: dict, now: datetime, rep: Report, is_paused: bool) -> None:
    try:
        last = json.loads((STATUS / "last_post.json").read_text())
    except (FileNotFoundError, ValueError):
        last = {}
    if now.time() < datetime.strptime("07:30", "%H:%M").time():
        rep.ok.append("6 AM post: not due yet")
        return
    if last.get("date") == now.date().isoformat():
        rep.ok.append("6 AM post went out today" + (" (skipped: paused)" if last.get("paused") else ""))
    elif is_paused:
        rep.info.append("6 AM post skipped today because Updraft is paused")
    else:
        rep.add_fix("daily-missed", f"**The 6 AM post hasn't gone out today.** Last post: {last.get('date', 'unknown')}. "
                                    "Check the latest *Daily weather graphic* run in the Actions tab.")


def check_site(cfg: dict, now: datetime, rep: Report) -> None:
    try:
        j = requests.get("https://updraft-weather.github.io/today.json", params={"t": int(now.timestamp())}, timeout=30).json()
        built = datetime.fromisoformat(j["generated"])
        age = (now - built).total_seconds() / 3600
        if age > 27:
            rep.add_fix("site-stale", f"**The website hasn't updated in {age:.0f} hours** (last build {built:%a %-I:%M %p}).")
        else:
            rep.ok.append(f"Website updated {age:.0f} h ago")
    except Exception as e:
        rep.add_fix("site-down", f"**The website couldn't be checked** ({str(e)[:120]}). Open https://updraft-weather.github.io to see if it loads.")


def check_workflows(now: datetime, rep: Report) -> None:
    for wf, (name, max_gap) in WORKFLOWS.items():
        try:
            r = control.gh(f"actions/workflows/{wf}/runs", params={"per_page": 20})
            r.raise_for_status()
            every = r.json().get("workflow_runs", [])
            runs = [x for x in every if x.get("status") == "completed" and x.get("conclusion") not in ("cancelled", "skipped")]
        except Exception as e:
            rep.info.append(f"{name}: couldn't read its runs ({str(e)[:80]})")
            continue
        if not runs:
            continue
        latest = runs[0]
        newest = every[0]  # includes runs still going (storm-alert runs stay on watch for hours)
        when = datetime.fromisoformat(latest["created_at"].replace("Z", "+00:00")).astimezone(now.tzinfo)
        if latest["conclusion"] == "failure":
            fails = sum(1 for x in runs[:5] if x["conclusion"] == "failure")
            rep.add_fix(f"wf-{wf}", f"**{name} failed** at {when:%a %-I:%M %p}"
                                    + (f" ({fails} of the last 5 runs)" if fails > 1 else "")
                                    + f". [Open the run]({latest['html_url']})")
        else:
            rep.ok.append(f"{name}: last run OK ({when:%a %-I:%M %p})")
        if max_gap:
            started = datetime.fromisoformat(newest["created_at"].replace("Z", "+00:00")).astimezone(now.tzinfo)
            gap = (now - started).total_seconds() / 3600
            if gap > max_gap:
                rep.add_fix(f"wf-stalled-{wf}", f"**{name} hasn't run in {gap:.0f} hours.** GitHub may have paused its schedule: "
                                                f"open Actions → {name} and re-enable it if it says *disabled*.")


def check_facebook(cfg: dict, now: datetime, rep: Report) -> dict:
    """Token health. Returns what it learned (for the weekly report)."""
    if not (os.environ.get("FB_PAGE_ID") and os.environ.get("FB_PAGE_TOKEN")):
        rep.info.append("Facebook token not available to this check")
        return {}
    out: dict = {}
    try:
        me = _graph(cfg, "me", fields="id,name")
        out["page"] = me.get("name")
        rep.ok.append(f"Facebook token works ({me.get('name')})")
    except Exception as e:
        msg = str(e)
        rep.add_fix("fb-token", "**The Facebook page token stopped working.** Posts to Facebook and Instagram will fail until it's "
                                f"replaced (Settings → Secrets → FB_PAGE_TOKEN). Facebook said: {msg[:160]}")
        return out
    try:
        d = _graph(cfg, "debug_token", input_token=os.environ["FB_PAGE_TOKEN"]).get("data", {})
        out["scopes"] = d.get("scopes", [])
        for field, label in (("expires_at", "expires"), ("data_access_expires_at", "data access expires")):
            ts = d.get(field) or 0
            if ts:
                left = (datetime.fromtimestamp(ts, timezone.utc) - now.astimezone(timezone.utc)).days
                if left <= 14:
                    rep.add_soon(f"fb-{field}", f"The Facebook page token {label} in **{max(left, 0)} days** "
                                                f"({datetime.fromtimestamp(ts, now.tzinfo):%b %-d}). Make a new one before then.")
                else:
                    rep.info.append(f"Facebook token {label} in {left} days")
        missing = [p for p in ("pages_manage_posts", "instagram_content_publish") if out["scopes"] and p not in out["scopes"]]
        if missing:
            rep.add_fix("fb-scopes", f"**The Facebook token is missing {', '.join(missing)}**, which posting needs.")
        if out["scopes"] and "pages_read_user_content" not in out["scopes"]:
            rep.info.append("Smart timing learns from Instagram (the Facebook token can't read post stats yet)")
    except Exception as e:
        rep.info.append(f"Couldn't read the token's expiry ({str(e)[:80]})")
    return out


def check_onesignal(cfg: dict, rep: Report) -> dict:
    key, app = os.environ.get("ONESIGNAL_REST_API_KEY"), cfg.get("push", {}).get("onesignal_app_id")
    if not (key and app):
        rep.info.append("OneSignal key not available to this check")
        return {}
    auth = key if key.lower().startswith(("key ", "basic ")) else f"Key {key}"
    try:
        r = requests.get("https://api.onesignal.com/notifications", params={"app_id": app, "limit": 20},
                         headers={"Authorization": auth}, timeout=30)
        if r.status_code in (401, 403):
            rep.add_fix("onesignal", "**The OneSignal key was rejected**: phone notifications (including storm alerts) can't be sent. "
                                     "Replace ONESIGNAL_REST_API_KEY in Settings → Secrets.")
            return {}
        r.raise_for_status()
        notes = r.json().get("notifications", [])
        rep.ok.append("Phone notifications (OneSignal) work")
        reach = max([n.get("successful") or 0 for n in notes] or [0])
        return {"phones": reach, "sent": len(notes)}
    except Exception as e:
        rep.info.append(f"Couldn't check OneSignal ({str(e)[:80]})")
        return {}


def check_sponsors(today: date, rep: Report) -> None:
    for p in sponsors.problems():
        rep.add_fix("sponsor-bad-" + p[:30], p)
    for s, left in sponsors.ending_soon(today):
        rep.add_soon(f"sponsor-end-{s['name']}", f"**{s['name']}**'s sponsorship ends "
                                                 + ("**today**" if left == 0 else f"in **{left} days**") + f" ({s['end']}). Time to ask about renewing.")
    live = [s for s in sponsors.load()["sponsors"] if sponsors.valid(s)
            and sponsors._day(s["start"]) <= today <= sponsors._day(s["end"])]
    if live:
        rep.info.append("Active sponsors: " + ", ".join(f"{s['name']} (until {s['end']})" for s in live))


def run_checks(cfg: dict, now: datetime) -> tuple[Report, dict]:
    rep = Report()
    is_paused = False
    try:
        i = control.pause_issue()
        if i:
            is_paused = True
            rep.info.append(f"⏸️ **Updraft is paused** by [#{i['number']}]({i['html_url']}). Close that issue to resume posting.")
    except Exception as e:
        rep.info.append(f"Couldn't check the pause switch ({str(e)[:80]})")
    if cfg.get("paused"):
        is_paused = True
        rep.info.append("⏸️ **Updraft is paused** in config.json (\"paused\": true).")
    check_daily(cfg, now, rep, is_paused)
    check_site(cfg, now, rep)
    check_workflows(now, rep)
    fb = check_facebook(cfg, now, rep)
    push = check_onesignal(cfg, rep)
    check_sponsors(now.date(), rep)
    return rep, {"facebook": fb, "push": push}


# ================================================================ the alert issue
def mention() -> str:
    """@-mention the repo owner so GitHub notifies them even when they aren't watching the repo."""
    owner = os.environ.get("GITHUB_REPOSITORY_OWNER") or control.repo().split("/")[0]
    return f"@{owner} "


def find_issue() -> dict | None:
    r = control.gh("issues", params={"state": "open", "per_page": 50, "creator": "github-actions[bot]"})
    r.raise_for_status()
    return next((i for i in r.json() if i.get("title") == ISSUE_TITLE and "pull_request" not in i), None)


def body_for(rep: Report, now: datetime) -> str:
    lines = [f"{mention()}_Checked {now:%a %b %-d, %-I:%M %p} Central. This issue updates itself and closes when everything is fine._", ""]
    if rep.fix:
        lines += ["### Needs you", *[f"- [ ] {t}" for _, t in rep.fix], ""]
    if rep.soon:
        lines += ["### Coming up", *[f"- [ ] {t}" for _, t in rep.soon], ""]
    if rep.info:
        lines += ["### Notes", *[f"- {t}" for t in rep.info], ""]
    if rep.ok:
        lines += ["<details><summary>Working normally</summary>", "", *[f"- ✅ {t}" for t in rep.ok], "", "</details>", ""]
    lines += ["**Pause everything:** open a new issue titled `pause` (posting stops within minutes; the website keeps updating). "
              "Close it to resume.", "", MARK + ",".join(sorted(k for k, _ in rep.fix + rep.soon)) + " -->"]
    return "\n".join(lines)


def sync_issue(rep: Report, now: datetime, dry: bool) -> None:
    keys = {k for k, _ in rep.fix + rep.soon}
    try:
        issue = find_issue()
    except Exception as e:
        if not dry:
            raise
        print(f"(couldn't look up the issue: {e})")
        issue = None
    if dry:
        print(body_for(rep, now))
        print(f"\n(dry run: issue {'#' + str(issue['number']) if issue else 'none'} open; would {'open/update' if keys else 'close'} it)")
        return
    if keys:
        body = body_for(rep, now)
        if not issue:
            r = control.gh("issues", "POST", json={"title": ISSUE_TITLE, "body": body})
            r.raise_for_status()
            print(f"Opened {r.json()['html_url']}")
            return
        old = (issue.get("body") or "")
        prev = set(old.split(MARK, 1)[1].split(" -->")[0].split(",")) - {""} if MARK in old else set()
        control.gh(f"issues/{issue['number']}", "PATCH", json={"body": body}).raise_for_status()
        new = [t for k, t in rep.fix + rep.soon if k not in prev]
        if new:  # a comment, so you get a notification for the new problem
            control.gh(f"issues/{issue['number']}/comments", "POST",
                       json={"body": mention() + "new since the last check:\n\n" + "\n".join(f"- {t}" for t in new)}).raise_for_status()
        print(f"Updated #{issue['number']} ({len(new)} new)")
    elif issue:
        control.gh(f"issues/{issue['number']}/comments", "POST",
                   json={"body": f"{mention()}✅ All clear as of {now:%a %-I:%M %p}: everything is running normally."}).raise_for_status()
        control.gh(f"issues/{issue['number']}", "PATCH", json={"state": "closed", "state_reason": "completed"}).raise_for_status()
        print(f"All clear: closed #{issue['number']}")
    else:
        print("All good: nothing needs attention.")


# ================================================================ weekly report
def audience(cfg: dict) -> dict:
    out: dict = {}
    if not (os.environ.get("FB_PAGE_ID") and os.environ.get("FB_PAGE_TOKEN")):
        return out
    try:
        p = _graph(cfg, os.environ["FB_PAGE_ID"], fields="followers_count,fan_count,instagram_business_account")
        out["facebook"] = p.get("followers_count") or p.get("fan_count")
        ig = (p.get("instagram_business_account") or {}).get("id")
        if ig:
            g = _graph(cfg, ig, fields="followers_count,media_count")
            out["instagram"] = g.get("followers_count")
            media = _graph(cfg, f"{ig}/media", fields="timestamp,caption,like_count,comments_count,permalink", limit=60).get("data", [])
            week_ago = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat()
            wk = [m for m in media if m.get("timestamp", "") >= week_ago[:19]]
            out["ig_posts_week"] = len(wk)
            out["ig_top"] = sorted(wk, key=lambda m: -((m.get("like_count") or 0) + 2 * (m.get("comments_count") or 0)))[:3]
    except Exception as e:
        out["error"] = str(e)[:160]
    return out


def _delta(now_v, prev_v) -> str:
    if now_v is None or prev_v is None:
        return ""
    d = now_v - prev_v
    return f" ({'+' if d >= 0 else ''}{d} this week)"


def weekly(cfg: dict, now: datetime, dry: bool) -> None:
    rep, extra = run_checks(cfg, now)
    aud = audience(cfg)
    try:
        growth = json.loads(GROWTH.read_text())
    except (FileNotFoundError, ValueError):
        growth = {"history": []}
    prev = growth["history"][-1] if growth["history"] else {}
    start = (now - timedelta(days=6)).date()
    lines = [f"## Updraft week of {start:%b %-d} – {now:%b %-d}", "",
             "### Audience",
             f"- **Facebook followers:** {aud.get('facebook', '—')}{_delta(aud.get('facebook'), prev.get('facebook'))}",
             f"- **Instagram followers:** {aud.get('instagram', '—')}{_delta(aud.get('instagram'), prev.get('instagram'))}"]
    phones = extra.get("push", {}).get("phones")
    if phones:
        lines.append(f"- **Phones with alerts on:** about {phones}{_delta(phones, prev.get('phones'))} (best reach of recent notifications)")
    if aud.get("ig_posts_week") is not None:
        lines.append(f"- **Instagram posts this week:** {aud['ig_posts_week']}")
    if aud.get("ig_top"):
        lines += ["", "### Best posts this week (Instagram)"]
        for m in aud["ig_top"]:
            first = (m.get("caption") or "").split("\n")[0][:70]
            lines.append(f"- [{first}]({m.get('permalink', '')}) · {m.get('like_count', 0)} likes, {m.get('comments_count', 0)} comments")
    try:
        plan = json.loads((STATUS / "plan.json").read_text())
        if plan.get("posts"):
            lines += ["", "### Smart timing (latest plan)"] + [f"- {v['at']} {k}: {v['why']}" for k, v in plan["posts"].items()]
    except (FileNotFoundError, ValueError):
        pass
    lines += ["", "### Health"]
    if rep.fix or rep.soon:
        lines += [f"- ⚠️ {t}" for _, t in rep.fix + rep.soon]
    else:
        lines.append("- ✅ Everything is running normally.")
    lines += [f"- {t}" for t in rep.info]
    if aud.get("error"):
        lines.append(f"- (couldn't read audience numbers: {aud['error']})")
    lines += ["", f"{mention()}_this report posts itself every Sunday evening and closes itself. Nothing to do unless something above says so._"]
    body = "\n".join(lines)
    title = f"📊 Updraft weekly report: {start:%b %-d} – {now:%b %-d}"
    if dry:
        print(title + "\n\n" + body)
        return
    growth["history"].append({"date": now.date().isoformat(), "facebook": aud.get("facebook"),
                              "instagram": aud.get("instagram"), "phones": phones})
    growth["history"] = growth["history"][-104:]
    GROWTH.parent.mkdir(exist_ok=True)
    GROWTH.write_text(json.dumps(growth, indent=1) + "\n")
    r = control.gh("issues", "POST", json={"title": title, "body": body})
    r.raise_for_status()
    n = r.json()["number"]
    control.gh(f"issues/{n}", "PATCH", json={"state": "closed", "state_reason": "completed"}).raise_for_status()
    print(f"Weekly report: {r.json()['html_url']}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--weekly", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    cfg = json.loads((ROOT / "config.json").read_text())
    now = datetime.now(ZoneInfo(cfg["timezone"]))
    if args.weekly:
        weekly(cfg, now, args.dry_run)
        return 0
    rep, _ = run_checks(cfg, now)
    for k, t in rep.fix:
        print("FIX:", t)
    for k, t in rep.soon:
        print("SOON:", t)
    for t in rep.info:
        print("NOTE:", t)
    for t in rep.ok:
        print("OK:", t)
    sync_issue(rep, now, args.dry_run)
    return 0


if __name__ == "__main__":
    sys.exit(main())
