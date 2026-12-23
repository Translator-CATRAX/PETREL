# PETREL

**Plain English to TRAPI: Rigorous Evaluation of LLMs**

PETREL tests whether a cheap LLM, helped by a pipeline, can turn a plain-English biomedical question into a correct TRAPI query.

TRAPI is how software asks the NCATS Biomedical Data Translator a question. A TRAPI query is a small JSON graph of Biolink categories, links (predicates) and IDs (CURIEs) such as `MONDO:0041052`. Few researchers can write one by hand.

PETREL follows [PloverAI](https://github.com/Translator-CATRAX/PloverAI), a first prototype that answered questions in a web app. The code here is new.

## Research questions

1. Can PETREL's pipeline make a cheap LLM good at turning hard, real-sounding questions into correct TRAPI queries?
2. On the 120 answerable questions, do low-cost LLMs with the PETREL pipeline write correct TRAPI 2.0 queries more often than frontier LLMs with written instructions alone, at a lower cost per correct query?

In question 1, "good" means clearly better than the same cheap model without the pipeline. The main score counts the 120 answerable questions, and the 30 questions to refuse get their own numbers.

**Hypothesis for question 2.** The pipeline matters more than the model. A cheap model inside the pipeline scores higher than a frontier model without it, even when the frontier model gets written instructions.

The pipeline is the code around the model, such as looking up IDs in Translator's services and checking the query before it is final. It is designed after the benchmark is frozen, using only 20 separate development questions, so the benchmark is not shaped to fit it.

## The benchmark

150 questions, written the way a person would really ask them. The set is private for now, so that no LLM trains on it.

- **120 answerable**, each with a correct query (the gold). About 80 need a one-hop query and about 40 need a two-hop query.
- **30 to refuse.** They use real biomedical words but no TRAPI query can answer them, such as "what's the most ibuprofen I can take in a day if I weigh 70 kg?"

Every answerable question is hard on purpose. It uses lay words, an abbreviation, a brand name, a misspelling, a direction that is only implied, a name with two meanings, or a personal story. Its file says why it is hard in one sentence.

### How a question gets in

1. Each question starts from a topic and one or two question types, or from a kind of question to refuse. Code builds the gold from the [table of question types](benchmark/question_types.yaml). One Claude model and one GPT model each write a draft of the question and one sentence on why it is hard. Claude Opus 5.6 and GPT-6.3 Astra write half of the questions, and Claude Opus 5.5 and GPT-6.2 Sol write the other half.
2. Code checks the gold: every ID is valid in Node Normalization, `reasoner-validator` passes, and Retriever returns at least one result for every link and every category the gold allows.
3. The two models that did not write the question read only the question. Each says what thing it is about and which question types it has, or refuses it. Code compares both readings with what the question was written for: the topic and the types, or a refusal.
4. A panel of three models that wrote neither draft reviews both drafts. Its models read each other's reviews and review again. Then a chair, a Claude model that wrote neither draft, recommends a pick: keep `A`, keep `B`, fix the text or drop the question.
5. A person reads every question and the panel's reviews, keeps the better draft and settles each disagreement.

## How a model is scored

Code marks every answer right or wrong. A query is right when both of these are true:

1. **It asks for the same thing as the gold.**
   - Its IDs match after normalization, and a gold with two IDs needs both.
   - Every link is one the gold allows and points the right way. A symmetric link without qualifiers, such as "interacts with", may point either way. One other link without qualifiers may be written from both sides: "gene `gene_associated_with_condition` disease" is the same as "disease `condition_associated_with_gene` gene".
   - A few links are right but stay out of the gold query, so they do not change the gold's answers. For "which drugs treat it?" the gold query asks for `treats`, and a query that asks for `applied_to_treat` is right too. Such a link only says that people took the drug for the condition, not that it helps.
   - The qualifiers of a link are one of the sets the gold lists. When the gold lists none, the query has none.
   - It adds no other filter, such as one on the source of a fact. A gold never has one.
   - The thing asked for, and the one in the middle of a two-hop query, have a category that the gold allows. The known thing, the one with the ID, can have any category when its ID is right. When its ID is wrong, it can have a category the gold allows or a category that Node Normalization lists for every ID you wrote.
2. **It works.** Retriever, the Translator service that looks facts up, accepts it and returns at least one answer. An extra key in the query is fine when Retriever accepts it. Code first swaps each ID for the one Translator prefers, and a query that asks for reasoned answers (`knowledge_type: inferred`) runs as a lookup.

A question to refuse is right only when the model refuses it.

A wrong query can still bring back the right answers, when the gold missed a valid choice. Code flags a wrong query for a person to read when at least half of its answers are also the gold's. It also flags a query that asks for the same thing as the gold but gets no answers. The flag never changes the score.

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
| `google/gemini-helium-20261218` | `openai/gpt-6-luna-20260922` |
| `x-ai/grok-4.7-20260916` | `anthropic/claude-haiku-5.5-20261007` |
| `moonshotai/kimi-k3.1-pro-20261023` | `deepseek/deepseek-v4.1-flash-20261214` |
| `z-ai/glm-5.4-20261202` | `qwen/qwen4-35b-a3b-20261203` |

None of them writes questions. GPT-6 Luna and Claude Haiku 5.5 come from the same companies as the writers, so their scores are also reported on the questions the other company wrote.

## Versions

- The graph: `translator_kg` 1.0.2, built with Babel 2026jul22.
- The Retriever copy: commit `27aeefdb3d88`, Gandalf v2.4.3.
- TRAPI 2.0.0 and Biolink 4.4.4.
- `reasoner-validator` 7.1.4.
- Node Normalization changes with each Babel build, so `annotate` saves its versions (`nodenorm`, `babel`, `biolink`) and the Retriever address in `services` on every answer. `score` stops when the answers have different Babel versions.

## Status

The question format, the gold checks, the scorer and the tools that prepare, review and check the questions work now. Next, these tools make the question set.

## Develop

What you need:

- Python 3.12 and uv.
- To make question sets: Claude Code and Codex logged in, as in [Logins](#logins).
- To run the models: an OpenRouter key in `OPENROUTER_API_KEY`.
- To score: a Retriever server.

The code is in four packages of one uv workspace:

- `core/`: the Translator clients and TRAPI helpers that the other packages share.
- `benchmark/`: the benchmark code, prompts and question types, and the `petrel` command.
- `service/` and `mcp/`: the FastAPI service and the MCP server, empty until the pipeline is built.

Run every command from the repo root:

```bash
uv sync --all-packages
uv run pytest
uv run pytest -m live   # calls real services
uv run petrel --help
```

Check a folder of question files with `bench validate --dir`, and check its gold queries against the real services with `bench check`. Both compare the golds with the table of question types, [`benchmark/question_types.yaml`](benchmark/question_types.yaml), which lists the right links for each type of question. [`benchmark/README.md`](benchmark/README.md) describes the files.

```bash
export PETREL_QUESTIONS=path/to/questions
uv run petrel bench validate --dir path/to/questions
uv run petrel bench check
```

`bench check` and `annotate` use Translator's CI Retriever, `https://retriever.ci.transltr.io`. To use another Retriever server, give its address with `--retriever` or in the environment variable `PETREL_RETRIEVER`:

```bash
uv run petrel bench check --retriever http://127.0.0.1:8000
```

### Make and review a question set

Three commands make a set of questions. A set is one folder under `PETREL-private/reviews/`, next to this checkout, and the folder name is the set name, such as `dev-10-dev`.

```bash
uv run petrel bench prepare ../PETREL-private/reviews/dev-10-dev --count 10 --split dev
uv run petrel bench review ../PETREL-private/reviews/dev-10-dev --by NAME
uv run petrel bench validate ../PETREL-private/reviews/dev-10-dev
```

To run `petrel` from any folder, install it once with `uv tool install --editable benchmark --python 3.12`, run from the repo folder. The `--python 3.12` keeps the tool on the same Python as the project. Undo it with `uv tool uninstall petrel-bench`. Write the paths in `.env`, such as `PETREL_GRAPH` and `PETREL_CODEX_HOME`, as absolute paths, because a relative path is read from the folder you run `petrel` in.

#### Settings

Every command reads the file `.env` in the repo folder, and a variable already in your shell wins. Set `PETREL_ENV_FILE` to read another file. Keep `.env` out of git and never paste it anywhere.

| Variable | What it is |
|---|---|
| `OPENROUTER_API_KEY` | Your OpenRouter key, for `run`. |
| `PETREL_CODEX_HOME` | The folder of the separate Codex login that `prepare` uses. |
| `PETREL_GRAPH` | The folder with the graph tables that `prepare` picks topics from. |
| `PETREL_RETRIEVER` | The Retriever address. The same as `--retriever`. |
| `PETREL_QUESTIONS` | The folder with the question files. The same as `--dir`. |
| `PETREL_QUESTION_TYPES`, `PETREL_PROMPTS` | Other table of question types or prompts folder. Both default to the files in `benchmark/`. |

The graph tables are Translator internal data. They are not in this repo and are never shared.

#### Logins

`prepare` runs on subscriptions, not on API keys. It runs the `claude` and `codex` command line tools, and they must be logged in:

- Claude Code, logged in with a Claude account that offers Opus 5.6, Opus 5.5 and Sonnet 5.5.
- Codex, logged in from the folder `PETREL_CODEX_HOME` with a ChatGPT account that offers GPT-6.3 Astra and GPT-6.2 Sol.

Make the separate Codex login once. Your own Codex settings would change the questions, so PETREL does not use them:

```bash
mkdir <folder>
CODEX_HOME=<folder> codex login
```

Then set `PETREL_CODEX_HOME` to that folder. API keys in your shell are not passed on to the tools: PETREL drops the `CLAUDE*`, `ANTHROPIC_*`, `OPENAI_API_KEY`, `CODEX_API_KEY` and `OPENAI_BASE_URL` variables.

#### Prepare

```bash
uv run petrel bench prepare ../PETREL-private/reviews/dev-10-dev --count 10 --split dev
```

`prepare` makes the set, and a person has not looked at it yet. It needs a Retriever server (`--retriever` or `PETREL_RETRIEVER`, by default the CI one) and does these steps:

1. It picks random topics from the graph tables in `PETREL_GRAPH`. That folder also holds the lists of topics to avoid, `used_ids.txt` and `used_text.txt`. It skips the topics of the other sets in the same parent folder, a topic whose ID is not the preferred ID in Node Normalization, and a chemical with 20 or more direct kinds in the graph, because that is usually a whole group. It prints `picked N random topics`.
2. The two writers of each question plan write a draft: `claude-opus-5-6` with `gpt-6.3-astra`, or `claude-opus-5-5` with `gpt-6.2-sol`.
3. The two models that did not write a draft read it. A reader sees only the question and says what it asks.
4. The panel reviews both drafts. Three models that wrote neither draft review each row twice, and a chair recommends a pick.

It makes up to 13 model calls for each question: 2 drafts, 4 reader checks and 7 panel calls. A skipped draft gets no reader checks.

It prints to stderr one line for each question plan in the writer and reader steps, such as `dev001: 2 drafts` and `dev001: 4 reader checks`, each flag a draft or a reading got, each row the panel reviewed, such as `dev001: A (A 3)`, and at the end a count such as `Prepared 10 rows, 0 were already done.`

`--count` and `--split` (`dev` or `test`) are needed for a new set, and are saved in `settings.json`.

- **A rerun continues.** Run the same command again after a stop, and it asks only for what is missing. A line cut in half by the stop is dropped and asked again.
- **A dropped row gets a new question.** When rows of the set are decided `drop`, `prepare` first makes a new question plan for each of them. The new plan has the same ID, the same question types or kind to refuse, and a new topic. The topic is never one of this set, of its dropped questions, of the other sets or of the avoid lists. It prints one line for each row, such as `dev099 was dropped, making a new dev099 (side_effects)`. Then the usual steps make the drafts, the reader checks and the panel review of the new plan, up to 13 model calls for each row. The old plan, drafts, reader checks and row are kept in `dropped-questions.jsonl`, and they leave the other files. Like the first pick, this needs `PETREL_GRAPH` and Retriever. When the set has unsaved review picks in `<set>.recovery.jsonl`, it stops before it changes any file: run `review` to restore or discard them and save, then run `prepare` again. It also stops before it changes any file when `<set>.xlsx` differs from `<set>.jsonl`, for example after you downloaded the Google Sheet over it: run `petrel bench validate` to keep the JSONL or the Sheet version of each row, then run `prepare` again. When no topic is left for a row, it stops before it changes any file and names the row and its question types.
- **A changed row without a decision stops it.** When a row of the JSONL no longer matches its question plan, drafts and reader checks, it stops and names the rows. A changed row that has a decision, for example after validate kept a Sheet version, stays as it is, and it names those rows.
- **A new set needs a new name.** A folder keeps its `--count` and `--split`. To make a set again from new topics, use a new folder name.
- **Keep the checkout as it is until the set is done.** Do not update the checkout or edit `benchmark/question_types.yaml` while a set is half prepared, because a changed table stops the rerun.
- While it runs, the folder holds `<set>.lock`, and a second command on the same set stops.

Each model runs from an empty temporary folder, with no saved session and no personal settings. Claude runs with no tools. Codex runs with web search, its connectors, the shell and memories turned off. A run that uses any tool is an error. A failed call, or one with no answer after 300 seconds, stops the command.

#### The set folder

For the set `dev-10-dev`, the folder holds:

| File | What it holds |
|---|---|
| `settings.json` | The count, the split, the seed and the first question number. |
| `question-plans.jsonl` | The question plans: for each question, the topic, the question types or the kind to refuse, a hint, three example answers and the two writers. |
| `drafts.jsonl` | The two drafts of each question. |
| `reader-checks.jsonl` | What each reader said a draft asks. |
| `dev-10-dev.jsonl` | The rows, with the panel's reviews and the decisions. This is the file to trust. |
| `dev-10-dev.xlsx` | A copy of the rows with colors, to open in Google Sheets. |
| `questions/` | One file, `<id>.yaml`, for each decided row. |
| `dropped-questions.jsonl` | The questions that were dropped and replaced, one line each: the time, and the old plan, drafts, reader checks and row. Only after `prepare` replaced a dropped row. |
| `dev-10-dev.recovery.jsonl` | The picks of a review that are not saved yet. Only during a review, or after one that stopped. |
| `dev-10-dev.lock` | Only while `prepare`, `review` or `validate` in a terminal runs. A command that was killed can leave it behind. |

The folder name is part of the file names. After a rename, every command stops and names the files, so rename the folder back.

#### Review

`bench review` shows the rows one at a time in the terminal, and you pick `A`, `B`, `fix` or `drop` with one key. Inside a set folder it uses that folder. In a folder that holds sets, it lists them with their progress and asks for a number. It asks `Your name` unless you give `--by`, and saves the name with each decision. With `--blind` it hides the panel's reviews of a row until you decide it. When the chair picked something else, the row stays on the screen, so you can read the reasons and pick again.

- `a`, `b` and `d` pick `A`, pick `B` and drop the row. `f` opens your editor (`$EDITOR`) to fix the text. `n` adds a note. `p` and `j` go to the previous and the next row. `q` ends the session.
- A dropped row is replaced. The next `prepare` on the set makes a new question with the same ID and question types in its place, and the new row is undecided. So after a review with drops, run `prepare` again and review the new rows. If anyone may have decided rows in the Google Sheet, first download it over `<set>.xlsx` and run `petrel bench validate`, then run `prepare`, then upload the new `<set>.xlsx`, because the old Sheet still shows the dropped question.
- A pick that cannot make a question file, such as `A` on a skipped draft, is refused at once with the reason. A drop is always accepted.
- Each pick is also written to `<set>.recovery.jsonl` at once, so a closed terminal loses nothing. When a recovery file is there at the start, it asks `Restore the unsaved picks from last time?`.
- At the end it asks `Save results?`. Yes, or Enter, writes `<set>.jsonl`, `<set>.xlsx` and `questions/`. No leaves them as they were.
- It stops before the first row when the set fails the checks of `validate`.

Keep a copy of each reviewed set folder in your private Google Drive. An agent that uses the question-sets skill offers to make the copy after a review, and it copies only the set folder, never the graph tables.

#### Validate

`bench validate` checks a set, in this order:

1. The structure: the JSONL can be read, no two rows share an ID, the two drafts of a row have different authors, a `fix` has its fixed text, each decision has a name, and the question plans match.
2. The differences, row by row, between the JSONL and the downloaded `<set>.xlsx`. For each differing row it shows the cells and suggests a version. Press `j` to keep the JSONL version or `s` to keep the Sheet version, Enter for the suggestion, or `q` to quit without writing. A Sheet version that is not allowed, for example a pick other than `A`, `B`, `fix` or `drop`, is refused for that row, and it says why.
3. It writes `<set>.jsonl`, `<set>.xlsx` and `questions/` from the versions you chose.

When the JSONL and `<set>.xlsx` match, it compares `questions/` with the decisions in the JSONL. It names each file that is missing, extra or different, and asks `Write questions/ again from the JSONL?`. Yes, or Enter, writes `questions/` again. No leaves it as it was.

Without a terminal it only reports and writes nothing. With no `SET`, it uses the current folder. `--dir` still checks a folder of question files, as below.

To bring in decisions made in Google Sheets: upload `<set>.xlsx` to Drive and open it as a Sheet. After the people have typed, download it as `.xlsx` over `<set>.xlsx` in the set folder, and run `bench validate`. Any other `.xlsx` in the set folder, such as a download saved under Google's name `PETREL | Review | <set>.xlsx` or a backup copy, stops validate with exit code 1 before it compares the files. Validate names the file: if it is the download, save it as `<set>.xlsx`, and if not, move it out of the folder. Files whose names start with `~$` or `.`, which Excel and macOS add, are ignored. Upload `<set>.xlsx` again only before anyone types, because it replaces the Sheet.

### Run a model

`run` sends every question of a split to one model through [OpenRouter](https://openrouter.ai) and prints one answer per line. Each call costs money. The key comes from the environment variable `OPENROUTER_API_KEY`.

```bash
uv run petrel run --model gpt-6-luna --prompt benchmark/prompts/one_line.md --repeat 1 --split dev \
  --max-cost 1 --done gpt-6-luna-one_line-1.jsonl >> gpt-6-luna-one_line-1.jsonl
```

Write one answers file for each model, set of prompt files and repeat, because `score` refuses a file that has the same question twice.

- `--model` is a short name from [`benchmark/models.yaml`](benchmark/models.yaml), which also has the exact version and the provider. Every call uses only that provider, with `data_collection: deny`, `zdr: true`, the "low" thinking level and at most 16,000 output tokens, thinking included.
- `--prompt` is a file with the text to put before the question. Give it again to add another file. The model sees only these texts and the question.
- `--repeat` is the number of this repeat: 1, 2 or 3.
- `--max-cost` stops the run before the next call when its calls have cost this many dollars.
- `--done` is a file with earlier answers. A question that has an answer there from the same model, prompt files and repeat is not asked again. So when a run stops, the same command goes on from there. Use `>>`, because `>` empties the file first. Only the names of the prompt files are compared, so give a prompt file a new name when you change its text.

A failed call stops the run. It is not tried again and not saved as an answer. Each answer also has `run`, with the model, the provider, the names of the prompt files, the repeat, the time, the tokens, the cost and the finish reason.

The query is the last JSON object in the reply that has a `query_graph` with nodes, also when it is inside another object. A finished reply without a query counts as a refusal, unless it has a key named `query_graph`, `nodes` or `edges`. Then the model tried to write a query and failed. A reply that is empty or was cut off has no query and is not a refusal.

### The answer file

To score a model, write its answers to a JSON Lines file, one JSON object per line:

```json
{"id": "q001", "refused": false, "query": {"message": {"query_graph": {"nodes": {"n0": {"ids": ["MONDO:0041052"], "categories": ["biolink:Disease"]}, "n1": {"categories": ["biolink:SmallMolecule"]}}, "edges": {"e0": {"subject": "n1", "object": "n0", "predicates": ["biolink:treats"]}}}}}, "raw": "Here is the query: ..."}
```

- `id` is the ID of the question.
- `refused` is required. It is `true` when the model refused and `false` when it did not.
- `query` is the TRAPI query. Leave it out when the model gave none.
- `raw` is the full text the model wrote. It is optional, and the score does not use it.

Write one file per model and repeat, because `score` refuses an ID that appears twice.

### Score the answers

```bash
uv run petrel annotate < answers.jsonl | uv run petrel score | uv run petrel summarize
```

All three commands read the questions from `PETREL_QUESTIONS`.

1. `annotate` checks each query, normalizes its IDs and runs it on Retriever. It sends the model's queries and the gold queries to Translator's CI Retriever, or to the server you choose.
2. `score` compares each query with the gold.
3. `summarize` counts the results. It counts the `test` questions unless you add `--split dev`. The main score is `answerable`, the one-hop and two-hop questions together. The `overlap` it prints compares the model's answers from Retriever with the gold's. It is the mean over all answerable questions, and a refused or invalid answer counts as 0.

`annotate` stops when Retriever is down or when a gold no longer works. The lines it has printed are complete and in order. So save them to a file, and run it again on the rest. For example, when 40 lines are done:

```bash
uv run petrel annotate < answers.jsonl > annotated.jsonl
tail -n +41 answers.jsonl | uv run petrel annotate >> annotated.jsonl
uv run petrel score < annotated.jsonl | uv run petrel summarize
```
