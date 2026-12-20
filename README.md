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

1. Each question starts from a topic and one or two question types, or from a kind of question to refuse. Code builds the gold from the [table of question types](benchmark/question_types.yaml). One Claude model and one GPT model each write a draft of the question and one sentence on why it is hard. Claude Fable 5.2 and GPT-6.3 Astra write half of the questions, and Claude Opus 5.5 and GPT-6.2 Sol write the other half.
2. Code checks the gold: every ID is valid in Node Normalization, `reasoner-validator` passes, and Retriever returns at least one result for every link and every category the gold allows.
3. The two models that did not write the question read only the question. Each says what thing it is about and which question types it has, or refuses it. Code compares both readings with what the question was written for: the topic and the types, or a refusal.
4. A panel of three models that wrote neither draft reviews both drafts. Its models read each other's reviews and review again. Then a chair, a Claude model that wrote neither draft, recommends a pick: keep `A`, keep `B`, fix the text or drop the question.
5. A person reads every question and the panel's reviews, keeps the better draft and settles each disagreement.

## How a model is scored

Code marks every answer right or wrong. A query is right when both of these are true:

1. **It asks for the same thing as the gold.**
   - Its IDs match after normalization, and a gold with two IDs needs both.
   - Every link is one the gold allows and points the right way. A symmetric link without qualifiers, such as "interacts with", may point either way. One other link without qualifiers may be written from both sides: "gene `gene_associated_with_condition` disease" is the same as "disease `condition_associated_with_gene` gene".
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

The question format, the gold checks, the scorer and the tools that write, read and review the questions work now. Next, these tools make the question set.

## Develop

What you need:

- Python 3.12 and uv.
- To write, read and review questions: Claude Code logged in with a Claude account that offers Fable 5.2, Opus 5.5 and Sonnet 5.5, and Codex logged in from `PETREL_CODEX_HOME` with a ChatGPT account that offers GPT-6.3 Astra and GPT-6.2 Sol. API keys in your shell are not passed on to them.
- To run the models: an OpenRouter key in `OPENROUTER_API_KEY`.
- To score: a Retriever server.

```bash
cd backend
uv sync
uv run pytest
uv run pytest -m live   # calls real services
uv run petrel --help
```

Check a folder of question files with `bench validate`, and check its gold queries against the real services with `bench check`. Both compare the golds with the table of question types, [`benchmark/question_types.yaml`](benchmark/question_types.yaml), which lists the right links for each type of question. [`benchmark/README.md`](benchmark/README.md) describes the files.

```bash
export PETREL_QUESTIONS=path/to/questions
export PETREL_QUESTION_TYPES=../benchmark/question_types.yaml
uv run petrel bench validate
uv run petrel bench check
```

`bench check` and `annotate` use Translator's CI Retriever, `https://retriever.ci.transltr.io`. To use another Retriever server, give its address with `--retriever` or in the environment variable `PETREL_RETRIEVER`:

```bash
uv run petrel bench check --retriever http://127.0.0.1:8000
```

### Write the questions

`bench write` asks the two writers of each slot for a draft of its question. `bench read` gives each draft to the two other writers, who say what it asks. Both commands run the `claude` and `codex` command line tools, which must be logged in.

```bash
export PETREL_QUESTION_TYPES=../benchmark/question_types.yaml
export PETREL_PROMPTS=../benchmark/prompts
export PETREL_CODEX_HOME=~/.codex-petrel
uv run petrel bench write --done drafts.jsonl < slots.jsonl >> drafts.jsonl
uv run petrel bench read --slots slots.jsonl --done readings.jsonl < drafts.jsonl >> readings.jsonl
```

- A slot is one JSON line with a topic, one or two question types (or a kind of question to refuse), a hint, three example answers and its two writers: `claude-fable-5-2` with `gpt-6.3-astra`, or `claude-opus-5-5` with `gpt-6.2-sol`.
- A writer gets `write.md` or `write_refuse.md` from the prompts folder, with the topic, the question type in words, the hint and the example answers. It answers with `question`, `why_hard` and `skip`, which says why nobody would ask this. `bench write` saves every draft, and prints to stderr when its question is empty, holds an ID, a database word, a link name or an example answer, or when `why_hard` is empty.
- A reader gets `read.md` with only the question and the list of question types. It answers with the thing the question is about and its types, or refuses. `bench read` adds the IDs that Name Resolution and Node Normalization give for the thing. It searches Name Resolution only in the category of the slot's topic, and for a gene or a protein only among human ones. It prints to stderr each way the reading differs from the slot: `refused`, `did not refuse`, `other thing: <name>` (Name Resolution does not know every ID, so a correct reading of such a topic is still flagged), `thing at rank <N>: <name>` (the topic is not the first hit for the name) or `other type: <types>`. A skipped draft is not read.
- Each model runs from an empty temporary folder, with no saved session and no personal settings. Claude runs with no tools. Codex runs with web search, its connectors, the shell and memories turned off, and logs in from `PETREL_CODEX_HOME` instead of your own Codex folder. Neither gets the `CLAUDE*`, `ANTHROPIC_*`, `OPENAI_API_KEY`, `CODEX_API_KEY` or `OPENAI_BASE_URL` variables of your shell, so each uses its own login. A run that uses any tool is an error.
- `--done` works as in `run`. A failed call, or one with no answer after 300 seconds, stops the command.

### Review questions

Each review set has its own folder under `PETREL-private/reviews/`, and the files in it are named after the folder. For the folder `pilot-10-dev`, `pilot-10-dev.jsonl` holds every row and is the file to trust, and `pilot-10-dev.xlsx` is a copy with colors to open in Google Sheets. Its `decision` column refuses any value other than `A`, `B`, `fix` or `drop`. `pilot-10-dev.recovery.jsonl` and `pilot-10-dev.lock` are there only during a review, or after one that stopped.

```bash
export PETREL_QUESTION_TYPES=../benchmark/question_types.yaml
export PETREL_PROMPTS=../benchmark/prompts
export PETREL_CODEX_HOME=~/.codex-petrel
review=../../PETREL-private/reviews/pilot-10-dev
uv run petrel bench prepare $review --slots slots.jsonl --drafts drafts.jsonl --readings readings.jsonl
uv run petrel bench review $review --by NAME
uv run petrel bench sync $review
uv run petrel bench validate $review
uv run petrel bench save $review --slots slots.jsonl --out questions
```

`bench prepare` makes a review folder from the slots, drafts and readings, and has a panel of models review each slot before a person does. Like `bench write`, it needs `PETREL_QUESTION_TYPES`, `PETREL_PROMPTS` and `PETREL_CODEX_HOME`.

- Each slot becomes one row with the slot's topic, what the question asks, the hint and the example answers, and the two drafts as `A` and `B`, each with its flags. Which draft goes on `A` depends only on the slot's ID, so it stays the same on every run, and `A` is not always the Claude draft.
- Three models that wrote neither draft review each row: the first two of Claude Opus 5.5, Fable 5.2 and Sonnet 5.5, and the first of GPT-6.2 Sol and GPT-6.3 Astra. Each gets `review.md`, which shows the row and the checks but no model names, and answers with `pick` (`A`, `B`, `fix` or `drop`), a `reason` and, for `fix`, the fixed text. In a second round each gets `review_again.md` with its own first review and the other two, and answers again. Then the first of Opus 5.5 and Fable 5.2 that wrote neither draft gets `chair.md` with the three final reviews and recommends a pick. Code counts the votes of the final picks. A control character in a reply becomes a space, because a spreadsheet cannot hold it.
- That is seven calls per row, through `claude` and `codex` as for `bench write`. The folder gets `<name>.jsonl`, written after each row, and `<name>.xlsx`, written at the end, where `<name>` is the name of the folder. A failed call stops the command, and that row is not written. Run the same command again to go on: a row that has a recommendation in the JSONL is kept and not asked again. It stops when the JSONL has rows that the slots do not make, and names them, so a smaller slots file never drops a row.
- It prints each row the panel reviewed to stderr with the chair's pick and the votes, such as `d001: A (A 3)`, and at the end a count, such as `Reviewed 8 items, 2 were already done.`
- While it runs, the folder holds `<name>.lock`, and a second `prepare` on the same folder stops. A closed terminal also removes the lock.

`bench review` shows the rows one at a time in the terminal, and you pick `A`, `B`, `fix` or `drop` with one key. `--by` is the name saved with each decision.

- It stops before the first row when the folder fails the checks of `bench validate`, or when `<name>.lock` shows that another command is using the folder. A recovery file does not stop it. When the decision columns differ, it says to run `bench sync` first. It holds the lock until it ends.
- Each row shows the context, `A` and `B` side by side, the three reviews of the panel and the recommendation of the chair. In a terminal narrower than 120 columns, `A` goes above `B`. Questions are bold and flags are yellow. `A`, `B`, `fix` and `drop` have the same colors as in the spreadsheet.
- It starts at the first row without a decision. To change a decision, go back to the row and decide again. When you decide the last row without a decision, it shows the counts, for example `10 decided: 6 A, 2 B, 1 fix, 1 drop`, and asks to save. When every row had a decision at the start, it says so with the counts, starts at the first row and goes on until you quit, so you can change several decisions.

| Key | What it does |
|---|---|
| `a`, `b`, `d` | Pick `A`, pick `B` or drop the row, then go to the next row without a decision, or to the next row when every row has one. |
| `f` | Open your editor (`$EDITOR`) with a `## question` line and a `## why hard` line, each followed by its text. The text comes from the recommendation's fix when it has one, else from `A`, or from `B` when `A` was skipped. When neither draft has a question, the text starts empty and counts as your own. Save and close to pick `fix` with that text. The decision keeps where the text came from (`chair`, `A`, `B` or `own`) and whether you changed it. If you close without saving, remove a `##` line or leave a text empty, nothing is decided. |
| `n` | Add a note to the row, or change it. It shows the current note first, and Enter on an empty line keeps it. A note on a row without a decision is saved only when you decide the row in the same session. |
| `p`, `j` | Go to the previous or the next row without deciding. |
| `q`, Ctrl-C | End the session. |

A control character in a note or in the editor's text becomes a space. Each pick and note is also written to `<name>.recovery.jsonl` at once, so a closed terminal loses nothing. At the end it asks "Save results?". Yes, or Enter, writes both files and deletes the recovery file. A failed write changes neither file. It also names the rows whose notes were not saved because they have no decision. No deletes the recovery file and leaves both files as they were. When a recovery file is there at the start, it asks "Restore the unsaved picks from last time?". Yes, or Enter, brings those picks back. No deletes them.

`bench validate` with a review folder checks that the JSONL can be read, that no two rows share an ID, that the two drafts of a row have different authors, that a `fix` has its fixed text and other picks have none, that each decision has a name, that no text holds a control character a spreadsheet cannot hold, that the spreadsheet has the same columns, each only once, and the same rows and text as the JSONL, and that no `<name>.recovery.jsonl` is left from a review that stopped. When all is well, it prints the number of rows and decisions. Otherwise it names each problem and exits with 1.

`bench sync` brings the decisions made in Google Sheets back into the JSONL. Download the sheet as `.xlsx` into the folder in place of `<name>.xlsx`, and run it. When others type in a shared sheet, keep this order: download the sheet and run `bench sync` first, then `bench review`, then upload `<name>.xlsx` to replace the sheet before anyone types again. A sheet that is older than the JSONL shows a decision made since then as removed.

- It holds the lock. It stops and copies nothing when `<name>.recovery.jsonl` holds unsaved picks (run `bench review` to restore or discard them), when the spreadsheet cannot be read, misses a row or a column of the JSONL, has one the JSONL does not, has a column twice, or has the rows in another order.
- It lists each difference by row and column. A difference in `decision`, `final question`, `final why hard`, `note` or `decided by` can be copied. A difference in any other column is marked `not copied, this text comes from the models`, and is never copied. The rows that already have a decision in the JSONL are listed last, under "These rows already have a decision in the JSONL, and the sheet would change or remove it:".
- Then it asks "Copy the new decisions into the JSONL?". No, or Enter, copies nothing and leaves both files as they were. When rows already have a decision, it then asks "Also change or remove these decisions?", or "Change or remove these decisions?" when there are no new ones. No, or Enter, keeps the JSONL's decision on those rows. When it copies anything, it writes the spreadsheet again from the JSONL, so both files match.
- A copied decision gets the time of the sync. A `fix` whose text is the recommendation's fix gets the source `chair`, also when the spaces or line breaks around a text differ, and other fixed text counts as the decider's own. A `fix` whose note or name changed but whose text did not keeps its source. To remove a decision, empty its `decision`, `final question`, `final why hard`, `note` and `decided by` cells.
- A decision without `decided by`, a pick other than `A`, `B`, `fix` or `drop`, a `fix` without its text, another pick with fixed text, or an empty `decision` with a filled note, name or fixed text stops it. It names the row and copies nothing.
- When the two files match, it says so and asks nothing. When only other columns differ, it lists them and asks "Write the spreadsheet again from the JSONL? The edits in these cells will be lost." Yes writes `<name>.xlsx` again from the JSONL, so both files match. No, or Enter, copies nothing and asks you to change those cells back in the sheet and download it again.

`bench save` writes one question file, `<id>.yaml`, for each row of a folder in which every row has a decision. `--slots` is the slots file the folder was made from.

- `A` or `B` keeps that draft. `fix` takes the fixed text. `drop` writes the file with the decision `dropped` and the text of draft `A`, or of `B` when `A` was skipped. When both drafts were skipped, the row gets no file, and it says so.
- `writer` is the author of the kept draft. For a `fix`, it is the chair's model when the text came from the chair, the author of the draft the text came from, or the decider when the text is their own. When the decider changed that text in the editor of `bench review`, ` edited by NAME` follows.
- `review` holds the name and the note of the decision.
- It holds the lock. It stops and writes nothing when `<name>.recovery.jsonl` holds unsaved picks, when the folder fails `bench validate`, when a row has no decision, when the writers, topic, hint or example answers of a row differ from its slot, when a text it needs is empty, or when a file exists already. Then it names the row or the file.

### Run a model

`run` sends every question of a split to one model through [OpenRouter](https://openrouter.ai) and prints one answer per line. Each call costs money. The key comes from the environment variable `OPENROUTER_API_KEY`.

```bash
uv run petrel run --model gpt-6-luna --prompt ../benchmark/prompts/one_line.md --repeat 1 --split dev \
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
