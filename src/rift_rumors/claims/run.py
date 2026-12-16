"""Run an extractor over (headline, player) rows and keep every answer.

Results go to `data/claims.db`, keyed by (model, effort, prompt version, headline,
player). Re-running is free: a row already answered with the same model, effort
and prompt is never sent again. Re-scoring after you relabel costs nothing. And a
reported number can always be traced to the exact outputs behind it.

Two baselines answer through the same interface, so the LLMs face the question
every eval should ask: **does this beat something cheap?**

- `baseline:every-mention`: every mention is roster news, leaving, reported. That's
  what Lesson 02's coverage numbers assumed.
- `baseline:keywords`: transfer words in the headline (sign, join, 이적, 재계약...).
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

from rift_rumors.claims.prompt import PROMPT_VERSION, SYSTEM, user_message
from rift_rumors.claims.schema import Claim
from rift_rumors.llm.client import OLLAMA_PREFIX, LLMResult, complete_structured

BASELINE_PREFIX = "baseline:"
SCHEMA = """
CREATE TABLE IF NOT EXISTS extractions (
    model          TEXT NOT NULL,
    effort         TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    item_id        TEXT NOT NULL,
    handle         TEXT NOT NULL,
    year           INTEGER NOT NULL,
    valid          INTEGER NOT NULL,  -- 0 = no valid output (refusal, bad JSON, cut off)
    about_player   INTEGER,
    roster_news    INTEGER,
    direction      TEXT,
    certainty      TEXT,
    destination    TEXT,
    served_model   TEXT,
    stop_reason    TEXT,
    input_tokens   INTEGER,
    output_tokens  INTEGER,
    cache_read     INTEGER,
    cache_write    INTEGER,
    cost_usd       REAL,
    latency_s      REAL,
    created_at     TEXT NOT NULL,
    PRIMARY KEY (model, effort, prompt_version, item_id, handle)
);
"""


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def version_for(model: str) -> str:
    return "rules-v1" if model.startswith(BASELINE_PREFIX) else PROMPT_VERSION


def effort_for(model: str, effort: str) -> str:
    """Effort only means something for Claude models; store '-' otherwise."""
    return "-" if model.startswith((BASELINE_PREFIX, OLLAMA_PREFIX)) else effort


# --- baselines -------------------------------------------------------------------

_MOVE = re.compile(
    r"\b(sign|signs|signed|join|joins|joined|leave|leaves|leaving|depart|transfer|"
    r"free agent|parts ways|part ways|released|retire|retires|retirement|roster|contract)\b"
    r"|이적|영입|결별|떠나|FA|합류|은퇴|방출|계약|로스터",
    re.IGNORECASE,
)
_STAY = re.compile(
    r"\b(re-sign|re-signs|re-signed|resign|extension|extends|extended|stay|stays|remain|remains)\b"
    r"|재계약|잔류|연장",
    re.IGNORECASE,
)
_OFFICIAL = re.compile(r"\b(official|officially|announce|announces|announced)\b|오피셜|공식", re.I)
_SPECULATIVE = re.compile(
    r"\b(could|might|rumou?r|rumou?red|interest|talks|linked|considering|candidate|eyeing)\b"
    r"|루머|관심|협상|후보|물망",
    re.IGNORECASE,
)


def baseline(model: str, row: dict) -> Claim:
    if model == "baseline:every-mention":
        return Claim(about_player=True, roster_news=True, direction="leaving",
                     certainty="reported", destination="")  # fmt: skip
    if model == "baseline:keywords":
        title = row["title"]
        stay, move = bool(_STAY.search(title)), bool(_MOVE.search(title))
        if not (stay or move):
            return Claim(about_player=True, roster_news=False, direction="not_applicable",
                         certainty="not_applicable", destination="")  # fmt: skip
        certainty = (
            "official" if _OFFICIAL.search(title)
            else "speculative" if _SPECULATIVE.search(title)
            else "reported"
        )  # fmt: skip
        return Claim(about_player=True, roster_news=True,
                     direction="staying" if stay else "leaving",
                     certainty=certainty, destination="")  # fmt: skip
    raise ValueError(f"unknown baseline {model!r}")


# --- running ---------------------------------------------------------------------


def extract_one(row: dict, model: str, effort: str) -> tuple[Claim | None, LLMResult | None]:
    if model.startswith(BASELINE_PREFIX):
        return baseline(model, row), None
    return complete_structured(
        user_message(row),
        model=model,
        schema=Claim,
        system=SYSTEM,
        max_tokens=4096,  # thinking tokens count against this; the JSON itself is ~60
        effort=effort,
        cache_system=True,
    )


def _store(conn, row, model, effort, claim: Claim | None, result: LLMResult | None) -> None:
    c = claim.normalized() if claim else None
    conn.execute(
        "INSERT OR REPLACE INTO extractions VALUES "
        "(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            model, effort_for(model, effort), version_for(model), row["item_id"], row["handle"],
            int(row["year"]), int(c is not None),
            None if c is None else int(c.about_player),
            None if c is None else int(c.roster_news),
            None if c is None else c.direction,
            None if c is None else c.certainty,
            None if c is None else c.destination,
            result.served_model if result else None,
            result.stop_reason if result else None,
            result.input_tokens if result else 0,
            result.output_tokens if result else 0,
            result.cache_read_tokens if result else 0,
            result.cache_write_tokens if result else 0,
            result.cost_usd if result else 0.0,
            result.latency_s if result else 0.0,
            datetime.now(UTC).isoformat(timespec="seconds"),
        ),
    )  # fmt: skip


def run(
    conn: sqlite3.Connection,
    rows: list[dict],
    model: str,
    *,
    effort: str = "low",
    workers: int = 4,
    on_result: Callable[[LLMResult], None] | None = None,
    log: Callable[[str], None] = print,
) -> dict[str, int]:
    """Extract every row not already stored for (model, effort, prompt version)."""
    eff, ver = effort_for(model, effort), version_for(model)
    done = {
        (r["item_id"], r["handle"])
        for r in conn.execute(
            "SELECT item_id, handle FROM extractions"
            " WHERE model=? AND effort=? AND prompt_version=?",
            (model, eff, ver),
        )
    }
    todo = [r for r in rows if (r["item_id"], r["handle"]) not in done]
    # Local models run one at a time (one GPU); the API handles a few in parallel.
    n_workers = 1 if model.startswith(OLLAMA_PREFIX) else workers
    stats = {"cached": len(rows) - len(todo), "ran": 0, "invalid": 0}
    with ThreadPoolExecutor(max_workers=n_workers) as pool:
        futures = [(row, pool.submit(extract_one, row, model, effort)) for row in todo]
        for row, future in futures:  # results are written from this thread only
            claim, result = future.result()
            _store(conn, row, model, effort, claim, result)
            conn.commit()
            if result and on_result:
                on_result(result)
            stats["ran"] += 1
            stats["invalid"] += claim is None
            if stats["ran"] % 20 == 0:
                log(f"  {stats['ran']}/{len(todo)}")
    return stats


def predictions(conn, model: str, effort: str = "low") -> dict[tuple[str, str], dict | None]:
    """{(item_id, handle): claim dict or None if invalid} for the current prompt version."""
    out = {}
    for r in conn.execute(
        "SELECT * FROM extractions WHERE model=? AND effort=? AND prompt_version=?",
        (model, effort_for(model, effort), version_for(model)),
    ):
        out[(r["item_id"], r["handle"])] = (
            None
            if not r["valid"]
            else {
                "about_player": bool(r["about_player"]),
                "roster_news": bool(r["roster_news"]),
                "direction": r["direction"],
                "certainty": r["certainty"],
            }
        )
    return out


def run_stats(conn, model: str, effort: str, keys: set[tuple[str, str]]) -> dict:
    """Cost and latency over the given rows."""
    rows = [
        r
        for r in conn.execute(
            "SELECT * FROM extractions WHERE model=? AND effort=? AND prompt_version=?",
            (model, effort_for(model, effort), version_for(model)),
        )
        if (r["item_id"], r["handle"]) in keys
    ]
    lat = sorted(r["latency_s"] for r in rows)
    return {
        "n": len(rows),
        "cost_usd": sum(r["cost_usd"] or 0 for r in rows),
        "median_latency_s": lat[len(lat) // 2] if lat else None,
        "output_tokens": sum(r["output_tokens"] or 0 for r in rows),
        "cache_read": sum(r["cache_read"] or 0 for r in rows),
    }
