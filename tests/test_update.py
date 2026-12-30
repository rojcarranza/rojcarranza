"""The state rules and page rules of the contributions section.

They come from the approved plan for the section: it never claims more than
GitHub shows, names each project once, and stays as it is when GitHub does not
answer in full. answers/ holds GitHub's real answers of December 30, 2026, cut
down to the fields update.py reads, and that day's contributions.json, so editing
the real one breaks no test.
"""

import copy
import datetime
import io
import itertools
import json
import re
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import update  # noqa: E402

ANSWERS = Path(__file__).resolve().parent / "answers"
TODAY = datetime.date(2026, 12, 30)


def saved(name):
    return json.loads((ANSWERS / name).read_text("utf-8"))


class GitHub:
    def __init__(self):
        self.search = saved("search.json")
        self.issues = saved("issues.json")

    def __call__(self, url):
        if "/search/" in url:
            return self.search
        repo, number = url.removeprefix("https://api.github.com/repos/").split("/issues/")
        return self.issues[f"{repo}#{number}"]

    def pull_request(self, number):
        return next(item for item in self.search["items"] if item["number"] == number)

    def add(self, item):
        self.search["items"].append(item)
        self.search["total_count"] += 1


class Page(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        shutil.copy(ANSWERS / "contributions.json", self.root)
        (self.root / "README.md").write_text(f"Above\n{update.START}\nold\n{update.END}\nBelow\n", "utf-8")
        shutil.copytree(ROOT / "logos", self.root / "logos")
        self.github = GitHub()

    def update(self):
        with redirect_stdout(io.StringIO()):
            update.update(self.root, self.github, TODAY)

    def files(self):
        return {str(path.relative_to(self.root)): path.read_bytes()
                for path in self.root.rglob("*") if path.is_file()}

    def card(self, name):
        """What the page's card for a project says and opens, or None."""
        readme = (self.root / "README.md").read_text("utf-8")
        found = re.findall(rf'<a href="([^"]*)">[^\n]*<img src="\./([^"]*)" alt="{name}, ([^"]*)">', readme)
        self.assertLessEqual(len(found), 1, f"{name} has more than one card")
        if not found:
            return None
        href, picture, said = found[0]
        self.assertTrue((self.root / picture).is_file())
        return href, said

    def test_todays_work_shows_with_its_state(self):
        self.update()
        self.assertEqual(self.card("sherpa-onnx"), (
            "https://github.com/k2-fsa/sherpa-onnx/pull/4615",
            "merged: Rust builds work again after a cache leaves the library folder empty (#4615 · Dec 26, 2026)",
        ))
        self.assertEqual(self.card("Bats"), (
            "https://github.com/bats-core/bats-core/issues?q=involves%3Arojcarranza",
            "in review, supporting: Keep the whole JUnit report on macOS when a test prints invalid UTF-8"
            " (#1339 · in review, Dec 26, 2026); Tested a timeout fix by Wuodan and wrote a test it was missing"
            " (#1270 #46 · supporting, still open)",
        ))
        self.assertEqual(self.card("mise")[1],
                         "supporting: Reported installs that fail while GitHub is briefly unreachable (#17875 · fixed)")

    def test_registry_listings_stay_off(self):
        self.update()
        self.assertNotIn("workload-limits", (self.root / "README.md").read_text("utf-8"))
        self.assertIn("2 in review, 2 supporting", self.card("Infinitary")[1])

    def test_git_patch_merged_by_mail_is_merged(self):
        self.github.add(saved("gitgitgadget.json")["merged"])
        self.update()
        self.assertTrue(self.card("Git")[1].startswith(
            "merged, 2 in review: remote-curl: match option names exactly (#2356 · merged, Dec 25, 2026)"))

    def test_git_patch_closed_without_reaching_master_stays_off(self):
        self.github.add(saved("gitgitgadget.json")["closed"])
        self.update()
        self.assertTrue(self.card("Git")[1].startswith("2 in review: "))
        self.assertNotIn("2342", self.card("Git")[1])

    def test_card_leaves_with_its_last_entry(self):
        self.update()
        self.assertTrue(list((self.root / "cards").glob("tailscale*")))
        self.github.pull_request(23492).update(state="closed", closed_at="2026-12-31T09:00:00Z")
        self.update()
        self.assertIsNone(self.card("Tailscale"))
        self.assertFalse(list((self.root / "cards").glob("tailscale*")))

    def test_supporting_is_fixed_only_when_every_item_is(self):
        self.github.issues["bats-core/bats-core#1270"].update(
            state="closed", closed_at="2026-12-31T09:00:00Z", pull_request={"merged_at": "2026-12-31T09:00:00Z"})
        self.update()
        self.assertIn("(#1270 #46 · supporting, still open)", self.card("Bats")[1])

    def test_supporting_leaves_when_an_item_closes_as_not_planned(self):
        not_planned = self.github.issues["infinitary-labs/infinitary-apps#3644"]
        config = json.loads((self.root / "contributions.json").read_text("utf-8"))
        config["supporting"].append({
            "text": "Asked for a way to leave more processors free",
            "items": [update.reference(not_planned)],
        })
        (self.root / "contributions.json").write_text(json.dumps(config), "utf-8")
        self.update()
        self.assertIn("2 supporting", self.card("Infinitary")[1])
        self.assertNotIn("3644", self.card("Infinitary")[1])

    def test_partial_answers_leave_the_page_as_it_is(self):
        self.update()
        before = self.files()
        self.github.pull_request(23492)["state"] = "closed"
        whole = copy.deepcopy(self.github.search)
        for name, part in {
            "marked incomplete": {**whole, "incomplete_results": True},
            "fewer than counted": {**whole, "total_count": 14, "items": []},
        }.items():
            with self.subTest(name):
                self.github.search = part
                with self.assertRaises(RuntimeError):
                    self.update()
                self.assertEqual(self.files(), before)
        with self.subTest("an item cannot be read"):
            self.github.search = whole
            del self.github.issues["jdx/mise#17875"]
            with self.assertRaises(KeyError):
                self.update()
            self.assertEqual(self.files(), before)

    def test_text_around_the_section_stays(self):
        self.update()
        readme = (self.root / "README.md").read_text("utf-8")
        self.assertTrue(readme.startswith(f"Above\n{update.START}\n"))
        self.assertTrue(readme.endswith(f"\n{update.END}\nBelow\n"))
        self.assertNotIn("old", readme.splitlines())

    def test_second_run_changes_nothing(self):
        self.update()
        before = self.files()
        self.update()
        self.assertEqual(self.files(), before)

    def test_fifth_entry_is_counted_and_linked_but_not_drawn(self):
        for number in (2356, 2357, 2358):
            self.github.add({**saved("gitgitgadget.json")["merged"], "number": number})
        self.update()
        self.assertTrue(self.card("Git")[1].startswith("3 merged, 2 in review: "))
        self.assertTrue(self.card("Git")[1].endswith("; and 1 more"))
        self.assertIn("/git/pull/2400", (self.root / "README.md").read_text("utf-8"))


class EveryMixture(unittest.TestCase):
    """Whatever mixture of pull requests GitHub returns, each open or merged one is on
    exactly one card with its true state, no project has two cards, and each card's
    labels add up to its entries. Tried: every ordered mixture of up to three pull
    requests, over five kinds and four repositories, two of which are one project."""

    PROJECTS = {
        "gitgitgadget/git": "Git",
        "bats-core/bats-core": "Bats",
        "bats-hardened/bats-core": "Bats",
        "example/unlisted": "unlisted",
    }
    KINDS = {
        "open": dict(state="open"),
        "merged": dict(state="closed", merged_at="2026-12-26T13:43:53Z"),
        "closed": dict(state="closed"),
        "closed with a master label": dict(state="closed", labels=["master", "next", "seen"]),
        "merged listing": dict(state="closed", merged_at="2026-12-29T22:15:35Z", labels=["registry listing"]),
    }

    def expected_state(self, repo, kind):
        if kind == "closed with a master label":
            return "merged" if repo == "gitgitgadget/git" else None
        return {"open": "in review", "merged": "merged"}.get(kind)

    def pull_request(self, number, repo, kind):
        shape = self.KINDS[kind]
        return {
            "repository_url": f"https://api.github.com/repos/{repo}",
            "html_url": f"https://github.com/{repo}/pull/{number}",
            "number": number,
            "title": f"Change {number}",
            "state": shape["state"],
            "created_at": f"2026-12-2{number}T10:00:00Z",
            "closed_at": None if shape["state"] == "open" else "2026-12-29T22:15:35Z",
            "labels": [{"name": label} for label in shape.get("labels", [])],
            "pull_request": {"merged_at": shape.get("merged_at")},
        }

    def test_every_mixture_of_up_to_three(self):
        config = saved("contributions.json")
        config["supporting"] = []
        choices = list(itertools.product(self.PROJECTS, self.KINDS))
        tried = 0
        for size in range(4):
            for mixture in itertools.product(choices, repeat=size):
                items = [self.pull_request(n, *choice) for n, choice in enumerate(mixture, 1)]
                answer = {"total_count": size, "incomplete_results": False, "items": items}
                expected = {}
                for number, (repo, kind) in enumerate(mixture, 1):
                    if state := self.expected_state(repo, kind):
                        expected.setdefault(self.PROJECTS[repo], {})[f"#{number}"] = state

                cards = update.group(config, update.read_entries(config, lambda url: answer))
                laid_out = [card for row in update.rows(cards) for card in row]
                shown = {}
                for card in laid_out:
                    self.assertNotIn(card["name"], shown, mixture)
                    shown[card["name"]] = {e["items"][0][0]: e["state"] for e in card["entries"]}
                    labelled = sum(int(label.split()[0]) if label[0].isdigit() else 1
                                   for _, label in update.counts(card))
                    self.assertEqual(labelled, len(expected[card["name"]]), mixture)
                self.assertEqual(shown, expected, mixture)
                tried += 1
        self.assertEqual(tried, 1 + 20 + 20**2 + 20**3)


if __name__ == "__main__":
    unittest.main()
