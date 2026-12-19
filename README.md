# PETREL

**Plain English to TRAPI: Rigorous Evaluation of LLMs**

PETREL tests whether a cheap LLM, helped by a pipeline, can turn a plain-English biomedical question into a correct TRAPI query.

TRAPI is how software asks the NCATS Biomedical Data Translator a question. A TRAPI query is a small JSON graph of Biolink categories, links (predicates) and IDs (CURIEs) such as `MONDO:0041052`. Few researchers can write one by hand.

PETREL follows [PloverAI](https://github.com/Translator-CATRAX/PloverAI), a first prototype that answered questions in a web app. The code here is new.

## Research question

Can PETREL's pipeline make a cheap LLM good at turning hard, real-sounding questions into correct TRAPI queries?

**Hypothesis.** The pipeline matters more than the model. A cheap model inside the pipeline scores higher than a frontier model without it, even when the frontier model gets written instructions.

The pipeline is the code around the model, such as looking up IDs in Translator's services and checking the query before it is final. It is designed after the benchmark is frozen, using only 20 separate development questions, so the benchmark is not shaped to fit it.

## The benchmark

150 questions, written the way a person would really ask them. The set is private for now, so that no LLM trains on it.

- **120 answerable**, each with a correct query (the gold). About 80 need a one-hop query and about 40 need a two-hop query.
- **30 to refuse.** They use real biomedical words but no TRAPI query can answer them, such as "what's the most ibuprofen I can take in a day if I weigh 70 kg?"

Every answerable question is hard on purpose. It uses lay words, an abbreviation, a brand name, a misspelling, a direction that is only implied, a name with two meanings, or a personal story. Its file says why it is hard in one sentence.

### How a question gets in

1. One Claude model and one GPT model each write a draft of the question and its gold query. Claude Fable 5.2 and GPT-6.3 Astra write half of the questions, and Claude Opus 5.5 and GPT-6.2 Sol write the other half.
2. Code checks the gold: every ID is valid in Node Normalization, every link exists in Retriever's meta knowledge graph, `reasoner-validator` passes, and Retriever returns at least one result.
3. The two models that did not write the question read only the question, and each writes its own query or refuses. Code compares both with the gold.
4. A person reads every question, keeps the better draft and settles each disagreement.

## How a model is scored

Code marks every answer right or wrong. A query is right when both of these are true:

1. **It asks for the same thing as the gold.** Its IDs match after normalization, every link and category is one the gold allows, and every link points the right way.
2. **It works.** Retriever, the Translator service that looks facts up, accepts it and returns at least one answer. Code first swaps each ID for the one Translator prefers, and a query that asks for reasoned answers (`knowledge_type: inferred`) runs as a lookup.

A question to refuse is right only when the model refuses it.

A wrong query can still bring back the right answers, when the gold missed a valid choice. Code flags a wrong query for a person to read when at least half of its answers are also the gold's. The flag never changes the score.

## First runs

| Run | Models | Setup |
|---|---|---|
| 1 | cheap | One line: "Convert this question to a TRAPI query." |
| 2 | cheap | The one line plus written instructions. |
| 3 | frontier | One line. |
| 4 | frontier | The one line plus written instructions. |
| 5 | cheap | Inside the pipeline. |

Eight models from eight companies, called through OpenRouter in these exact versions, chosen on 2026-12-18. Each model answers each question 3 times, at the "low" thinking level.

| Frontier | Cheap |
|---|---|
| `google/gemini-4-carbon-20261110` | `openai/gpt-6-luna-20260922` |
| `x-ai/grok-4.7-20260916` | `anthropic/claude-haiku-5.5-20261007` |
| `moonshotai/kimi-k3.1-pro-20261023` | `deepseek/deepseek-v4.1-flash-20261214` |
| `z-ai/glm-5.4-20261202` | `qwen/qwen4-35b-a3b-20261203` |

None of them writes questions. GPT-6 Luna and Claude Haiku 5.5 come from the same companies as the writers, so their scores are also reported on the questions the other company wrote.

## Status

The question format, the gold checks and the scorer work now. The question set comes next.

## Develop

```bash
cd backend
uv sync
uv run pytest
uv run pytest -m live   # calls real services
uv run petrel --help
```

Check the format of a folder of question files with `bench validate`, and check its gold queries against the real services with `bench check`. [`benchmark/README.md`](benchmark/README.md) describes the files.

```bash
export PETREL_QUESTIONS=path/to/questions
uv run petrel bench validate
uv run petrel bench check
```

To score a model, write its answers to a JSON Lines file, one answer per line, and run this pipe. `annotate` checks each query, normalizes its IDs and runs it on Retriever, `score` compares it with the gold, and `summarize` counts the results. All three commands read the questions from `PETREL_QUESTIONS`.

```bash
uv run petrel annotate < answers.jsonl | uv run petrel score | uv run petrel summarize
```
