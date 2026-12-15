"""Lesson 03: claim schema, eval sampling and scoring, baselines, cached runs. No network."""

from rift_rumors.claims import run as runner
from rift_rumors.claims.prompt import PROMPT_VERSION, SYSTEM, user_message
from rift_rumors.claims.schema import Claim
from rift_rumors.evals import claim_labels as cl
from rift_rumors.llm import client


def _row(item, handle="Zyrex", title="Sources: Zyrex set to join Nova", **labels):
    base = {"row": "1", "split": "dev", "lang": "en", "match_kind": "player", "handle": handle,
            "team": "Team Aurora (2024 Team)", "matched": handle, "title": title,
            "about_player": "", "roster_news": "", "direction": "", "certainty": "", "notes": "",
            "year": "2025", "published": "2025-11-01", "outlet": "Sheep Esports",
            "item_id": item}  # fmt: skip
    return {**base, **labels}


def test_normalized_clears_fields_when_not_roster_news():
    c = Claim(about_player=False, roster_news=True, direction="leaving", certainty="reported",
              destination="Nova").normalized()  # fmt: skip
    assert (c.roster_news, c.direction, c.certainty, c.destination) == (
        False, "not_applicable", "not_applicable", "")  # fmt: skip


def test_schema_is_strict_for_structured_outputs():
    schema = Claim.model_json_schema()
    assert schema["additionalProperties"] is False
    assert set(schema["required"]) == set(Claim.model_fields)


def test_prompt_hides_disambiguators_and_has_no_eval_headlines():
    msg = user_message(_row("i1"))
    assert "Team Aurora" in msg and "(2024 Team)" not in msg
    assert len(PROMPT_VERSION) == 8 and "Zyrex" in SYSTEM  # examples use made-up players


def test_is_labeled_needs_direction_and_certainty_only_for_roster_news():
    assert cl.is_labeled(_row("i", about_player="n", roster_news="n"))
    assert not cl.is_labeled(_row("i", about_player="y", roster_news="y", direction="leaving"))


def test_score_counts_invalid_output_as_wrong():
    rows = [
        _row("a", about_player="y", roster_news="y", direction="leaving", certainty="reported"),
        _row("b", about_player="y", roster_news="n"),
        _row("c", about_player="y", roster_news="y", direction="staying", certainty="official"),
    ]
    preds = {
        ("a", "Zyrex"): {"about_player": True, "roster_news": True, "direction": "leaving",
                         "certainty": "speculative"},
        ("b", "Zyrex"): {"about_player": True, "roster_news": True, "direction": "leaving",
                         "certainty": "reported"},
        # ("c", ...) missing: the model produced no valid output
    }  # fmt: skip
    s = cl.score(rows, preds)
    assert s["invalid"] == 1
    assert (s["roster"]["tp"], s["roster"]["fp"], s["roster"]["fn"]) == (1, 1, 1)
    assert s["direction_accuracy"] == 0.5 and s["certainty_accuracy"] == 0.0
    assert (s["leaving"]["tp"], s["leaving"]["fp"]) == (1, 1)


def test_keyword_baseline():
    def kw(title):
        return runner.baseline("baseline:keywords", {"title": title})

    assert kw("'케리아' 재계약 발표").direction == "staying"
    assert kw("[오피셜] 한화생명, '제우스' 영입").certainty == "official"
    assert kw("Zyrex could join Nova, sources say").certainty == "speculative"
    assert kw("Zyrex wins MVP").roster_news is False


def test_runs_are_cached_per_model_and_prompt(tmp_path):
    conn = runner.connect(tmp_path / "c.db")
    rows = [_row("a"), _row("b")]
    assert runner.run(conn, rows, "baseline:keywords", log=lambda m: None)["ran"] == 2
    again = runner.run(conn, rows, "baseline:keywords", log=lambda m: None)
    assert again == {"cached": 2, "ran": 0, "invalid": 0}
    assert runner.predictions(conn, "baseline:keywords")[("a", "Zyrex")]["roster_news"] is True


def test_complete_structured_returns_none_for_invalid_json(monkeypatch):
    def fake(prompt, model, system, max_tokens, effort, json_schema=None, cache_system=False):
        assert json_schema["additionalProperties"] is False and cache_system
        return client.LLMResult("anthropic", model, model, '{"about_player": tr', 1, 1, 0, 0,
                                0.1, 0.0, "max_tokens", True)  # fmt: skip

    monkeypatch.setattr(client, "_complete_claude", fake)
    parsed, result = client.complete_structured(
        "x", model="claude-haiku-5-5", schema=Claim, cache_system=True
    )
    assert parsed is None and result.truncated


def test_label_flow_asks_direction_only_for_roster_news(tmp_path):
    path = tmp_path / "l.csv"
    cl.write_sample(path, [_row("a"), {**_row("b"), "row": "2"}])
    answers = iter(["y", "y", "l", "r", "", "n", ""])
    cl.label(path, ask=lambda prompt: next(answers))
    a, b = cl.load(path)
    assert (a["direction"], a["certainty"]) == ("leaving", "reported")
    assert (b["about_player"], b["roster_news"], b["direction"]) == ("n", "n", "")


def test_labeler_prints_translation_for_korean_rows(tmp_path, capsys):
    path = tmp_path / "l.csv"
    cl.write_sample(path, [_row("k", lang="ko", title="'제우스' 이적")])
    answers = iter(["q"])
    cl.label(path, ask=lambda prompt: next(answers), translations={"k": "'Zeus' transfer"})
    assert "EN: 'Zeus' transfer" in capsys.readouterr().out
