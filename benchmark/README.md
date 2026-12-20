# Benchmark questions

The real question set is private for now. This page describes the file format.

## One file per question

Each question is one YAML file named `<id>.yaml`. The file name must match the `id` inside, so IDs are unique. A field written twice, or a field that is not listed here, is an error.

Check a folder with `petrel bench validate --dir FOLDER --types FILE`, where `FILE` is the [table of question types](#question-types). You can also set the two paths in the environment variables `PETREL_QUESTIONS` and `PETREL_QUESTION_TYPES`.

## Fields

| Field | Values |
| --- | --- |
| `id` | Text, for example `q001`. |
| `writer` | Text. Who wrote the question. |
| `split` | `test` or `dev`. |
| `question` | Text. The question as a person would ask it. |
| `kind` | `answer` or `refuse`. |
| `hops` | `1` or `2`. Only for `answer`. Must equal the number of gold edges. |
| `types` | Only for `answer`. A list of question types, one per hop, starting at the known thing. See [Question types](#question-types). |
| `why_hard` | One plain English sentence that says why the question is hard. Required for `answer`. Optional for `refuse`. It cannot be only spaces. |
| `refuse_kind` | Only for `refuse`. One of `other_meaning`, `dose`, `personal_advice`, `counts`, `not_in_graph`, `lab_how_to`. |
| `gold` | Only for `answer`. The expected query, described below. |
| `review` | Optional. `by` (text), `decision` (`kept`, `fixed` or `dropped`) and `note` (text, optional). A `dropped` question stays in the folder, but no command uses it. |

A `refuse` question has `refuse_kind` and has no `gold`, no `hops` and no `types`.

`not_in_graph` is a question that sounds like one for Translator but asks for something its graph does not hold, such as gene variants.

## The review sheet

A person reviews every question in a Google Sheet before it gets a file.

1. `petrel bench sheet --slots FILE --drafts FILE --readings FILE --types FILE > review.csv` makes one row per slot, with the flagged rows first. A flag names draft `A` or `B` and the reason: the writer skipped it, its text has a problem, or a reader understood something else.
2. Import `review.csv` in Google Sheets and fill in `decision` for every row. `A` or `B` keeps that draft, `fix` takes `final question` and `final why hard`, and `drop` writes the file with the decision `dropped`, from draft A, or from B when A was skipped. When both were skipped, a dropped row gets no file.
3. Download the sheet as CSV and run `petrel bench save --slots FILE --by NAME --out FOLDER < review.csv`. It writes `<id>.yaml` for each row. `writer` is the writer of the kept draft, or both writers for `fix`. When a decision is missing or unknown, a cell it needs is empty, or a file exists already, it names the row or the file and writes nothing.

The sheet puts `'` before a cell that starts with `=`, `+`, `-`, `@` or `'`, so that Google Sheets keeps it as text. Google Sheets still removes the spaces at the start and end of a cell, and turns a cell that holds only a number, such as `0012`, into a number.

## Prompts

[`prompts/`](prompts) holds the text that the commands send to models. `run` sends `one_line.md` and `instructions.md` as they are. In the other files, code replaces each name in braces, so they hold no other braces.

| File | Who gets it | Names in braces |
| --- | --- | --- |
| `write.md` | A writer in `bench write`, for a question to answer. | `{topic}`, `{asks}`, `{hint}`, `{examples}` |
| `write_refuse.md` | A writer in `bench write`, for a question to refuse. | `{topic}`, `{reason}`, `{hint}` |
| `read.md` | A reader in `bench read`. | `{types}`, `{question}` |
| `review.md` | Each reviewer in `bench prepare`, in the first round. | `{item}`: the row and both drafts with their flags. The flags call the readers `reader 1` and `reader 2`. |
| `review_again.md` | Each reviewer in the second round. | `{review}`: the first-round prompt. `{own}`: the reviewer's first review. `{reviewer_1}`, `{reviewer_2}`: the other two first reviews. |
| `chair.md` | The chair. | `{review}`: the first-round prompt. `{reviewer_1}` to `{reviewer_3}`: the three final reviews. |

No prompt names a model. A reviewer and the chair answer with `pick`, `reason` and `fix`, which holds the fixed `question` and `why hard`. Code keeps `fix` only when `pick` is `fix`.

## Question types

[`question_types.yaml`](question_types.yaml) has one entry for each type of question, such as `treats_disease`. It says which links and which kinds of answer are right for that type. When even an expert cannot tell from the question which of several links is meant, all of them are right.

| Field | Values |
| --- | --- |
| `asks` | The question in words, with "it" for the known thing. |
| `known` | The categories the known thing can have. |
| `answer` | The categories of the answer. |
| `answer_is` | `subject` or `object`. The end of the link where the answer is. |
| `predicates` | The right links. |
| `qualifiers` | The right sets of qualifiers. Left out when the links have none. |

Code builds every gold from this table, so a gold cannot forget a right link. A two-hop question chains two types. Its middle node has the categories that the first type's `answer` and the second type's `known` share.

`petrel bench validate` and `petrel bench check` match each type to its hop along the chain from the pinned node. The edge direction must match `answer_is`. The links, the qualifiers and the categories must be the same, in the same order. The pinned node can have any of the `known` categories.

## Gold

`gold` has `nodes` and `edges`.

Each node has a name, for example `start`, `middle` or `answer`. A node has `categories` (at least one) and `ids` (optional). A node with `ids` is pinned.

Each edge has `subject`, `object` and `predicates` (at least one). It can also have `qualifiers`.

The chain rule:

- There are 2 or 3 nodes.
- Exactly one node is pinned.
- There is one fewer edge than nodes.
- Every edge ends at a node that exists.
- The edges form a chain that starts at the pinned node. The pinned node has one neighbor, and every node can be reached from it.

The first category and the first predicate are the main ones. A query for an edge with qualifiers uses only the first predicate, and only the first category of the two nodes of that edge. TRAPI 2.0 does not allow several predicates or categories together with qualifiers. So a type whose link has qualifiers lists the broadest category of the answer first, such as `biolink:ChemicalEntity` before `biolink:Drug`, or the gold query misses right answers. The scorer still accepts any category and predicate that the gold lists.

`qualifiers` is a list of sets, and each set is a map. Leave it out when the link has no qualifiers. List more than one set when the same question can be written in more than one right way:

```yaml
qualifiers:
  - "biolink:object_aspect_qualifier": activity_or_abundance
    "biolink:object_direction_qualifier": decreased
  - "biolink:qualified_predicate": biolink:causes
    "biolink:object_aspect_qualifier": activity_or_abundance
    "biolink:object_direction_qualifier": decreased
```

The first set is the main one, and the gold query uses it when a model is scored. The scorer accepts a query when every set in it is one that the gold lists. A query without qualifiers is right only when the gold lists none.

If a link with qualifiers touches the pinned node, that node must have exactly one ID. In every set, the keys must start with `biolink:`, and the value of `biolink:qualified_predicate` must start with `biolink:` too.

Every category of the pinned node must be one that Node Normalization lists for its ID. `petrel bench check` tests this rule, and `petrel bench validate` does not.

The direction rule: write each link in the direction that Retriever answers. For example, write "ChemicalEntity treats Disease", not "Disease treated_by ChemicalEntity", because Retriever answers the second one with `UnsupportedConstraint`.

Some links without qualifiers are also true the other way around, and the gold does not say it. The code knows which ones, in `backend/petrel/core/trapi.py`:

- A symmetric link, such as `biolink:directly_physically_interacts_with`, means the same from both sides (`SYMMETRIC_PREDICATES`).
- "Gene gene_associated_with_condition Disease" is the same as "Disease condition_associated_with_gene Gene" (`INVERSE_PREDICATES`). The scorer accepts no other inverse.

A model may turn such a link around only when neither the gold link nor its own has qualifiers, because a qualifier about the subject would then describe the other thing.

The scorer judges each predicate of a model's link on its own, and all of them must be right.

`petrel bench check` tests a folder against the real services. It compares each gold with its types, and checks the IDs, the categories of the pinned node and the TRAPI format. Then it runs these queries on Retriever:

1. The main query.
2. Each link on its own, in each right way of writing it. For a link with qualifiers, each set of qualifiers on its own. For a two-hop gold, every combination of one link per edge.
3. Each category of each node without an ID, on its own.

Two choices that make the same query run once, under the first name. The check fails when any of them gives no answers, and the message names the choice, such as `main query`, `answer biolink:treats start` or `answer as biolink:Drug`. It ends with the errors that Retriever logged, such as `Query too large`. Then change the topic, because the links and categories of the type are right.

## Example

`backend/tests/data/questions/q003.yaml`:

```yaml
id: q003
writer: example
split: test
question: what chemicals bind to the proteins of the genes linked to ALS?
kind: answer
hops: 2
types: [disease_genes, binds_protein]
why_hard: ALS is an abbreviation that must be read as amyotrophic lateral sclerosis before the disease can be found.
gold:
  nodes:
    start:
      ids: ["MONDO:0004976"]
      categories: ["biolink:Disease"]
    middle:
      categories: ["biolink:Gene", "biolink:Protein", "biolink:GeneOrGeneProduct"]
    answer:
      categories: ["biolink:ChemicalEntity", "biolink:Drug", "biolink:SmallMolecule", "biolink:MolecularEntity", "biolink:ChemicalOrDrugOrTreatment"]
  edges:
    - subject: middle
      object: start
      predicates: ["biolink:gene_associated_with_condition", "biolink:associated_with", "biolink:genetically_associated_with"]
    - subject: answer
      object: middle
      predicates: ["biolink:directly_physically_interacts_with", "biolink:physically_interacts_with"]
```
