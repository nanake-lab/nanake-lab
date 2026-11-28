"""Refresh the profile from GitHub's public repository and contribution data."""

from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from html import escape
import json
from pathlib import Path
import subprocess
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
THEMES = {
    "light": ("#f7f8ff", "#20264a", "#485679", "#345cc4", "#7755bb", "#ced5ea"),
    "dark": ("#13182b", "#eff1ff", "#b4c0df", "#8eacff", "#bc9cf4", "#394364"),
}


def api(*args):
    result = subprocess.run(["gh", "api", *args], check=True, stdout=subprocess.PIPE)
    return json.loads(result.stdout)


def read_projects():
    pages = api("--paginate", "--slurp", f"users/{OWNER}/repos?type=owner&per_page=100")
    return {r["name"]: r for page in pages for r in page
            if r["visibility"] == "public" and not r["fork"] and r["name"] != OWNER}


def read_contributions(start, end):
    fields = " ".join(
        f"{name}(maxRepositories:100) {{ repository {{ nameWithOwner visibility }} contributions {{ totalCount }} }}"
        for name in TYPES.values()
    )
    query = """query($user:String!, $start:DateTime!, $end:DateTime!) {
      user(login:$user) { contributionsCollection(from:$start, to:$end) { FIELDS } }
    }""".replace("FIELDS", fields)
    data = api("graphql", "-f", f"query={query}", "-f", f"user={OWNER}",
               "-f", f"start={start.isoformat()}", "-f", f"end={end.isoformat()}")
    groups = data["data"]["user"]["contributionsCollection"]
    counts = defaultdict(Counter)
    for kind, field in TYPES.items():
        if len(groups[field]) >= 100:
            raise ValueError("Repository limit reached. Check coverage before publishing.")
        for row in groups[field]:
            repo = row["repository"]
            if repo["visibility"] == "PUBLIC" and repo["nameWithOwner"] != f"{OWNER}/{OWNER}":
                counts[repo["nameWithOwner"]][kind] += row["contributions"]["totalCount"]
    return counts


def svg(width, height, label, body):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
            f'viewBox="0 0 {width} {height}" role="img"><title>{escape(label)}</title>'
            f'<g font-family="DejaVu Sans, Arial, sans-serif">{body}</g></svg>\n')


def header(colors):
    bg, fg, muted, blue, violet, line = colors
    body = f"""
    <rect x=".5" y=".5" width="719" height="141" rx="16" fill="{bg}" stroke="{line}"/>
    <text x="32" y="63" font-size="40" font-weight="700" letter-spacing="-1.8" fill="{fg}">nanake-lab</text>
    <text x="34" y="98" font-size="18" fill="{muted}">Desktop companions &amp; cognitive systems</text>
    <g fill="none" stroke-width="2" stroke-linecap="round">
      <path d="M486 71H676 M542 38V104 M611 38V104" stroke="{line}" stroke-dasharray="2 7"/>
      <path d="M486 71H510 C535 71 521 40 547 40H574 C599 40 594 71 621 71H676" stroke="{blue}"/>
      <path d="M486 71H529 C553 71 550 102 574 102H594 C620 102 618 71 646 71H676" stroke="{violet}"/>
    </g>
    <g fill="{bg}" stroke-width="2.5">
      <circle cx="486" cy="71" r="4" stroke="{blue}"/>
      <circle cx="547" cy="40" r="4" stroke="{blue}"/>
      <circle cx="594" cy="102" r="4" stroke="{violet}"/>
      <circle cx="676" cy="71" r="5" stroke="{violet}"/>
    </g>"""
    return svg(720, 142, OWNER, body)


def card(name, lines, details, colors, index):
    bg, fg, muted, blue, violet, line = colors
    symbols = [
        'M0 11H5Q9 11 12 4T19 8T26 11H32',
        'M0 5H8L17 15H32 M8 5L17 5H32',
        'M1 4L9 11L1 18 M15 18H31',
    ]
    body = f"""
    <rect x=".5" y=".5" width="231" height="133" rx="12" stroke="{line}" fill="{bg}"/>
    <path d="{symbols[index]}" transform="translate(181 17)" fill="none" stroke="{violet}" stroke-width="2"/>
    <text x="17" y="40" font-size="24" font-weight="700" fill="{fg}">{escape(name)}</text>
    <g font-size="14" fill="{muted}">
      <text x="18" y="67">{escape(lines[0])}</text>
      <text x="18" y="86">{escape(lines[1])}</text>
    </g>
    <path d="M18 99H214" stroke="{line}"/>
    <text x="18" y="120" font-size="12" font-weight="600" fill="{blue}">{escape(details)}</text>"""
    return svg(232, 134, name, body)


def write_svg(filename, source):
    ET.fromstring(source)
    (ASSETS / filename).write_text(source, encoding="utf-8", newline="\n")


def language_bar(parts, size):
    palette = ["#3d63c9", "#627de0", "#846ad0", "#aa86d5", "#c2a6dd", "#929bb1"]
    segments = []
    offset = 0
    for amount, color in zip(parts, palette):
        width = 720 * amount / size
        segments.append(f'<rect x="{offset:.3f}" width="{width:.3f}" height="10" fill="{color}"/>')
        offset += width
    body = ('<defs><clipPath id="bar"><rect width="720" height="10" rx="5"/></clipPath></defs>'
            + '<g clip-path="url(#bar)">' + "".join(segments) + '</g>')
    write_svg("languages.svg", svg(720, 10, "Language shares in listed order", body))
    return '<img src="./assets/languages.svg" alt="" width="720">'


def project_cards(projects):
    nemu, qo = projects["nemu"], projects["QO"]
    docs_path = "docs/echo-core"
    docs = api(f"repos/{OWNER}/nemu/contents/{docs_path}")
    doc_count = sum(f["type"] == "file" and f["name"].endswith(".md") for f in docs)
    if not any(f["name"] == "README.md" for f in docs):
        raise ValueError("Echo Core documentation entry point changed.")
    echo_url = f'{nemu["html_url"]}/tree/{quote(nemu["default_branch"], safe="")}/{docs_path}'

    def repo_details(repo):
        stars = repo["stargazers_count"]
        return f'{repo["language"] or "Repository"}  ·  {stars:,} {"star" if stars == 1 else "stars"}'

    items = [
        ("Nemu", "nemu", nemu["html_url"], ("A desktop companion shaped", "by what she remembers."), repo_details(nemu)),
        ("Echo Core", "echo-core", echo_url, ("The state, memory and", "permissions inside Nemu."), f"Nemu docs  ·  {doc_count} top-level files"),
        ("QO", "qo", qo["html_url"], ("One local service for desktop", "and browser agent clients."), repo_details(qo)),
    ]
    pictures = []
    for index, (name, slug, url, lines, detail) in enumerate(items):
        for mode, colors in THEMES.items():
            write_svg(f"{slug}-{mode}.svg", card(name, lines, detail, colors, index))
        alt = escape(f'{name} — {" ".join(lines)} {detail}', quote=True)
        pictures.append(f'<a href="{url}"><picture><source media="(prefers-color-scheme: dark)" '
                        f'srcset="./assets/{slug}-dark.svg"><img width="232" alt="{alt}" '
                        f'src="./assets/{slug}-light.svg"></picture></a>')
    return "\n".join(pictures)


def build_report(projects, counts, start, end):
    totals = sum(counts.values(), Counter())
    stars = sum(r["stargazers_count"] for r in projects.values())
    languages = Counter()
    for repo in projects.values():
        languages.update(api(f'repos/{repo["full_name"]}/languages'))
    size = sum(languages.values())
    ranked = languages.most_common(5)
    labels = [f"**{name}** {n / size:.1%}" for name, n in ranked]
    parts = [n for _, n in ranked]
    if len(languages) > len(ranked):
        remainder = size - sum(parts)
        parts.append(remainder)
        labels.append(f"Other {remainder / size:.1%}")
    ranked_repos = sorted(counts, key=lambda name: (-counts[name].total(), name.lower()))[:5]
    table = ["| Repository | Commits | PRs | Issues | Reviews |",
             "| :--- | ---: | ---: | ---: | ---: |"]
    for name in ranked_repos:
        c = counts[name]
        table.append(f"| [{name}](https://github.com/{name}) | {c['commits']:,} | {c['prs']:,} | {c['issues']:,} | {c['reviews']:,} |")

    return "\n\n".join([
        project_cards(projects),
        "## GitHub stats",
        f"**{stars:,}** stars received across my public, non-fork project repositories.",
        f"**{totals['commits']:,}** commits · **{totals['prs']:,}** pull requests · "
        f"**{totals['issues']:,}** issues opened · **{totals['reviews']:,}** pull request reviews",
        f"Public contributions credited by GitHub, {start:%d %b %Y} – {end:%d %b %Y} UTC. "
        "This profile repository is excluded throughout.",
        "### Top contributions",
        "Public repositories ranked by the sum of the four contribution types.",
        "\n".join(table) if ranked_repos else "No public contributions in this period.",
        "### Most used languages",
        language_bar(parts, size) + "\n\n" + " · ".join(labels) if size else "GitHub has not reported any language bytes yet.",
        f"Share of language bytes in my {len(projects)} public, non-fork project repositories, "
        f"as measured by GitHub Linguist. Updated {end:%d %b %Y} UTC.",
    ])


def main():
    end = datetime.now(timezone.utc).replace(microsecond=0)
    start = (end - timedelta(days=364)).replace(hour=0, minute=0, second=0)
    projects = read_projects()
    counts = read_contributions(start, end)
    ASSETS.mkdir(exist_ok=True)
    for mode, colors in THEMES.items():
        write_svg(f"header-{mode}.svg", header(colors))
    report = build_report(projects, counts, start, end)
    readme = ROOT / "README.md"
    before, marker, remainder = readme.read_text(encoding="utf-8").partition("<!-- public-data:start -->")
    _, closing, after = remainder.partition("<!-- public-data:end -->")
    if not marker or not closing:
        raise ValueError("README update markers missing.")
    readme.write_text(f"{before}{marker}\n\n{report}\n\n{closing}{after}", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
