"""The Lesson 03 eval set: (headline, player) pairs labeled by hand, with the same
four questions the extractor answers (see claims/schema.py and claims/prompt.py).

Design, building on Lesson 02's mention labels (evals/mention_labels.py):

- **Two languages, balanced.** Half English (Google News EN), half Korean
  (Google News KO, Hangul handles). Lesson 02's open question is whether reading
  the Korean headlines fixes the LCK signal, so both need enough rows.
- **Dev and test splits.** You may look at *dev* rows while improving the prompt.
  *Test* rows are scored only to report the result. Tuning a prompt on the rows
  you report on overstates how well it works on new headlines.
- **Independent of exercise 1.** Items already in `mention_precision.csv` are
  excluded, so neither set leaks into the other.
- **One player per headline**, so a headline naming two players doesn't count twice.
- **Public-safe**, as before: the file with headlines stays in `data/labels/`
  (never committed). `evals/labels/` gets keys and labels only.
"""

from __future__ import annotations

import csv
import os
import random
import sqlite3
import urllib.parse
from collections.abc import Callable
from pathlib import Path

from rift_rumors.evals.mention_labels import wilson

SEED = 2027
YEARS = (2023, 2024, 2025)
LANGS = {"en": ("gnews", ("player", "player_common_word")), "ko": ("gnews_ko", ("player_ko",))}
ABOUT, ROSTER, DIRECTION, CERTAINTY = "about_player", "roster_news", "direction", "certainty"
LABELS = (ABOUT, ROSTER, DIRECTION, CERTAINTY)
FIELDS = [
    "row", "split", "lang", "match_kind", "handle", "team", "matched", "title",
    ABOUT, ROSTER, DIRECTION, CERTAINTY, "notes",
    "year", "published", "outlet", "item_id",
]  # fmt: skip
PUBLIC_FIELDS = [f for f in FIELDS if f != "title"]
DIRECTIONS = {"l": "leaving", "s": "staying", "u": "unclear"}
CERTAINTIES = {"o": "official", "r": "reported", "s": "speculative"}


def sample(
    rumors: sqlite3.Connection,
    gt: sqlite3.Connection,
    *,
    per_lang: int = 60,
    dev_per_lang: int = 15,
    exclude_items: set[str] = frozenset(),
    seed: int = SEED,
) -> list[dict]:
    """`per_lang` pairs per language; the first `dev_per_lang` of each go to dev."""
    handles = {r[0]: r[1] for r in gt.execute("SELECT player, handle FROM players")}
    rng = random.Random(seed)
    picked = []
    for lang, (source, kinds) in LANGS.items():
        rows = rumors.execute(
            f"""SELECT m.item_id, m.year, m.player, m.team, m.matched, m.match_kind,
                       i.title, i.outlet, substr(i.published_at, 1, 10) AS published
                FROM rumor_mentions m JOIN rumor_items i ON i.id = m.item_id
                WHERE i.source = ? AND m.match_kind IN ({",".join("?" for _ in kinds)})
                  AND m.year IN ({",".join("?" for _ in YEARS)})
                ORDER BY m.item_id, m.player""",
            (source, *kinds, *YEARS),
        ).fetchall()
        by_item: dict[str, list] = {}
        for r in rows:
            if r["item_id"] not in exclude_items:
                by_item.setdefault(r["item_id"], []).append(r)
        items = sorted(by_item)
        if len(items) < per_lang:
            raise ValueError(f"only {len(items)} {lang} headlines available, need {per_lang}")
        for n, item in enumerate(rng.sample(items, per_lang)):
            r = rng.choice(by_item[item])  # one player per headline
            picked.append(
                {
                    "split": "dev" if n < dev_per_lang else "test",
                    "lang": lang,
                    "match_kind": r["match_kind"],
                    "handle": handles.get(r["player"]) or r["player"].split(" (")[0],
                    "team": r["team"],
                    "matched": r["matched"],
                    "title": r["title"],
                    "year": r["year"],
                    "published": r["published"],
                    "outlet": r["outlet"],
                    "item_id": r["item_id"],
                }
            )
    # Dev first, then test; languages interleaved within each, in random order.
    dev = [r for r in picked if r["split"] == "dev"]
    test = [r for r in picked if r["split"] == "test"]
    rng.shuffle(dev)
    rng.shuffle(test)
    return [{"row": i, **r} for i, r in enumerate(dev + test, 1)]


def write_sample(path: Path, rows: list[dict]) -> None:
    if path.exists():
        raise FileExistsError(f"{path} exists; it may hold labels. Move it aside first.")
    _save(path, rows)


def _save(path: Path, rows: list[dict], fields: list[str] = FIELDS) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with tmp.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows({k: r.get(k, "") for k in fields} for r in rows)
    os.replace(tmp, path)


def load(path: Path) -> list[dict]:
    with path.open(newline="", encoding="utf-8") as f:
        return [{k: r.get(k) or "" for k in FIELDS} for r in csv.DictReader(f)]


def export_public(working: Path, public: Path) -> int:
    rows = load(working)
    _save(public, rows, PUBLIC_FIELDS)
    return len(rows)


def is_labeled(r: dict) -> bool:
    if not (r[ABOUT] and r[ROSTER]):
        return False
    return r[ROSTER] != "y" or bool(r[DIRECTION] and r[CERTAINTY])


def _choose(prompt: str, options: dict[str, str], ask: Callable[[str], str]) -> str:
    while True:
        answer = ask(prompt).strip().lower()
        if answer in options:
            return options[answer]
        print(f"    please answer one of: {', '.join(options)}")


def label(
    path: Path,
    ask: Callable[[str], str] = input,
    split: str | None = None,
    start_row: int | None = None,
    translations: dict[str, str] | None = None,
) -> int:
    """Label rows one at a time, saving after each. Resumes where you left off.

    q quits, s skips. Answer before looking at any model's output for that row.
    `translations` ({item_id: English}) are printed under Korean headlines.
    """
    rows = load(path)
    todo = [r for r in rows if (split is None or r["split"] == split)]
    todo = (
        [r for r in todo if int(r["row"]) >= start_row]
        if start_row
        else [r for r in todo if not is_labeled(r)]
    )
    yn = {"y": "y", "n": "n", "?": "?"}
    done = 0
    for r in todo:
        print(f"\n── {r['row']}/{len(rows)} ({r['split']}) " + "─" * 44)
        print(f"  {r['title']}")
        print(f"  {r['outlet']}, {r['published']}")
        if r["lang"] == "ko":
            if (translations or {}).get(r["item_id"]):
                print(f"  EN: {translations[r['item_id']]}  (machine translation, literal)")
            q = urllib.parse.quote(r["title"])
            print(f"  translate: https://translate.google.com/?sl=ko&tl=en&text={q}")
        print(f'\n  matched "{r["matched"]}" → {r["handle"]} ({r["team"]}, {r["year"]} offseason)')
        about = _choose(
            f'  1. Does "{r["matched"]}" refer to {r["handle"]}? [y/n/?, s skip, q quit] ',
            {**yn, "s": "s", "q": "q"},
            ask,
        )
        if about == "q":
            break
        if about == "s":
            continue
        direction = certainty = ""
        roster = (
            "n"
            if about == "n"
            else _choose(
                f"  2. Is it about {r['handle']}'s team for next season? [y/n/?] ", yn, ask
            )
        )
        if roster == "y":
            direction = _choose(
                f"  3. Relative to {r['team']}: [l]eaving, [s]taying or [u]nclear? ",
                DIRECTIONS, ask,
            )  # fmt: skip
            certainty = _choose("  4. [o]fficial, [r]eported, or [s]peculative? ", CERTAINTIES, ask)
        note = ask("  note (Enter to skip): ").strip()
        r[ABOUT], r[ROSTER], r[DIRECTION], r[CERTAINTY] = about, roster, direction, certainty
        if note:
            r["notes"] = note
        _save(path, rows)
        done += 1
    scope = [r for r in rows if split is None or r["split"] == split]
    left = sum(1 for r in scope if not is_labeled(r))
    print(f"\nSaved. {left} rows still to label." if left else "\nAll rows labeled.")
    return done


# --- scoring ----------------------------------------------------------------------


def _prf(tp: int, fp: int, fn: int) -> dict:
    p = tp / (tp + fp) if tp + fp else None
    r = tp / (tp + fn) if tp + fn else None
    f1 = 2 * p * r / (p + r) if p and r else None
    return {"precision": p, "recall": r, "f1": f1, "tp": tp, "fp": fp, "fn": fn}


def score(rows: list[dict], predictions: dict[tuple[str, str], dict]) -> dict:
    """Compare one system's predictions with the labels.

    `predictions[(item_id, handle)]` is a normalized Claim as a dict, or missing /
    None when the system produced no valid output (counted as wrong, not skipped).
    Rows labeled '?' on a question are left out of that question's score.

    - about_player: accuracy.
    - roster_news: precision / recall / F1, positive = "roster news about this player".
    - direction, certainty: accuracy on rows *labeled* roster news (a system that
      missed the roster news gets them wrong).
    - leaving: precision / recall for "roster news, leaving". This is the signal a
      prediction model can use: it's what Lesson 02's mentions were standing in for.
    """
    about_n = about_ok = 0
    roster = {"tp": 0, "fp": 0, "fn": 0}
    leaving = {"tp": 0, "fp": 0, "fn": 0}
    dir_n = dir_ok = cert_n = cert_ok = invalid = 0
    for r in rows:
        if not is_labeled(r):
            continue
        p = predictions.get((r["item_id"], r["handle"]))
        if p is None:
            invalid += 1
            p = {ABOUT: None, ROSTER: False, DIRECTION: None, CERTAINTY: None}
        if r[ABOUT] in ("y", "n"):
            about_n += 1
            about_ok += p[ABOUT] == (r[ABOUT] == "y")
        if r[ROSTER] in ("y", "n"):
            gold, pred = r[ROSTER] == "y", bool(p[ROSTER])
            if gold and pred:
                roster["tp"] += 1
            elif pred:
                roster["fp"] += 1
            elif gold:
                roster["fn"] += 1
            gold_leave = gold and r[DIRECTION] == "leaving"
            pred_leave = pred and p[DIRECTION] == "leaving"
            if gold_leave and pred_leave:
                leaving["tp"] += 1
            elif pred_leave:
                leaving["fp"] += 1
            elif gold_leave:
                leaving["fn"] += 1
            if gold:
                dir_n += 1
                dir_ok += p[DIRECTION] == r[DIRECTION]
                cert_n += 1
                cert_ok += p[CERTAINTY] == r[CERTAINTY]
    return {
        "rows": sum(1 for r in rows if is_labeled(r)),
        "invalid": invalid,
        "about_accuracy": about_ok / about_n if about_n else None,
        "about_ci95": wilson(about_ok, about_n),
        "roster": _prf(roster["tp"], roster["fp"], roster["fn"]),
        "direction_accuracy": dir_ok / dir_n if dir_n else None,
        "direction_ci95": wilson(dir_ok, dir_n),
        "certainty_accuracy": cert_ok / cert_n if cert_n else None,
        "certainty_ci95": wilson(cert_ok, cert_n),
        "leaving": _prf(leaving["tp"], leaving["fp"], leaving["fn"]),
    }
