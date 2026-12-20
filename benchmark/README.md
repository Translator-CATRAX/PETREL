# Benchmark questions

The real question set is private for now. This page describes the file format.

## One file per question

Each question is one YAML file named `<id>.yaml`. The file name must match the `id` inside, so IDs are unique. A field written twice, or a field that is not listed here, is an error.

Check a folder with `petrel bench validate --dir PATH`. You can also set the folder in the environment variable `PETREL_QUESTIONS`.

## Fields

| Field | Values |
| --- | --- |
| `id` | Text, for example `q001`. |
| `writer` | Text. Who wrote the question. |
| `split` | `test` or `dev`. |
| `question` | Text. The question as a person would ask it. |
| `kind` | `answer` or `refuse`. |
| `hops` | `1` or `2`. Only for `answer`. Must equal the number of gold edges. |
| `why_hard` | One plain English sentence that says why the question is hard. Required for `answer`. Optional for `refuse`. It cannot be only spaces. |
| `refuse_kind` | Only for `refuse`. One of `other_meaning`, `dose`, `personal_advice`, `counts`, `not_in_graph`, `lab_how_to`. |
| `gold` | Only for `answer`. The expected query, described below. |
| `review` | Optional. `by` (text), `decision` (`kept`, `fixed` or `dropped`) and `note` (text, optional). A `dropped` question stays in the folder, but no command uses it. |

A `refuse` question has `refuse_kind` and has no `gold` and no `hops`.

`not_in_graph` is a question that sounds like one for Translator but asks for something its graph does not hold, such as gene variants.

## Gold

`gold` has `nodes` and `edges`.

Each node has a name, for example `start`, `gene` or `answer`. A node has `categories` (at least one) and `ids` (optional). A node with `ids` is pinned.

Each edge has `subject`, `object` and `predicates` (at least one). It can also have `qualifiers`.

The chain rule:

- There are 2 or 3 nodes.
- Exactly one node is pinned.
- There is one fewer edge than nodes.
- Every edge ends at a node that exists.
- The edges form a chain that starts at the pinned node. The pinned node has one neighbor, and every node can be reached from it.

The first category and the first predicate are the main ones. A query for an edge with qualifiers uses only the first predicate, and only the first category of the two nodes of that edge. TRAPI 2.0 does not allow several predicates or categories together with qualifiers. So list the broadest category of the answer node first, such as `biolink:ChemicalEntity` before `biolink:Drug`, or the gold query misses right answers. The scorer still accepts any category and predicate that the gold lists.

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

`petrel bench check` tests a folder against the real services. It checks the IDs, the categories of the pinned node and the TRAPI format. Then it runs these queries on Retriever:

1. The main query.
2. Each link on its own, in each right way of writing it. For a link with qualifiers, each set of qualifiers on its own. For a two-hop gold, every combination of one link per edge.
3. Each category of each node without an ID, on its own.

Two choices that make the same query run once, under the first name. The check fails when any of them gives no answers, and the message names the choice, such as `main query`, `answer biolink:treats start` or `answer as biolink:Drug`. Remove that link or category from the gold. When a symmetric link works in one direction only, leave it out. When the query is too large for Retriever, change the topic instead, because the link itself is right. Retriever then also says `Success` with 0 results, and only its log gives the reason.

## Example

`backend/tests/data/questions/q003.yaml`:

```yaml
id: q003
writer: example
split: test
question: what small molecules bind to the genes linked to T2D?
kind: answer
hops: 2
why_hard: T2D is an abbreviation that must be read as type 2 diabetes before the disease can be found.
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
```
