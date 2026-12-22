---
name: question-sets
description: Use when asked to make, continue, review or check a set of PETREL benchmark questions. Covers naming a set, running `petrel bench prepare`, and handing over to the person for `petrel bench review`.
---

# Question sets

A question set is one folder under `PETREL-private/reviews/`, next to the repo checkout. The README part "Make and review a question set" describes the commands and the files. Run commands from the repo root with `uv run`.

## Make or continue a set

1. **Name it** `<purpose>-<count>-<split>`, such as `dev-10-dev`. Ask the person when the purpose, count or split is not clear.
2. **Check if it exists.** If the folder is there, the same `prepare` command continues it and asks only for what is missing. A different count or split, or a redo from new topics, needs a new name. Never delete or edit the files of a set.
3. **Check the Retriever copy runs.** `prepare` uses `--retriever` or `PETREL_RETRIEVER`, by default the CI server. If the person uses a local copy, check that it answers. If it does not, tell the person and stop.
4. **Run** `uv run petrel bench prepare ../PETREL-private/reviews/<set> --count N --split dev|test`. A rerun needs only the folder. It makes up to 13 model calls for each question on the person's subscriptions: 2 drafts, 4 reader checks and 7 panel calls. Before a large set, tell the person the total, up to 13 times the count. A stopped run is safe to run again. Make one set at a time, and wait for `picked N random topics` before starting another.
5. **Report** what it printed: the number of random topics picked, the flags on drafts and readings, and the final count line. Do not copy a question, a topic, a gold or an ID into the report.
6. **Tell the person** to run `petrel bench review` on the set. A person decides every row, never an agent.
7. **Replace the dropped rows.** After the review, ask the person how many rows they dropped. When the last row is decided, the review prints the counts, as in `10 decided: 5 A, 3 B, 1 fix, 1 drop`. If they dropped any, tell them the next `prepare` makes a new question for each dropped row, up to 13 model calls each. If anyone may have decided rows in the Google Sheet, ask the person to download it over `<set>.xlsx` and run `petrel bench validate` first. When they agree, run the same `prepare` command again, report what it printed as in step 5, and tell the person to review the new rows. If they use a Google Sheet, tell them to upload the new `<set>.xlsx`, because the old Sheet still shows the dropped question.
8. **Back up the set.** After the person has reviewed it, offer to copy the set folder to their private Google Drive folder for PETREL, and copy it when they say yes. Ask the person for that folder if you do not know it. Copy only the files of the set folder, never the graph tables in `PETREL_GRAPH` or anything else outside the set folder.

`petrel bench validate <set>` checks a set. Without a terminal it only reports.

Upload `<set>.xlsx` to Drive only when the person asks. A Sheet that people edited comes back as a download over `<set>.xlsx`, and `validate` compares it.

## Privacy

- No question, topic, gold query or ID from a set goes into the repo, a test, a commit, a report or an agent prompt.
- The only example topics are the public ones: TP53 `NCBIGene:7157`, BRCA1 `NCBIGene:672`, ibuprofen `CHEBI:5855` and ALS `MONDO:0004976`.
- Never open `.env` or the folder of `PETREL_CODEX_HOME`.
- You may read `PETREL-private/docs/` (papers, decisions and plans). You may run `petrel` commands on a set in `PETREL-private/reviews/` and read their output. Open a file inside a set only when the person asks for that file, and open nothing else in `PETREL-private/`. Never copy anything from `PETREL-private/` into the repo, a test, a commit or a prompt.
- The graph tables in `PETREL_GRAPH` are internal data and are never shared.
