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

# Render cards as a quiet, GitHub-native dashboard. Keep the data layer separate.
BG = "#0D1117"
BORDER = "#30363D"
FG = "#E6EDF3"
MUTED = "#9DA7B3"
ACCENT = "#58A6FF"
PUBLIC = "#63788F"
PRIVATE = "#388BFD"
WIDTH = 820
PAD = 24

def text(x, y, value, *, size=14, color=MUTED, bold=False, anchor="start"):
    weight = ' font-weight="700"' if bold else ""
    return (
        f'<text x="{x}" y="{y}" fill="{color}" font-size="{size}"'
        f'{weight} text-anchor="{anchor}">{esc(value)}</text>'
    )

def rect(x, y, width, height, color, radius=0, stroke=None):
    outline = f' stroke="{stroke}"' if stroke else ""
    return f'<rect x="{x}" y="{y}" width="{width}" height="{height}" rx="{radius}" fill="{color}"{outline}/>'

def line(x1, y1, x2, y2, color=BORDER):
    return f'<path d="M {x1} {y1} L {x2} {y2}" stroke="{color}" stroke-width="1" fill="none"/>'

def svg(title, height, body):
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{height}"'
        f' viewBox="0 0 {WIDTH} {height}" role="img">'
        f'<title>{esc(title)}</title>'
        f'{rect(0.5, 0.5, WIDTH-1, height-1, BG, 10, BORDER)}'
        '<g font-family="-apple-system, BlinkMacSystemFont, Segoe UI, Helvetica, Arial, sans-serif">'
        + "".join(body) + '</g></svg>\n'
    )

def stats_card(collection, stars, scope, direct=None):
    calendar = collection["contributionCalendar"]
    restricted = collection["restrictedContributionsCount"]
    visible_commits = collection["totalCommitContributions"]
    parts = [
        text(PAD, 32, "Contributions", size=15, color=MUTED),
        text(PAD, 78, f'{calendar["totalContributions"]:,}', size=42, color=FG, bold=True),
        text(WIDTH-PAD, 32, "Last 12 months", size=12, anchor="end"),
        line(410, 24, 410, 119),
        text(436, 32, "Authored commits" if direct is not None else "Visible commits", size=15),
        text(436, 78, f'{direct["total"] if direct is not None else visible_commits:,}',
             size=42, color=FG, bold=True),
    ]
    if restricted:
        parts.append(text(PAD, 105, f"{restricted:,} anonymized contributions", size=13))
    else:
        parts.append(text(PAD, 105, "Private activity without counts may be excluded.", size=12))
    if direct is not None:
        total = direct["total"]
        parts.extend([
            rect(436, 94, 8, 8, PUBLIC, 2),
            text(450, 102, f'{direct["public"]:,} public', size=13, color=FG),
            rect(607, 94, 8, 8, PRIVATE, 2),
            text(621, 102, f'{direct["private"]:,} private', size=13, color=FG),
            rect(436, 116, 360, 4, "#21262D", 2),
        ])
        if total:
            public_width = round(360*direct["public"]/total, 2)
            parts.append(rect(436, 116, public_width, 4, PUBLIC, 2))
            parts.append(rect(436+public_width, 116, 360-public_width, 4, PRIVATE, 2))
    else:
        parts.append(text(436, 105, "Detailed commit count unavailable", size=13))
    parts.append(line(PAD, 140, WIDTH-PAD, 140))

    items = [
        ("Pull requests", collection["totalPullRequestContributions"]),
        ("Issues", collection["totalIssueContributions"]),
        ("PR reviews", collection["totalPullRequestReviewContributions"]),
        ("Stars · all time", stars),
    ]
    if direct is not None:
        items.insert(0, ("Visible commits", visible_commits))
    column = (WIDTH-2*PAD)/len(items)
    for i, (label, value) in enumerate(items):
        x = PAD + i*column
        parts.extend([
            text(x, 164, label, size=13),
            text(x, 194, f"{value:,}", size=24, color=FG, bold=True),
        ])
    height = 216
    if direct is not None and direct["skipped"]:
        parts.append(text(PAD, 220, f'{direct["skipped"]} repositories could not be read; authored counts are partial.', size=12))
        height += 28
    if scope == "Public visibility":
        height += 26
        parts.append(text(PAD, height-14, "Public view only; private counts depend on profile visibility.", size=11))
    return svg("GitHub activity summary", height, parts)

def graph_card(collection, scope):
    calendar = collection["contributionCalendar"]
    weeks = calendar["weeks"]
    active = sorted(
        d["contributionCount"]
        for w in weeks for d in w["contributionDays"]
        if d["contributionCount"] > 0
    )
    # Quartiles across active days create readable contrast without changing counts.
    thresholds = [active[(len(active)-1)*q//4] for q in (1, 2, 3)] if active else [0, 0, 0]
    palette = ["#21262D", "#0E4429", "#006D32", "#26A641", "#3FB950"]
    parts = [text(PAD, 29, "Contribution calendar", size=16, color=FG, bold=True)]
    if not weeks:
        parts.append(text(PAD, 57, "No contribution calendar available."))
        return svg("Contribution calendar", 80, parts)
    x0, y0 = 56, 65
    step = min(14.0, (WIDTH-PAD-x0)/max(1, len(weeks)))
    cell = round(step-2, 2)
    last_label_x = -100
    for i, week in enumerate(weeks):
        entries = week["contributionDays"]
        x = x0 + round(i*step, 2)
        month_start = next(
            (dt.date.fromisoformat(d["date"]) for d in entries if d["date"].endswith("-01")),
            None,
        )
        if month_start is not None and x-last_label_x >= 35 and x+28 <= WIDTH-PAD:
            parts.append(text(x, 53, month_start.strftime("%b"), size=11))
            last_label_x = x
        for day in entries:
            count = day["contributionCount"]
            level = 0 if count == 0 else 1+sum(count > threshold for threshold in thresholds)
            y = y0 + day["weekday"]*14
            parts.append(rect(x, y, cell, 12, palette[level], 2))
    for label, weekday in [("Mon", 1), ("Wed", 3), ("Fri", 5)]:
        parts.append(text(PAD, y0+9+14*weekday, label, size=10))
    legend_x = 650
    parts.append(text(legend_x-8, 187, "Less", size=11, anchor="end"))
    for i, color in enumerate(palette):
        parts.append(rect(legend_x+i*15, 177, 12, 12, color, 2))
    parts.append(text(legend_x+83, 187, "More", size=11))
    return svg("Contribution calendar", 204, parts)

def language_card(languages, colors, scope):
    total = sum(languages.values())
    if not total:
        return svg("Top languages", 76, [text(PAD, 43, "No language data available.")])
    top = languages.most_common(5)
    other = total-sum(n for _, n in top)
    if other:
        top.append(("Other languages", other))

    bar_width = WIDTH-2*PAD
    x = PAD
    parts = [
        f'<defs><clipPath id="language-bar"><rect x="{PAD}" y="24" width="{bar_width}" height="10" rx="5"/></clipPath></defs>',
        '<g clip-path="url(#language-bar)">',
    ]
    legend = []
    for i, (name, value) in enumerate(top):
        color = colors.get(name, "#768390")
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
            color = "#768390"
        width = (WIDTH-PAD-x) if i == len(top)-1 else round(bar_width*value/total, 2)
        parts.append(rect(x, 24, max(0, width), 10, color))
        x += width
        col, row = i%2, i//2
        lx = PAD + 397*col
        ly = 65 + 26*row
        legend.extend([
            rect(lx, ly-9, 9, 9, color, 2),
            text(lx+17, ly, name[:30], size=14, color=FG),
            text(lx+351, ly, f"{100*value/total:.1f}%", size=14, anchor="end"),
        ])
    parts.append('</g>')
    parts.extend(legend)
    height = 89+26*((len(top)-1)//2)
    return svg("Top languages", height, parts)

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
