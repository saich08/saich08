"""Render GitHub contribution cards as SVGs using only the standard library.

Usage: GITHUB_TOKEN=... python3 profile_stats.py OUTPUT_DIR LOGIN[:HUE] ...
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


def fetch_days(token, login, today):
    """Return {date: contributions} for the account's whole history up to today."""
    data = graphql(
        token,
        "query($login: String!) { user(login: $login) {"
        " contributionsCollection { contributionYears } } }",
        login=login,
    )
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
    return days


def streaks(days, today):
    """Return (current, longest) streaks in days. An empty today doesn't end a streak."""
    longest = run = 0
    previous = None
    for when in sorted(d for d, count in days.items() if count):
        run = run + 1 if previous == when - timedelta(days=1) else 1
        longest = max(longest, run)
        previous = when
    current = run if previous and previous >= today - timedelta(days=1) else 0
    return current, longest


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


def render_card(login, days, today, theme):
    total = sum(days.values())
    since = min((d.year for d, count in days.items() if count), default=today.year)
    current, longest = streaks(days, today)
    columns = [
        (f"{total:,}", "Total contributions", f"since {since}"),
        (plural(current, "day"), "Current streak", ""),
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
    title = (f"{login}: {plural(total, 'contribution')} since {since}, current streak "
             f"{plural(current, 'day')}, longest streak {plural(longest, 'day')}")
    return svg(495, 140, theme, title, body)


def render_chart(login, days, today, theme, color):
    weeks = weekly_totals(days, today)
    total, peak = sum(n for _, n in weeks), max(n for _, n in weeks)
    left, right, top, base = 24, 816, 84, 196
    slot = (right - left) / WEEKS
    bar = slot - 4
    body = [
        text(left, 34, f"{login} · contributions per week", 16, theme["text"], weight=600),
        text(left, 54, f"{total:,} in the last {WEEKS} weeks", 13, theme["muted"]),
        f'<path d="M{left} {base + 0.5}H{right}" stroke="{theme["border"]}"/>',
    ]
    month = weeks[0][0].month
    peak_labelled = False
    for i, (first, count) in enumerate(weeks):
        x = left + slot * i + 2
        if first.month != month:
            month = first.month
            if x < right - 24:
                body.append(text(x, base + 20, first.strftime("%b"), 12, theme["muted"]))
        if not count:
            continue
        height = max(3, (base - top) * count / peak)
        r = min(3, height)
        body.append(
            f'<path d="M{x:.1f} {base}v{-(height - r):.1f}q0 {-r:g} {r:g} {-r:g}'
            f'h{bar - 2 * r:.1f}q{r:g} 0 {r:g} {r:g}V{base}z" fill="{color}"/>'
        )
        if count == peak and not peak_labelled:
            peak_labelled = True
            body.append(text(x + bar / 2, base - height - 6, count, 12, theme["text"], "middle"))
    title = f"{login}: {plural(total, 'contribution')} in the last {WEEKS} weeks, by week"
    return svg(840, 232, theme, title, body)


def main():
    out, accounts = Path(sys.argv[1]), sys.argv[2:]
    token = os.environ["GITHUB_TOKEN"]
    today = datetime.now(timezone.utc).date()
    files = {}
    for account in accounts:
        login, _, hue = account.partition(":")
        days = fetch_days(token, login, today)
        for name, theme in THEMES.items():
            files[f"{login}-card-{name}.svg"] = render_card(login, days, today, theme)
            files[f"{login}-chart-{name}.svg"] = render_chart(
                login, days, today, theme, theme[hue or "blue"])
    # Write only after every account succeeded, so a failure never publishes a partial set.
    out.mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        (out / name).write_text(content, encoding="utf-8")


if __name__ == "__main__":
    main()
