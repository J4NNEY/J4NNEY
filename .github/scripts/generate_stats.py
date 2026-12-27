"""Generate aggregate profile cards using GitHub's GraphQL API.

No repository names, commit messages, source code or tokens are published.
Without PROFILE_STATS_TOKEN, only public/otherwise visible data is available.
"""
import collections
import datetime as dt
import html
import json
import os
import re
import urllib.error
import urllib.request
import urllib.parse
from pathlib import Path

API = "https://api.github.com/graphql"
USERNAME = "J4NNEY"
PRIVATE_TOKEN = os.environ.get("PROFILE_STATS_TOKEN", "").strip()
TOKEN = PRIVATE_TOKEN or os.environ["GITHUB_TOKEN"]
OUT = Path("assets")

CONTRIBUTIONS = """
query ProfileContributions($login: String!) {
  user(login: $login) {
    login
    contributionsCollection {
      totalCommitContributions
      totalPullRequestContributions
      totalIssueContributions
      totalPullRequestReviewContributions
      restrictedContributionsCount
      contributionCalendar {
        totalContributions
        weeks {
          contributionDays { date weekday contributionCount }
        }
      }
    }
  }
}
"""
REPOS = """
query ProfileRepositories($login: String!, $after: String) {
  user(login: $login) {
    repositories(first: 100, after: $after, ownerAffiliations: [OWNER], isFork: false) {
      pageInfo { hasNextPage endCursor }
      nodes {
        stargazerCount
        languages(first: 20, orderBy: {field: SIZE, direction: DESC}) {
          edges { size node { name color } }
        }
      }
    }
  }
}
"""

def gql(query, variables=None):
    req = urllib.request.Request(
        API,
        data=json.dumps({"query": query, "variables": variables or {}}).encode(),
        headers={
            "Authorization": "Bearer " + TOKEN,
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": "J4NNEY-profile-stats",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=45) as response:
            result = json.load(response)
    except urllib.error.HTTPError as error:
        raise RuntimeError(f"GitHub GraphQL returned HTTP {error.code}; verify token access.") from None
    if result.get("errors"):
        types = []
        for error in result["errors"]:
            code = error.get("type", "")
            if re.fullmatch(r"[A-Z_]+", code):
                types.append(code)
        detail = ", ".join(sorted(set(types))) or "query or permission error"
        raise RuntimeError("GitHub GraphQL failed: " + detail)
    return result["data"]


class RestError(Exception):
    def __init__(self, status):
        self.status = status
        super().__init__(f"GitHub REST returned HTTP {status}")

def rest_pages(path, params):
    """Paginate GitHub API responses without logging names or response bodies."""
    for page in range(1, 1001):
        query = urllib.parse.urlencode({**params, "per_page": 100, "page": page})
        req = urllib.request.Request(
            "https://api.github.com" + path + "?" + query,
            headers={
                "Authorization": "Bearer " + TOKEN,
                "Accept": "application/vnd.github+json",
                "User-Agent": "J4NNEY-profile-stats",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as response:
                records = json.load(response)
        except urllib.error.HTTPError as error:
            raise RestError(error.code) from None
        if not isinstance(records, list):
            raise RuntimeError("Unexpected GitHub REST response.")
        yield from records
        if len(records) < 100:
            return
    raise RuntimeError("GitHub REST pagination limit reached.")

def count_authored_commits():
    """Count unique author-filtered default-branch commits in accessible repos."""
    since = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=365)).strftime("%Y-%m-%dT%H:%M:%SZ")
    public_shas, private_shas = set(), set()
    skipped = 0
    repositories = rest_pages("/user/repos", {
        "visibility": "all",
        "affiliation": "owner,collaborator,organization_member"
    })
    for repo in repositories:
        if repo.get("fork"):
            continue
        owner, name = repo["full_name"].split("/", 1)
        path = "/repos/" + urllib.parse.quote(owner, safe="") + "/" + urllib.parse.quote(name, safe="") + "/commits"
        shas = set()
        try:
            for commit in rest_pages(path, {"author": USERNAME, "since": since}):
                sha = commit.get("sha", "")
                author = commit.get("author") or {}
                if author.get("login", "").casefold() == USERNAME.casefold() and re.fullmatch(r"[0-9a-fA-F]{40}", sha):
                    shas.add(sha)
        except RestError as error:
            if error.status == 409:
                continue  # Empty repository
            if error.status in (403, 404, 451):
                skipped += 1
                continue
            raise
        (private_shas if repo.get("private") else public_shas).update(shas)
    # A shared SHA is counted once; it is public if present in a public repository.
    private_only = private_shas - public_shas
    return {
        "total": len(public_shas | private_shas),
        "public": len(public_shas),
        "private": len(private_only),
        "skipped": skipped,
    }

def esc(value):
    return html.escape(str(value), quote=True)

def text(x, y, value, *, size=15, color="#B7C5E2", bold=False, anchor="start"):
    weight = ' font-weight="700"' if bold else ""
    return (
        f'<text x="{x}" y="{y}" fill="{color}" font-size="{size}"'
        f'{weight} text-anchor="{anchor}">{esc(value)}</text>'
    )

def rect(x, y, width, height, color, radius=0, stroke=None):
    outline = f' stroke="{stroke}"' if stroke else ""
    return f'<rect x="{x}" y="{y}" width="{width}" height="{height}" rx="{radius}" fill="{color}"{outline}/>'

def svg(title, width, height, body):
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}"'
        f' viewBox="0 0 {width} {height}" role="img">'
        f'<title>{esc(title)}</title>'
        f'{rect(0.5, 0.5, width-1, height-1, "#151C30", 15, "#34415D")}'
        '<g font-family="Segoe UI, Helvetica, Arial, sans-serif">'
        + "".join(body) + '</g></svg>\n'
    )

def stats_card(collection, stars, scope, direct=None):
    calendar = collection["contributionCalendar"]
    items = [
        ("Total contributions", calendar["totalContributions"]),
        ("Commit contributions", collection["totalCommitContributions"]),
        ("Pull requests opened", collection["totalPullRequestContributions"]),
        ("Issues opened", collection["totalIssueContributions"]),
        ("PR reviews", collection["totalPullRequestReviewContributions"]),
        ("Stars earned*", stars),
    ]
    parts = [
        text(24, 36, "GitHub Statistics", size=23, color="#88A8FA", bold=True),
        text(24, 61, scope + " | Last 12 months", size=13),
    ]
    for index, (label, value) in enumerate(items):
        x = 24 + (index % 3)*261
        y = 78 + (index//3)*84
        parts.extend([
            rect(x, y, 250, 74, "#1C273D", 9),
            text(x+13, y+24, label, size=13),
            text(x+13, y+54, f"{value:,}", size=25, color="#65D0C6", bold=True),
        ])
    restricted = collection["restrictedContributionsCount"]
    visibility = (
        f"{restricted:,} restricted contributions (not broken down by type)."
        if restricted
        else "No restricted count returned; hidden activity may be excluded."
    )
    parts += [
        text(24, 267, visibility, size=12, color="#A9B8D4"),
        text(24, 286, "* All-time stars on accessible owned, non-fork repositories.", size=12, color="#A9B8D4"),
    ]
    if direct is not None:
        parts += [
            text(24, 322, "Authored commits (direct repository count)", size=17, color="#88A8FA", bold=True)
        ]
        for i, (label, key) in enumerate([
            ("Accessible total", "total"), ("Public", "public"), ("Private-only", "private")
        ]):
            x = 24 + i*261
            parts.extend([
                rect(x, 336, 250, 68, "#1C273D", 9),
                text(x+13, 358, label, size=13),
                text(x+13, 387, f"{direct[key]:,}", size=24, color="#65D0C6", bold=True),
            ])
        note = "Unique authored commits • default branches • accessible non-fork repos • last 365 days."
        parts.append(text(24, 424, note, size=12, color="#A9B8D4"))
        if direct["skipped"]:
            note2 = f'Partial result: {direct["skipped"]} repositories could not be read; this is not the contribution graph total.'
        else:
            note2 = "Separate metric from the contribution graph; repositories outside token access are excluded."
        parts.append(text(24, 443, note2, size=12, color="#A9B8D4"))
        return svg("GitHub Statistics", 820, 461, parts)
    return svg("GitHub Statistics", 820, 304, parts)

def graph_card(collection, scope):
    calendar = collection["contributionCalendar"]
    weeks = calendar["weeks"]
    maxcount = max(
        (d["contributionCount"] for w in weeks for d in w["contributionDays"]),
        default=0,
    )
    parts = [
        text(24, 34, "Contribution Calendar", size=23, color="#88A8FA", bold=True),
        text(24, 57, f'{calendar["totalContributions"]:,} contributions | {scope}', size=13),
    ]
    step = min(14, 755 / max(1, len(weeks)))
    cell = round(step - 2, 2)
    palette = ["#253047", "#164B65", "#176D87", "#269DB1", "#65D0C6"]
    prior_month = None
    for i, week in enumerate(weeks):
        entries = week["contributionDays"]
        if not entries:
            continue
        first = dt.date.fromisoformat(entries[0]["date"])
        x = 44 + round(i*step, 2)
        if prior_month != first.month:
            if i + 2 < len(weeks) or i == 0:
                parts.append(text(x, 85, first.strftime("%b"), size=10))
            prior_month = first.month
        for day in entries:
            count = day["contributionCount"]
            level = 0 if count == 0 else min(4, max(1, (4*count+maxcount-1)//max(1,maxcount)))
            y = 94 + (day["weekday"] * 14)
            parts.append(rect(x, y, cell, 12, palette[level], 2))
    for label, weekday in [("M", 1), ("W", 3), ("F", 5)]:
        parts.append(text(24, 103+14*weekday, label, size=10))
    parts.append(text(650, 211, "Less", size=11))
    for i, color in enumerate(palette):
        parts.append(rect(680+i*15, 200, 12, 12, color, 2))
    parts.append(text(758, 211, "More", size=11))
    return svg("Contribution Calendar", 820, 230, parts)

def language_card(languages, colors, scope):
    parts = [
        text(24, 34, "Top Languages", size=23, color="#88A8FA", bold=True),
        text(24, 57, "Code bytes in accessible owned non-fork repositories | " + scope, size=13),
    ]
    total = sum(languages.values())
    if not total:
        parts.append(text(24, 95, "No language data available.", size=15))
        return svg("Top Languages", 820, 118, parts)
    top = languages.most_common(5)
    other = total - sum(n for _, n in top)
    if other:
        top.append(("Other", other))
    x = 24
    for i, (name, value) in enumerate(top):
        color = colors.get(name, "#7487AF")
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
            color = "#7487AF"
        width = (796-x) if i == len(top)-1 else round(772*value/total, 2)
        parts.append(rect(x, 76, max(0, width), 13, color, 3))
        x += width
        col = i % 2
        row = i // 2
        lx = 24 + 390*col
        ly = 117 + 25*row
        parts.extend([
            rect(lx, ly-10, 10, 10, color, 3),
            text(lx+18, ly, name[:30], size=14),
            text(lx+350, ly, f"{100*value/total:.1f}%", size=14, anchor="end"),
        ])
    return svg("Top Languages", 820, 140+25*((len(top)-1)//2), parts)

def main():
    if PRIVATE_TOKEN:
        viewer = gql("query { viewer { login } }")["viewer"]["login"]
        if viewer.casefold() != USERNAME.casefold():
            raise RuntimeError("PROFILE_STATS_TOKEN must belong to J4NNEY.")
    scope = "Authenticated visibility" if PRIVATE_TOKEN else "Public visibility"
    print("GitHub API mode: profile token (identity verified)." if PRIVATE_TOKEN else "GitHub API mode: public visibility.")
    collection = gql(CONTRIBUTIONS, {"login": USERNAME})["user"]["contributionsCollection"]
    stars, languages, colors, cursor = 0, collections.Counter(), {}, None
    while True:
        page = gql(REPOS, {"login": USERNAME, "after": cursor})["user"]["repositories"]
        for repo in page["nodes"]:
            stars += repo["stargazerCount"]
            for edge in repo["languages"]["edges"]:
                name = edge["node"]["name"]
                languages[name] += edge["size"]
                colors[name] = edge["node"]["color"] or "#7487AF"
        if not page["pageInfo"]["hasNextPage"]:
            break
        cursor = page["pageInfo"]["endCursor"]
    direct = None
    if PRIVATE_TOKEN:
        try:
            direct = count_authored_commits()
            print("Direct authored commit aggregation completed.")
        except (RestError, RuntimeError, urllib.error.URLError, TimeoutError):
            print("Direct authored commit aggregation unavailable; contribution statistics retained.")
    OUT.mkdir(exist_ok=True)
    cards = {
        "github-stats.svg": stats_card(collection, stars, scope, direct),
        "contribution-calendar.svg": graph_card(collection, scope),
        "top-languages.svg": language_card(languages, colors, scope),
    }
    for name, body in cards.items():
        (OUT / name).write_text(body, encoding="utf-8")
    print("Generated three aggregate-only profile cards.")

if __name__ == "__main__":
    main()
