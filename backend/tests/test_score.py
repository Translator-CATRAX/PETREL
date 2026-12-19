from pathlib import Path

import pytest

from ploverai.core.question import load_questions
from ploverai.core.score import Answer, ErrorKind, NotAnnotatedError, Score, Summary, Tally, score, summarize

QUESTIONS = load_questions(Path(__file__).parent / "data" / "questions")
QUESTION_BY_ID = {question.id: question for question in QUESTIONS}


def graph(nodes, edges):
    return {"message": {"query_graph": {"nodes": nodes, "edges": edges}}}


PHN = {"ids": ["MONDO:0041052"], "categories": ["biolink:Disease"]}
MOLECULE = {"categories": ["biolink:SmallMolecule"]}
TREATS = {"subject": "n1", "object": "n0", "predicates": ["biolink:treats"]}
PHN_ID = {"MONDO:0041052": "MONDO:0041052"}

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
TP53_ID = {"NCBIGene:7157": "NCBIGene:7157"}

T2D = {"ids": ["MONDO:0005148"], "categories": ["biolink:Disease"]}
GENE = {"categories": ["biolink:Gene"]}
LINKED = {"subject": "y", "object": "x", "predicates": ["biolink:gene_associated_with_condition"]}
BINDS = {"subject": "z", "object": "y", "predicates": ["biolink:directly_physically_interacts_with"]}
T2D_ID = {"MONDO:0005148": "MONDO:0005148"}


@pytest.mark.parametrize(
    "question_id, query, normalized, expected",
    [
        pytest.param("q001", graph({"n0": PHN, "n1": MOLECULE}, {"e0": TREATS}), PHN_ID, [], id="other_keys"),
        pytest.param(
            "q001",
            graph({"n0": PHN | {"ids": ["UMLS:C0032768"]}, "n1": MOLECULE}, {"e0": TREATS}),
            {"UMLS:C0032768": "MONDO:0041052"},
            [],
            id="equivalent_id",
        ),
        pytest.param(
            "q001",
            graph({"n0": PHN | {"ids": ["MONDO:0005148"]}, "n1": MOLECULE}, {"e0": TREATS}),
            {"MONDO:0005148": "MONDO:0005148"},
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
            graph({"n0": PHN, "n1": {"categories": ["biolink:Gene"]}}, {"e0": TREATS}),
            PHN_ID,
            [ErrorKind.WRONG_CATEGORY],
            id="gene_answer",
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
            [ErrorKind.WRONG_CATEGORY],
            id="pinned_gene",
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
            [ErrorKind.WRONG_SHAPE],
            id="none_pinned",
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
            graph({"x": T2D, "y": GENE, "z": MOLECULE}, {"e0": LINKED, "e1": BINDS}),
            T2D_ID,
            [],
            id="q003_right",
        ),
        pytest.param(
            "q003",
            graph(
                {"x": T2D, "y": GENE, "z": MOLECULE},
                {"e0": LINKED, "e1": BINDS | {"subject": "y", "object": "z"}},
            ),
            T2D_ID,
            [],
            id="q003_symmetric",
        ),
        pytest.param(
            "q003",
            graph(
                {"x": T2D, "y": {"categories": ["biolink:Protein"]}, "z": MOLECULE},
                {"e0": LINKED, "e1": BINDS},
            ),
            T2D_ID,
            [ErrorKind.WRONG_CATEGORY],
            id="q003_protein",
        ),
        pytest.param(
            "q003",
            graph({"x": T2D, "y": GENE, "z": MOLECULE}, {"e0": LINKED, "e1": LINKED}),
            T2D_ID,
            [ErrorKind.WRONG_SHAPE],
            id="q003_two_edges_same_pair",
        ),
    ],
)
def test_score(question_id, query, normalized, expected):
    answer = Answer(id=question_id, refused=False, query=query, trapi_errors=[], normalized=normalized)
    assert score(QUESTION_BY_ID[question_id], answer) == Score(
        id=question_id, correct=expected == [], errors=expected
    )


def test_invalid_trapi():
    answer = Answer(
        id="q001",
        refused=False,
        query=graph({"n0": PHN, "n1": MOLECULE}, {"e0": TREATS}),
        trapi_errors=["critical.trapi.validation"],
        normalized={},
    )
    assert score(QUESTION_BY_ID["q001"], answer) == Score(
        id="q001", correct=False, errors=[ErrorKind.INVALID_TRAPI]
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
    assert score(QUESTION_BY_ID[question_id], answer) == Score(
        id=question_id, correct=expected == [], errors=expected
    )


def test_not_annotated():
    answer = Answer(
        id="q001",
        refused=False,
        query=graph({"n0": PHN, "n1": MOLECULE}, {"e0": TREATS}),
        trapi_errors=None,
        normalized=PHN_ID,
    )
    with pytest.raises(NotAnnotatedError, match="q001"):
        score(QUESTION_BY_ID["q001"], answer)


SCORES = [
    Score(id="q001", correct=True, errors=[]),
    Score(id="q002", correct=False, errors=[ErrorKind.WRONG_QUALIFIER]),
    Score(id="q003", correct=False, errors=[ErrorKind.WRONG_CATEGORY]),
    Score(id="q004", correct=True, errors=[]),
]


def test_summarize():
    assert summarize(QUESTIONS, SCORES) == Summary(
        total=4,
        correct=2,
        one_hop=Tally(total=2, correct=1),
        two_hop=Tally(total=1, correct=0),
        refusals=Tally(total=1, correct=1),
        wrong_refusals=0,
        errors={ErrorKind.WRONG_QUALIFIER: 1, ErrorKind.WRONG_CATEGORY: 1},
    )


def test_summarize_missing_score():
    with pytest.raises(ValueError, match="q004"):
        summarize(QUESTIONS, SCORES[:3])


def test_summarize_duplicate_score():
    with pytest.raises(ValueError, match="q001"):
        summarize(QUESTIONS, [*SCORES, Score(id="q001", correct=False, errors=[ErrorKind.WRONG_ID])])
