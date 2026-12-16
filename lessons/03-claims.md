# Lesson 03: Claim extraction with LLMs, measured

**Goal:** turn each linked headline into a structured claim (is it roster news about this player, are they leaving or staying, and how sure is the report?), then measure how well each model does that against labels you make by hand.
**Ends with:** an eval set of 120 hand-labeled (headline, player) pairs, a scoreboard comparing Claude Haiku 5.5, Sonnet 5.5, Opus 5.5 and a local Llama 3.2 3B against two cheap baselines, and an answer to Lesson 02's open question: once headlines are *read* rather than just *matched*, does the LCK rumor signal point the right way?

> Status: done. 120 rows labeled; every model run on test once. Results in §7.

```bash
uv run rift-rumors claims sample                 # draw the eval set (done: 30 dev, 90 test)
uv run rift-rumors claims label --split dev      # you: label the 30 dev rows (~10 min)
uv run rift-rumors claims run --model claude-haiku-5-5
uv run rift-rumors claims score --split dev
```

---

## 1. Why extraction, and why measure it

Lesson 02 ended with a warning: **a mention is not a rumor.** For LCK, players named in Korean headlines before Nov 10 left *less* often than players who weren't, because most of those headlines were Worlds coverage. String matching can't tell "'제우스' 영입" ("Zeus signed") from "'제우스' MVP". A language model can, but "an LLM read it" is not a result. **How often it's right** is a result, and that needs an answer key made by a person.

## 2. The output: a schema, not prose

Each (headline, player) pair gets a `Claim` ([claims/schema.py](../src/rift_rumors/claims/schema.py)):

| Field | Values | Question |
|---|---|---|
| `about_player` | true / false | Does the matched text refer to this player? |
| `roster_news` | true / false | Is it about their team for next season? |
| `direction` | leaving / staying / unclear | Relative to the team they ended the season on |
| `certainty` | official / reported / speculative | Announced, reported as happening, or speculation? |
| `destination` | text | Team they're said to join, if any |

Claude returns it through **structured outputs**: the request carries the JSON schema (`output_config.format`), and the API constrains generation to it, so the reply always parses. The local model gets the same schema through Ollama's `format` option. Small models can still produce wrong-but-valid JSON, so both are validated with Pydantic, and invalid output counts as **wrong**, not skipped.

**Why `certainty` matters (leakage again).** An *official* announcement before the prediction date means the player is already resolved, so they aren't predicted at all. An official announcement *after* it is the outcome itself. Only *reported* and *speculative* claims before the cutoff are honest features.

## 3. The prompt is the labeling guide

[claims/prompt.py](../src/rift_rumors/claims/prompt.py) spells out what counts as roster news, using the rules you settled on in Lesson 02's exercise 1 (completed moves count; benching and looks back at old offseasons don't; a passing mention is "no" for that player). If the prompt and the labels disagree about what counts, the eval measures the disagreement instead of the model.

- **Examples use made-up players.** Never put eval headlines in a prompt: the model would be graded on answers it was shown.
- **Versioned by hash.** Any edit to the prompt text gives a new `PROMPT_VERSION`, and stored results are keyed by it, so numbers from an old prompt never mix with a new one.
- **Cached.** The ~650-token system prompt is identical on every call, so it's marked for prompt caching: after the first call it's read from cache at about a tenth of the input price.

## 4. The eval set: dev and test

`claims sample` drew **120 pairs** from the finished 2023–2025 offseasons (seed 2027):

- **Half English, half Korean**, because Lesson 02's open question is about Korean headlines.
- **One player per headline**, so nothing counts twice.
- **No overlap with exercise 1's labels.**
- **30 dev, 90 test.** You may read dev rows and model outputs on them while improving the prompt. **Test is scored only to report the final number.** Tuning on the rows you report on makes a prompt look better than it is on new headlines. This is the same mistake as the temporal leakage in Lesson 01, applied to prompts.

As in Lesson 02, the file you label (with headlines) stays in `data/labels/`, since Korean headlines often print legal names. `evals/labels/claims_eval.csv` gets keys and labels only.

## 5. Labeling (your turn)

```bash
cd .worktrees/lesson03   # Lesson 03's working copy
uv run rift-rumors claims label --split dev    # then: --split test
```

Each row asks up to four questions. Korean rows print a literal English translation (from `claims translate`) and a Google Translate link. Answer **before** looking at any model's output for that row: seeing an answer first anchors you to it. `?` marks a row you genuinely can't decide (left out of that question's score), `s` skips, `q` quits. Progress saves after every row.

| Question | Rule of thumb |
|---|---|
| 1. Refers to this player? | "Life" inside "Hanwha Life" is no; a teammate's re-signing that names them in passing is a yes here, but a no on question 2 |
| 2. Their team next season? | Moves, re-signings, releases, FA, retirement, interviews about a move this offseason: yes. Matches, awards, benching, old offseasons: no |
| 3. Leaving / staying / unclear | Relative to the team shown. Re-sign or extension = staying |
| 4. Official / reported / speculative | `[오피셜]`, "announces", a completed "X joins Y" = official. "Sources:", "set to", `[단독]` = reported. "Interest", "talks", "linked", "could" = speculative |

**A caveat about the translations.** They come from Claude Sonnet 5.5, the same model family being graded. A translation that interprets a headline would quietly pull your labels toward Claude's reading, and Claude would then score better than it should. Two things limit this: the translation prompt asks for literal output that keeps every hedge and marker (`?`, 유력 "likely", `[오피셜]` "[Official]"), and the Korean original stays on screen. An independent translator, such as Google's Cloud Translation API, would remove the risk entirely; for 60 headlines it wasn't worth setting up another account.

## 6. What gets compared

| System | What it is | Why it's here |
|---|---|---|
| `baseline:every-mention` | Every mention is roster news, leaving, reported | What Lesson 02's coverage numbers implicitly assumed |
| `baseline:keywords` | Transfer words (sign, join, 이적, 재계약, 오피셜...) | A cheap rule an LLM has to beat to be worth paying for |
| `ollama:llama3.2:3b` | Local, free, ~6 s/row on this laptop | The "can I avoid the API?" row |
| `claude-haiku-5-5` | Cheapest Claude, built for bulk work | The likely production choice |
| `claude-sonnet-5-5`, `claude-opus-5-5` | Stronger, pricier | Does paying more buy accuracy here? |

The scoreboard (`claims score`) reports, per language:
- `about_player` accuracy;
- roster-news **precision and recall**;
- direction and certainty accuracy on true roster news;
- **leaving** precision and recall, the signal a prediction model will actually use;
- cost per 100 headlines;
- median latency.

## 7. Results

All runs at effort `low`, prompt `e736f7ce`. Every Claude reply was schema-valid (120/120 per model). "Fully right" means all four answers match the label. Brackets are 95% Wilson intervals.

### 7a. Dev: improving the prompt (30 rows)

The first pass on dev turned up as many **label** problems as model problems. All three Claude models called rows 5 and 26 roster news, and under the written rules they were: an article about Zeus's departure dispute, and a Faker interview about his extension. Relabeling those two lifted every model's precision without changing a single model output (Haiku 85% → 95%). Disagreement review is how an eval finds its own mistakes.

The one roster-news error all three models shared was a new-season interview with no move in the headline (row 1). The labels already said "no", but the prompt never stated that rule. Adding one sentence fixed it for Sonnet and Opus. Haiku still got it wrong, and changed its answers on two rows the rule doesn't touch: that's **run-to-run noise**, and it is why a one-row gain on 30 rows proves nothing.

| Prompt | Haiku fully right | Sonnet | Opus |
|---|---|---|---|
| `d1f7f2b2` (first) | 24/30 | 27/30 | 27/30 |
| `e736f7ce` (+ interview rule) | 23/30 | 29/30 | 28/30 |

### 7b. Test: the reported numbers (90 rows, scored once)

The test split was labeled after the prompt was frozen and scored once. Reviewing the disagreements afterwards found seven labels that contradicted the written rules: one slip (row 69, leaving labeled as staying), four official-vs-reported calls (`[단독]` scoops, "will play for", "X claims") and two offseason interviews/explainers labeled not roster news. Those were corrected, and **both versions are reported** below. The original labels are kept locally, and each corrected row is marked in `evals/labels/claims_eval.csv`. The prompt was **not** changed after test was scored.

| System | Fully right (original labels) | Fully right (after review) | Leaving precision | Leaving recall | $ per 100 headlines |
|---|---|---|---|---|---|
| Every mention counts | 9% | 14% [9–23] | 46% [36–56] | 100% [91–100] | 0 |
| Keyword rule | 42% | 44% [35–55] | 77% [63–87] | 83% [69–91] | 0 |
| Llama 3.2 3B (local) | 68% | 68% [58–77] | 100% [88–100] | 71% [56–82] | 0 (~6 s/row) |
| Haiku 5.5 | 81% | 87% [78–92] | 95% [84–99] | 95% [84–99] | 0.006 |
| Sonnet 5.5 | 89% | 94% [88–98] | 98% [87–100] | 95% [84–99] | 0.095 |
| Opus 5.5 | 90% | **97%** [91–99] | **100%** [91–100] | **98%** [87–100] | 0.20 |

Leaving precision and recall are after review. By language (after review): Opus 44/45 Korean, 43/45 English; Haiku 41/45 Korean, 37/45 English. `claims score --split test` prints the full table.

**What it means**

- **Mentions → claims fixes Lesson 02's signal.** Treating every mention as a rumor makes more than half of the "leaving" signals false (46% precision). Reading the headline lifts that to 95–100% while still catching 95–98% of real departures.
- **The local 3B model is cautious, not clever.** Every reply was valid JSON (the schema in Ollama's `format` guarantees that much), and when it says "leaving" it's right (29/29). But it misses 29% of real departures and gets certainty right only 67% of the time, for slower, free answers that lose to a Haiku run costing a few cents.
- **The cheap rule isn't enough.** Keywords get 77% leaving precision and almost never get certainty right (26%): "will join" and "has joined" share words but not meaning.
- **Haiku is the production choice.** It is within a few points of Opus on the leaving signal at about 1/35th of the price. Extracting all 786 of Lesson 02's linked player mentions costs about 5 cents with Haiku and about $1.60 with Opus.
- **Korean was not the hard part.** Korean headlines mark their certainty explicitly (`[오피셜]`, `[단독]`, `유력`), so they were easier, not harder.

**What the models still get wrong (test, after review)**

- *Missing rules.* A 12-month suspension (row 117) counts as leaving under your judgment; every model said "not roster news", because the prompt never mentions suspensions. Fixing that is a new prompt version, to be checked on fresh rows, not on this test set.
- *Certainty edges.* "Peanut leaving the pro scene in 2026" and "DRX chooses development centered on Rascal" split official/reported/speculative across models. These are hard for people too.
- *Occasional slips.* Sonnet called a `[Official]` transfer "unclear" (row 50).

**Caveats**

- 90 rows give wide intervals: the three Claude models are not separable at 95% on most metrics.
- One labeler (you). A second labeler on a subset would measure how much people disagree on these questions, which caps how well any model can score.
- The labels were made with Claude's literal translations on screen (§5). At least one was wrong: "Dplus Kia parts ways with coaching staff & Canna, Deft, Canyon" came back as "…parts ways with coaching staff, Kanavi?", dropping three players and inventing one. You caught it because the original stayed on screen. Machine translation as a labeling aid needs the source text beside it.
- Two of your notes point at rules the prompt lacks: suspensions (row 117) and military service (row 90) both count as leaving in your labels.
- The review step looked at model outputs. That's normal adjudication, but it can only move labels toward the models, so the "after review" numbers are an upper bound and the original ones a lower bound.

## 8. Exercises (after results)

1. **Error analysis.** For the best Claude model, list every dev row it got wrong. Is each error the model's fault, the prompt's (a rule it never stated), or the label's?
2. **One prompt change.** *(Done in §7a: the new-season interview rule.)* Next candidate: a rule for suspensions (row 117). Make it, re-run **dev**, then check it on rows that aren't in this test set.
3. **Effort.** Run Haiku at `--effort medium`. Does more thinking buy accuracy on a task this small? What does it cost?
4. **Reason first.** Add a short `reason` field before the answer fields for the 3B model. Does writing a reason first help a model with no built-in thinking?
