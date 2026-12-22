import json
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from reasoner_validator.biolink import get_biolink_model_toolkit
from ruamel.yaml import YAML
from typer.testing import CliRunner

from petrel_bench.cli import app
from petrel_bench.questions.checks import parse_retriever_result
from petrel_bench.questions.golds import gold_to_query
from petrel_bench.questions.question import load_questions
from petrel_bench.questions.question_types import load_question_types
from petrel_bench.sets.drafts import Draft, Reading, Slot
from petrel_bench.sets.panel import build_items, prepare
from petrel_bench.sets.review import ReviewFolder, read_items
from petrel_bench.sets.writers import ask_writer
from petrel_core.nameres import find_ids
from petrel_core.nodenorm import get_normalized_nodes, nodenorm_versions, preferred_ids
from petrel_core.retriever import RETRIEVER_URL, post_query
from petrel_core.trapi import BIOLINK_VERSION, INVERSE_PREDICATES, SYMMETRIC_PREDICATES
from petrel_core.validator import trapi_errors

QUESTIONS = Path(__file__).parent / "data" / "questions"
TYPES = Path(__file__).parents[2] / "benchmark" / "question_types.yaml"
PROMPTS = Path(__file__).parents[2] / "benchmark" / "prompts"
REVIEW_DATA = Path(__file__).parent / "data" / "review"
Q001 = load_questions(QUESTIONS)[0].gold

Q001_QUERY = {
    "message": {
        "query_graph": {
            "nodes": {
                "n0": {"ids": ["UMLS:C0032768"], "categories": ["biolink:Disease"]},
                "n1": {"categories": ["biolink:SmallMolecule"]},
            },
            "edges": {"e0": {"subject": "n1", "object": "n0", "predicates": ["biolink:treats"]}},
        }
    }
}
Q001_STRING_CATEGORY_QUERY = {
    "message": {
        "query_graph": {
            "nodes": {
                "n0": {"ids": ["UMLS:C0032768"], "categories": "biolink:Gene"},
                "n1": {"categories": ["biolink:SmallMolecule"]},
            },
            "edges": {"e0": {"subject": "n1", "object": "n0", "predicates": ["biolink:treats"]}},
        }
    }
}


def q002_old_qualifiers_query(qualifier_constraints):
    return {
        "message": {
            "query_graph": {
                "nodes": {
                    "n0": {"ids": ["NCBIGene:7157"], "categories": ["biolink:Gene"]},
                    "n1": {"categories": ["biolink:ChemicalEntity"]},
                },
                "edges": {
                    "e0": {
                        "subject": "n1",
                        "object": "n0",
                        "predicates": ["biolink:affects"],
                        "qualifier_constraints": qualifier_constraints,
                    }
                },
            }
        }
    }


OLD_QUALIFIERS = [
    {
        "qualifier_set": [
            {
                "qualifier_type_id": "biolink:object_aspect_qualifier",
                "qualifier_value": "activity_or_abundance",
            },
            {
                "qualifier_type_id": "biolink:object_direction_qualifier",
                "qualifier_value": "decreased",
            },
        ]
    }
]


def parse_lines(text):
    return [json.loads(line) for line in text.splitlines()]


def annotate(*answers, directory=QUESTIONS):
    lines = "".join(json.dumps(answer) + "\n" for answer in answers)
    result = CliRunner().invoke(app, ["annotate", "--dir", str(directory)], input=lines)
    assert result.exit_code == 0
    return result.stdout


def annotate_and_score(question_id, query, directory=QUESTIONS):
    annotated = annotate({"id": question_id, "refused": False, "query": query}, directory=directory)
    scored = CliRunner().invoke(app, ["score", "--dir", str(directory)], input=annotated)
    assert scored.exit_code == 0
    return json.loads(scored.stdout)["errors"]


def changed_question(question_id, old, new):
    text = (QUESTIONS / f"{question_id}.yaml").read_text()
    assert old in text
    return text.replace(old, new)


def bench_check(directory, *options):
    # The table agrees with every gold here, so only the services can find a problem
    table = {}
    for question in load_questions(directory):
        nodes = question.gold.nodes
        [edge] = question.gold.edges
        answer_is = "object" if nodes[edge.subject].ids else "subject"
        known, answer = (edge.subject, edge.object) if answer_is == "object" else (edge.object, edge.subject)
        table[question.types[0]] = {
            "asks": question.question,
            "known": nodes[known].categories,
            "answer": nodes[answer].categories,
            "answer_is": answer_is,
            "predicates": edge.predicates,
            "also_right": edge.also_right,
            "qualifiers": edge.qualifiers,
        }
    types = directory / "types.json"
    types.write_text(json.dumps(table))
    return CliRunner().invoke(
        app, ["bench", "check", "--dir", str(directory), "--types", str(types), *options]
    )


@pytest.fixture
def client():
    with httpx.Client(base_url=RETRIEVER_URL, timeout=60) as client:
        yield client


@pytest.mark.live
def test_nodenorm_live(client):
    assert preferred_ids(get_normalized_nodes(["UMLS:C0032768"], client)) == {
        "UMLS:C0032768": "MONDO:0041052"
    }


@pytest.mark.live
def test_nodenorm_versions_live(client):
    versions = nodenorm_versions(client)
    assert list(versions) == ["nodenorm", "babel", "biolink"]
    assert all(isinstance(value, str) and value for value in versions.values())


@pytest.mark.live
def test_find_ids_live(client):
    assert "CHEBI:8871" in find_ids("Risperdal", client)


@pytest.mark.live
@pytest.mark.parametrize(
    ("name", "category", "first"),
    [
        ("TP53", "biolink:Gene", "NCBIGene:7157"),
        ("BRCA1", "biolink:Gene", "NCBIGene:672"),
    ],
)
def test_find_ids_in_a_category(client, name, category, first):
    assert find_ids(name, client, category)[0] == first


@pytest.mark.live
def test_bench_prepare_stops_at_a_topic_without_its_preferred_id_live(tmp_path):
    gold = YAML(typ="safe").load(QUESTIONS / "q001.yaml")["gold"]
    gold["nodes"]["start"]["ids"] = ["UMLS:C0032768"]
    slot = {
        "id": "s001",
        "split": "dev",
        "kind": "answer",
        "types": ["treats_disease"],
        "topic": {"id": "UMLS:C0032768", "name": "postherpetic neuralgia"},
        "gold": gold,
        "hint": "lay words",
        "example_answers": ["Gabapentin", "Pregabalin", "Lidocaine"],
        "writers": ["claude-opus-5-6", "gpt-6.3-astra"],
    }
    drafts = [
        {"id": "s001", "writer": writer, "question": "what helps", "why_hard": "", "skip": None}
        for writer in slot["writers"]
    ]
    folder = tmp_path / "set"
    folder.mkdir()
    (folder / "question-plans.jsonl").write_text(json.dumps(slot) + "\n")
    (folder / "drafts.jsonl").write_text("".join(json.dumps(draft) + "\n" for draft in drafts))
    result = CliRunner().invoke(
        app,
        ["bench", "prepare", str(folder), "--count", "1", "--split", "dev"]
        + ["--types", str(TYPES), "--prompts", str(PROMPTS)],
        env={"PETREL_CODEX_HOME": str(tmp_path), "PATH": str(tmp_path)},
    )
    assert (result.exit_code, result.stdout, result.stderr) == (
        1,
        "",
        "s001: UMLS:C0032768 normalizes to MONDO:0041052, use the preferred ID\n",
    )


@pytest.mark.live
def test_validator_live():
    query = gold_to_query(Q001)
    assert trapi_errors(query) == []
    query["message"]["query_graph"]["nodes"]["answer"]["categories"] = ["biolink:Drugz"]
    assert "error.query_graph.node.category.unknown" in trapi_errors(query)
    assert "critical.trapi.validation" in trapi_errors({})


@pytest.mark.live
def test_retriever_live(client):
    result = parse_retriever_result(post_query(gold_to_query(Q001), client))
    assert result.status == "Success"
    assert result.results > 0
    assert result.schema_version == "2.0.0"


def meta_graph_predicates(client):
    meta_graph = client.get("/meta_knowledge_graph").raise_for_status().json()
    return {edge["predicate"] for edge in meta_graph["edges"]}


@pytest.mark.live
def test_symmetric_predicates_live(client):
    toolkit = get_biolink_model_toolkit(BIOLINK_VERSION)
    assert toolkit.get_model_version() == "4.4.4"
    # Retriever answers this one with the facts of its child links, so the meta graph leaves it out
    used = meta_graph_predicates(client) | {"biolink:genetically_associated_with"}
    assert {predicate for predicate in used if toolkit.is_symmetric(predicate)} == SYMMETRIC_PREDICATES


@pytest.mark.live
def test_inverse_predicates_live(client):
    toolkit = get_biolink_model_toolkit(BIOLINK_VERSION)
    listed = meta_graph_predicates(client)
    question_types = load_question_types(TYPES).values()
    edges = [edge for question in load_questions(QUESTIONS) if question.gold for edge in question.gold.edges]
    used = listed | {predicate for item in [*question_types, *edges] for predicate in item.predicates}
    inverse_of = {predicate: toolkit.get_inverse_predicate(predicate, formatted=True) for predicate in used}
    pairs = {frozenset(pair) for pair in inverse_of.items() if pair[1] in listed and pair[0] != pair[1]}
    accepted = frozenset({"biolink:gene_associated_with_condition", "biolink:condition_associated_with_gene"})
    # The scorer accepts no other inverse. No gold uses the links of the next two pairs. In the last pair,
    # has_participant leads to a gene only from a pathway, so it misses most facts of participates_in.
    assert pairs == {
        accepted,
        frozenset({"biolink:enables", "biolink:enabled_by"}),
        frozenset({"biolink:has_part", "biolink:part_of"}),
        frozenset({"biolink:participates_in", "biolink:has_participant"}),
    }
    assert {frozenset(pair) for pair in INVERSE_PREDICATES.items()} == {accepted}


@pytest.mark.live
def test_bench_check_live():
    result = CliRunner().invoke(app, ["bench", "check", "--dir", str(QUESTIONS), "--types", str(TYPES)])
    assert result.exit_code == 0
    lines = parse_lines(result.stdout)
    assert [(line["id"], line["problems"], len(line["retriever"])) for line in lines] == [
        ("q001", [], 7),
        ("q002", [], 8),
        ("q003", [], 33),
    ]


@pytest.mark.live
def test_bench_check_unknown_id_live(tmp_path):
    (tmp_path / "q001.yaml").write_text(changed_question("q001", "MONDO:0041052", "MONDO:9999999"))
    result = bench_check(tmp_path)
    assert result.exit_code == 1
    assert parse_lines(result.stdout) == [
        {
            "id": "q001",
            "problems": ["MONDO:9999999 is unknown to Node Normalization"],
            "retriever": [],
        }
    ]


@pytest.mark.live
def test_bench_check_wrong_category_live(tmp_path):
    (tmp_path / "q001.yaml").write_text(
        changed_question("q001", '["biolink:Disease"]', '["biolink:Disease", "biolink:PhenotypicFeature"]')
    )
    result = bench_check(tmp_path)
    assert result.exit_code == 1
    assert parse_lines(result.stdout) == [
        {
            "id": "q001",
            "problems": ["MONDO:0041052 is not a biolink:PhenotypicFeature in Node Normalization"],
            "retriever": [],
        }
    ]


@pytest.mark.live
def test_bench_check_unknown_predicate_live(tmp_path):
    (tmp_path / "q001.yaml").write_text(changed_question("q001", "biolink:treats", "biolink:treatz"))
    result = bench_check(tmp_path)
    assert result.exit_code == 1
    assert parse_lines(result.stdout) == [
        {
            "id": "q001",
            "problems": [
                f"{choice}: reasoner-validator: error.query_graph.edge.predicate.unknown"
                for choice in (
                    "main query",
                    "answer as biolink:ChemicalEntity",
                    "answer as biolink:Drug",
                    "answer as biolink:SmallMolecule",
                    "answer as biolink:MolecularEntity",
                    "answer as biolink:ChemicalOrDrugOrTreatment",
                )
            ],
            "retriever": [],
        }
    ]


@pytest.mark.live
@pytest.mark.parametrize(
    "question_id, old, new, status, choices",
    [
        (
            "q001",
            'predicates: ["biolink:treats"]\n      also_right: ["biolink:applied_to_treat"]',
            'predicates: ["biolink:treats"]\n'
            '      qualifiers: [{"biolink:object_aspect_qualifier": activity}]',
            "UnsupportedConstraint",
            [
                "main query",
                "answer as biolink:Drug",
                "answer as biolink:SmallMolecule",
                "answer as biolink:MolecularEntity",
                "answer as biolink:ChemicalOrDrugOrTreatment",
            ],
        ),
        (
            "q002",
            "activity_or_abundance",
            "no_such_aspect",
            "Success",
            [
                "main query",
                "answer biolink:affects start with qualifier set 2",
                "answer as biolink:Drug",
                "answer as biolink:SmallMolecule",
                "answer as biolink:MolecularEntity",
                "answer as biolink:ChemicalOrDrugOrTreatment",
            ],
        ),
        (
            "q002",
            'biolink:qualified_predicate": biolink:causes',
            'biolink:qualified_predicate": biolink:treats',
            "Success",
            [
                "answer biolink:affects start with qualifier set 2",
                "answer biolink:affects start with qualifier set 4",
            ],
        ),
    ],
)
def test_bench_check_without_results_live(tmp_path, question_id, old, new, status, choices):
    (tmp_path / f"{question_id}.yaml").write_text(changed_question(question_id, old, new))
    result = bench_check(tmp_path)
    assert result.exit_code == 1
    line = parse_lines(result.stdout)[0]
    assert line["problems"] == [f"{choice}: Retriever returned {status} with 0 results" for choice in choices]


def write_tp53_question(directory, category, edge):
    yaml = YAML(typ="safe")
    record = yaml.load(QUESTIONS / "q002.yaml")
    record["gold"]["nodes"]["answer"] = {"categories": [category]}
    record["gold"]["edges"] = [edge]
    yaml.dump(record, directory / "q002.yaml")


@pytest.mark.live
@pytest.mark.parametrize(
    "category, edge, problems",
    [
        pytest.param(
            "biolink:CellularComponent",
            {"subject": "start", "object": "answer", "predicates": ["biolink:colocalizes_with"]},
            [
                "answer biolink:colocalizes_with start: "
                "Retriever returned UnsupportedConstraint with 0 results"
            ],
            id="one_way",
        ),
        pytest.param(
            "biolink:SmallMolecule",
            {"subject": "answer", "object": "start", "predicates": ["biolink:interacts_with"]},
            [],
            id="both_ways",
        ),
    ],
)
def test_bench_check_symmetric_link_live(tmp_path, category, edge, problems):
    write_tp53_question(tmp_path, category, edge)
    result = bench_check(tmp_path)
    line = parse_lines(result.stdout)[0]
    assert line["problems"] == problems
    assert len(line["retriever"]) == 2


@pytest.mark.live
def test_bench_check_runs_every_true_form_live(tmp_path):
    yaml = YAML(typ="safe")
    record = yaml.load(QUESTIONS / "q001.yaml")
    record["gold"] = {
        "nodes": {
            "disease": {"ids": ["MONDO:0005148"], "categories": ["biolink:Disease"]},
            "gene": {"categories": ["biolink:Gene", "biolink:Protein"]},
        },
        "edges": [
            {
                "subject": "gene",
                "object": "disease",
                "predicates": [
                    "biolink:gene_associated_with_condition",
                    "biolink:associated_with",
                    "biolink:genetically_associated_with",
                ],
            }
        ],
    }
    yaml.dump(record, tmp_path / "q001.yaml")
    result = bench_check(tmp_path)
    assert result.exit_code == 0
    line = parse_lines(result.stdout)[0]
    assert line["problems"] == []
    assert [item["results"] > 0 for item in line["retriever"]] == [True] * 9


@pytest.mark.live
def test_bench_check_goes_on_after_a_failed_request_live(tmp_path):
    edge = {
        "subject": "answer",
        "object": "start",
        "predicates": ["biolink:affects"],
        "qualifiers": [{"biolink:no_such_qualifier": "activity"}],
    }
    write_tp53_question(tmp_path, "biolink:ChemicalEntity", edge)
    (tmp_path / "q003.yaml").write_text(changed_question("q001", "id: q001", "id: q003"))
    result = bench_check(tmp_path)
    assert result.exit_code == 1
    failed, good = parse_lines(result.stdout)
    assert failed["id"] == "q002"
    assert failed["retriever"] == []
    assert len(failed["problems"]) == 1
    assert failed["problems"][0].startswith("main query: Retriever request failed: Server error '500 ")
    assert (good["id"], good["problems"]) == ("q003", [])


@pytest.mark.live
def test_bench_check_uses_the_given_retriever_live(tmp_path):
    edge = {"subject": "answer", "object": "start", "predicates": ["biolink:affects"]}
    write_tp53_question(tmp_path, "biolink:ChemicalEntity", edge)
    result = bench_check(tmp_path, "--retriever", "http://127.0.0.1:9")
    assert result.exit_code == 1
    problem = parse_lines(result.stdout)[0]["problems"][0]
    assert problem.startswith("main query: Retriever request failed: ")
    assert problem.endswith("Connection refused")


@pytest.mark.live
def test_annotate_uses_the_given_retriever_live():
    result = CliRunner().invoke(
        app,
        ["annotate", "--dir", str(QUESTIONS)],
        input=json.dumps({"id": "q001", "refused": False, "query": Q001_QUERY}),
        env={"PETREL_RETRIEVER": "http://127.0.0.1:9"},
    )
    assert result.exit_code == 1
    assert result.stderr == "q001: the gold query returned ConnectError\n"


@pytest.mark.live
def test_bench_check_refuse_question_live():
    result = CliRunner().invoke(
        app, ["bench", "check", "--dir", str(QUESTIONS), "--types", str(TYPES), "q004"]
    )
    assert result.exit_code == 0
    assert result.stdout == ""


@pytest.mark.live
def test_annotate_live():
    annotated = annotate(
        {"id": "q001", "refused": False, "query": Q001_QUERY},
        {"id": "q001", "refused": False, "query": Q001_STRING_CATEGORY_QUERY},
        {"id": "q002", "refused": False, "query": q002_old_qualifiers_query(OLD_QUALIFIERS)},
        {"id": "q004", "refused": True},
    )
    right, string_category, old_key, refused = parse_lines(annotated)
    assert right["trapi_errors"] == []
    assert list(right["normalized"]) == ["UMLS:C0032768"]
    assert right["normalized"]["UMLS:C0032768"]["id"] == "MONDO:0041052"
    assert "biolink:DiseaseOrPhenotypicFeature" in right["normalized"]["UMLS:C0032768"]["categories"]
    assert string_category["trapi_errors"] == ["critical.trapi.validation"]
    assert string_category["normalized"] == {}
    assert old_key["trapi_errors"] == []
    assert old_key["retrieved"]["status"] == "Failed"
    assert old_key["retrieved"]["logged_errors"][-1].startswith("Execution failed in query handling")
    assert old_key["normalized"]["NCBIGene:7157"]["id"] == "NCBIGene:7157"
    assert refused["trapi_errors"] == []
    assert refused["normalized"] == {}


@pytest.mark.live
@pytest.mark.parametrize(
    "question_id, old, new, reason",
    [
        ("q002", "activity_or_abundance", "no_such_aspect", "the gold query returned no answers"),
        ("q001", "MONDO:0041052", "UMLS:C0032768", "UMLS:C0032768 normalizes to MONDO:0041052, use"),
    ],
)
def test_annotate_stops_on_a_broken_gold_live(tmp_path, question_id, old, new, reason):
    (tmp_path / f"{question_id}.yaml").write_text(changed_question(question_id, old, new))
    answer = {"id": question_id, "refused": False, "query": Q001_QUERY}
    result = CliRunner().invoke(app, ["annotate", "--dir", str(tmp_path)], input=json.dumps(answer))
    assert result.exit_code == 1
    assert result.stdout == ""
    assert result.stderr.startswith(f"{question_id}: {reason}")


@pytest.mark.live
@pytest.mark.parametrize(
    "qualifier_constraints",
    [
        "decreased",
        [None],
        [{"qualifier_type_id": "biolink:object_aspect_qualifier", "qualifier_value": "activity"}],
        [{"qualifier_set": [{"biolink:object_aspect_qualifier": "activity"}]}],
    ],
)
def test_annotate_broken_old_qualifiers_live(qualifier_constraints):
    query = q002_old_qualifiers_query(qualifier_constraints)
    errors = annotate_and_score("q002", query)
    assert errors == ["wrong_qualifier", "retriever_failed"]


def q002_fuller_query():
    query = gold_to_query(load_questions(QUESTIONS)[1].gold)
    sets = query["message"]["query_graph"]["edges"]["e0"]["constraints"]["qualifiers"]
    sets[0]["biolink:qualified_predicate"] = "biolink:causes"
    return query


def q001_with_pinned_node(**changes):
    query = gold_to_query(Q001)
    query["message"]["query_graph"]["nodes"]["start"].update(changes)
    return query


@pytest.mark.live
@pytest.mark.parametrize(
    "question_id, query, errors",
    [
        pytest.param("q002", q002_fuller_query(), [], id="fuller_qualifiers"),
        pytest.param("q001", q001_with_pinned_node(name="postherpetic neuralgia"), [], id="name"),
        pytest.param("q001", q001_with_pinned_node(is_set=False), [], id="is_set"),
        pytest.param(
            "q001",
            q001_with_pinned_node(categories=["biolink:DiseaseOrPhenotypicFeature"]),
            [],
            id="broader_category",
        ),
        pytest.param(
            "q002",
            q002_old_qualifiers_query(OLD_QUALIFIERS),
            ["wrong_qualifier", "retriever_failed"],
            id="old_qualifiers",
        ),
    ],
)
def test_query_counts_by_what_it_asks_live(question_id, query, errors):
    assert annotate_and_score(question_id, query) == errors


@pytest.mark.live
def test_symmetric_link_with_qualifiers_has_one_direction_live(tmp_path):
    edge = {
        "subject": "answer",
        "object": "start",
        "predicates": ["biolink:directly_physically_interacts_with"],
        "qualifiers": [{"biolink:causal_mechanism_qualifier": "inhibition"}],
    }
    write_tp53_question(tmp_path, "biolink:SmallMolecule", edge)
    query = gold_to_query(load_questions(tmp_path)[0].gold)
    assert annotate_and_score("q002", query, tmp_path) == []
    query["message"]["query_graph"]["edges"]["e0"] |= {"subject": "start", "object": "answer"}
    assert annotate_and_score("q002", query, tmp_path) == ["wrong_direction"]


def q001_variant(**edge_changes):
    query = gold_to_query(Q001)
    query["message"]["query_graph"]["edges"]["e0"].update(edge_changes)
    return query


@pytest.mark.live
def test_annotate_retrieved_live():
    only_drug = q001_variant()
    only_drug["message"]["query_graph"]["nodes"]["answer"]["categories"] = ["biolink:Drug"]
    inferred = q001_variant(knowledge_type="inferred")
    annotated = annotate(
        *(
            {"id": "q001", "refused": False, "query": query}
            for query in (
                gold_to_query(Q001),
                only_drug,
                q001_variant(predicates=["biolink:related_to"]),
                inferred,
            )
        )
    )
    gold, drug, related, inferred_answer = (item["retrieved"] for item in parse_lines(annotated))
    assert gold["shared"] == gold["answers"] == gold["gold_answers"] >= 1
    assert drug["shared"] == drug["answers"] >= 1
    assert related["answers"] > gold["answers"]
    assert inferred_answer["status"] == "Success"
    assert (gold["schema_version"], gold["biolink_version"]) == ("2.0.0", "4.4.4")
    assert gold["checked_on"] == datetime.now(UTC).date().isoformat()
    assert gold["description"].startswith(f"Execution completed, obtained {gold['answers']} results")
    assert parse_lines(annotated)[3]["query"] == inferred


@pytest.mark.live
def test_post_query_does_not_accept_inferred_live(client):
    with pytest.raises(httpx.HTTPStatusError) as error:
        post_query(q001_variant(knowledge_type="inferred"), client)
    assert error.value.response.status_code == 422


@pytest.mark.live
def test_annotate_score_pipeline_live():
    annotated = annotate({"id": "q001", "refused": False, "query": Q001_QUERY})
    scored = CliRunner().invoke(app, ["score", "--dir", str(QUESTIONS)], input=annotated)
    assert scored.exit_code == 0
    result = json.loads(scored.stdout)
    assert (result["id"], result["correct"], result["errors"]) == ("q001", True, [])


@pytest.mark.live
def test_annotate_score_pipeline_synonym_id_live():
    query = gold_to_query(load_questions(QUESTIONS)[1].gold)
    query["message"]["query_graph"]["nodes"]["start"]["ids"] = ["HGNC:11998"]
    annotated = annotate({"id": "q002", "refused": False, "query": query})
    scored = CliRunner().invoke(app, ["score", "--dir", str(QUESTIONS)], input=annotated)
    assert scored.exit_code == 0
    result = json.loads(scored.stdout)
    assert (result["id"], result["correct"], result["errors"]) == ("q002", True, [])


def read_review_data(model, name):
    return [model.model_validate(json.loads(line)) for line in (REVIEW_DATA / name).read_text().splitlines()]


@pytest.mark.live
def test_panel_on_public_slots(tmp_path):
    items = build_items(
        read_review_data(Slot, "slots.jsonl"),
        read_review_data(Draft, "drafts.jsonl"),
        read_review_data(Reading, "readings.jsonl"),
        load_question_types(TYPES),
    )
    calls = []

    def recording_ask(model, prompt, schema):
        calls.append(model)
        return ask_writer(model, prompt, schema)

    # d002 is by Opus 5.6 and Astra, d003 by Opus 5.5 and Sol, so each reviewer and each chair answers
    chosen = [item for item in items if item.id in ("d002", "d003")]
    (tmp_path / "live").mkdir()
    list(prepare(ReviewFolder(tmp_path / "live"), chosen, recording_ask, PROMPTS, lambda line: None))
    reviewed = read_items(tmp_path / "live" / "live.jsonl")
    assert len(calls) == 14
    assert sorted(set(calls)) == [
        "claude-opus-5-6",
        "claude-opus-5-5",
        "claude-sonnet-5-5",
        "gpt-6.2-sol",
        "gpt-6.3-astra",
    ]
    assert [item.recommendation.by for item in reviewed] == ["claude-opus-5-5", "claude-opus-5-6"]
    assert [len(item.panel) for item in reviewed] == [3, 3]
