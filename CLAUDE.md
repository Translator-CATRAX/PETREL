# PETREL

A public benchmark that tests whether LLMs can turn plain-English biomedical questions into TRAPI queries. The code is in four packages: `core/` (Translator clients and TRAPI helpers, shared), `benchmark/` (the benchmark code, prompts and question types, and the `petrel` command), and `service/` and `mcp/` (empty until the pipeline is built). Question sets are private, in `PETREL-private/reviews/` next to this checkout.

## Checks

Run from the repo root, all must pass:

- `uv run ruff check`
- `uv run ruff format --check`
- `uv run mypy core/petrel_core benchmark/petrel_bench service/petrel_service mcp/petrel_mcp`
- `uv run pytest -q`

## Privacy

- No question, topic, gold query or ID from a private set goes into the repo, a test, a doc, a commit or an agent prompt. Examples use only TP53 `NCBIGene:7157`, BRCA1 `NCBIGene:672`, ibuprofen `CHEBI:5855` and ALS `MONDO:0004976`.
- Never open `.env` or the folder of `PETREL_CODEX_HOME`.
- You may read `PETREL-private/docs/` (papers, decisions and plans). You may run `petrel` commands on a set in `PETREL-private/reviews/` and read their output. Open a file inside a set only when the person asks for that file, and open nothing else in `PETREL-private/`. Never copy anything from `PETREL-private/` into the repo, a test, a commit or a prompt.

## Question sets

To make, continue, review or check a set of questions, read `.claude/skills/question-sets/SKILL.md` first.
