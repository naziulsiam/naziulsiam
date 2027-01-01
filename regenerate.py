"""python3 regenerate.py --input public-stats.json (offline), or --fetch (public GitHub)."""
import argparse
import json
import re
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.request import HTTPRedirectHandler, Request, build_opener
from xml.etree import ElementTree
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parent
USER = "naziulsiam"
API = f"https://api.github.com/users/{USER}"
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
FULL = "January February March April May June July August September October November December".split()
LEVELS = ["#203344", "#368c88", "#53bfa3", "#8be7aa", "#e0ffb3"]
PALETTE = ["#80dfbc", "#79c6ed", "#c9b3ed", "#a3b6c7"]


def require(condition, message):
    if not condition:
        raise ValueError(message)


def natural(n):
    require(type(n) is int and n >= 0, "Expected non-negative integer")
    return n


def validate(data):
    require(data["username"] == USER, "Wrong profile")
    end = date.fromisoformat(data["as_of"])
    days = data["days"]
    require(len(days) == 364 + (end.weekday()+1) % 7 + 1, "Incomplete calendar")
    start = end - timedelta(days=len(days)-1)
    require(start.weekday() == 6, "Expected Sunday start")
    for i, day in enumerate(days):
        require(day["date"] == (start + timedelta(days=i)).isoformat(), "Calendar date mismatch")
        level = natural(day["level"])
        require(level <= 4 and bool(level) == bool(natural(day["count"])), "Invalid level/count")
    require(sum(d["count"] for d in days) == natural(data["contributions"]), "Total mismatch")
    natural(data["stars_earned"])
    langs = data["language_by_repo"]
    require(langs and all(re.fullmatch(r"[A-Za-z0-9+#. -]{1,32}", k) and natural(v)
                          for k, v in langs.items()), "Bad language data")
    require(sum(langs.values()) == natural(data["public_repos"]), "Repository count mismatch")


class Calendar(HTMLParser):
    """Join GitHub's weekday-ordered table cells to their tooltips by ID."""
    def __init__(self):
        super().__init__()
        self.cells, self.tips, self.headings = {}, {}, []
        self.capture = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "td" and ("data-date" in a or "data-level" in a):
            key = a["id"]
            require(key and key not in self.cells and a["data-level"] in list("01234"), "Bad cell")
            self.cells[key] = (a["data-date"], int(a["data-level"]))
        if tag in ("h2", "tool-tip"):
            require(self.capture is None, "Nested calendar markup")
            self.capture = tag
            self.key = a.get("for")
            self.parts = []

    def handle_data(self, text):
        if self.capture:
            self.parts.append(text)

    def handle_endtag(self, tag):
        if tag == self.capture:
            value = " ".join("".join(self.parts).split())
            if tag == "h2":
                self.headings.append(value)
            elif self.key:
                require(self.key not in self.tips, "Duplicate tooltip")
                self.tips[self.key] = value
            self.capture = None

    def result(self):
        totals = [m[1] for s in self.headings if (m := re.fullmatch(
            r"(0|[1-9]\d{0,2}(?:,\d{3})*) contributions? in the last year", s))]
        require(len(totals) == 1 and self.cells and not self.capture, "Unexpected calendar markup")
        days = []
        for key, (iso, level) in self.cells.items():
            when = date.fromisoformat(iso)
            m = re.fullmatch(r"(No|[1-9]\d*) contributions? on ([A-Z][a-z]+) (\d{1,2})(?:st|nd|rd|th)?(?:, (\d{4}))?\.?",
                             self.tips[key])
            require(m and m[2] == FULL[when.month-1] and int(m[3]) == when.day
                    and (not m[4] or int(m[4]) == when.year), "Unexpected tooltip")
            days.append(dict(date=iso, level=level, count=0 if m[1] == "No" else int(m[1])))
        return int(totals[0].replace(",", "")), sorted(days, key=lambda d: d["date"])


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        raise ValueError("Unexpected redirect")


def read(url):
    req = Request(url, headers={"User-Agent": "profile-observatory", "Accept-Language": "en"})
    with build_opener(NoRedirect).open(req, timeout=20) as response:
        return response.read().decode("utf-8")


def fetch(get=read):
    calendar = Calendar()
    calendar.feed(get(f"https://github.com/users/{USER}/contributions"))
    calendar.close()
    total, days = calendar.result()
    profile = json.loads(get(API))
    require(profile["login"] == USER, "Unexpected account")
    size = natural(profile["public_repos"])
    stars, seen, langs = 0, set(), Counter()
    for page in range(1, (size+99)//100 + 1):
        repos = json.loads(get(f"{API}/repos?type=owner&sort=full_name&per_page=100&page={page}"))
        require(isinstance(repos, list) and len(repos) == min(100, size-len(seen)), "Incomplete page")
        for repo in repos:
            require(repo["private"] is False and repo["owner"]["login"] == USER
                    and natural(repo["id"]) not in seen, "Unexpected repository")
            seen.add(repo["id"])
            stars += natural(repo["stargazers_count"])
            lang = repo["language"]
            require(lang is None or (isinstance(lang, str) and lang.strip()), "Bad language")
            langs[lang or "Other"] += 1
    return dict(username=USER, as_of=datetime.now(timezone.utc).date().isoformat(),
                contributions=total, days=days, public_repos=size, stars_earned=stars,
                language_by_repo=dict(langs))


def render(data):
    validate(data)
    days = data["days"]
    repos = data["public_repos"]
    metrics = [("Contributions", data["contributions"]), ("Public repos", repos),
               ("Stars earned", data["stars_earned"])]
    # Keep the graphic compact as the portfolio grows; group smaller or long labels.
    entries = sorted(data["language_by_repo"].items(), key=lambda pair: (-pair[1], pair[0]))
    if len(entries) <= 4 and all(len(k) <= 12 for k, _ in entries):
        langs = entries
    else:
        langs = [(k, v) for k, v in entries if k != "Other" and len(k) <= 12][:3]
        other = sum(v for k, v in entries if k not in {name for name, _ in langs})
        if other:
            langs.append(("Other", other))
    svg = ['''<svg xmlns="http://www.w3.org/2000/svg" width="800" height="402" viewBox="0 0 800 402" role="img" aria-labelledby="title desc">
<title id="title">GitHub observatory</title>
<desc id="desc">Public profile totals, daily contribution levels and repository languages. A moving marker below the calendar is decorative.</desc>
<style>
@keyframes sweep { 0% {opacity:0;transform:translateX(0)} 6%,88% {opacity:1} 96%,100% {opacity:0;transform:translateX(730px)} }
@media (prefers-reduced-motion:no-preference) { .trace {animation:sweep 18s linear infinite} }
@media (prefers-reduced-motion:reduce) { .trace {animation:none} }
</style>
<rect width="800" height="402" rx="10" fill="#0a1521"/>
<g font-family="Arial,Helvetica,sans-serif" fill="#effaf7">
<path d="M30 32h18m-9-9v18" stroke="#80dfbc" stroke-width="2"/>
<circle cx="39" cy="32" r="6" fill="none" stroke="#80dfbc"/>
<path d="M306 67v69m239-69v69" stroke="#304758"/>''']
    def label(x, y, text, size=18, colour="#bed4df", extra=""):
        svg.append(f'<text x="{x}" y="{y}" font-size="{size}" fill="{colour}"{extra}>{escape(str(text))}</text>')

    def block(x, y, w, h, colour, extra=""):
        svg.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="2" fill="{colour}"{extra}/>')

    mono = ' font-family="Menlo,Consolas,monospace"'
    label(60, 39, "GITHUB OBSERVATORY", 18, PALETTE[0], mono+' letter-spacing="2"')
    label(770, 39, data["as_of"], 18, "#bed4df", mono+' text-anchor="end"')
    for i, (name, value) in enumerate(metrics):
        x = [30, 344, 584][i]
        require(value < 100000, "Metric too wide")
        label(x, 105, f"{value:,}", 48, PALETTE[0] if not i else "#effaf7", ' font-weight="bold"')
        label(x, 133, name, 21)
    # One vertical strip per week. GitHub supplies levels, including zeroes.
    last = -100
    for i, day in enumerate(days):
        col, row = divmod(i, 7)
        x, y = 30 + 14*col, 185 + 14*row
        when = date.fromisoformat(day["date"])
        if when.day == 1 and col-last >= 15 and col <= 35:
            label(x, 174, MONTHS[when.month-1] + " ’" + str(when.year)[2:], 17)
            last = col
        level = day["level"]
        block(x, y, 12, 12, LEVELS[level],
              f' data-date="{when}" data-level="{level}" data-count="{day["count"]}"')
    svg.append('''<path d="M30 290H770" stroke="#365465"/>
<path class="trace" d="M30 290h10" stroke="#88ecd4" stroke-width="3" stroke-linecap="round"/>''')
    label(30, 329, "Repositories by primary language", 19)
    label(601, 174, "Less", 17)
    for i, colour in enumerate(LEVELS):
        block(644+16*i, 162, 12, 12, colour)
    label(728, 174, "More", 17)
    x = 30
    for i, (lang, count) in enumerate(langs):
        width = 740*count/repos
        block(round(x, 3), 343, round(width, 3), 9, PALETTE[i])
        x += width
        pos = 30 + i*740//len(langs)
        block(pos, 370, 11, 11, PALETTE[i])
        label(pos+18, 382, f"{lang}  {count}", 18)
    svg.append("</g></svg>\n")
    result = "\n".join(svg)
    ElementTree.fromstring(result)
    summary = (f'Updated **{data["as_of"]}** · **{data["contributions"]} contributions** on GitHub’s '
               f'public-view calendar ({days[0]["date"]} to {days[-1]["date"]}, inclusive). '
               'Each square uses GitHub’s daily level, with Sunday at the top.\n\n'
               f'**{repos} public repositories** owned by me · **{data["stars_earned"]} stars earned** '
               'across those repositories, summed from GitHub’s stargazer counts.\n\n'
               'Each repository counts once under its primary language on GitHub. Smaller categories may be grouped as Other. '
               + ", ".join(f"{k} **{v}**" for k, v in langs) + ".")
    return result, summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    options = parser.add_mutually_exclusive_group(required=True)
    options.add_argument("--input", type=Path)
    options.add_argument("--fetch", action="store_true")
    args = parser.parse_args()
    svg, summary = render(json.loads(args.input.read_text(encoding="utf8")) if args.input else fetch())
    path = ROOT / "README.md"
    old = path.read_text(encoding="utf8")
    start, end = "<!-- stats -->", "<!-- /stats -->"
    require(old.count(start) == old.count(end) == 1 and old.index(start) < old.index(end), "Bad markers")
    updated = old.split(start)[0] + start + "\n" + summary + "\n" + end + old.split(end)[1]
    (ROOT / "assets/2027/activity.svg").write_text(svg, encoding="utf8")
    path.write_text(updated, encoding="utf8")


if __name__ == "__main__":
    main()
