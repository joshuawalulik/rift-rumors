"""Hand-label sampling and scoring (Lesson 02, exercise 1). No network."""

import csv

import pytest

from rift_rumors.data import db
from rift_rumors.evals import mention_labels as ml
from rift_rumors.rumors import store


@pytest.fixture
def dbs(tmp_path):
    gt = db.connect(tmp_path / "gt.db")
    gt.execute("INSERT INTO players (player, handle) VALUES ('Clear (Song Hyeon-min)', 'Clear')")
    rumors = store.connect(tmp_path / "r.db")
    for year in (2025, 2026):
        for kind in ml.KINDS:
            for i in range(4):
                item = f"{year}-{kind}-{i}"
                rumors.execute(
                    "INSERT INTO rumor_items VALUES (?,?,?,?,?,?,?,?,?)",
                    (item, "gnews", "Outlet", f"title {item}", None,
                     f"{year}-11-0{i + 1}T00:00:00+00:00", "T", "T", None),
                )  # fmt: skip
                rumors.execute(
                    "INSERT INTO rumor_mentions VALUES (?,?,?,?,?,?)",
                    (item, year, "Clear (Song Hyeon-min)", "Team Aurora", kind, "Clear"),
                )
    rumors.commit()
    return rumors, gt


def test_sample_is_reproducible_and_per_kind(dbs):
    rumors, gt = dbs
    a = ml.sample(rumors, gt, per_kind=3, seed=1)
    assert a == ml.sample(rumors, gt, per_kind=3, seed=1)
    assert a != ml.sample(rumors, gt, per_kind=3, seed=2)
    assert sorted(r["match_kind"] for r in a) == sorted(ml.KINDS * 3)
    assert [r["row"] for r in a] == list(range(1, 10))


def test_sample_uses_completed_years_and_no_page_names(dbs):
    rumors, gt = dbs
    rows = ml.sample(rumors, gt, per_kind=4)
    assert {r["year"] for r in rows} == {2025}  # 2026 is live and still growing
    assert {r["handle"] for r in rows} == {"Clear"}  # never "Clear (Song Hyeon-min)"
    assert all("(" not in str(v) for r in rows for v in r.values())


def test_sample_needs_enough_mentions(dbs):
    rumors, gt = dbs
    with pytest.raises(ValueError, match="only 4"):
        ml.sample(rumors, gt, per_kind=5)


def test_write_never_overwrites_labels(tmp_path, dbs):
    rumors, gt = dbs
    path = tmp_path / "labels.csv"
    ml.write_sample(path, ml.sample(rumors, gt, per_kind=1))
    with pytest.raises(FileExistsError):
        ml.write_sample(path, ml.sample(rumors, gt, per_kind=1))


def _labeled(path, labels):
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["row", "match_kind", ml.LABEL, ml.ROSTER])
        w.writeheader()
        for i, (kind, label, *roster) in enumerate(labels, 1):
            w.writerow({"row": i, "match_kind": kind, ml.LABEL: label, ml.ROSTER: "".join(roster)})
    return path


def _answers(*replies):
    it = iter(replies)
    return lambda _prompt: next(it)


@pytest.fixture
def sample_csv(tmp_path, dbs):
    rumors, gt = dbs
    path = tmp_path / "labels.csv"
    ml.write_sample(path, ml.sample(rumors, gt, per_kind=1))  # 3 rows
    return path


def test_label_saves_each_row_and_resumes(sample_csv):
    # row 1: yes + roster yes + note; row 2: typo, then no (roster auto-n), no note; then quit
    ml.label(sample_csv, ask=_answers("y", "y", "left T1", "yy", "n", "", "q"))
    rows = ml.load(sample_csv)
    assert [(r[ml.LABEL], r[ml.ROSTER], r["notes"]) for r in rows] == [
        ("y", "y", "left T1"),
        ("n", "n", ""),
        ("", "", ""),
    ]
    # resume: only row 3 is asked
    assert ml.label(sample_csv, ask=_answers("?", "n", "")) == 1
    assert ml.load(sample_csv)[2][ml.LABEL] == "?"


def test_label_skip_and_redo_from_row(sample_csv):
    ml.label(sample_csv, ask=_answers("s", "y", "n", "", "y", "y", ""))
    rows = ml.load(sample_csv)
    assert [r[ml.LABEL] for r in rows] == ["", "y", "y"]
    ml.label(sample_csv, ask=_answers("n", "", "q"), start_row=2)  # relabel row 2
    assert [r[ml.LABEL] for r in ml.load(sample_csv)] == ["", "n", "y"]


def test_load_adds_columns_missing_from_older_files(tmp_path):
    rows = ml.load(_labeled(tmp_path / "l.csv", [("player", "y")]))
    assert rows[0]["notes"] == "" and set(rows[0]) == set(ml.FIELDS)


def test_score_precision_ignores_unsure_and_blank(tmp_path):
    path = _labeled(tmp_path / "l.csv", [("player", "y", "y"), ("player", "Yes", "n"),
                                         ("player", "n", "n"), ("player", "?"), ("player", ""),
                                         ("player_ko", "y", "n")])  # fmt: skip
    s = ml.score(path)
    assert (s["player"]["yes"], s["player"]["no"]) == (2, 1)
    assert (s["player"]["unsure"], s["player"]["blank"]) == (1, 1)
    assert s["player"]["precision"] == pytest.approx(2 / 3)
    assert s["player"]["roster_share"] == 0.5  # of the 2 correct matches, 1 is roster news
    assert s["player_ko"]["precision"] == 1.0 and s["player_ko"]["roster_share"] == 0.0


def test_score_rejects_typos(tmp_path):
    with pytest.raises(ValueError, match="rows 2"):
        ml.score(_labeled(tmp_path / "l.csv", [("player", "y"), ("player", "yy")]))


def test_wilson_is_wide_for_ten_labels():
    lo, hi = ml.wilson(10, 10)
    assert hi == 1.0 and 0.69 < lo < 0.73  # 10/10 still only says "probably above 70%"
    assert ml.wilson(0, 0) == (0.0, 1.0)


def test_public_copy_has_labels_but_no_headlines(sample_csv, tmp_path):
    ml.label(sample_csv, ask=_answers("y", "y", "", "q"))
    public = tmp_path / "public" / "labels.csv"
    assert ml.export_public(sample_csv, public) == 3
    text = public.read_text()
    assert "title" not in text.splitlines()[0]
    assert all(r["title"] not in text for r in ml.load(sample_csv))
    assert ml.score(public) == ml.score(sample_csv)  # scoring needs no headlines
