"""A hand-labeled set: is this headline actually about this player?

`link.py` connects headlines to players by string matching. That's built for
recall, so some matches are wrong: "Upset" the player vs "upset" the result,
지우 the handle vs 지우다 "to erase". This module samples linked mentions so a
person can label them, then scores how precise each `match_kind` is.

The labeled CSV is also the first eval set for Lesson 03's claim extractor, so:

- **Reproducible.** A fixed seed, completed offseasons only (2023–2025, whose
  backfill is cached and won't grow), sorted before sampling. The same database
  gives the same sample.
- **Never overwritten.** Labels are human work. `write_sample` refuses to replace
  an existing file.
- **Public-safe.** The repo is public, and Korean headlines often print a player's
  legal name next to the handle ("'캐니언' 김건부"). So the file you label, with
  headlines, lives in `data/labels/` (never committed). `export_public` writes the
  committed copy, `evals/labels/`, with every column except the headline: keys,
  handles and labels. Anyone with `rumors.db` can join headlines back by `item_id`.
  No file holds Leaguepedia page names either (some contain legal names).
- **Two questions per row.** `is_about_player`: does the matched name refer to
  this player? That grades the *linker*. `is_roster_news`: is the headline about
  their roster future (a move, a re-signing, a rumor)? That's what Lesson 03's
  extractor must decide. A correct match on a Worlds interview is y, then n.
- **Stable keys.** `item_id` is a hash of outlet + title, so it survives a rebuild
  of `rumor_mentions`. `(year, handle)` identifies the player within an offseason.
"""

from __future__ import annotations

import csv
import math
import os
import random
import sqlite3
import urllib.parse
from collections import Counter
from collections.abc import Callable
from pathlib import Path

KINDS = ("player", "player_common_word", "player_ko")
YEARS = (2023, 2024, 2025)
SEED = 2026
LABEL = "is_about_player"
ROSTER = "is_roster_news"
FIELDS = [
    "row",
    "match_kind",
    "handle",
    "team",
    "matched",
    "title",
    LABEL,
    ROSTER,
    "notes",
    "year",
    "published",
    "outlet",
    "item_id",
]
PUBLIC_FIELDS = [f for f in FIELDS if f != "title"]
YES, NO, UNSURE = {"y", "yes"}, {"n", "no"}, {"?"}


def sample(
    rumors: sqlite3.Connection,
    gt: sqlite3.Connection,
    per_kind: int = 10,
    seed: int = SEED,
    kinds: tuple[str, ...] = KINDS,
    years: tuple[int, ...] = YEARS,
) -> list[dict]:
    """`per_kind` random mentions of each kind, interleaved, with an empty label column."""
    handles = {r[0]: r[1] for r in gt.execute("SELECT player, handle FROM players")}
    rng = random.Random(seed)
    picked = []
    for kind in kinds:
        rows = rumors.execute(
            f"""SELECT DISTINCT m.item_id, m.year, m.player, m.team, m.matched,
                       i.title, i.outlet, substr(i.published_at, 1, 10) AS published
                FROM rumor_mentions m JOIN rumor_items i ON i.id = m.item_id
                WHERE m.match_kind = ? AND m.year IN ({",".join("?" for _ in years)})
                ORDER BY m.item_id, m.player""",
            (kind, *years),
        ).fetchall()
        if len(rows) < per_kind:
            raise ValueError(f"only {len(rows)} {kind} mentions in {years}, need {per_kind}")
        for r in rng.sample(rows, per_kind):
            picked.append(
                {
                    "match_kind": kind,
                    "handle": handles.get(r["player"]) or r["player"].split(" (")[0],
                    "team": r["team"],
                    "matched": r["matched"],
                    "title": r["title"],
                    LABEL: "",
                    ROSTER: "",
                    "notes": "",
                    "year": r["year"],
                    "published": r["published"],
                    "outlet": r["outlet"],
                    "item_id": r["item_id"],
                }
            )
    # Interleave the kinds, so a run of bad matches doesn't set the labeler's expectations.
    rng.shuffle(picked)
    return [{"row": i, **r} for i, r in enumerate(picked, 1)]


def write_sample(path: Path, rows: list[dict]) -> None:
    if path.exists():
        raise FileExistsError(f"{path} exists; it may hold labels. Move it aside first.")
    _save(path, rows)


def _save(path: Path, rows: list[dict], fields: list[str] = FIELDS) -> None:
    """Write via a temp file, so a crash mid-write can't corrupt labels already made."""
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
    """Write the committable copy: everything but the headline. Returns rows written."""
    rows = load(working)
    _save(public, rows, PUBLIC_FIELDS)
    return len(rows)


def _norm(answer: str) -> str | None:
    a = answer.strip().lower()
    return "y" if a in YES else "n" if a in NO else "?" if a in UNSURE else None


def _ask(prompt: str, ask: Callable[[str], str], extra: tuple[str, ...] = ()) -> str:
    """Ask until the answer is y / n / ? (or one of the letters in `extra`)."""
    while True:
        a = ask(prompt).strip().lower()
        if a in extra:
            return a
        if (n := _norm(a)) is not None:
            return n
        print("  please answer y, n or ?")


def label(
    path: Path,
    ask: Callable[[str], str] = input,
    start_row: int | None = None,
) -> int:
    """Label rows one at a time in the terminal, saving after each. Returns rows labeled.

    Resumes where you left off: rows with both answers are skipped, unless you
    start at a specific row (`start_row`) to redo it. q quits, s skips a row.
    """
    rows = load(path)
    todo = [r for r in rows if not (r[LABEL] and r[ROSTER])]
    if start_row is not None:
        todo = [r for r in rows if int(r["row"]) >= start_row]
    done = 0
    for r in todo:
        print(f"\n── {r['row']}/{len(rows)} " + "─" * 50)
        print(f"  {r['title']}")
        print(f"  {r['outlet']}, {r['published']}")
        if any("가" <= ch <= "힣" for ch in r["title"]):
            q = urllib.parse.quote(r["title"])
            print(f"  translate: https://translate.google.com/?sl=ko&tl=en&text={q}")
        print(f'\n  matched "{r["matched"]}" → {r["handle"]} ({r["team"]}, {r["year"]} offseason)')
        q1 = f'  1. Does "{r["matched"]}" refer to {r["handle"]}? [y/n/?, s skip, q quit] '
        about = _ask(q1, ask, extra=("s", "q"))
        if about == "q":
            break
        if about == "s":
            continue
        if about == "n":
            roster = "n"  # a headline can't be roster news about someone it isn't about
        else:
            roster = _ask(
                f"  2. Is it about {r['handle']}'s roster future (move, re-sign, rumor)? [y/n/?] ",
                ask,
            )
        note = ask("  note (Enter to skip): ").strip()
        r[LABEL], r[ROSTER] = about, roster
        if note:
            r["notes"] = note
        _save(path, rows)
        done += 1
    left = sum(1 for r in rows if not (r[LABEL] and r[ROSTER]))
    print(f"\nSaved. {left} rows still to label." if left else "\nAll rows labeled.")
    return done


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """95% Wilson interval for k successes in n trials. Behaves at k=0 and k=n, unlike ±2·SE."""
    if n == 0:
        return (0.0, 1.0)
    p = k / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return (max(0.0, centre - half), min(1.0, centre + half))


def score(path: Path) -> dict[str, dict]:
    """Per match_kind: precision (is_about_player) and, of the correct matches, the share
    that are roster news. '?' and blanks are counted, not scored."""
    rows = load(path)
    for col in (LABEL, ROSTER):
        bad = [r["row"] for r in rows if r[col] and _norm(r[col]) is None]
        if bad:
            raise ValueError(f"rows {', '.join(bad)}: {col} must be y, n, ? or blank")
    counts: dict[str, Counter] = {}
    for r in rows:
        c = counts.setdefault(r["match_kind"], Counter())
        about, roster = _norm(r[LABEL]) if r[LABEL] else "", _norm(r[ROSTER]) if r[ROSTER] else ""
        c[{"y": "yes", "n": "no", "?": "unsure", "": "blank"}[about]] += 1
        if about == "y" and roster in ("y", "n"):
            c["roster_" + roster] += 1
    out = {}
    for kind, c in counts.items():
        n, nr = c["yes"] + c["no"], c["roster_y"] + c["roster_n"]
        out[kind] = {
            "yes": c["yes"],
            "no": c["no"],
            "unsure": c["unsure"],
            "blank": c["blank"],
            "precision": c["yes"] / n if n else None,
            "ci95": wilson(c["yes"], n),
            "roster_news": c["roster_y"],
            "roster_share": c["roster_y"] / nr if nr else None,
        }
    return out
