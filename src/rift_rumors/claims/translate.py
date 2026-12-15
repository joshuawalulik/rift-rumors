"""Literal English translations of Korean headlines, as a labeling aid.

Translated once and stored in data/labels/ (never committed: headlines carry
legal names). The labeler prints them under the original.

Caveat for the eval: the translator is a Claude model, from the same family as
the extractors being graded. A translation that interpreted a headline ("likely
to join" for 합류 유력) would quietly push your labels toward Claude's reading,
and Claude would then look better than it is. So the prompt asks for a literal
translation that keeps every hedge and marker, and the original stays on screen.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from rift_rumors.llm.client import LLMResult, complete

MODEL = "claude-sonnet-5-5"
SYSTEM = """\
Translate the Korean esports news headline into English, literally. Keep every \
hedge and marker as written: ? stays ?, 유력 is "likely", 관심 is "interest", \
협상 is "negotiating", [오피셜] is "[Official]", [단독] is "[Exclusive]". Romanize \
handles in quotes the way the player spells them ('제우스' → 'Zeus') and keep \
legal names as written in Hangul. Do not explain, summarize, or add anything. \
Reply with the translated headline only, on one line."""


def load(path: Path) -> dict[str, str]:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def translate_titles(
    rows: list[dict],
    path: Path,
    *,
    model: str = MODEL,
    on_result: Callable[[LLMResult], None] | None = None,
    workers: int = 4,
) -> int:
    """Translate every Korean title not already in `path`. Returns how many were added."""
    done = load(path)
    todo = {
        r["item_id"]: r["title"] for r in rows if r["lang"] == "ko" and r["item_id"] not in done
    }

    def one(title: str) -> LLMResult:
        return complete(title, model=model, system=SYSTEM, max_tokens=1024, effort="low")

    with ThreadPoolExecutor(max_workers=workers) as pool:
        for item_id, result in zip(todo, pool.map(one, todo.values()), strict=True):
            done[item_id] = result.text.strip().splitlines()[0] if result.text.strip() else ""
            if on_result:
                on_result(result)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(done, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)
    return len(todo)
