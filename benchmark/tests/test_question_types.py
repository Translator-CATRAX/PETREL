from pathlib import Path

import pytest
from ruamel.yaml import YAML

from petrel_bench.questions.golds import gold_to_query
from petrel_bench.questions.question import Question, QuestionFileError, load_questions
from petrel_bench.questions.question_types import build_gold, check_types, load_question_types

TABLE_FILE = Path(__file__).parents[2] / "benchmark" / "question_types.yaml"
TABLE = load_question_types(TABLE_FILE)
QUESTIONS = Path(__file__).parent / "data" / "questions"


def test_table_has_17_types():
    assert list(TABLE) == [
        "treats_disease",
        "drug_used_for",
        "trials_for_disease",
        "drug_trials",
        "side_effects",
        "contraindicated",
        "symptoms",
        "diseases_with_symptom",
        "disease_genes",
        "gene_diseases",
        "less_active",
        "more_active",
        "binds_protein",
        "drug_binds",
        "touches_protein",
        "processes",
        "expressed_in",
    ]


@pytest.mark.parametrize(
    "number, types, topic_id, topic_category",
    [
        (0, ["treats_disease"], "MONDO:0041052", "biolink:Disease"),
        (1, ["less_active"], "NCBIGene:7157", "biolink:Gene"),
        (2, ["disease_genes", "binds_protein"], "MONDO:0004976", "biolink:Disease"),
    ],
)
def test_build_gold(number, types, topic_id, topic_category):
    gold = build_gold([TABLE[name] for name in types], topic_id, [topic_category])
    assert gold == load_questions(QUESTIONS)[number].gold


@pytest.mark.parametrize(
    "name, topic_id, topic_category",
    [
        ("treats_disease", "MONDO:0004976", "biolink:Disease"),
        ("drug_used_for", "CHEBI:5855", "biolink:Drug"),
    ],
)
def test_treats_gold_queries_only_treats(name, topic_id, topic_category):
    gold = build_gold([TABLE[name]], topic_id, [topic_category])
    [edge] = gold.edges
    assert (edge.predicates, edge.also_right) == (["biolink:treats"], ["biolink:applied_to_treat"])
    [qedge] = gold_to_query(gold)["message"]["query_graph"]["edges"].values()
    assert qedge["predicates"] == ["biolink:treats"]


def test_answer_can_be_the_object():
    gold = build_gold([TABLE["drug_used_for"]], "CHEBI:8871", ["biolink:ChemicalEntity"])
    assert (gold.edges[0].subject, gold.edges[0].object) == ("start", "answer")


def test_middle_node_gets_the_shared_categories():
    gold = build_gold([TABLE["side_effects"], TABLE["symptoms"]], "CHEBI:8871", ["biolink:Drug"])
    assert gold.nodes["middle"].categories == ["biolink:Disease"]


def test_types_that_do_not_chain():
    with pytest.raises(ValueError, match="^the second type cannot start from what the first one answers$"):
        build_gold([TABLE["treats_disease"], TABLE["symptoms"]], "MONDO:0041052", ["biolink:Disease"])


def test_examples_agree_with_the_table():
    assert [check_types(question, TABLE) for question in load_questions(QUESTIONS)] == [[], [], [], []]


def changed(question_id, change):
    record = YAML(typ="safe").load(QUESTIONS / f"{question_id}.yaml")
    change(record)
    return Question.model_validate(record)


@pytest.mark.parametrize(
    "question_id, change, problems",
    [
        pytest.param(
            "q001",
            lambda q: q["gold"]["edges"][0].pop("also_right"),
            ["treats_disease: also_right must be ['biolink:applied_to_treat']"],
            id="missing_link",
        ),
        pytest.param(
            "q001",
            lambda q: q["gold"]["edges"][0].update(
                predicates=["biolink:applied_to_treat"], also_right=["biolink:treats"]
            ),
            [
                "treats_disease: predicates must be ['biolink:treats']",
                "treats_disease: also_right must be ['biolink:applied_to_treat']",
            ],
            id="other_main_link",
        ),
        pytest.param(
            "q002",
            lambda q: q["gold"]["edges"][0].pop("qualifiers"),
            [
                "less_active: qualifiers must be ["
                "{'biolink:object_aspect_qualifier': 'activity_or_abundance', "
                "'biolink:object_direction_qualifier': 'decreased'}, "
                "{'biolink:qualified_predicate': 'biolink:causes', "
                "'biolink:object_aspect_qualifier': 'activity_or_abundance', "
                "'biolink:object_direction_qualifier': 'decreased'}, "
                "{'biolink:object_aspect_qualifier': 'activity', "
                "'biolink:object_direction_qualifier': 'decreased'}, "
                "{'biolink:qualified_predicate': 'biolink:causes', "
                "'biolink:object_aspect_qualifier': 'activity', "
                "'biolink:object_direction_qualifier': 'decreased'}]"
            ],
            id="no_qualifiers",
        ),
        pytest.param(
            "q003",
            lambda q: q["gold"]["nodes"]["middle"].update(categories=["biolink:Gene"]),
            [
                "disease_genes: subject categories must be "
                "['biolink:Gene', 'biolink:Protein', 'biolink:GeneOrGeneProduct']",
                "binds_protein: object categories must be "
                "['biolink:Gene', 'biolink:Protein', 'biolink:GeneOrGeneProduct']",
            ],
            id="middle_category",
        ),
        pytest.param(
            "q001",
            lambda q: q["gold"]["edges"][0].update(subject="start", object="answer"),
            [
                "treats_disease: the answer must be the subject",
                "treats_disease: subject categories must be "
                "['biolink:ChemicalEntity', 'biolink:Drug', 'biolink:SmallMolecule', "
                "'biolink:MolecularEntity', 'biolink:ChemicalOrDrugOrTreatment']",
                "treats_disease: object categories must be ['biolink:Disease']",
            ],
            id="turned",
        ),
        pytest.param(
            "q001",
            lambda q: q["gold"]["nodes"]["start"].update(categories=["biolink:Disease", "biolink:Gene"]),
            ["treats_disease: the known thing cannot be a biolink:Gene"],
            id="known_category",
        ),
        pytest.param(
            "q003",
            lambda q: q.update(types=["disease_gene", "binds"]),
            ["no question type is named disease_gene", "no question type is named binds"],
            id="unknown_types",
        ),
        pytest.param(
            "q003",
            lambda q: q.update(types=["treats_disease", "symptoms"]),
            ["the second type cannot start from what the first one answers"],
            id="types_that_do_not_chain",
        ),
    ],
)
def test_check_types(question_id, change, problems):
    assert check_types(changed(question_id, change), TABLE) == problems


@pytest.mark.parametrize(
    "name, question_type, problem",
    [
        pytest.param(
            "touches_protein",
            TABLE["touches_protein"],
            "touches_protein: the answer must be the object",
            id="symmetric",
        ),
        pytest.param(
            "affects_gene",
            TABLE["touches_protein"].model_copy(
                update={"answer_is": "subject", "predicates": ["biolink:affects"]}
            ),
            "affects_gene: the answer must be the subject",
            id="asymmetric",
        ),
    ],
)
def test_check_types_rejects_reversed_edge_with_matching_categories(name, question_type, problem):
    def reverse_edge(record):
        categories = ["biolink:Gene", "biolink:Protein", "biolink:GeneOrGeneProduct"]
        gold = build_gold([question_type], "NCBIGene:7157", categories).model_dump()
        edge = gold["edges"][0]
        edge["subject"], edge["object"] = edge["object"], edge["subject"]
        record.update(types=[name], gold=gold)

    assert check_types(changed("q001", reverse_edge), {name: question_type}) == [problem]


def test_check_types_follows_chain_when_edges_are_out_of_order():
    question = changed("q003", lambda q: q["gold"]["edges"].reverse())
    assert check_types(question, TABLE) == []


def test_node_names_are_free():
    def rename(record):
        nodes = record["gold"]["nodes"]
        nodes["gene"] = nodes.pop("middle")
        record["gold"]["edges"][0]["subject"] = "gene"
        record["gold"]["edges"][1]["object"] = "gene"

    assert check_types(changed("q003", rename), TABLE) == []


@pytest.mark.parametrize(
    "text, reason",
    [
        ("treats_disease:\n  asks: What treats it?\n", "treats_disease.known: Field required"),
        ("treats_disease: {}\ntreats_disease: {}\n", "duplicate key"),
    ],
)
def test_broken_table_names_the_file(tmp_path, text, reason):
    path = tmp_path / "question_types.yaml"
    path.write_text(text)
    with pytest.raises(QuestionFileError, match=rf"^question_types\.yaml: .*{reason}"):
        load_question_types(path)
