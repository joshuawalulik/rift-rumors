# Lesson 03: Claim extraction with LLMs, measured

**Goal:** turn each linked headline into a structured claim (is it roster news about this player, are they leaving or staying, and how sure is the report?), then measure how well each model does that against labels you make by hand.
**Ends with:** an eval set of 120 hand-labeled (headline, player) pairs, a scoreboard comparing Claude Haiku 5.5, Sonnet 5.5, Opus 5.5 and a local Llama 3.2 3B against two cheap baselines, and an answer to Lesson 02's open question: once headlines are *read* rather than just *matched*, does the LCK rumor signal point the right way?

> Status: tooling done, eval set drawn. **Waiting on labels** (§5). Results (§7) fill in after.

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
| `ollama:llama3.2:3b` | Local, free, ~10 s/row on an M2 | The "can I avoid the API?" row |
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

*Pending labels.* So far: both baselines have run on all 120 rows, the local model returned schema-valid JSON on 3 of 3 smoke-test rows, and the Claude runs are blocked on a rejected API key.

## 8. Exercises (after results)

1. **Error analysis.** For the best Claude model, list every dev row it got wrong. Is each error the model's fault, the prompt's (a rule it never stated), or the label's?
2. **One prompt change.** Fix the most common prompt-caused error, re-run on **dev**, and compare. Only then run **test** once.
3. **Effort.** Run Haiku at `--effort medium`. Does more thinking buy accuracy on a task this small? What does it cost?
4. **Reason first.** Add a short `reason` field before the answer fields for the 3B model. Does writing a reason first help a model with no built-in thinking?
