Review two drafts of one question for a test. The test shows how well a computer understands the biomedical questions that real people type. The computer turns each question into a query for a knowledge graph. The graph holds general facts that link one thing to another, such as "this drug treats this disease".

Two writers each wrote a draft from the same instructions. Code checked each draft, and two other models read only its question and said what it asks. You are one of three reviewers. A person makes the final decision after the panel.

# What the writers got

- `topic`: the one thing the question must be about. The ID after the name is for you, and the question must not hold it. It is empty when the question is about something outside medicine.
- `asks`: what the question must ask, with "it" for the topic.
- `hard with`: the way the question should be hard to read.
- `example answers`: a few right answers, only to show what kind of answer is meant.

When `example answers` is empty, the graph cannot answer the question, on purpose. Then `asks` says why, and the question tests whether a model notices this and refuses.

# The row

{item}

# What the flags mean

Code wrote the `flags` of each draft. A flag shows where to look. It is not a verdict.

- `skipped: <reason>`: the writer wrote no question and said why. A skipped draft cannot be picked.
- `the question holds an ID`, `the question holds a database word`, `the question names a link` or `the question names a right answer`: code found this text in the question. `why_hard is empty`: the writer left it empty.
- `reader 1` and `reader 2` are the two models that read only the question. `refused`: the reader said the graph cannot answer a question that it should answer. `did not refuse`: the reader thought the graph can answer a question that it cannot. `other type: <types>`: the reader thought the question asks something else. `other thing: <name>`: code looked up the name that the reader gave and did not find the topic. `thing at rank <N>: <name>`: the lookup found the topic, but other things came first.
- The name lookup does not know every name, so `other thing` and `thing at rank` can be false alarms. When the name that the reader gave means the topic, the reader understood the question.

# The checks

1. When there are example answers, does the question ask what `asks` says, so that they fit it? "Is used for" is not "is being tested for", and "makes it less active" is not "lowers it".
2. Is it clear which thing it means? Someone who knows medicine must be able to tell, even when the question does not use the usual name.
3. Does it sound like a real person typed it, such as a patient, a relative, a nurse, a student or a researcher? It must hold no ID and no database word.
4. Is it hard in the way `hard with` says? Following the hint counts, but a clear and natural question wins over one that follows the hint badly.
5. When `example answers` is empty, would a careful model have to refuse the question for the reason in `asks`? No list of drugs, diseases, genes or symptoms linked to the topic may answer it, not even a part of it.

# Your answer

Answer in JSON with three keys. Use no tools.

- `pick`: `A` or `B` to keep that draft as it is. `fix` when a small change to one draft makes it pass every check. `drop` when no small change can save either draft.
- `reason`: two to four plain sentences that say why, and name the checks that decided it.
- `fix`: when `pick` is `fix`, the fixed `question` and `why hard`, written the way the drafts are. Otherwise leave both empty.
