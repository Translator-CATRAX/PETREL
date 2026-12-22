from itertools import permutations
from pathlib import Path

import pytest

from petrel_bench.questions.question import Gold, GoldEdge, GoldNode, load_questions
from petrel_bench.runs.score import (
    Answer,
    ErrorKind,
    NormalizedId,
    NotAnnotatedError,
    Overlap,
    Retrieved,
    Score,
    Summary,
    Tally,
    node_errors,
    score,
    summarize,
)

QUESTIONS = load_questions(Path(__file__).parent / "data" / "questions")
QUESTION_BY_ID = {question.id: question for question in QUESTIONS}


@pytest.mark.parametrize(
    ("qnode", "errors"),
    [
        pytest.param({"ids": ["CHEBI:5855"], "categories": ["biolink:Drug"]}, [], id="right_id"),
        pytest.param(
            {"ids": ["CHEBI:9999"], "categories": ["biolink:Drug"]},
            [ErrorKind.WRONG_ID, ErrorKind.WRONG_CATEGORY],
            id="wrong_id",
        ),
    ],
)
def test_category_of_a_right_id_is_not_checked(qnode, errors):
    gold_node = GoldNode(ids=["CHEBI:5855"], categories=["biolink:SmallMolecule"])
    normalized = {
        "CHEBI:5855": NormalizedId(id="CHEBI:5855", categories=["biolink:SmallMolecule"]),
        "CHEBI:9999": NormalizedId(id="CHEBI:9999", categories=["biolink:SmallMolecule"]),
    }
    assert list(node_errors(qnode, gold_node, normalized)) == errors


@pytest.mark.parametrize(
    ("categories", "errors"),
    [
        (["biolink:Gene"], []),
        (["biolink:Disease"], [ErrorKind.WRONG_CATEGORY]),
    ],
)
def test_category_of_a_node_without_ids_is_checked(categories, errors):
    gold_node = GoldNode(categories=["biolink:Gene"])
    assert list(node_errors({"categories": categories}, gold_node, {})) == errors


def graph(nodes, edges):
    return {"message": {"query_graph": {"nodes": nodes, "edges": edges}}}


PHN = {"ids": ["MONDO:0041052"], "categories": ["biolink:Disease"]}
MOLECULE = {"categories": ["biolink:SmallMolecule"]}
TREATS = {"subject": "n1", "object": "n0", "predicates": ["biolink:treats"]}
DISEASE_TYPES = ["biolink:Disease", "biolink:DiseaseOrPhenotypicFeature", "biolink:NamedThing"]
GENE_TYPES = ["biolink:Gene", "biolink:NamedThing"]
PHN_ID = {"MONDO:0041052": {"id": "MONDO:0041052", "categories": DISEASE_TYPES}}

TP53 = {"ids": ["NCBIGene:7157"], "categories": ["biolink:Gene"]}
AFFECTS = {"subject": "n1", "object": "n0", "predicates": ["biolink:affects"]}
DECREASED = {
    "biolink:object_aspect_qualifier": "activity_or_abundance",
    "biolink:object_direction_qualifier": "decreased",
}
INCREASED = {
    "biolink:object_aspect_qualifier": "activity_or_abundance",
    "biolink:object_direction_qualifier": "increased",
}
FULLER = DECREASED | {"biolink:qualified_predicate": "biolink:causes"}
OLD_FORM = [
    {
        "qualifier_set": [
            {
                "qualifier_type_id": "biolink:object_aspect_qualifier",
                "qualifier_value": "activity_or_abundance",
            },
            {"qualifier_type_id": "biolink:object_direction_qualifier", "qualifier_value": "decreased"},
        ]
    }
]
TP53_ID = {"NCBIGene:7157": {"id": "NCBIGene:7157", "categories": GENE_TYPES}}

SOURCES = {"behavior": "ALLOW", "values": ["infores:drugcentral"]}
APPROVED = {"id": "biolink:highest_FDA_approval_status", "name": "status", "operator": "==", "value": "4"}

T2D = {"ids": ["MONDO:0005148"], "categories": ["biolink:Disease"]}
GENE = {"categories": ["biolink:Gene"]}
LINKED = {"subject": "y", "object": "x", "predicates": ["biolink:gene_associated_with_condition"]}
BINDS = {"subject": "z", "object": "y", "predicates": ["biolink:directly_physically_interacts_with"]}
T2D_ID = {"MONDO:0005148": {"id": "MONDO:0005148", "categories": DISEASE_TYPES}}
ALS = {"ids": ["MONDO:0004976"], "categories": ["biolink:Disease"]}
ALS_ID = {"MONDO:0004976": {"id": "MONDO:0004976", "categories": DISEASE_TYPES}}


def retrieved_counts(status, answers, gold_answers, shared):
    return Retrieved(
        status=status,
        answers=answers,
        gold_answers=gold_answers,
        shared=shared,
        schema_version="2.0.0",
        biolink_version="4.4.4",
        checked_on="2026-12-19",
        description=None,
        logged_errors=[],
    )


NO_OVERLAP = retrieved_counts("Success", answers=1, gold_answers=1, shared=0)
NO_OVERLAP_SCORE = Overlap(precision=0.0, recall=0.0, f1=0.0)


@pytest.mark.parametrize(
    "question_id, query, normalized, expected",
    [
        pytest.param("q001", graph({"n0": PHN, "n1": MOLECULE}, {"e0": TREATS}), PHN_ID, [], id="other_keys"),
        pytest.param(
            "q001",
            graph({"n1": MOLECULE, "n0": PHN}, {"e0": TREATS}),
            PHN_ID,
            [],
            id="answer_node_first",
        ),
        pytest.param(
            "q001",
            graph({"n0": PHN | {"ids": ["UMLS:C0032768"]}, "n1": MOLECULE}, {"e0": TREATS}),
            {"UMLS:C0032768": {"id": "MONDO:0041052", "categories": DISEASE_TYPES}},
            [],
            id="equivalent_id",
        ),
        pytest.param(
            "q001",
            graph({"n0": PHN | {"ids": ["MONDO:0005148"]}, "n1": MOLECULE}, {"e0": TREATS}),
            T2D_ID,
            [ErrorKind.WRONG_ID],
            id="other_disease",
        ),
        pytest.param(
            "q001",
            graph({"n0": PHN | {"ids": ["MONDO:9999999"]}, "n1": MOLECULE}, {"e0": TREATS}),
            {"MONDO:9999999": None},
            [ErrorKind.WRONG_ID],
            id="unknown_id",
        ),
        pytest.param(
            "q001",
            graph({"n0": PHN | {"ids": ["MONDO:0041052", "MONDO:0005148"]}, "n1": MOLECULE}, {"e0": TREATS}),
            PHN_ID | T2D_ID,
            [ErrorKind.WRONG_ID],
            id="extra_id",
        ),
        pytest.param(
            "q001",
            graph({"n0": PHN, "n1": {"categories": ["biolink:Gene"]}}, {"e0": TREATS}),
            PHN_ID,
            [ErrorKind.WRONG_CATEGORY],
            id="gene_answer",
        ),
        pytest.param(
            "q001",
            graph(
                {"n0": PHN, "n1": {"categories": ["biolink:SmallMolecule", "biolink:Gene"]}},
                {"e0": TREATS},
            ),
            PHN_ID,
            [ErrorKind.WRONG_CATEGORY],
            id="extra_answer_category",
        ),
        pytest.param(
            "q001",
            graph({"n0": PHN, "n1": {}}, {"e0": TREATS}),
            PHN_ID,
            [ErrorKind.WRONG_CATEGORY],
            id="no_answer_category",
        ),
        pytest.param(
            "q001",
            graph({"n0": PHN | {"categories": ["biolink:Gene"]}, "n1": MOLECULE}, {"e0": TREATS}),
            PHN_ID,
            [],
            id="pinned_gene_on_right_id",
        ),
        pytest.param(
            "q001",
            graph({"n0": {"ids": ["MONDO:0041052"]}, "n1": MOLECULE}, {"e0": TREATS}),
            PHN_ID,
            [],
            id="no_pinned_category",
        ),
        pytest.param(
            "q001",
            graph(
                {"n0": PHN | {"categories": ["biolink:DiseaseOrPhenotypicFeature"]}, "n1": MOLECULE},
                {"e0": TREATS},
            ),
            PHN_ID,
            [],
            id="broader_pinned_category",
        ),
        pytest.param(
            "q001",
            graph(
                {"n0": PHN | {"categories": ["biolink:NamedThing", "biolink:Gene"]}, "n1": MOLECULE},
                {"e0": TREATS},
            ),
            PHN_ID,
            [],
            id="one_wrong_pinned_category_on_right_id",
        ),
        pytest.param(
            "q001",
            graph(
                {
                    "n0": {
                        "ids": ["MONDO:0041052", "NCBIGene:7157"],
                        "categories": ["biolink:DiseaseOrPhenotypicFeature"],
                    },
                    "n1": MOLECULE,
                },
                {"e0": TREATS},
            ),
            PHN_ID | TP53_ID,
            [ErrorKind.WRONG_ID, ErrorKind.WRONG_CATEGORY],
            id="category_of_only_one_id",
        ),
        pytest.param(
            "q001",
            graph(
                {"n0": {"ids": ["MONDO:9999999"], "categories": ["biolink:NamedThing"]}, "n1": MOLECULE},
                {"e0": TREATS},
            ),
            {"MONDO:9999999": None},
            [ErrorKind.WRONG_ID, ErrorKind.WRONG_CATEGORY],
            id="broader_category_of_an_unknown_id",
        ),
        pytest.param(
            "q001",
            graph({"n0": {"categories": ["biolink:NamedThing"]}, "n1": MOLECULE}, {"e0": TREATS}),
            {},
            [ErrorKind.WRONG_ID, ErrorKind.WRONG_CATEGORY],
            id="broader_category_without_an_id",
        ),
        pytest.param(
            "q001",
            graph({"n0": PHN, "n1": MOLECULE}, {"e0": TREATS | {"predicates": ["biolink:affects"]}}),
            PHN_ID,
            [ErrorKind.WRONG_LINK],
            id="other_link",
        ),
        pytest.param(
            "q001",
            graph(
                {"n0": PHN, "n1": MOLECULE},
                {"e0": TREATS | {"predicates": ["biolink:treats", "biolink:affects"]}},
            ),
            PHN_ID,
            [ErrorKind.WRONG_LINK],
            id="extra_link",
        ),
        pytest.param(
            "q001",
            graph({"n0": PHN, "n1": MOLECULE}, {"e0": {"subject": "n1", "object": "n0"}}),
            PHN_ID,
            [ErrorKind.WRONG_LINK],
            id="no_predicates",
        ),
        pytest.param(
            "q001",
            graph({"n0": PHN, "n1": MOLECULE}, {"e0": TREATS | {"subject": "n0", "object": "n1"}}),
            PHN_ID,
            [ErrorKind.WRONG_DIRECTION],
            id="reversed",
        ),
        pytest.param(
            "q001",
            graph(
                {"n0": PHN, "n1": MOLECULE},
                {"e0": {"subject": "n0", "object": "n1", "predicates": ["biolink:treated_by"]}},
            ),
            PHN_ID,
            [ErrorKind.WRONG_LINK, ErrorKind.WRONG_DIRECTION],
            id="reversed_inverse",
        ),
        pytest.param(
            "q001",
            graph(
                {"n0": PHN, "n1": MOLECULE, "n2": GENE},
                {"e0": TREATS, "e1": TREATS | {"subject": "n2"}},
            ),
            PHN_ID,
            [ErrorKind.WRONG_SHAPE],
            id="three_nodes",
        ),
        pytest.param(
            "q001",
            graph({"n0": PHN, "n1": MOLECULE | {"ids": ["CHEBI:6801"]}}, {"e0": TREATS}),
            PHN_ID,
            [ErrorKind.WRONG_SHAPE],
            id="two_pinned",
        ),
        pytest.param(
            "q001",
            graph({"n0": {"categories": ["biolink:Disease"]}, "n1": MOLECULE}, {"e0": TREATS}),
            {},
            [ErrorKind.WRONG_ID],
            id="none_pinned",
        ),
        pytest.param(
            "q001",
            graph(
                {"n0": PHN, "n1": MOLECULE},
                {
                    "e0": TREATS
                    | {"constraints": {"qualifiers": [{"biolink:object_direction_qualifier": "decreased"}]}}
                },
            ),
            PHN_ID,
            [ErrorKind.WRONG_QUALIFIER],
            id="extra_qualifier",
        ),
        pytest.param(
            "q001",
            {"message": {"query_graph": {"nodes": {"n0": PHN, "n1": MOLECULE}}}},
            PHN_ID,
            [ErrorKind.WRONG_SHAPE],
            id="no_edges_key",
        ),
        pytest.param(
            "q001",
            graph({"n0": PHN, "n1": MOLECULE}, {"e0": TREATS | {"subject": "n9"}}),
            PHN_ID,
            [ErrorKind.WRONG_SHAPE],
            id="edge_to_missing_node",
        ),
        pytest.param(
            "q001",
            graph({"n0": PHN, "n1": MOLECULE}, {"e0": TREATS | {"constraints": {"sources": SOURCES}}}),
            PHN_ID,
            [ErrorKind.EXTRA_FILTER],
            id="edge_filter",
        ),
        pytest.param(
            "q001",
            graph({"n0": PHN, "n1": MOLECULE | {"constraints": [APPROVED]}}, {"e0": TREATS}),
            PHN_ID,
            [ErrorKind.EXTRA_FILTER],
            id="node_filter",
        ),
        pytest.param(
            "q001",
            graph(
                {"n0": PHN | {"constraints": []}, "n1": MOLECULE},
                {"e0": TREATS | {"constraints": {"attributes": []}}},
            ),
            PHN_ID,
            [],
            id="empty_filters",
        ),
        pytest.param(
            "q002",
            graph(
                {"n0": TP53, "n1": MOLECULE},
                {"e0": AFFECTS | {"constraints": {"qualifiers": [DECREASED], "sources": SOURCES}}},
            ),
            TP53_ID,
            [ErrorKind.EXTRA_FILTER],
            id="q002_filter_next_to_qualifiers",
        ),
        pytest.param(
            "q002",
            graph(
                {"n0": TP53, "n1": MOLECULE},
                {"e0": AFFECTS | {"constraints": {"qualifiers": [DECREASED]}}},
            ),
            TP53_ID,
            [],
            id="q002_right",
        ),
        pytest.param(
            "q002",
            graph(
                {"n0": TP53, "n1": MOLECULE},
                {"e0": AFFECTS | {"constraints": {"qualifiers": [INCREASED]}}},
            ),
            TP53_ID,
            [ErrorKind.WRONG_QUALIFIER],
            id="q002_increased",
        ),
        pytest.param(
            "q002",
            graph(
                {"n0": TP53, "n1": MOLECULE},
                {"e0": AFFECTS | {"constraints": {"qualifiers": [FULLER]}}},
            ),
            TP53_ID,
            [],
            id="q002_second_set",
        ),
        pytest.param(
            "q002",
            graph(
                {"n0": TP53, "n1": MOLECULE},
                {"e0": AFFECTS | {"constraints": {"qualifiers": [FULLER, DECREASED]}}},
            ),
            TP53_ID,
            [],
            id="q002_both_sets",
        ),
        pytest.param(
            "q002",
            graph(
                {"n0": TP53, "n1": MOLECULE},
                {"e0": AFFECTS | {"constraints": {"qualifiers": [DECREASED, INCREASED]}}},
            ),
            TP53_ID,
            [ErrorKind.WRONG_QUALIFIER],
            id="q002_one_set_too_many",
        ),
        pytest.param(
            "q002",
            graph({"n0": TP53, "n1": MOLECULE}, {"e0": AFFECTS}),
            TP53_ID,
            [ErrorKind.WRONG_QUALIFIER],
            id="q002_no_qualifier",
        ),
        pytest.param(
            "q002",
            graph({"n0": TP53, "n1": MOLECULE}, {"e0": AFFECTS | {"qualifier_constraints": OLD_FORM}}),
            TP53_ID,
            [ErrorKind.WRONG_QUALIFIER],
            id="q002_old_form",
        ),
        pytest.param(
            "q003",
            graph({"x": ALS, "y": GENE, "z": MOLECULE}, {"e0": LINKED, "e1": BINDS}),
            ALS_ID,
            [],
            id="q003_right",
        ),
        pytest.param(
            "q003",
            graph(
                {"x": ALS, "y": GENE, "z": MOLECULE},
                {"e0": LINKED, "e1": BINDS | {"subject": "y", "object": "z"}},
            ),
            ALS_ID,
            [],
            id="q003_symmetric",
        ),
        pytest.param(
            "q003",
            graph(
                {"x": ALS, "y": {"categories": ["biolink:NamedThing"]}, "z": MOLECULE},
                {"e0": LINKED, "e1": BINDS},
            ),
            ALS_ID,
            [ErrorKind.WRONG_CATEGORY],
            id="q003_any_middle",
        ),
        pytest.param(
            "q003",
            graph({"x": ALS, "y": GENE, "z": MOLECULE}, {"e0": LINKED, "e1": LINKED}),
            ALS_ID,
            [ErrorKind.WRONG_SHAPE],
            id="q003_two_edges_same_pair",
        ),
    ],
)
def test_score(question_id, query, normalized, expected):
    answer = Answer(
        id=question_id,
        refused=False,
        query=query,
        trapi_errors=[],
        normalized=normalized,
        retrieved=NO_OVERLAP,
    )
    assert score(QUESTION_BY_ID[question_id], answer) == Score(
        id=question_id, correct=expected == [], errors=expected, overlap=NO_OVERLAP_SCORE
    )


@pytest.mark.parametrize(
    "predicates, errors",
    [
        pytest.param(["biolink:treats"], [], id="treats"),
        pytest.param(["biolink:applied_to_treat"], [], id="applied_to_treat"),
        pytest.param(["biolink:treats", "biolink:applied_to_treat"], [], id="both"),
        pytest.param(["biolink:related_to"], [ErrorKind.WRONG_LINK], id="related_to"),
    ],
)
def test_also_right_link_is_right(predicates, errors):
    query = graph({"n0": PHN, "n1": MOLECULE}, {"e0": TREATS | {"predicates": predicates}})
    answer = retrieved_answer("q001", query, PHN_ID, NO_OVERLAP)
    assert score(QUESTION_BY_ID["q001"], answer).errors == errors


INTERACTS = "biolink:directly_physically_interacts_with"
INHIBITION = {"biolink:causal_mechanism_qualifier": "inhibition"}


def q001_with_edge(**changes):
    q001 = QUESTION_BY_ID["q001"]
    edge = q001.gold.edges[0].model_copy(update=changes)
    return q001.model_copy(update={"gold": q001.gold.model_copy(update={"edges": [edge]})})


@pytest.mark.parametrize(
    "predicates, gold_qualifiers, qualifiers, forward_errors, backward_errors",
    [
        pytest.param([INTERACTS], [], [], [], [], id="symmetric"),
        pytest.param(["biolink:affects"], [], [], [], [ErrorKind.WRONG_DIRECTION], id="plain"),
        pytest.param([INTERACTS, "biolink:affects"], [], [], [], [ErrorKind.WRONG_DIRECTION], id="mixed"),
        pytest.param(
            [INTERACTS], [INHIBITION], [INHIBITION], [], [ErrorKind.WRONG_DIRECTION], id="both_qualified"
        ),
        pytest.param(
            [INTERACTS],
            [INHIBITION],
            [],
            [ErrorKind.WRONG_QUALIFIER],
            [ErrorKind.WRONG_DIRECTION, ErrorKind.WRONG_QUALIFIER],
            id="gold_qualified",
        ),
        pytest.param(
            [INTERACTS],
            [],
            [INHIBITION],
            [ErrorKind.WRONG_QUALIFIER],
            [ErrorKind.WRONG_DIRECTION, ErrorKind.WRONG_QUALIFIER],
            id="query_qualified",
        ),
    ],
)
def test_direction(predicates, gold_qualifiers, qualifiers, forward_errors, backward_errors):
    question = q001_with_edge(predicates=[INTERACTS, "biolink:affects"], qualifiers=gold_qualifiers)
    forward = TREATS | {"predicates": predicates}
    if qualifiers:
        forward |= {"constraints": {"qualifiers": qualifiers}}
    backward = forward | {"subject": "n0", "object": "n1"}
    for qedge, errors in ((forward, forward_errors), (backward, backward_errors)):
        query = graph({"n0": PHN, "n1": MOLECULE}, {"e0": qedge})
        assert score(question, retrieved_answer("q001", query, PHN_ID, NO_OVERLAP)).errors == errors


def t2d_question(**edge):
    nodes = {
        "disease": GoldNode(ids=["MONDO:0005148"], categories=["biolink:Disease"]),
        "gene": GoldNode(categories=["biolink:Gene"]),
    }
    gold = Gold(nodes=nodes, edges=[GoldEdge(**edge)])
    return QUESTION_BY_ID["q001"].model_copy(update={"gold": gold})


@pytest.mark.parametrize(
    "subject, predicates, object_, errors",
    [
        pytest.param("gene", ["biolink:gene_associated_with_condition"], "disease", [], id="as_written"),
        pytest.param("disease", ["biolink:condition_associated_with_gene"], "gene", [], id="inverse"),
        pytest.param(
            "disease",
            ["biolink:associated_with", "biolink:condition_associated_with_gene"],
            "gene",
            [],
            id="symmetric_and_inverse",
        ),
        pytest.param(
            "gene",
            ["biolink:condition_associated_with_gene"],
            "disease",
            [ErrorKind.WRONG_DIRECTION],
            id="inverse_not_turned",
        ),
        pytest.param(
            "disease",
            ["biolink:gene_associated_with_condition"],
            "gene",
            [ErrorKind.WRONG_DIRECTION],
            id="turned",
        ),
        pytest.param(
            "disease", ["biolink:genetically_associated_with"], "gene", [], id="symmetric_not_in_meta_graph"
        ),
        pytest.param(
            "disease",
            ["biolink:causes"],
            "gene",
            [ErrorKind.WRONG_LINK, ErrorKind.WRONG_DIRECTION],
            id="other_link",
        ),
        pytest.param(
            "gene",
            ["biolink:gene_associated_with_condition", "biolink:condition_associated_with_gene"],
            "disease",
            [ErrorKind.WRONG_DIRECTION],
            id="link_and_its_inverse",
        ),
        pytest.param(
            "disease",
            ["biolink:gene_associated_with_condition", "biolink:condition_associated_with_gene"],
            "gene",
            [ErrorKind.WRONG_DIRECTION],
            id="link_and_its_inverse_turned",
        ),
    ],
)
def test_each_predicate_has_its_own_direction(subject, predicates, object_, errors):
    question = t2d_question(
        subject="gene",
        object="disease",
        predicates=[
            "biolink:gene_associated_with_condition",
            "biolink:associated_with",
            "biolink:genetically_associated_with",
        ],
    )
    query = graph(
        {"disease": T2D, "gene": GENE},
        {"e0": {"subject": subject, "object": object_, "predicates": predicates}},
    )
    assert score(question, retrieved_answer("q001", query, T2D_ID, NO_OVERLAP)).errors == errors


GENE_TO_DISEASE = {
    "subject": "gene",
    "object": "disease",
    "predicates": ["biolink:gene_associated_with_condition"],
}
DISEASE_TO_GENE = {
    "subject": "disease",
    "object": "gene",
    "predicates": ["biolink:condition_associated_with_gene"],
}
VARIANT = {"biolink:subject_form_or_variant_qualifier": "genetic_variant_form"}


@pytest.mark.parametrize(
    "gold_edge, qedge, errors",
    [
        pytest.param(DISEASE_TO_GENE, GENE_TO_DISEASE, [], id="gold_written_as_the_inverse"),
        pytest.param(
            DISEASE_TO_GENE
            | {
                "predicates": ["biolink:related_to"],
                "also_right": ["biolink:condition_associated_with_gene"],
            },
            GENE_TO_DISEASE,
            [],
            id="inverse_of_an_also_right_link",
        ),
        pytest.param(
            GENE_TO_DISEASE | {"qualifiers": [VARIANT]},
            DISEASE_TO_GENE | {"constraints": {"qualifiers": [VARIANT]}},
            [ErrorKind.WRONG_DIRECTION],
            id="both_qualified",
        ),
    ],
)
def test_inverse_link(gold_edge, qedge, errors):
    query = graph({"disease": T2D, "gene": GENE}, {"e0": qedge})
    answer = retrieved_answer("q001", query, T2D_ID, NO_OVERLAP)
    assert score(t2d_question(**gold_edge), answer).errors == errors


@pytest.mark.parametrize("node_names", list(permutations("xyz")), ids="".join)
def test_none_pinned_ignores_node_order(node_names):
    nodes = {"x": MOLECULE, "y": GENE, "z": MOLECULE}
    edges = {
        "e0": {"subject": "y", "object": "x", "predicates": ["biolink:directly_physically_interacts_with"]},
        "e1": {"subject": "z", "object": "y", "predicates": ["biolink:gene_associated_with_condition"]},
    }
    query = graph({name: nodes[name] for name in node_names}, edges)
    answer = Answer(
        id="q003", refused=False, query=query, trapi_errors=[], normalized={}, retrieved=NO_OVERLAP
    )
    assert score(QUESTION_BY_ID["q003"], answer) == Score(
        id="q003",
        correct=False,
        errors=[ErrorKind.WRONG_ID, ErrorKind.WRONG_CATEGORY, ErrorKind.WRONG_LINK],
        overlap=NO_OVERLAP_SCORE,
    )


@pytest.mark.parametrize(
    "query, trapi_errors",
    [
        pytest.param(
            graph({"n0": PHN, "n1": MOLECULE}, {"e0": TREATS}),
            ["critical.trapi.validation"],
            id="validator_code",
        ),
        pytest.param(None, [], id="no_query"),
    ],
)
def test_invalid_trapi(query, trapi_errors):
    answer = Answer(id="q001", refused=False, query=query, trapi_errors=trapi_errors, normalized={})
    assert score(QUESTION_BY_ID["q001"], answer) == Score(
        id="q001", correct=False, errors=[ErrorKind.INVALID_TRAPI], overlap=NO_OVERLAP_SCORE
    )


@pytest.mark.parametrize(
    "question_id, refused, expected",
    [
        ("q004", True, []),
        ("q004", False, [ErrorKind.MISSED_REFUSAL]),
        ("q001", True, [ErrorKind.WRONG_REFUSAL]),
    ],
)
def test_refusals(question_id, refused, expected):
    answer = Answer(id=question_id, refused=refused)
    overlap = None if question_id == "q004" else NO_OVERLAP_SCORE
    assert score(QUESTION_BY_ID[question_id], answer) == Score(
        id=question_id, correct=expected == [], errors=expected, overlap=overlap
    )


@pytest.mark.parametrize(
    "trapi_errors, normalized",
    [
        pytest.param(None, PHN_ID, id="no_trapi_errors"),
        pytest.param([], None, id="no_normalized"),
    ],
)
def test_not_annotated(trapi_errors, normalized):
    answer = Answer(
        id="q001",
        refused=False,
        query=graph({"n0": PHN, "n1": MOLECULE}, {"e0": TREATS}),
        trapi_errors=trapi_errors,
        normalized=normalized,
        retrieved=NO_OVERLAP,
    )
    with pytest.raises(NotAnnotatedError, match="q001"):
        score(QUESTION_BY_ID["q001"], answer)


def retrieved_answer(question_id, query, normalized, retrieved):
    return Answer(
        id=question_id,
        refused=False,
        query=query,
        trapi_errors=[],
        normalized=normalized,
        retrieved=retrieved,
    )


Q001_RIGHT = graph({"n0": PHN, "n1": MOLECULE}, {"e0": TREATS})
Q002_DECREASED = AFFECTS | {"constraints": {"qualifiers": [DECREASED]}}


@pytest.mark.parametrize(
    "question_id, query, normalized, counts, expected, read_by_hand",
    [
        pytest.param("q001", Q001_RIGHT, PHN_ID, (16, 16, 16), [], False, id="q001_gold"),
        pytest.param(
            "q001",
            graph({"n0": PHN, "n1": {"categories": ["biolink:Drug"]}}, {"e0": TREATS}),
            PHN_ID,
            (9, 16, 9),
            [],
            False,
            id="q001_only_drug",
        ),
        pytest.param(
            "q001",
            graph({"n0": PHN, "n1": {"categories": ["biolink:NamedThing"]}}, {"e0": TREATS}),
            PHN_ID,
            (18, 16, 16),
            [ErrorKind.WRONG_CATEGORY],
            True,
            id="q001_named_thing",
        ),
        pytest.param(
            "q001",
            graph({"n0": PHN, "n1": MOLECULE}, {"e0": TREATS | {"constraints": {"sources": SOURCES}}}),
            PHN_ID,
            (5, 16, 5),
            [ErrorKind.EXTRA_FILTER],
            True,
            id="q001_filter",
        ),
        pytest.param(
            "q001",
            graph({"n0": PHN, "n1": MOLECULE}, {"e0": TREATS | {"predicates": ["biolink:related_to"]}}),
            PHN_ID,
            (202, 16, 16),
            [ErrorKind.WRONG_LINK],
            False,
            id="q001_related_to",
        ),
        pytest.param(
            "q001",
            graph({"n0": PHN | {"ids": ["MONDO:0005609"]}, "n1": MOLECULE}, {"e0": TREATS}),
            {"MONDO:0005609": {"id": "MONDO:0005609", "categories": DISEASE_TYPES}},
            (23, 16, 7),
            [ErrorKind.WRONG_ID],
            False,
            id="q001_other_disease",
        ),
        pytest.param(
            "q002",
            graph({"n0": TP53, "n1": MOLECULE}, {"e0": Q002_DECREASED | {"subject": "n0", "object": "n1"}}),
            TP53_ID,
            (951, 464, 249),
            [ErrorKind.WRONG_DIRECTION],
            False,
            id="q002_opposite_direction",
        ),
        pytest.param(
            "q002",
            graph({"n0": TP53, "n1": MOLECULE}, {"e0": AFFECTS}),
            TP53_ID,
            (1535, 464, 464),
            [ErrorKind.WRONG_QUALIFIER],
            False,
            id="q002_no_qualifiers",
        ),
        pytest.param(
            "q001",
            graph({"n0": PHN, "n1": MOLECULE}, {"e0": TREATS | {"predicates": ["biolink:causes"]}}),
            PHN_ID,
            (0, 16, 0),
            [ErrorKind.WRONG_LINK, ErrorKind.NO_ANSWERS],
            False,
            id="q001_wrong_link_without_answers",
        ),
    ],
)
def test_score_with_retriever_counts(question_id, query, normalized, counts, expected, read_by_hand):
    retrieved = retrieved_counts("Success", *counts)
    scored = score(QUESTION_BY_ID[question_id], retrieved_answer(question_id, query, normalized, retrieved))
    assert (scored.correct, scored.errors, scored.read_by_hand) == (expected == [], expected, read_by_hand)


def test_overlap_of_only_drug():
    retrieved = retrieved_counts("Success", answers=9, gold_answers=16, shared=9)
    query = graph({"n0": PHN, "n1": {"categories": ["biolink:Drug"]}}, {"e0": TREATS})
    scored = score(QUESTION_BY_ID["q001"], retrieved_answer("q001", query, PHN_ID, retrieved))
    assert scored.overlap == Overlap(precision=1.0, recall=0.5625, f1=0.72)


@pytest.mark.parametrize(
    "retrieved, expected, read_by_hand",
    [
        pytest.param(
            retrieved_counts("Failed", answers=0, gold_answers=16, shared=0),
            [ErrorKind.RETRIEVER_FAILED],
            False,
            id="failed",
        ),
        pytest.param(
            retrieved_counts("HTTP 422", answers=0, gold_answers=16, shared=0),
            [ErrorKind.RETRIEVER_FAILED],
            False,
            id="http_error",
        ),
        pytest.param(
            retrieved_counts("Success", answers=0, gold_answers=16, shared=0),
            [ErrorKind.NO_ANSWERS],
            True,
            id="no_answers",
        ),
    ],
)
def test_matching_query_that_does_not_work(retrieved, expected, read_by_hand):
    scored = score(QUESTION_BY_ID["q001"], retrieved_answer("q001", Q001_RIGHT, PHN_ID, retrieved))
    assert (scored.correct, scored.errors, scored.read_by_hand) == (False, expected, read_by_hand)
    assert scored.overlap == NO_OVERLAP_SCORE


def test_matching_query_without_retrieved():
    with pytest.raises(NotAnnotatedError, match="q001: .* no Retriever result"):
        score(QUESTION_BY_ID["q001"], retrieved_answer("q001", Q001_RIGHT, PHN_ID, None))


def test_wrong_query_without_retrieved_is_wrong_not_unannotated():
    query = graph({"n0": PHN, "n1": MOLECULE}, {"e0": TREATS | {"predicates": ["biolink:affects"]}})
    scored = score(QUESTION_BY_ID["q001"], retrieved_answer("q001", query, PHN_ID, None))
    assert scored.errors == [ErrorKind.WRONG_LINK]
    assert scored.overlap == NO_OVERLAP_SCORE


SCORES = [
    Score(id="q001", correct=True, errors=[], overlap=Overlap(precision=1.0, recall=0.5, f1=0.75)),
    Score(
        id="q002",
        correct=False,
        errors=[ErrorKind.WRONG_QUALIFIER],
        read_by_hand=True,
        overlap=Overlap(precision=0.5, recall=0.5, f1=0.5),
    ),
    Score(
        id="q003",
        correct=False,
        errors=[ErrorKind.WRONG_CATEGORY],
        overlap=Overlap(precision=0.0, recall=0.0, f1=0.0),
    ),
    Score(id="q004", correct=True, errors=[]),
]


def test_summarize():
    assert summarize(QUESTIONS, SCORES) == Summary(
        answerable=Tally(total=3, correct=1),
        one_hop=Tally(total=2, correct=1),
        two_hop=Tally(total=1, correct=0),
        refusals=Tally(total=1, correct=1),
        wrong_refusals=0,
        errors={ErrorKind.WRONG_QUALIFIER: 1, ErrorKind.WRONG_CATEGORY: 1},
        read_by_hand=1,
        overlap=Overlap(precision=1.5 / 3, recall=1.0 / 3, f1=1.25 / 3),
    )


def test_summarize_wrong_refusal():
    scores = [
        Score(
            id="q001",
            correct=False,
            errors=[ErrorKind.WRONG_REFUSAL],
            overlap=Overlap(precision=0.0, recall=0.0, f1=0.0),
        ),
        *SCORES[1:],
    ]
    assert summarize(QUESTIONS, scores) == Summary(
        answerable=Tally(total=3, correct=0),
        one_hop=Tally(total=2, correct=0),
        two_hop=Tally(total=1, correct=0),
        refusals=Tally(total=1, correct=1),
        wrong_refusals=1,
        errors={ErrorKind.WRONG_REFUSAL: 1, ErrorKind.WRONG_QUALIFIER: 1, ErrorKind.WRONG_CATEGORY: 1},
        read_by_hand=1,
        overlap=Overlap(precision=0.5 / 3, recall=0.5 / 3, f1=0.5 / 3),
    )


def test_summarize_counts_only_given_questions():
    assert summarize(QUESTIONS[:2], SCORES) == Summary(
        answerable=Tally(total=2, correct=1),
        one_hop=Tally(total=2, correct=1),
        two_hop=Tally(total=0, correct=0),
        refusals=Tally(total=0, correct=0),
        wrong_refusals=0,
        errors={ErrorKind.WRONG_QUALIFIER: 1},
        read_by_hand=1,
        overlap=Overlap(precision=1.5 / 2, recall=1.0 / 2, f1=1.25 / 2),
    )


def test_summarize_without_answerable_questions():
    assert summarize(QUESTIONS[3:], SCORES[3:]) == Summary(
        answerable=Tally(total=0, correct=0),
        one_hop=Tally(total=0, correct=0),
        two_hop=Tally(total=0, correct=0),
        refusals=Tally(total=1, correct=1),
        wrong_refusals=0,
        errors={},
        read_by_hand=0,
        overlap=None,
    )


def test_summarize_missing_score():
    with pytest.raises(ValueError, match="q004"):
        summarize(QUESTIONS, SCORES[:3])


def test_summarize_missing_overlap():
    scores = [SCORES[0], *(item.model_copy(update={"overlap": None}) for item in SCORES[1:])]
    with pytest.raises(ValueError, match="^no overlap in the scores of these questions: q002, q003$"):
        summarize(QUESTIONS, scores)


def test_summarize_duplicate_score():
    with pytest.raises(ValueError, match="q001"):
        summarize(QUESTIONS, [*SCORES, Score(id="q001", correct=False, errors=[ErrorKind.WRONG_ID])])
