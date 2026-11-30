from __future__ import annotations

import json
import os
import re
import sys
import urllib.error
import urllib.request
from datetime import UTC, datetime

token = os.environ.get("GH_TOKEN", "")
owner = os.environ.get("GITHUB_OWNER", "Garrettc123")
if not re.fullmatch(r"[A-Za-z0-9-]{1,39}", owner):
    raise ValueError("Invalid GITHUB_OWNER")


def request(url: str, *, authenticated: bool = True):
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "garcar-repository-readiness",
    }
    if authenticated and token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=20) as response:
        return json.load(response)


def collect_repositories(route: str, *, authenticated: bool):
    records = []
    exhausted = True
    for page in range(1, 11):
        separator = "&" if "?" in route else "?"
        url = f"https://api.github.com{route}{separator}per_page=100&page={page}"
        batch = request(url, authenticated=authenticated)
        if not isinstance(batch, list):
            raise ValueError("Unexpected GitHub repository response")
        records.extend(batch)
        if len(batch) < 100:
            exhausted = False
            break
    return records, exhausted


try:
    repos, truncated = collect_repositories(
        "/user/repos?affiliation=owner&sort=updated", authenticated=True
    )
    scope = "authenticated owner inventory (token permissions apply)"
except urllib.error.HTTPError as exc:
    if exc.code not in (401, 403):
        raise
    # A repo-scoped GITHUB_TOKEN cannot enumerate /user/repos. Never claim that
    # public-only fallback includes private repositories.
    print("::warning::Owner inventory denied; using public-only inventory.", file=sys.stderr)
    repos, truncated = collect_repositories(
        f"/users/{owner}/repos?type=owner&sort=updated", authenticated=False
    )
    scope = "PUBLIC ONLY (private repositories not inspected)"


active = [r for r in repos if not r["archived"]]
archived = [r for r in repos if r["archived"]]
without_description = [r for r in active if not r.get("description")]
without_topics = [r for r in active if not r.get("topics")]
without_license = [r for r in active if not r.get("license")]

print("<!-- garcar-daily-repository-readiness -->")
print("# Daily repository readiness audit")
print()
print(f"Generated: {datetime.now(UTC).strftime('%Y-%m-%d %H:%M UTC')}")
print()
print("## Scope")
print(f"- Inventory scope: {scope}")
print(f"- Accessible repositories inspected: {len(repos)}")
print(f"- Pagination limit reached: {str(truncated).lower()}")
print(f"- Active repositories: {len(active)}")
print(f"- Archived repositories: {len(archived)}")
print()
print("## Governance signals")
print(f"- Active repos without descriptions: {len(without_description)}")
print(f"- Active repos without topics: {len(without_topics)}")
print(f"- Active repos without licenses: {len(without_license)}")
print()
print("## Recommended human-reviewed work")
for label, records in [
    ("Descriptions", without_description),
    ("Topics", without_topics),
    ("Licenses", without_license),
]:
    sample = ", ".join(f"`{r['name']}`" for r in records[:20]) or "None"
    print(f"- **{label}:** {sample}")
print()
print("## Safety boundary")
print("This audit only reads repository metadata and maintains this single issue. It does not modify application repositories, secrets, deployments, billing systems, pull requests, or financial accounts. Review any proposed implementation work before assigning it to an agent.")
