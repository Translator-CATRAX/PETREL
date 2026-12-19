# Benchmark questions

The real question set is private for now. This page describes the file format.

## One file per question

Each question is one YAML file named `<id>.yaml`. The file name must match the `id` inside, so IDs are unique. A field written twice, or a field that is not listed here, is an error.

Check a folder with `ploverai bench validate --dir PATH`. You can also set the folder in the environment variable `PLOVERAI_QUESTIONS`.

## Fields

| Field | Values |
| --- | --- |
| `id` | Text, for example `q001`. |
| `writer` | Text. Who wrote the question. |
| `split` | `test` or `dev`. |
| `question` | Text. The question as a person would ask it. |
| `kind` | `answer` or `refuse`. |
| `hops` | `1` or `2`. Only for `answer`. Must equal the number of gold edges. |
| `hard` | A list of tags. At least one for `answer`. Allowed tags: `lay_words`, `abbreviation`, `brand_name`, `misspelling`, `implied_direction`, `two_meanings`, `personal_story`. |
| `refuse_kind` | Only for `refuse`. One of `other_meaning`, `dose`, `personal_advice`, `counts`, `money_and_history`, `lab_how_to`. |
| `gold` | Only for `answer`. The expected query, described below. |
| `review` | Optional. `by` (text), `decision` (`kept`, `fixed` or `dropped`) and `note` (text, optional). |

A `refuse` question has `refuse_kind` and has no `gold` and no `hops`.

## Gold

`gold` has `nodes` and `edges`.

Each node has a name, for example `start`, `gene` or `answer`. A node has `categories` (at least one) and `ids` (optional). A node with `ids` is pinned.

Each edge has `subject`, `object` and `predicates` (at least one). It can also have `qualifiers` and `either_direction`.

The chain rule:

- There are 2 or 3 nodes.
- Exactly one node is pinned.
- There is one fewer edge than nodes.
- Every edge ends at a node that exists.
- The edges form a chain that starts at the pinned node. The pinned node has one neighbor, and every node can be reached from it.

The first category and the first predicate are the main ones. A query for an edge with qualifiers uses only the first predicate, and only the first category of the two nodes of that edge. TRAPI 2.0 does not allow several predicates or categories together with qualifiers. The scorer still accepts any category and predicate that the gold lists.

If a link with qualifiers touches the pinned node, that node must have exactly one ID. Qualifier keys must start with `biolink:`. The value of `biolink:qualified_predicate` must start with `biolink:` too. Every category you list must fit the link, which means the meta graph has an edge for it with one of the predicates and one of the categories on the other side. The first category and the first predicate of a link with qualifiers must also form a meta graph edge.

The direction rule: gold edges point in the direction the meta knowledge graph lists. For example, write "ChemicalEntity treats Disease", not "Disease treated_by ChemicalEntity", because the Retriever answers the second one with `UnsupportedConstraint`. A gold edge can allow both directions only with `either_direction: true`, for symmetric links such as `biolink:directly_physically_interacts_with`. An edge with `either_direction: true` cannot have a qualifier that starts with `biolink:subject_` or `biolink:object_`, because the subject and the object can swap.

## Example

`backend/tests/data/questions/q003.yaml`:

```yaml
id: q003
writer: example
split: test
question: what small molecules bind to the genes linked to T2D?
kind: answer
hops: 2
hard: [abbreviation]
gold:
  nodes:
    start:
      ids: ["MONDO:0005148"]
      categories: ["biolink:Disease"]
    gene:
      categories: ["biolink:Gene"]
    answer:
      categories: ["biolink:SmallMolecule", "biolink:ChemicalEntity"]
  edges:
    - subject: gene
      object: start
      predicates: ["biolink:gene_associated_with_condition"]
    - subject: answer
      object: gene
      predicates: ["biolink:directly_physically_interacts_with"]
      either_direction: true
```
