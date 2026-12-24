"""Refresh public project stars without editing the rest of the profile."""

import json
import os
import re
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from string import Template
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

USER = "ruiguoz"
ROOT = Path(__file__).resolve().parents[1]
START, END = "<!-- stars:start -->", "<!-- stars:end -->"


def api(path, **params):
    url = "https://api.github.com/" + path
    if params:
        url += "?" + urlencode(params)
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "ruiguoz-profile"}
    if os.getenv("GH_TOKEN"):
        headers["Authorization"] = "Bearer " + os.environ["GH_TOKEN"]
    for attempt in range(4):
        try:
            with urlopen(Request(url, headers=headers), timeout=30) as response:
                return json.load(response)
        except HTTPError as error:
            if error.code not in (429, 500, 502, 503, 504) or attempt == 3:
                raise
        except (TimeoutError, URLError):
            if attempt == 3:
                raise
        time.sleep(2 ** (attempt + 1))


def pull_requests():
    # Split large searches into disjoint ranges instead of
    # silently accepting GitHub's 1,000-result search limit.
    def window(lo, hi):
        query = f"is:pr is:merged is:public author:{USER} created:{lo}..{hi}"
        seen = set()
        for page in range(1, 11):
            result = api("search/issues", q=query, sort="created", order="asc",
                         per_page=100, page=page)
            if result["incomplete_results"]:
                raise RuntimeError("Incomplete GitHub search. Keeping the previous profile.")
            count = result["total_count"]
            if count > 1000:
                if page != 1 or lo == hi:
                    raise RuntimeError("Search results changed or exceeded the daily limit.")
                mid = lo + (hi - lo) // 2
                yield from window(lo, mid)
                yield from window(mid + timedelta(days=1), hi)
                return
            for pr in result["items"]:
                if pr["id"] not in seen:
                    seen.add(pr["id"])
                    yield pr
            if len(seen) == count:
                return
            if len(result["items"]) < 100:
                break
        raise RuntimeError("Partial pull request list. Keeping the previous profile.")

    yield from window(date(2008, 1, 1), datetime.now(timezone.utc).date())


def collect():
    targets = set()
    for pr in pull_requests():
        # GitHub author search also returns PRs opened by a delegated agent.
        # Only include PRs directly authored by the profile owner.
        if (pr.get("user") or {}).get("login", "").lower() != USER:
            continue
        if not pr["pull_request"].get("merged_at"):
            continue
        match = re.fullmatch(r"https://api\.github\.com/repos/([\w.-]+/[\w.-]+)", pr["repository_url"])
        if not match:
            raise ValueError("Unexpected repository URL")
        targets.add(match[1])

    projects = {}
    for name in sorted(targets):
        repo = api(f"repos/{name}")
        if not repo["private"] and not repo.get("disabled"):
            # A renamed project may have more than one path but only one ID.
            projects[repo["id"]] = repo
    if not projects:
        raise RuntimeError("No merged projects found. Keeping the previous profile.")
    return sorted(projects.values(), key=lambda r: (-r["stargazers_count"], r["full_name"].lower()))


def render(projects, today):
    personal = sum(r["stargazers_count"] for r in projects if r["owner"]["login"].lower() == USER)
    stars = sum(r["stargazers_count"] for r in projects)
    external = stars - personal
    total = f"{stars:,}"
    svg = Template((ROOT / "scripts/stars.svg.in").read_text(encoding="utf-8")).substitute(
        total=total, personal=f"{personal:,}", external=f"{external:,}", count=len(projects),
        size=min(64, 420 // len(total)))
    alt = f"{total} stars across {len(projects)} projects with merged contributions · {personal:,} on my repositories + {external:,} on external projects"
    lines = [
        f"![{alt}](./assets/stars.svg)", "",
        f"I’ve had contributions merged in **{len(projects)} public repositories**. Each repository counts once.", "",
        "| Repository | Stars |", "|:--|--:|"
    ]
    for repo in projects:
        name, count = repo["full_name"], repo["stargazers_count"]
        lines.append(f"| [{name}](https://github.com/{name}) | {count:,} |")
    lines.extend(["",
                  f"<sub>Updated {today} (UTC+8) · [Daily refresh](https://github.com/{USER}/{USER}/actions/workflows/stars.yml)</sub>"])
    return "\n".join(lines), svg


def main():
    readme = ROOT / "README.md"
    original = readme.read_text(encoding="utf-8")
    if original.count(START) != 1 or original.count(END) != 1 or original.index(END) < original.index(START):
        raise ValueError("Profile markers missing or ambiguous")
    projects = collect()
    block, svg = render(projects, datetime.now(ZoneInfo("Asia/Shanghai")).date())
    updated = original.split(START)[0] + START + "\n" + block + "\n" + END + original.split(END)[1]
    (ROOT / "assets").mkdir(exist_ok=True)
    (ROOT / "assets/stars.svg").write_text(svg, encoding="utf-8")
    readme.write_text(updated, encoding="utf-8")
    print(block.splitlines()[0])


if __name__ == "__main__":
    main()
