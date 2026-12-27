"""Generate two GitHub-safe activity graphics. Python 3.11+, standard library."""
from datetime import date, datetime, timedelta, timezone
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time
from urllib.request import Request, urlopen
import xml.etree.ElementTree as ET

OWNER = "amkumirab"
DEST = Path(__file__).resolve().parents[1] / "assets" / "eclipse"
LEVELS = ("NONE", "FIRST_QUARTILE", "SECOND_QUARTILE", "THIRD_QUARTILE", "FOURTH_QUARTILE")
COLORS = ("#1b282e", "#245458", "#408c88", "#80d2bc", "#f7d99d")
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
QUERY = """query Calendar($login:String!) {
  user(login:$login) { login contributionsCollection {
    contributionCalendar { totalContributions weeks { contributionDays {
      date contributionLevel contributionCount
    } } }
  } }
}"""


def validate(rows, total, today):
    rows = sorted(rows)
    if not 365 <= len(rows) <= 372:
        raise ValueError("Unexpected calendar length")
    prev = rows[0][0] - timedelta(days=1)
    for day, level, n in rows:
        if day != prev + timedelta(days=1):
            raise ValueError("Missing or repeated date")
        if type(n) is not int or n < 0 or level not in range(5) or bool(n) != bool(level):
            raise ValueError("Invalid daily value")
        prev = day
    if not today - timedelta(days=1) <= prev <= today:
        raise ValueError("Stale or future calendar")
    if type(total) is not int or total != sum(d[2] for d in rows) or total < 1:
        raise ValueError("Missing data or inconsistent total")
    return rows


def graphql(payload, today):
    if payload.get("errors"):
        raise ValueError("Incomplete GraphQL response")
    user = payload["data"]["user"]
    if user["login"].lower() != OWNER:
        raise ValueError("Wrong account")
    cal = user["contributionsCollection"]["contributionCalendar"]
    rows = [(date.fromisoformat(d["date"]), LEVELS.index(d["contributionLevel"]),
             d["contributionCount"]) for w in cal["weeks"] for d in w["contributionDays"]]
    return validate(rows, cal["totalContributions"], today)


class PublicCalendar(HTMLParser):
    """Read only the public calendar and English count labels. Fail on markup drift."""
    def __init__(self):
        super().__init__()
        self.cells, self.tips, self.key = {}, {}, None
        self.heading = ""

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "td" and "data-date" in a and "data-level" in a:
            if a["id"] in self.cells:
                raise ValueError("Repeated day")
            self.cells[a["id"]] = date.fromisoformat(a["data-date"]), int(a["data-level"])
        if tag == "tool-tip":
            self.key = a.get("for")
        if a.get("id") == "js-contribution-activity-description":
            self.key = "heading"

    def handle_data(self, s):
        if self.key == "heading":
            self.heading += s
        elif self.key:
            self.tips[self.key] = self.tips.get(self.key, "") + s

    def handle_endtag(self, tag):
        if tag in {"tool-tip", "h2"}:
            self.key = None

    def result(self, today):
        rows = []
        for key, (day, level) in self.cells.items():
            label = self.tips[key].strip().replace(",", "")
            m = re.match(r"(No|[0-9]+) contributions? on ", label)
            if not m:
                raise ValueError("Unexpected day label")
            rows.append((day, level, 0 if m[1] == "No" else int(m[1])))
        total = int(self.heading.strip().split()[0].replace(",", ""))
        return validate(rows, total, today)


def request(req):
    with urlopen(req, timeout=22) as response:
        if response.url != req.full_url or response.status != 200:
            raise ValueError("Unexpected endpoint")
        return response.read(2_000_000).decode("utf-8")


def fetch():
    today = datetime.now(timezone.utc).date()
    headers = {"User-Agent": "Mirab-Moon-Profile", "Accept-Language": "en-US"}
    token = os.environ.get("GITHUB_TOKEN") if os.environ.get("GITHUB_ACTIONS") == "true" else None
    for attempt in range(2):
        if token:
            try:
                payload = json.dumps({"query": QUERY, "variables": {"login": OWNER}}).encode()
                req = Request("https://api.github.com/graphql", data=payload, headers={
                    **headers, "Authorization": "Bearer " + token, "Content-Type": "application/json"})
                return graphql(json.loads(request(req)), today), "GraphQL"
            except (OSError, ValueError, KeyError, TypeError, AttributeError) as err:
                print("GraphQL unavailable:", type(err).__name__, file=sys.stderr)
        try:
            parser = PublicCalendar()
            parser.feed(request(Request(f"https://github.com/users/{OWNER}/contributions", headers=headers)))
            parser.close()
            return parser.result(today), "public calendar"
        except (OSError, ValueError, KeyError, IndexError, TypeError) as err:
            print("Public calendar unavailable:", type(err).__name__, file=sys.stderr)
        if not attempt:
            time.sleep(3)
    raise RuntimeError("No complete GitHub calendar available. Previous files retained.")


def streak(rows):
    # A still-open final date with no contributions does not break yesterday's streak.
    completed = rows if rows[-1][2] else rows[:-1]
    result = 0
    for _, _, n in reversed(completed):
        if not n:
            break
        result += 1
    return result


def short(d):
    return f"{MONTHS[d.month-1]} {d.day}, {d.year}"


def draw(rows, mobile=False):
    first, last = rows[0][0], rows[-1][0]
    offset = (first.weekday() + 1) % 7
    cols = (len(rows) + offset + 6) // 7
    total, active, run = sum(d[2] for d in rows), sum(bool(d[2]) for d in rows), streak(rows)
    w, h, start, top, padding = (410, 172, 12, 84, 12) if mobile else (846, 228, 55, 80, 22)
    step = (w - start - padding) / cols
    side = step * .8
    stats = f"{total:,} contributions   ·   {run} day{'s' if run != 1 else ''} in a row"
    dates = f"{short(first)} – {short(last)}"
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" role="img">',
           f'<title>A Year in Embers · {stats}</title><desc>{dates}. {active} active days. One square per day, weeks begin on Sunday.</desc>',
           '''<defs>
<linearGradient id="bg" x2="1" y2="1"><stop stop-color="#111a1e"/><stop offset="1" stop-color="#070e13"/></linearGradient>
<radialGradient id="glow" cx=".84" cy=".45" r=".7"><stop stop-color="#123139"/><stop offset="1" stop-color="#10292e" stop-opacity="0"/></radialGradient>
<style>text{font-family:"Segoe UI",Arial,sans-serif;fill:#b4c7c7;font-size:11px}.gold{font-family:Georgia,serif;fill:#f2e7c7;letter-spacing:1px}.stats{fill:#dfdeca;font-size:13px}</style>
</defs>''',
           f'<rect x=".5" y=".5" width="{w-1}" height="{h-1}" rx="4" fill="url(#bg)" stroke="#354342"/>',
           f'<rect x="1" y="1" width="{w-2}" height="{h-2}" rx="4" fill="url(#glow)"/>',
           f'<path d="M6 19V6H19M{w-6} {h-19}v13h-13" fill="none" stroke="#b59c64"/>']
    for i in range(68):
        out.append(f'<circle cx="{(i*151+42)%w}" cy="{(i*31+12)%h}" r="{.8 if i%7 else 1}" fill="#fbe2a9" opacity=".27"/>')
    out.append(f'<g transform="translate({12 if mobile else 21} {10 if mobile else 16}) scale(.85)" stroke="#dac69a" fill="none">'
               '<circle cx="20" cy="20" r="13"/><circle cx="20" cy="20" r="10" stroke-opacity=".4"/>'
               '<path d="M20 0L21 6H19ZM20 40L21 34H19ZM0 20L6 19V21ZM40 20L34 19V21Z" fill="#eed8ac"/>'
               '<path d="M14 12Q12 26 28 26A10 10 0 0 1 14 12" fill="#f3e5b3"/></g>')
    out.append(f'<text x="{52 if mobile else 66}" y="{34 if mobile else 41}" class="gold" style="font-size:{20 if mobile else 22}px">A Year in Embers</text>')
    out.append(f'<text class="stats" x="{15 if mobile else w-padding}" y="{57 if mobile else 39}" text-anchor="{"start" if mobile else "end"}">{stats}</text>')
    if not mobile:
        for i, label in ((1,"Mon"),(3,"Wed"),(5,"Fri")):
            out.append(f'<text x="21" y="{top+(i+.72)*step:.1f}">{label}</text>')
    prev = -100
    for k, (day, level, n) in enumerate(rows):
        col, row = divmod(k + offset, 7)
        x, y = start + step*col, top + step*row
        if day.day == 1 and x - prev >= (42 if mobile else 32) and x+21 <= w-4:
            out.append(f'<text x="{x:.2f}" y="{top-7}">{MONTHS[day.month-1]}</text>')
            prev = x
        stroke = "#efd59a" if day == last else "#ffffff16"
        out.append(f'<rect class="day" x="{x:.2f}" y="{y:.2f}" width="{side:.2f}" height="{side:.2f}" rx="{1 if mobile else 2}" fill="{COLORS[level]}" stroke="{stroke}" stroke-width=".7"><title>{day.isoformat()} · {n}</title></rect>')
    extra = f"{active} active days"
    out.append(f'<text x="{padding}" y="{h-17}">{dates}{"   ·   "+extra if not mobile else ""}</text>')
    if mobile:
        out.append(f'<text x="{w-padding}" text-anchor="end" y="{h-17}">{extra}</text>')
    else:
        out.append(f'<text x="{w-160}" y="{h-17}">Less</text><text x="{w-50}" y="{h-17}">More</text>')
        for i, color in enumerate(COLORS):
            out.append(f'<rect x="{w-128+i*15}" y="{h-26}" width="10" height="10" rx="2" fill="{color}"/>')
    out.append('</svg>')
    svg = "\n".join(out) + "\n"
    tree = ET.fromstring(svg)
    if len(tree.findall('.//*[@class="day"]')) != len(rows):
        raise ValueError("Incomplete SVG")
    return svg.encode()


def write(rows, folder=DEST):
    # Both files are rendered and checked before touching the destination.
    outputs = {"embers.svg": draw(rows), "embers-mobile.svg": draw(rows, True)}
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        for name, data in outputs.items():
            (Path(temp) / name).write_bytes(data)
        for name in outputs:
            (Path(temp) / name).replace(folder / name)


if __name__ == "__main__":
    calendar, source = fetch()
    write(calendar)
    print(f"{source}: {len(calendar)} days ending {calendar[-1][0]}, {sum(r[2] for r in calendar)} contributions.")
