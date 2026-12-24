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
DA_WAM = "LeapWM/da-wam"
DA_WAM_ID = 1336527102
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
        query = f"is:pr is:merged is:public author:{USER} -user:{USER} created:{lo}..{hi}"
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


def is_mine(repo):
    return repo["owner"]["login"].lower() == USER


def is_personal_project(repo):
    # DA-WAM is hosted by LeapWM but belongs in my project totals.
    return is_mine(repo) or repo["id"] == DA_WAM_ID


def personal_repositories():
    # The public user endpoint includes forks and archived repositories.
    page = 1
    while True:
        batch = api(f"users/{USER}/repos", type="owner", sort="full_name",
                    per_page=100, page=page)
        for repo in batch:
            if is_mine(repo) and not repo["private"] and not repo.get("disabled"):
                yield repo
        if len(batch) < 100:
            return
        page += 1


def collect():
    projects = {repo["id"]: repo for repo in personal_repositories()}
    if not projects:
        raise RuntimeError("Empty personal repository list. Keeping the previous profile.")
    # Fetch DA-WAM even when it is missing from pull request search.
    targets = {DA_WAM}
    for pr in pull_requests():
        # Use GitHub's author attribution. It includes delegated work even
        # when the account that opened the PR is Copilot.
        if not pr["pull_request"].get("merged_at"):
            continue
        match = re.fullmatch(r"https://api\.github\.com/repos/([\w.-]+/[\w.-]+)", pr["repository_url"])
        if not match:
            raise ValueError("Unexpected repository URL")
        if match[1].split("/")[0].lower() != USER:
            targets.add(match[1])

    for name in sorted(targets):
        repo = api(f"repos/{name}")
        if name == DA_WAM and repo["id"] != DA_WAM_ID:
            raise RuntimeError("Unexpected repository at the DA-WAM URL.")
        if not is_mine(repo) and not repo["private"] and not repo.get("disabled"):
            # A renamed project may have more than one path but only one ID.
            projects[repo["id"]] = repo
    if not any(not is_personal_project(r) for r in projects.values()):
        raise RuntimeError("Empty external project list. Keeping the previous profile.")
    return sorted(projects.values(), key=lambda r: (-r["stargazers_count"], r["full_name"].lower()))


def render(projects, today):
    personal = sum(r["stargazers_count"] for r in projects if is_personal_project(r))
    stars = sum(r["stargazers_count"] for r in projects)
    external = stars - personal
    total = f"{stars:,}"
    svg = Template((ROOT / "scripts/stars.svg.in").read_text(encoding="utf-8")).substitute(
        total=total, personal=f"{personal:,}", external=f"{external:,}", count=len(projects),
        size=min(64, 420 // len(total)))
    alt = (f"{total} project stars · {personal:,} on my projects "
           f"+ {external:,} on external projects with merged contributions")
    mine = []
    external_rows = []
    unstarred = []
    for repo in projects:
        name, count = repo["full_name"], repo["stargazers_count"]
        link = f"[{name}](https://github.com/{name})"
        if is_mine(repo) and count == 0:
            unstarred.append(link)
        else:
            rows = mine if is_personal_project(repo) else external_rows
            rows.append(f"| {link} | {count:,} |")
    owned = sum(is_mine(repo) for repo in projects)
    extra = " and **DA-WAM**" if any(r["id"] == DA_WAM_ID and not is_mine(r) for r in projects) else ""
    lines = [
        f"![{alt}](./assets/stars.svg)", "",
        f"My projects include the **{owned} public repositories** on my account{extra}. "
        "Other projects count once they merge a contribution from me.", "",
        "| My projects | Stars |", "|:--|--:|", *mine
    ]
    if unstarred:
        lines.extend(["", "<details>",
                      f"<summary>My other public repositories ({len(unstarred)} with 0 stars)</summary>",
                      "", *[f"- {link}" for link in unstarred], "", "</details>"])
    lines.extend(["", "| Other projects | Stars |", "|:--|--:|", *external_rows])
    lines.extend(["", f"<sub>Updated {today} (UTC+8) · "
                  f"[Daily refresh](https://github.com/{USER}/{USER}/actions/workflows/stars.yml)</sub>"])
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
