"""Render GitHub profile stats as SVGs using only the standard library.

Usage: GITHUB_TOKEN=... python3 profile_stats.py OUTPUT_DIR TARGET ...

A TARGET is an account, LOGIN[:blue|green], which gets a card and a weekly chart,
or a project, OWNER/REPO:stars|release, which gets a small badge.
"""

import json
import os
import sys
import urllib.request
from datetime import date, datetime, timedelta, timezone
from html import escape
from pathlib import Path

API_URL = "https://api.github.com/graphql"
FONT = "-apple-system, BlinkMacSystemFont, 'Segoe UI', 'Noto Sans', Helvetica, Arial, sans-serif"
THEMES = {
    "light": {"bg": "#ffffff", "border": "#d1d9e0", "text": "#1f2328", "muted": "#59636e",
              "blue": "#0969da", "green": "#1a7f37"},
    "dark": {"bg": "#0d1117", "border": "#3d444d", "text": "#f0f6fc", "muted": "#9198a1",
             "blue": "#4493f8", "green": "#2ea043"},
}
WEEKS = 52


def graphql(token, query, **variables):
    request = urllib.request.Request(
        API_URL,
        data=json.dumps({"query": query, "variables": variables}).encode(),
        headers={"Authorization": f"Bearer {token}", "User-Agent": "profile-stats"},
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        body = json.load(response)
    if body.get("errors"):
        raise RuntimeError(f"GitHub API error: {body['errors']}")
    return body["data"]


def fetch_account(token, login, today):
    """Return ({date: contributions}, merged pull requests) for the account's whole history."""
    data = graphql(
        token,
        "query($login: String!) { user(login: $login) {"
        " contributionsCollection { contributionYears }"
        " pullRequests(states: MERGED) { totalCount } } }",
        login=login,
    )
    merged = data["user"]["pullRequests"]["totalCount"]
    years = data["user"]["contributionsCollection"]["contributionYears"]
    # The API covers at most one year per collection, so request each year by alias.
    # Last year is always included so the 52-week chart has its full range.
    fields = " ".join(
        f'y{year}: contributionsCollection(from: "{year}-01-01T00:00:00Z",'
        f' to: "{year}-12-31T23:59:59Z")'
        " { contributionCalendar { weeks { contributionDays { date contributionCount } } } }"
        for year in sorted({*years, today.year, today.year - 1})
    )
    data = graphql(token, f"query($login: String!) {{ user(login: $login) {{ {fields} }} }}",
                   login=login)
    days = {}
    for collection in data["user"].values():
        for week in collection["contributionCalendar"]["weeks"]:
            for day in week["contributionDays"]:
                when = date.fromisoformat(day["date"])
                if when <= today:
                    days[when] = day["contributionCount"]
    return days, merged


def fetch_badge(token, repo, kind):
    """Return the badge text for a project: its stars and forks, or its latest release."""
    owner, name = repo.split("/")
    data = graphql(
        token,
        "query($owner: String!, $name: String!) { repository(owner: $owner, name: $name) {"
        " stargazerCount forkCount latestRelease { tagName } } }",
        owner=owner, name=name,
    )["repository"]
    if kind == "stars":
        return f"★ {plural(data['stargazerCount'], 'star')} · {plural(data['forkCount'], 'fork')}"
    if kind == "release":
        release = data["latestRelease"]
        return f"latest {release['tagName']}" if release else "no releases yet"
    raise ValueError(f"Unknown badge type {kind!r} for {repo}")


def longest_streak(days):
    """Return the longest run of consecutive days with contributions."""
    longest = run = 0
    previous = None
    for when in sorted(d for d, count in days.items() if count):
        run = run + 1 if previous == when - timedelta(days=1) else 1
        longest = max(longest, run)
        previous = when
    return longest


def weekly_totals(days, today):
    """Return [(first_day, total)] for the last WEEKS seven-day periods ending today."""
    start = today - timedelta(days=7 * WEEKS - 1)
    firsts = [start + timedelta(days=7 * i) for i in range(WEEKS)]
    return [(f, sum(days.get(f + timedelta(days=i), 0) for i in range(7))) for f in firsts]


def svg(width, height, theme, title, body):
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}"'
        f' viewBox="0 0 {width} {height}" role="img" font-family="{FONT}">\n'
        f"<title>{escape(title)}</title>\n"
        f'<rect x="0.5" y="0.5" width="{width - 1}" height="{height - 1}" rx="6"'
        f' fill="{theme["bg"]}" stroke="{theme["border"]}"/>\n' + "\n".join(body) + "\n</svg>\n"
    )


def text(x, y, value, size, fill, anchor="start", weight=400):
    return (f'<text x="{x:g}" y="{y:g}" font-size="{size}" fill="{fill}"'
            f' text-anchor="{anchor}" font-weight="{weight}">{escape(str(value))}</text>')


def plural(count, noun):
    return f"{count:,} {noun}" + ("" if count == 1 else "s")


def render_card(login, days, merged, today, theme):
    total = sum(days.values())
    since = min((d.year for d, count in days.items() if count), default=today.year)
    longest = longest_streak(days)
    columns = [
        (f"{total:,}", "Total contributions", f"since {since}"),
        (f"{merged:,}", "Merged pull requests", ""),
        (plural(longest, "day"), "Longest streak", ""),
    ]
    body = []
    for i, (value, label, note) in enumerate(columns):
        x = 82.5 + 165 * i
        body.append(text(x, 62, value, 28, theme["text"], "middle", 600))
        body.append(text(x, 88, label, 14, theme["muted"], "middle"))
        if note:
            body.append(text(x, 107, note, 12, theme["muted"], "middle"))
        if i:
            body.append(f'<path d="M{165 * i} 32V108" stroke="{theme["border"]}"/>')
    title = (f"{login}: {plural(total, 'contribution')} since {since}, "
             f"{plural(merged, 'merged pull request')}, longest streak {plural(longest, 'day')}")
    return svg(495, 140, theme, title, body)


def render_chart(login, days, today, theme, color):
    weeks = weekly_totals(days, today)
    total, peak = sum(n for _, n in weeks), max(n for _, n in weeks)
    left, right, top, base = 24, 471, 84, 168
    slot = (right - left) / WEEKS
    bar = slot - 2
    body = [
        text(left, 34, f"{login} · contributions per week", 16, theme["text"], weight=600),
        text(left, 54, f"{total:,} in the last {WEEKS} weeks", 13, theme["muted"]),
        f'<path d="M{left} {base + 0.5}H{right}" stroke="{theme["border"]}"/>',
    ]
    month, last_label = weeks[0][0].month, 0
    peak_labelled = False
    for i, (first, count) in enumerate(weeks):
        x = left + slot * i + 1
        if first.month != month:
            month = first.month
            # Skip a month rather than crowd its neighbour or run off the edge.
            if x - last_label >= 30 and x < right - 20:
                last_label = x
                body.append(text(x, base + 20, first.strftime("%b"), 12, theme["muted"]))
        if not count:
            continue
        height = max(3, (base - top) * count / peak)
        r = min(2, height)
        body.append(
            f'<path d="M{x:.1f} {base}v{-(height - r):.1f}q0 {-r:g} {r:g} {-r:g}'
            f'h{bar - 2 * r:.1f}q{r:g} 0 {r:g} {r:g}V{base}z" fill="{color}"/>'
        )
        if count == peak and not peak_labelled:
            peak_labelled = True
            body.append(text(x + bar / 2, base - height - 6, count, 12, theme["text"], "middle"))
    title = f"{login}: {plural(total, 'contribution')} in the last {WEEKS} weeks, by week"
    return svg(495, 204, theme, title, body)


def render_badge(repo, label, theme):
    # SVG can't measure text, so the width is an estimate and textLength makes the text fit it.
    inner = round(6.2 * len(label))
    body = [
        f'<text x="8" y="14" font-size="12" fill="{theme["muted"]}" textLength="{inner}"'
        f' lengthAdjust="spacingAndGlyphs">{escape(label)}</text>'
    ]
    return svg(inner + 16, 20, theme, f"{repo}: {label}", body)


def main():
    out, targets = Path(sys.argv[1]), sys.argv[2:]
    token = os.environ["GITHUB_TOKEN"]
    today = datetime.now(timezone.utc).date()
    files = {}
    for target in targets:
        subject, _, option = target.partition(":")
        if "/" in subject:
            label = fetch_badge(token, subject, option)
            for name, theme in THEMES.items():
                files[f"{subject.split('/')[1]}-badge-{name}.svg"] = render_badge(
                    subject, label, theme)
            continue
        days, merged = fetch_account(token, subject, today)
        for name, theme in THEMES.items():
            files[f"{subject}-card-{name}.svg"] = render_card(subject, days, merged, today, theme)
            files[f"{subject}-chart-{name}.svg"] = render_chart(
                subject, days, today, theme, theme[option or "blue"])
    # Write only after every target succeeded, so a failure never publishes a partial set.
    out.mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        (out / name).write_text(content, encoding="utf-8")


if __name__ == "__main__":
    main()
