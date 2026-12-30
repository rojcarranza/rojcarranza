"""Redraw the "Contributions to other projects" section of README.md.

Run `python3 update.py`. It reads GitHub, draws one picture per project into
cards/ and rewrites README.md between its two marker comments.

contributions.json is kept by hand: a sentence per pull request (without one,
the card shows the pull request's own title), the supporting list, each
project's name and logo, and what to leave out.
"""

import base64
import datetime
import json
import os
import re
import unicodedata
import urllib.parse
import urllib.request
from html import escape
from pathlib import Path

API = "https://api.github.com"
START = "<!-- contributions:start -->"
END = "<!-- contributions:end -->"

STATES = ("merged", "in review", "supporting")
COLORS = {"merged": "#8957e5", "in review": "#238636", "supporting": "#1f6feb"}
SHOWN = 4

CARD, GAP, PAD = 410, 4, 16
WIDE = 2 * CARD + GAP
TEXT, NAME, PILL, META = 13.5, 15.5, 12, 11.5
LINE, META_LINE, ENTRY_GAP = 19, 21, 10
SANS = "-apple-system,BlinkMacSystemFont,'Segoe UI','Noto Sans',Helvetica,Arial,sans-serif"
MONO = "ui-monospace,SFMono-Regular,Menlo,Consolas,'Liberation Mono',monospace"


# Reading GitHub


def get(url):
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "profile-readme"}
    if token := os.environ.get("GITHUB_TOKEN"):
        headers["Authorization"] = f"Bearer {token}"
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as answer:
        return json.load(answer)


def pull_requests(get, user):
    query = urllib.parse.quote(f"author:{user} is:pr is:public -user:{user}")
    found, page = {}, 1
    while True:
        answer = get(f"{API}/search/issues?q={query}&sort=created&order=desc&per_page=100&page={page}")
        if answer["incomplete_results"]:
            raise RuntimeError("GitHub's search answered only in part")
        found.update((reference(item), item) for item in answer["items"])
        if len(found) >= answer["total_count"]:
            return found
        if not answer["items"]:
            raise RuntimeError(f"GitHub's search gave {len(found)} of {answer['total_count']} pull requests")
        page += 1


def repository(item):
    return item["repository_url"].removeprefix(f"{API}/repos/")


def reference(item):
    return f"{repository(item)}#{item['number']}"


def merged_on(item):
    if merged_at := (item.get("pull_request") or {}).get("merged_at"):
        return merged_at
    # Git merges patches by mail, so GitHub never marks its pull requests merged.
    # GitGitGadget labels them with the branch they reached, and closes them at master.
    if (
        repository(item) == "gitgitgadget/git"
        and item["state"] == "closed"
        and "master" in labels(item)
    ):
        return item["closed_at"]
    return None


def labels(item):
    return {label["name"] for label in item["labels"]}


def is_fixed(item):
    if item.get("pull_request"):
        return bool(merged_on(item))
    return item["state"] == "closed" and item["state_reason"] == "completed"


def day(stamp):
    date = datetime.date.fromisoformat(stamp[:10])
    return f"{date:%b} {date.day}, {date.year}"


def read_entries(config, get):
    left_out = set(config["leave_out"]["items"])
    supporting, covered = [], set()
    for wanted in config["supporting"]:
        items = []
        for ref in wanted["items"]:
            repo, number = ref.split("#")
            items.append(get(f"{API}/repos/{repo}/issues/{number}"))
        # A sentence may describe a fix, so it goes once an item closes without one.
        if any(item["state"] == "closed" and not is_fixed(item) for item in items):
            print(f"Left out, closed without a fix: {wanted['text']}")
            continue
        covered.update(wanted["items"])
        supporting.append({
            "repository": wanted["items"][0].split("#")[0],
            "state": "supporting",
            "text": wanted["text"],
            "items": [(f"#{item['number']}", item["html_url"]) for item in items],
            "sort": max(item["created_at"] for item in items),
            "when": "fixed" if all(map(is_fixed, items)) else "still open",
        })

    entries = []
    for ref, item in pull_requests(get, config["user"]).items():
        if ref in covered or ref in left_out or labels(item) & set(config["leave_out"]["labels"]):
            continue
        merged = merged_on(item)
        if item["state"] == "closed" and not merged:
            continue
        stamp = merged or item["created_at"]
        entries.append({
            "repository": repository(item),
            "state": "merged" if merged else "in review",
            "text": config["sentences"].get(ref, item["title"]),
            "items": [(f"#{item['number']}", item["html_url"])],
            "sort": stamp,
            "when": day(stamp),
        })
    entries.sort(key=lambda entry: entry["sort"], reverse=True)
    entries.sort(key=lambda entry: STATES.index(entry["state"]))
    return entries + supporting


# Arranging the cards


def group(config, entries):
    known = {repo: project for project in config["projects"] for repo in project["repositories"]}
    projects = {}
    for entry in entries:
        repo = entry["repository"]
        project = known.get(repo) or {"name": repo.split("/")[1], "repositories": [repo]}
        key = project["repositories"][0]
        projects.setdefault(key, {**project, "entries": []})["entries"].append(entry)
    cards = list(projects.values())
    cards.sort(key=lambda card: max(entry["sort"] for entry in card["entries"]), reverse=True)
    cards.sort(key=lambda card: min(STATES.index(entry["state"]) for entry in card["entries"]))
    return cards


def rows(cards):
    waiting, result = list(cards), []
    while waiting:
        card = waiting.pop(0)
        size = len(card["entries"])
        partner = next((other for other in waiting if len(other["entries"]) == size), None)
        if size < 3 and partner:
            waiting.remove(partner)
            result.append([card, partner])
        else:
            result.append([card])
    return result


def counts(card):
    states = [entry["state"] for entry in card["entries"]]
    found = [(state, states.count(state)) for state in STATES if state in states]
    return [(state, state if count == 1 else f"{count} {state}") for state, count in found]


def link(card, user):
    items = [url for entry in card["entries"] for _, url in entry["items"]]
    if len(card["entries"]) == 1:
        return items[0]
    query = urllib.parse.quote(f"involves:{user}")
    return f"https://github.com/{card['repositories'][0]}/issues?q={query}"


def footnote(entry, alone):
    numbers = " ".join(number for number, _ in entry["items"])
    if alone:
        return f"{numbers} · {entry['when']}"
    return f"{numbers} · {entry['state']}, {entry['when']}"


# Drawing


def width(text, size):
    """A width no reader's font exceeds by much: an SVG cannot wrap or measure text itself."""
    total = 0
    for char in text:
        if unicodedata.east_asian_width(char) in "WF":
            total += 1
        elif char in "iljtf.,:;'|!()[]I":
            total += 0.34
        elif char == " ":
            total += 0.29
        elif char in "mwMW@%":
            total += 0.92
        elif char.isupper():
            total += 0.7
        else:
            total += 0.54
    return total * size


def wrap(text, limit, measure):
    lines = [""]
    for word in text.split():
        longer = f"{lines[-1]} {word}".strip()
        if measure(longer) <= limit:
            lines[-1] = longer
            continue
        if lines[-1]:
            lines.append("")
        for char in word:
            if measure(lines[-1] + char) > limit:
                lines.append("")
            lines[-1] += char
    return lines


def draw(card, card_width, columns, logo, height=0):
    """The card as SVG text and its height; a larger height than it needs stretches it."""
    entries = card["entries"][:SHOWN]
    alone = len(card["entries"]) == 1
    indent = 0 if alone else 18
    gutter = 28
    column = (card_width - 2 * PAD - gutter * (columns - 1)) / columns
    limit = column - indent

    blocks = []
    for entry in entries:
        blocks.append((
            wrap(entry["text"], limit, lambda text: width(text, TEXT)),
            wrap(footnote(entry, alone), limit, lambda text: len(text) * META * 0.61),
            entry["state"],
        ))

    out = []
    per_column = -(-len(blocks) // columns)
    top = 57
    for row in range(per_column):
        tallest = 0
        for position, (text, meta, state) in enumerate(blocks[row::per_column]):
            left = PAD + position * (column + gutter)
            if not alone:
                out.append(f'<circle cx="{left + 4:g}" cy="{top + 9}" r="4" fill="{COLORS[state]}"/>')
            y = top + 14
            for line in text:
                out.append(f'<text class="t" x="{left + indent:g}" y="{y}">{escape(line)}</text>')
                y += LINE
            for line in meta:
                out.append(f'<text class="m" x="{left + indent:g}" y="{y + 1}">{escape(line)}</text>')
                y += META_LINE
            tallest = max(tallest, len(text) * LINE + len(meta) * META_LINE)
        top += tallest + ENTRY_GAP
    if more := len(card["entries"]) - len(entries):
        out.append(f'<text class="m" x="{PAD + indent}" y="{top + 12}">and {more} more</text>')
        top += META_LINE + 4
    height = max(height, top)

    right = card_width - PAD
    pills = []
    for state, label in reversed(counts(card)):
        size = round(width(label, PILL) + 20)
        right -= size
        pills.append(
            f'<rect x="{right}" y="19" width="{size}" height="22" rx="11" fill="{COLORS[state]}"/>'
            f'<text class="p" x="{right + size / 2:g}" y="34.2">{label}</text>'
        )
        right -= 6

    name = card["name"]
    room = right - PAD - 42
    while width(name, NAME * 1.05) > room:
        name = name.removesuffix("…")[:-1] + "…"

    if logo:
        data = base64.b64encode(logo).decode()
        picture = (
            f'<clipPath id="l"><rect x="{PAD}" y="14" width="32" height="32" rx="7"/></clipPath>'
            f'<image x="{PAD}" y="14" width="32" height="32" clip-path="url(#l)" href="data:image/png;base64,{data}"/>'
        )
    else:
        picture = (
            f'<rect x="{PAD + .5}" y="14.5" width="31" height="31" rx="7" fill="#21262d" stroke="#30363d"/>'
            f'<text class="n" x="{PAD + 16}" y="35.5" text-anchor="middle">{escape(card["name"][0])}</text>'
        )

    svg = "\n".join([
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{card_width}" height="{height}"'
        f' viewBox="0 0 {card_width} {height}" role="img" aria-label="{escape(describe(card))}">',
        "<style>",
        f"text{{font-family:{SANS}}}",
        f".n{{font-size:{NAME}px;font-weight:600;fill:#e6edf3}}",
        f".p{{font-size:{PILL}px;font-weight:600;fill:#fff;text-anchor:middle}}",
        f".t{{font-size:{TEXT}px;fill:#c9d1d9}}",
        f".m{{font-family:{MONO};font-size:{META}px;fill:#8b949e}}",
        "</style>",
        f'<rect x=".5" y=".5" width="{card_width - 1}" height="{height - 1}" rx="12" fill="#0d1117" stroke="#30363d"/>',
        picture,
        f'<text class="n" x="{PAD + 42}" y="35.5">{escape(name)}</text>',
        *pills,
        *out,
        "</svg>",
        "",
    ])
    return svg, height


def describe(card):
    alone = len(card["entries"]) == 1
    said = [f"{entry['text']} ({footnote(entry, alone)})" for entry in card["entries"][:SHOWN]]
    if more := len(card["entries"]) - SHOWN:
        if more > 0:
            said.append(f"and {more} more")
    return f"{card['name']}, {', '.join(label for _, label in counts(card))}: {'; '.join(said)}"


# Writing the page


def build(config, get, read_logo, today):
    """Every picture by its path, and the text between the markers."""
    cards = group(config, read_entries(config, get))
    pictures, lines = {}, []
    layout = rows(cards)
    for row in layout:
        logos = [read_logo(card["logo"]) if "logo" in card else None for card in row]
        if len(row) == 2:
            height = max(draw(card, CARD, 1, logo)[1] for card, logo in zip(row, logos))
        for card, logo in zip(row, logos):
            slug = re.sub(r"[^a-z0-9]+", "-", card["repositories"][0].lower())
            path = f"cards/{slug}.svg"
            image = f'<img src="./{path}" alt="{escape(describe(card))}">'
            if len(row) == 2:
                pictures[path] = draw(card, CARD, 1, logo, height)[0]
            else:
                phone = f"cards/{slug}-phone.svg"
                columns = min(2, len(card["entries"]))
                pictures[path] = draw(card, WIDE, columns, logo)[0]
                pictures[phone] = draw(card, CARD, 1, logo)[0]
                # Below this width the page's column is narrower than the wide card.
                image = f'<picture><source media="(max-width: 1100px)" srcset="./{phone}">{image}</picture>'
            lines.append(f'<a href="{escape(link(card, config["user"]))}">{image}</a>')

    items = []
    for card in (card for row in layout for card in row):
        said = []
        for entry in card["entries"]:
            links = " ".join(f'<a href="{escape(url)}">{number}</a>' for number, url in entry["items"])
            said.append(f"{escape(entry['text'])} {links}")
        items.append(f"<li><b>{escape(card['name'])}</b>: {'; '.join(said)}</li>")

    query = urllib.parse.quote(f"author:{config['user']} is:pr -user:{config['user']}")
    section = "\n".join([
        '<p align="center">',
        *lines,
        "</p>",
        "",
        "<details>",
        "<summary>Every entry, with its link</summary>",
        "<ul>",
        *items,
        "</ul>",
        "</details>",
        "",
        f'<sub><a href="https://github.com/search?q={query}&amp;type=pullrequests">All my pull requests elsewhere</a>'
        # The month changes the page at least monthly: GitHub stops a scheduled
        # job after 60 days without a commit.
        f" · Checked in {today:%B %Y}</sub>",
    ])
    return pictures, section


def update(root, get, today):
    config = json.loads((root / "contributions.json").read_text("utf-8"))
    readme = root / "README.md"
    before, start, rest = readme.read_text("utf-8").partition(START)
    _, end, after = rest.partition(END)
    if not start or not end:
        raise RuntimeError("README.md has lost a contributions marker")

    # Everything is read and drawn before the first write, so a failure leaves the page whole.
    pictures, section = build(config, get, lambda path: (root / path).read_bytes(), today)

    folder = root / "cards"
    folder.mkdir(exist_ok=True)
    for old in folder.glob("*.svg"):
        if f"cards/{old.name}" not in pictures:
            old.unlink()
    for path, svg in pictures.items():
        (root / path).write_text(svg, "utf-8")
    readme.write_text(f"{before}{START}\n{section}\n{END}{after}", "utf-8")


if __name__ == "__main__":
    update(Path(__file__).resolve().parent, get, datetime.datetime.now(datetime.timezone.utc).date())
