"""Refresh public project stars without editing the rest of the profile."""

import json
import os
import re
import time
from collections import Counter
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


def public_repos():
    page = 1
    while True:
        batch = api(f"users/{USER}/repos", type="owner", per_page=100, page=page)
        for repo in batch:
            if not repo["private"] and not repo.get("disabled") and repo["owner"]["login"].lower() == USER:
                yield repo
        if len(batch) < 100:
            return
        page += 1


def pull_requests():
    # Search all states. Split large searches into disjoint ranges instead of
    # silently accepting GitHub's 1,000-result search limit.
    def window(lo, hi):
        query = f"is:pr is:public author:{USER} -user:{USER} created:{lo}..{hi}"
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
    owned = {r["id"]: r for r in public_repos()}
    targets = {}
    for pr in pull_requests():
        if pr["user"]["login"].lower() != USER:
            raise ValueError("Unexpected PR author")
        match = re.fullmatch(r"https://api\.github\.com/repos/([\w.-]+/[\w.-]+)", pr["repository_url"])
        if not match:
            raise ValueError("Unexpected repository URL")
        name = match[1]
        if name.split("/")[0].lower() == USER:
            continue
        status = "merged" if pr["pull_request"].get("merged_at") else pr["state"]
        targets.setdefault(name, {})[int(pr["number"])] = status

    projects = {}
    for name, prs in targets.items():
        repo = api(f"repos/{name}")
        if repo["private"] or repo.get("disabled") or repo["id"] in owned:
            continue
        # Different paths may point to the same repository after a rename.
        projects.setdefault(repo["id"], (repo, {}))[1].update(prs)
    if not owned or not projects:
        raise RuntimeError("No public projects found. Check API access before publishing.")
    return sum(r["stargazers_count"] for r in owned.values()), sorted(
        projects.values(), key=lambda pair: (-pair[0]["stargazers_count"], pair[0]["full_name"].lower())
    )


def render(personal, projects, today):
    external = sum(repo["stargazers_count"] for repo, _ in projects)
    total = f"{personal + external:,}"
    statuses = Counter(state for _, prs in projects for state in prs.values())
    if set(statuses) - {"merged", "open", "closed"}:
        raise ValueError("Unknown pull request state")
    summary = " · ".join(f"**{statuses[s]}** {s}" for s in ("merged", "open", "closed") if statuses[s])
    svg = Template((ROOT / "scripts/stars.svg.in").read_text(encoding="utf-8")).substitute(
        total=total, personal=f"{personal:,}", external=f"{external:,}", count=len(projects),
        size=min(64, 420 // len(total)))
    alt = f"{total} project stars · {personal:,} on my repositories + {external:,} on projects I sent PRs to"
    lines = [
        f"![{alt}](./assets/stars.svg)", "",
        f"**{len(projects)} external projects** · {summary} pull requests", "",
        "Each public repository counts once, including projects with unmerged PRs.", "",
        "<details>", "<summary>Projects and pull requests, ranked by stars</summary>", "",
        "| Project | Stars | My pull requests |", "|:--|--:|:--|"
    ]
    for repo, prs in projects:
        name, stars = repo["full_name"], repo["stargazers_count"]
        url = f"https://github.com/{name}"
        links = " · ".join(f"[#{n}]({url}/pull/{n}) {prs[n]}" for n in sorted(prs, reverse=True))
        lines.append(f"| [{name}]({url}) | {stars:,} | {links} |")
    lines.extend(["", "</details>", "",
                  f"<sub>Updated {today} (UTC+8) · [Daily refresh](https://github.com/{USER}/{USER}/actions/workflows/stars.yml)</sub>"])
    return "\n".join(lines), svg


def main():
    readme = ROOT / "README.md"
    original = readme.read_text(encoding="utf-8")
    if original.count(START) != 1 or original.count(END) != 1 or original.index(END) < original.index(START):
        raise ValueError("Profile markers missing or ambiguous")
    personal, projects = collect()
    block, svg = render(personal, projects, datetime.now(ZoneInfo("Asia/Shanghai")).date())
    updated = original.split(START)[0] + START + "\n" + block + "\n" + END + original.split(END)[1]
    (ROOT / "assets").mkdir(exist_ok=True)
    (ROOT / "assets/stars.svg").write_text(svg, encoding="utf-8")
    readme.write_text(updated, encoding="utf-8")
    print(block.splitlines()[0])


if __name__ == "__main__":
    main()
