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

If a link with qualifiers touches the pinned node, that node must have exactly one ID. In every set, the keys must start with `biolink:`, and the value of `biolink:qualified_predicate` must start with `biolink:` too. Every category you list must fit the link, which means the meta graph has an edge for it with one of the predicates and one of the categories on the other side. The first category and the first predicate of a link with qualifiers must also form a meta graph edge.

Every category of the pinned node must be one that Node Normalization lists for its ID. `petrel bench check` tests this rule, and `petrel bench validate` does not.

The direction rule: gold edges point in the direction the meta knowledge graph lists. For example, write "ChemicalEntity treats Disease", not "Disease treated_by ChemicalEntity", because the Retriever answers the second one with `UnsupportedConstraint`. You always give this forward direction, except for symmetric links.

Some links are symmetric, such as `biolink:directly_physically_interacts_with`, and mean the same from both sides. The code knows which ones (`SYMMETRIC_PREDICATES` in `backend/petrel/core/trapi.py`), so the gold does not say it. A model may write a link the other way only when every predicate it uses is symmetric. The meta graph must list a symmetric link in at least one direction. Retriever answers some of these links in one direction only, so `petrel bench check` also runs a symmetric link without qualifiers turned around. Leave out a symmetric link that works in one direction only. An edge that lists a symmetric predicate cannot have a qualifier that starts with `biolink:subject_` or `biolink:object_`, because the subject and the object can swap.

`petrel bench check` tests a folder against the real services. It checks the IDs, the categories, the links in the meta graph, the TRAPI format and that the Retriever returns at least one result. It runs the gold query once for each set of qualifiers, and once more for each symmetric link turned around.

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
