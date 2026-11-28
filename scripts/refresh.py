"""Refresh nanake-lab's GitHub profile from public repository and contribution data.

Design system: Scheme C Dark (Midnight-Violet Observation Journal)
- Zero external Python dependencies (stdlib + GitHub CLI `gh api`).
- Strictly excludes private repositories, forks, and the `nanake-lab/nanake-lab` profile repo itself.
- Generates crisp dark SVG cards with transparent outer corners so they blend cleanly on both
  GitHub Dark (#0d1117) and GitHub Light (#ffffff).
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from html import escape
import json
from pathlib import Path
import subprocess
import time
from urllib.parse import quote
import xml.etree.ElementTree as ET

OWNER = "nanake-lab"
ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "assets"

TYPES = {
    "commits": "commitContributionsByRepository",
    "prs": "pullRequestContributionsByRepository",
    "issues": "issueContributionsByRepository",
    "reviews": "pullRequestReviewContributionsByRepository",
}

SANS = "'Inter', 'SF Pro Display', 'Segoe UI', -apple-system, BlinkMacSystemFont, 'PingFang SC', 'Microsoft YaHei', sans-serif"
SERIF = "'Iowan Old Style', 'Georgia', 'Source Han Serif SC', 'Noto Serif SC', 'Songti SC', serif"
MONO = "'JetBrains Mono', 'SFMono-Regular', 'Cascadia Mono', 'Consolas', monospace"

# Velvety midnight-violet Scheme C Dark palette (mist blue, pale lavender, cool frost white, slate)
PALETTE = {
    "card_bg": "#11131F",
    "border": "#26293D",
    "ink": "#EDEFF7",
    "ink_soft": "#B9BCD0",
    "muted": "#8B8FA8",
    "accent": "#A79AD8",      # pale iris lavender
    "accent2": "#89A9D6",     # mist blue
    "ring_bg": "#212539",     # visible level-0 bead
    "heat": ["#212539", "#2E3F5E", "#4E6E9A", "#7E72B0", "#B2A2E2"],
    "langs": ["#82A2CE", "#A79AD8", "#6F94BE", "#BFB3E4", "#8894B0", "#5E6880"],
}


def api(*args: str, retries: int = 5):
    for attempt in range(retries):
        try:
            result = subprocess.run(["gh", "api", *args], check=True, stdout=subprocess.PIPE)
            return json.loads(result.stdout)
        except subprocess.CalledProcessError:
            if attempt == retries - 1:
                raise
            time.sleep(2 * (attempt + 1))


def fmt_bytes(n: int) -> str:
    if n >= 1_000_000:
        return f"{n / 1_000_000:.2f} MB"
    if n >= 1_000:
        return f"{n / 1_000:.0f} KB"
    return f"{n} B"


def svg_wrap(width: int, height: int, title: str, body: str) -> str:
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" role="img" aria-label="{escape(title, quote=True)}">'
        f"<title>{escape(title)}</title>"
        f"{body}"
        f"</svg>\n"
    )


def write_svg(filename: str, source: str) -> None:
    ET.fromstring(source)
    (ASSETS / filename).write_text(source, encoding="utf-8", newline="\n")


def read_projects() -> dict[str, dict]:
    pages = api("--paginate", "--slurp", f"users/{OWNER}/repos?type=owner&per_page=100")
    return {
        r["name"]: r
        for page in pages
        for r in page
        if r.get("visibility") == "public" and not r.get("fork") and r["name"] != OWNER
    }


def read_contributions(start: datetime, end: datetime):
    fields = " ".join(
        f"{name}(maxRepositories:100) {{ repository {{ nameWithOwner visibility }} contributions {{ totalCount }} }}"
        for name in TYPES.values()
    )
    query = """query($user:String!, $start:DateTime!, $end:DateTime!) {
      user(login:$user) {
        contributionsCollection(from:$start, to:$end) {
          contributionCalendar {
            totalContributions
            weeks {
              contributionDays {
                date
                contributionCount
              }
            }
          }
          FIELDS
        }
      }
    }""".replace("FIELDS", fields)

    data = api(
        "graphql",
        "-f", f"query={query}",
        "-f", f"user={OWNER}",
        "-f", f"start={start.isoformat()}",
        "-f", f"end={end.isoformat()}",
    )
    cc = data["data"]["user"]["contributionsCollection"]

    counts: dict[str, Counter] = defaultdict(Counter)
    for kind, field in TYPES.items():
        if len(cc[field]) >= 100:
            raise ValueError("Repository limit reached. Check coverage before publishing.")
        for row in cc[field]:
            repo = row["repository"]
            if repo["visibility"] == "PUBLIC" and repo["nameWithOwner"] != f"{OWNER}/{OWNER}":
                counts[repo["nameWithOwner"]][kind] += row["contributions"]["totalCount"]

    weeks = cc["contributionCalendar"]["weeks"]
    all_days = [d for w in weeks for d in w["contributionDays"]]
    active_days = sum(1 for d in all_days if d["contributionCount"] > 0)

    # Current streak: if today UTC has 0 contributions so far (e.g., 03:27 UTC cron),
    # allow streak ending yesterday so an active daily streak isn't reset before morning pushes.
    streak = 0
    idx = len(all_days) - 1
    if idx >= 0 and all_days[idx]["contributionCount"] == 0:
        idx -= 1
    while idx >= 0 and all_days[idx]["contributionCount"] > 0:
        streak += 1
        idx -= 1

    last_7_weeks = weeks[-7:] if len(weeks) >= 7 else weeks
    calendar_stats = {
        "total": cc["contributionCalendar"]["totalContributions"],
        "active_days": active_days,
        "streak": streak,
        "last_7_weeks": last_7_weeks,
    }
    return counts, calendar_stats


def read_languages(projects: dict[str, dict]) -> tuple[list[dict], int]:
    totals: Counter = Counter()
    for repo in projects.values():
        totals.update(api(f'repos/{repo["full_name"]}/languages'))
    grand = sum(totals.values())
    if grand <= 0:
        return [], 0
    ranked = totals.most_common(5)
    items = [
        {"name": name, "bytes": n, "pct": round(n / grand * 100.0, 1)}
        for name, n in ranked
    ]
    remainder = grand - sum(n for _, n in ranked)
    if remainder > 0:
        items.append({"name": "Other", "bytes": remainder, "pct": round(remainder / grand * 100.0, 1)})
    return items, grand


def read_recent_activity(projects: dict[str, dict], limit: int = 4) -> list[dict]:
    merged: list[dict] = []
    for name, repo in projects.items():
        prs = api(f'repos/{repo["full_name"]}/pulls?state=closed&sort=updated&direction=desc&per_page=10')
        for pr in prs:
            merged_at = pr.get("merged_at")
            if not merged_at:
                continue
            title = " ".join((pr.get("title") or "").split())
            title = title.replace("<", "&lt;").replace(">", "&gt;")
            merged.append({
                "date": merged_at[:10],
                "ts": merged_at,
                "repo": name,
                "number": pr["number"],
                "title": title,
                "url": pr["html_url"],
            })
    merged.sort(key=lambda x: x["ts"], reverse=True)
    return merged[:limit]


def render_stats_svg(commits: int, prs: int, calendar: dict) -> str:
    p = PALETTE
    weeks = calendar["last_7_weeks"]

    def heat_color(cnt: int) -> str:
        if cnt <= 0:
            return p["heat"][0]
        if cnt <= 6:
            return p["heat"][1]
        if cnt <= 14:
            return p["heat"][2]
        if cnt <= 24:
            return p["heat"][3]
        return p["heat"][4]

    # Poised 7x7 rounded-square pastel bead matrix (12x12, rx=3.2, right-aligned to x=384)
    beads = []
    gx0, gy0 = 272.0, 48.0
    for wi, wk in enumerate(weeks):
        for di, day in enumerate(wk["contributionDays"]):
            bx = gx0 + wi * 16.5
            by = gy0 + di * 16.2
            beads.append(
                f'<rect x="{bx:.1f}" y="{by:.1f}" width="12" height="12" rx="3.2" '
                f'fill="{heat_color(day["contributionCount"])}"/>'
            )

    rows = [
        ("Commits", f"{commits:,}"),
        ("Pull Requests", f"{prs:,}"),
        ("Streak", f'{calendar["streak"]} days'),
        ("Active Days", f'{calendar["active_days"]} days'),
    ]
    m_svg = []
    for idx, (lbl, val) in enumerate(rows):
        ry = 68 + idx * 26
        m_svg.append(f'<text x="22" y="{ry}" font-family="{SANS}" font-size="12.5" fill="{p["ink_soft"]}">{lbl}</text>')
        m_svg.append(
            f'<text x="228" y="{ry}" text-anchor="end" font-family="{SANS}" '
            f'font-size="13.2" font-weight="600" fill="{p["ink"]}">{val}</text>'
        )

    body = (
        f'<rect x="0.5" y="4.5" width="405" height="167" rx="12" fill="{p["card_bg"]}" stroke="{p["border"]}"/>'
        f'<text x="22" y="34" font-family="{SERIF}" font-size="16" fill="{p["accent"]}">Activity Notes</text>'
        f'<text x="384" y="34" text-anchor="end" font-family="{MONO}" font-size="10.2" fill="{p["muted"]}">49-day rhythm</text>'
        + "".join(m_svg)
        + "".join(beads)
    )
    return svg_wrap(406, 176, f"Activity Notes: {commits} commits, {prs} pull requests, {calendar['streak']}-day streak", body)


def render_languages_svg(langs: list[dict], total_bytes: int) -> str:
    p = PALETTE
    rows = []
    for i, item in enumerate(langs[:6]):
        ry = 58 + i * 19.2
        col = p["langs"][i % len(p["langs"])]
        rows.append(
            f'<text x="22" y="{ry + 1:.1f}" font-family="{SANS}" font-size="11.8" '
            f'fill="{p["ink_soft"]}">{escape(item["name"])}</text>'
        )
        # 10-bead watercolor dot-proportion ledger (40% cap -> 4% per bead for clean differentiation)
        filled = item["pct"] / 4.0
        bx0 = 128.0
        for b in range(10):
            bx = bx0 + b * 17.5
            if b + 1 <= filled:
                fill_c, op = col, "0.95"
            elif b < filled:
                fill_c, op = col, "0.50"
            else:
                fill_c, op = p["ring_bg"], "1.0"
            rows.append(
                f'<rect x="{bx:.1f}" y="{ry - 7.5:.1f}" width="11" height="9" rx="3" '
                f'fill="{fill_c}" opacity="{op}"/>'
            )
        rows.append(
            f'<text x="384" y="{ry + 1:.1f}" text-anchor="end" font-family="{MONO}" '
            f'font-size="11.2" fill="{p["ink"]}">{item["pct"]:.1f}%</text>'
        )

    size_label = fmt_bytes(total_bytes) if total_bytes else "0 B"
    body = (
        f'<rect x="0.5" y="4.5" width="405" height="167" rx="12" fill="{p["card_bg"]}" stroke="{p["border"]}"/>'
        f'<text x="22" y="34" font-family="{SERIF}" font-size="16" fill="{p["accent2"]}">Language Palette</text>'
        f'<text x="384" y="34" text-anchor="end" font-family="{MONO}" font-size="10.2" fill="{p["muted"]}">{escape(size_label)}</text>'
        + "".join(rows)
    )
    summary = ", ".join(f'{x["name"]} {x["pct"]:.1f}%' for x in langs[:6])
    return svg_wrap(406, 176, f"Language Palette: {summary}", body)


def render_field_note_svg(
    index: str,
    title: str,
    line1: str,
    line2: str,
    lang: str,
    lang_idx: int,
    meta: str,
    accent_key: str,
) -> str:
    p = PALETTE
    accent = p[accent_key]
    lang_col = p["langs"][lang_idx]
    body = (
        f'<rect x="0.5" y="4.5" width="267" height="147" rx="12" fill="{p["card_bg"]}" stroke="{p["border"]}"/>'
        f'<rect x="20" y="4.5" width="38" height="2.4" rx="1.2" fill="{accent}" opacity="0.78"/>'
        f'<text x="20" y="30" font-family="{MONO}" font-size="10" fill="{p["muted"]}">{escape(index)}</text>'
        f'<text x="20" y="57" font-family="{SERIF}" font-size="18.5" font-weight="600" fill="{accent}">{escape(title)}</text>'
        f'<text x="20" y="82" font-family="{SANS}" font-size="12.2" fill="{p["ink_soft"]}">{escape(line1)}</text>'
        f'<text x="20" y="100" font-family="{SANS}" font-size="12.2" fill="{p["ink_soft"]}">{escape(line2)}</text>'
        f'<line x1="20" y1="118" x2="248" y2="118" stroke="{p["border"]}" stroke-width="0.9" opacity="0.8"/>'
        f'<circle cx="24.5" cy="134.5" r="3.8" fill="{lang_col}"/>'
        f'<text x="34" y="138" font-family="{SANS}" font-size="11" fill="{p["muted"]}">{escape(lang)}</text>'
        f'<text x="248" y="138" text-anchor="end" font-family="{MONO}" font-size="10.5" fill="{p["muted"]}">{escape(meta)}</text>'
    )
    return svg_wrap(268, 156, f"{title} — {line1} {line2} ({meta})", body)


def replace_section(text: str, tag: str, content: str) -> str:
    start_marker = f"<!-- {tag}:start -->"
    end_marker = f"<!-- {tag}:end -->"
    before, start, remainder = text.partition(start_marker)
    _, end, after = remainder.partition(end_marker)
    if not start or not end:
        raise ValueError(f"README update markers missing for '{tag}'.")
    return f"{before}{start}\n\n{content}\n\n{end}{after}"


def main() -> None:
    end = datetime.now(timezone.utc).replace(microsecond=0)
    start = (end - timedelta(days=364)).replace(hour=0, minute=0, second=0)

    projects = read_projects()
    counts, calendar = read_contributions(start, end)
    langs, total_bytes = read_languages(projects)
    recent = read_recent_activity(projects, limit=4)

    totals = sum(counts.values(), Counter())
    ASSETS.mkdir(exist_ok=True)

    # 1. Stats & Languages cards
    write_svg("stats.svg", render_stats_svg(totals["commits"], totals["prs"], calendar))
    write_svg("languages.svg", render_languages_svg(langs, total_bytes))

    # 2. Featured Projects & Top Contributions Field Note Triptych
    nemu = projects["nemu"]
    qo = projects["QO"]
    docs_path = "docs/echo-core"
    docs = api(f"repos/{OWNER}/nemu/contents/{docs_path}")
    doc_count = sum(f["type"] == "file" and f["name"].endswith(".md") for f in docs)
    if not any(f["name"] == "README.md" for f in docs):
        raise ValueError("Echo Core documentation entry point changed.")
    echo_url = f'{nemu["html_url"]}/tree/{quote(nemu["default_branch"], safe="")}/{docs_path}'

    nemu_c = counts[f"{OWNER}/nemu"]
    qo_c = counts[f"{OWNER}/QO"]
    nemu_meta = f'{nemu_c["commits"]}c · {nemu_c["prs"]}pr'
    qo_meta = f'{qo_c["commits"]}c · {qo_c["prs"]}pr'

    write_svg(
        "project-nemu.svg",
        render_field_note_svg(
            "NOTE 01 · COMPANION", "Nemu",
            "A desktop companion shaped", "only by what she has lived.",
            "Rust · Python · TS", 0, nemu_meta, "accent",
        ),
    )
    write_svg(
        "project-echo.svg",
        render_field_note_svg(
            "NOTE 02 · KERNEL", "Echo Core",
            "Experience & state kernel", "kept outside the LLM.",
            f"{doc_count} formal specs", 1, "v0.6.4 / v1.0", "accent2",
        ),
    )
    write_svg(
        "project-qo.svg",
        render_field_note_svg(
            "NOTE 03 · SERVICE", "QO",
            "One local Rust daemon for", "desktop & browser clients.",
            "Rust · TypeScript", 0, qo_meta, "accent",
        ),
    )

    stats_alt = escape(
        f'Activity Notes — {totals["commits"]} commits, {totals["prs"]} PRs, {calendar["streak"]}-day streak',
        quote=True,
    )
    lang_alt = escape(
        "Language Palette — " + ", ".join(f'{x["name"]} {x["pct"]:.1f}%' for x in langs[:6]),
        quote=True,
    )

    public_data_block = "\n\n".join([
        f'<img alt="{stats_alt}" src="./assets/stats.svg" width="406">&#160; '
        f'<img alt="{lang_alt}" src="./assets/languages.svg" width="406">',
        "### Featured Projects & Top Contributions",
        (
            f'<p align="center">'
            f'<a href="{nemu["html_url"]}"><img alt="Nemu — {nemu_meta}" src="./assets/project-nemu.svg" width="268"></a>&#160; '
            f'<a href="{echo_url}"><img alt="Echo Core — {doc_count} formal specs" src="./assets/project-echo.svg" width="268"></a>&#160; '
            f'<a href="{qo["html_url"]}"><img alt="QO — {qo_meta}" src="./assets/project-qo.svg" width="268"></a>'
            f"</p>"
        ),
    ])

    recent_lines = [
        f'- `{it["date"]}` — [{it["repo"]}#{it["number"]}]({it["url"]}) · {it["title"]}'
        for it in recent
    ]
    recent_block = "\n".join(recent_lines) if recent_lines else "_No recent public merged pull requests._"

    readme_path = ROOT / "README.md"
    readme = readme_path.read_text(encoding="utf-8")
    readme = replace_section(readme, "public-data", public_data_block)
    readme = replace_section(readme, "recent-activity", recent_block)
    readme_path.write_text(readme, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
