"""The pause switch: stop every public post and phone notification without touching code.

Two ways to pause, either one works:
  1. From your phone: open an issue in the GitHub repo titled "pause" (GitHub app → repo → Issues → New).
     Close the issue to resume. Only issues opened by the repo owner or collaborators count, so a
     stranger can't pause the page.
  2. In config.json: set "paused": true (and back to false to resume).

While paused, the website and app still update; nothing goes to Facebook, Instagram or phones.
Posts that come due while paused are skipped, not saved for later.
"""
from __future__ import annotations

import os

import requests

_CACHE: dict = {}
TRUSTED = {"OWNER", "MEMBER", "COLLABORATOR"}


def repo() -> str:
    return os.environ.get("GITHUB_REPOSITORY", "UpDraft-Weather/updraft-weather.github.io")


def gh(path: str, method: str = "GET", **kw) -> requests.Response:
    """GitHub API call with the workflow's token when there is one."""
    headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
    if os.environ.get("GITHUB_TOKEN"):
        headers["Authorization"] = f"Bearer {os.environ['GITHUB_TOKEN']}"
    url = path if path.startswith("http") else f"https://api.github.com/repos/{repo()}/{path.lstrip('/')}"
    return requests.request(method, url, headers=headers, timeout=30, **kw)


def pause_issue() -> dict | None:
    """The open "pause" issue from the owner, if any."""
    r = gh("issues", params={"state": "open", "per_page": 50})
    r.raise_for_status()
    for i in r.json():
        title = (i.get("title") or "").strip().lower()
        if "pull_request" in i or i.get("author_association") not in TRUSTED:
            continue
        if title == "pause" or title.startswith(("pause ", "pause:", "pause!", "paused")):
            return i
    return None


def paused(cfg: dict | None = None) -> bool:
    """True when Updraft is paused. Checked once per run. If GitHub can't be reached, it is not paused
    (so a GitHub hiccup never silently stops a storm alert)."""
    if cfg and cfg.get("paused"):
        return True
    if "paused" not in _CACHE:
        try:
            i = pause_issue()
            _CACHE["paused"] = bool(i)
            if i:
                print(f"PAUSED by issue #{i['number']} ({i['html_url']}): nothing will be posted or sent.")
        except Exception as e:
            print(f"pause check failed ({e}); continuing as not paused")
            _CACHE["paused"] = False
    return _CACHE["paused"]
