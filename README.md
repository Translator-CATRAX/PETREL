# PloverAI

PloverAI tests whether a cheap LLM, helped by a pipeline, can turn a plain-English biomedical question into a correct TRAPI query.

TRAPI is how software asks the NCATS Biomedical Data Translator a question. A TRAPI query is a small JSON graph of Biolink categories, links (predicates) and IDs (CURIEs) such as `MONDO:0041052`. Few researchers can write one by hand.

## What was here before

The first PloverAI was a web app. It turned a question into a TRAPI query, sent it to ARAX and explained the answers. Its code, its 110-question benchmark and its docs are in [`archive/`](archive), unchanged and no longer maintained. The new work starts from scratch and keeps none of its design choices.

## Research question

Can PloverAI's pipeline make a cheap LLM good at turning hard, real-sounding questions into correct TRAPI queries?

**Hypothesis.** The pipeline matters more than the model. A cheap model inside the pipeline scores higher than an expensive model without it, even when the expensive model gets written instructions.

The pipeline is the code around the model, such as looking up IDs in Translator's services and checking the query before it is final. It is designed after the benchmark is frozen, using only 20 separate development questions, so the benchmark is not shaped to fit it.

## The benchmark

150 questions, written the way a person would really ask them. The set is private for now, so that no LLM trains on it.

- **120 answerable**, each with a correct query (the gold). About 80 need a one-hop query and about 40 need a two-hop query.
- **30 to refuse.** They use real biomedical words but no TRAPI query can answer them, such as "what's the most ibuprofen I can take in a day if I weigh 70 kg?"

Every answerable question is hard on purpose. It uses lay words, an abbreviation, a brand name, a misspelling, a direction that is only implied, a name with two meanings, or a personal story.

### How a question gets in

1. Opus and Fable each write a draft of the question and its gold query.
2. Code checks the gold: every ID is valid in Node Normalization, every link exists in Retriever's meta knowledge graph, `reasoner-validator` passes, and Retriever returns at least one result.
3. Codex reads only the question and writes its own query, or refuses. Code compares it with the gold.
4. A person reads every question, keeps the better draft and settles each place where Codex and the gold disagree.

## How a model is scored

Code compares the model's query with the gold. No Translator service is needed for the score. A query is correct when its IDs match after normalization, every link and category is one the gold allows, and every link points the right way. A question to refuse is correct only when the model refuses it.

## First runs

| Run | Models | Setup |
|---|---|---|
| 1 | cheap | One line: "Convert this question to a TRAPI query." |
| 2 | cheap | The one line plus written instructions. |
| 3 | expensive | One line. |
| 4 | expensive | The one line plus written instructions. |
| 5 | cheap | Inside the pipeline. |

Cheap models: `gpt-6-luna`, `claude-haiku-5.5`, `deepseek-v4.1-flash-1017` and `gemini-3.1-flash-lite`. Expensive models: `gpt-6.2-sol`, `claude-opus-5.5` and `gemini-3.1-pro-preview`. Each model answers each question 3 times.

Opus also writes some of the questions, so its score is also reported on the questions it did not write.

## Status

The question format, the gold checks and the scorer work now. The question set comes next and stays private for now.

## Develop

```bash
cd backend
uv sync
uv run pytest
uv run pytest -m live   # calls real services
uv run ploverai --help
```

To score a model, write its answers to a JSON Lines file, one answer per line, and run this pipe. `annotate` checks each query and normalizes its IDs, `score` compares it with the gold, and `summarize` counts the results.

```bash
export PLOVERAI_QUESTIONS=path/to/questions
uv run ploverai annotate < answers.jsonl | uv run ploverai score | uv run ploverai summarize
```
