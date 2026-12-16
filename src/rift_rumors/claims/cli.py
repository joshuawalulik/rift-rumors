"""`rift-rumors claims ...`: Lesson 03's commands.

claims sample                      draw the eval set (120 headline-player pairs)
claims label [--split dev]         label it in the terminal, saving as you go
claims run --model M [--split S]   extract with a model or baseline (cached)
claims score [--split test]        compare every model that has run
claims export                      write the public copy (no headlines)
"""

from __future__ import annotations

import argparse
import sqlite3

BASELINES = ["baseline:every-mention", "baseline:keywords"]
EFFORTS = ["low", "medium", "high", "xhigh", "max"]


def add_parser(sub) -> None:
    claims = sub.add_parser("claims", help="Lesson 03: extract claims from headlines with LLMs")
    csub = claims.add_subparsers(dest="action", required=True)
    s = csub.add_parser("sample", help="draw the eval set")
    s.add_argument("--per-lang", type=int, default=60)
    s.add_argument("--dev-per-lang", type=int, default=15)
    csub.add_parser("translate", help="translate Korean headlines for the labeler")
    lab = csub.add_parser("label", help="label the eval set one row at a time")
    lab.add_argument("--split", choices=["dev", "test"])
    lab.add_argument("--row", type=int, help="start at this row, relabeling from there")
    r = csub.add_parser("run", help="extract claims for the eval set with one model")
    r.add_argument("--model", required=True, help="a Claude model, ollama:<name>, or baseline:*")
    r.add_argument("--effort", default="low", choices=EFFORTS)
    r.add_argument("--split", choices=["dev", "test"], help="default: both")
    r.add_argument("--limit", type=int, help="only the first N rows (smoke test)")
    sc = csub.add_parser("score", help="score every model that has run on the eval set")
    sc.add_argument("--split", choices=["dev", "test"], default="dev")
    csub.add_parser("export", help="write evals/labels/claims_eval.csv (no headlines)")


def handle(args: argparse.Namespace) -> None:
    from rift_rumors import config
    from rift_rumors.claims import run as runner
    from rift_rumors.evals import claim_labels as cl

    path = config.CLAIM_LABELS_CSV
    if args.action == "sample":
        from rift_rumors.evals import mention_labels as ml

        rumors = sqlite3.connect(config.RUMORS_DB)
        rumors.row_factory = sqlite3.Row
        gt = sqlite3.connect(config.GROUND_TRUTH_DB)
        exclude = set()
        if config.MENTION_LABELS_PUBLIC.exists():
            exclude = {r["item_id"] for r in ml.load(config.MENTION_LABELS_PUBLIC)}
        rows = cl.sample(rumors, gt, per_lang=args.per_lang,
                         dev_per_lang=args.dev_per_lang, exclude_items=exclude)  # fmt: skip
        cl.write_sample(path, rows)
        dev = sum(r["split"] == "dev" for r in rows)
        print(f"Wrote {len(rows)} rows ({dev} dev, {len(rows) - dev} test) to {path}")
        print("Label them with: uv run rift-rumors claims label --split dev")
        return
    if not path.exists():
        raise SystemExit(f"No eval set at {path}. Run: uv run rift-rumors claims sample")
    rows = cl.load(path)
    if args.action == "translate":
        from rift_rumors.claims import translate
        from rift_rumors.llm.ledger import Ledger

        ledger = Ledger(config.LEDGER_PATH)
        n = translate.translate_titles(
            rows, config.TITLE_TRANSLATIONS,
            on_result=lambda result: ledger.record("claims-translate", result),
        )  # fmt: skip
        print(f"Translated {n} headlines into {config.TITLE_TRANSLATIONS}")
    elif args.action == "label":
        from rift_rumors.claims import translate

        cl.label(path, split=args.split, start_row=args.row,
                 translations=translate.load(config.TITLE_TRANSLATIONS))  # fmt: skip
        print(f"Public copy updated: {cl.export_public(path, config.CLAIM_LABELS_PUBLIC)} rows")
    elif args.action == "export":
        print(f"Wrote {cl.export_public(path, config.CLAIM_LABELS_PUBLIC)} rows")
    elif args.action == "run":
        from rift_rumors.llm.ledger import Ledger

        todo = [r for r in rows if args.split is None or r["split"] == args.split]
        todo = todo[: args.limit] if args.limit else todo
        ledger = Ledger(config.LEDGER_PATH)
        conn = runner.connect(config.CLAIMS_DB)
        stats = runner.run(
            conn, todo, args.model, effort=args.effort,
            on_result=lambda result: ledger.record("claims-eval", result),
        )  # fmt: skip
        keys = {(r["item_id"], r["handle"]) for r in todo}
        cost = runner.run_stats(conn, args.model, args.effort, keys)
        print(f"{args.model}: {stats}; ${cost['cost_usd']:.4f} for {cost['n']} rows")
    elif args.action == "score":
        _print_scores(rows, args.split)


def _models_run(conn) -> list[tuple[str, str]]:
    from rift_rumors.claims import run as runner

    out = []
    for r in conn.execute("SELECT DISTINCT model, effort FROM extractions ORDER BY model, effort"):
        if conn.execute(
            "SELECT 1 FROM extractions WHERE model=? AND effort=? AND prompt_version=? LIMIT 1",
            (r["model"], r["effort"], runner.version_for(r["model"])),
        ).fetchone():
            out.append((r["model"], r["effort"]))
    return out


def _print_scores(rows: list[dict], split: str) -> None:
    from rift_rumors import config
    from rift_rumors.claims import run as runner
    from rift_rumors.claims.prompt import PROMPT_VERSION
    from rift_rumors.evals import claim_labels as cl

    scope = [r for r in rows if r["split"] == split]
    labeled = [r for r in scope if cl.is_labeled(r)]
    print(f"Split: {split}. {len(labeled)}/{len(scope)} rows labeled. Prompt {PROMPT_VERSION}.")
    if not labeled:
        print("Nothing to score yet: label first (uv run rift-rumors claims label).")
        return
    conn = runner.connect(config.CLAIMS_DB)
    keys = {(r["item_id"], r["handle"]) for r in labeled}

    def pct(x):
        return "   -" if x is None else f"{x:4.0%}"

    print(
        f"\n{'model':<28}{'eff':<7}{'n':>4}{'bad':>4}{'about':>7}{'rosterP':>8}{'rosterR':>8}"
        f"{'dir':>6}{'cert':>6}{'leaveP':>8}{'leaveR':>8}{'$/100':>8}{'p50 s':>7}"
    )
    for lang in ("all", "en", "ko"):
        subset = labeled if lang == "all" else [r for r in labeled if r["lang"] == lang]
        print(f"-- {lang} ({len(subset)} rows)")
        for model, effort in _models_run(conn):
            preds = runner.predictions(conn, model, effort)
            if not keys & preds.keys():
                continue
            s = cl.score(subset, preds)
            c = runner.run_stats(conn, model, effort, {(r["item_id"], r["handle"]) for r in subset})
            per100 = 100 * c["cost_usd"] / c["n"] if c["n"] else 0.0
            lat = "-" if not c["median_latency_s"] else f"{c['median_latency_s']:.1f}"
            print(
                f"{model:<28}{effort:<7}{s['rows']:>4}{s['invalid']:>4}"
                f"{pct(s['about_accuracy']):>7}{pct(s['roster']['precision']):>8}"
                f"{pct(s['roster']['recall']):>8}{pct(s['direction_accuracy']):>6}"
                f"{pct(s['certainty_accuracy']):>6}{pct(s['leaving']['precision']):>8}"
                f"{pct(s['leaving']['recall']):>8}{per100:>8.3f}{lat:>7}"
            )
