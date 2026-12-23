import json
from pathlib import Path

import duckdb
import httpx
import pytest

from petrel_bench.questions.question_types import build_gold, load_question_types
from petrel_bench.sets.drafts import Slot, Topic
from petrel_bench.sets.question_set import SetSettings
from petrel_bench.sets.random_topics import TopicGraph, load_avoid_lists, open_graph, pick_plans

TABLE = load_question_types(Path(__file__).parents[2] / "benchmark" / "question_types.yaml")
TREATS_DISEASE = {"treats_disease": TABLE["treats_disease"]}
ALS = ("MONDO:0004976", "amyotrophic lateral sclerosis", ["biolink:Disease"])
MADE_UP_DISEASE = ("MONDO:9900001", "made-up disease 1", ["biolink:Disease"])
MADE_UP = range(1, 12)
EVERY_KIND = [
    ALS,
    ("CHEBI:5855", "ibuprofen", ["biolink:ChemicalEntity"]),
    ("NCBIGene:7157", "TP53", ["biolink:Gene"]),
    ("NCBIGene:672", "BRCA1", ["biolink:Gene"]),
    *[(f"MONDO:99{n:05}", f"made-up disease {n}", ["biolink:Disease"]) for n in MADE_UP],
    *[(f"CHEBI:99{n:05}", f"made-up chemical {n}", ["biolink:ChemicalEntity"]) for n in MADE_UP],
    *[(f"NCBIGene:99{n:05}", f"MADEUP{n}", ["biolink:Gene"]) for n in MADE_UP],
    *[(f"HP:99{n:05}", f"made-up symptom {n}", ["biolink:PhenotypicFeature"]) for n in MADE_UP],
]
# Seed 3 also draws disease_genes+binds_protein and symptoms+treats_disease, which start from a disease
TWO_HOP_WITHOUT_DISEASES = [
    ["drug_binds", "processes"],
    ["touches_protein", "gene_diseases"],
    ["drug_used_for", "symptoms"],
]


def write_graph(folder: Path, nodes: list[tuple], edges: list[tuple[str, str, str]]) -> None:
    database = duckdb.connect()
    database.execute("CREATE TABLE nodes (id VARCHAR, name VARCHAR, category VARCHAR[])")
    database.execute("CREATE TABLE edges (subject VARCHAR, predicate VARCHAR, object VARCHAR)")
    database.executemany("INSERT INTO nodes VALUES (?, ?, ?)", nodes)
    if edges:
        database.executemany("INSERT INTO edges VALUES (?, ?, ?)", edges)
    database.execute(f"COPY nodes TO '{folder / 'nodes.parquet'}' (FORMAT parquet)")
    database.execute(f"COPY edges TO '{folder / 'edges.parquet'}' (FORMAT parquet)")


def small_graph(
    folder: Path, nodes: list[tuple], edges: list[tuple[str, str, str]] | None = None
) -> TopicGraph:
    write_graph(folder, nodes, edges or [])
    return open_graph(folder, ranks=(0, 100))


def four_answers(topic_id: str) -> list[str]:
    return [f"{topic_id}-answer-{n}" for n in range(1, 5)]


def fake_retriever(
    answers_of=lambda topic_id, query_graph: four_answers(topic_id), failing: frozenset[str] = frozenset()
) -> httpx.Client:
    def respond(request):
        query_graph = json.loads(request.content)["message"]["query_graph"]
        topic_id = next(node["ids"][0] for node in query_graph["nodes"].values() if "ids" in node)
        results = [
            {"node_bindings": {"answer": {"ids": [answer]}}} for answer in answers_of(topic_id, query_graph)
        ]
        status = "Failed" if topic_id in failing else "Success"
        return httpx.Response(200, json={"status": status, "message": {"results": results}})

    return httpx.Client(base_url="http://retriever.test", transport=httpx.MockTransport(respond))


def fake_nameres(
    hits_by_name: dict[str, list[dict[str, str]]],
    asked: list[dict[str, str]] | None = None,
    preferred: dict[str, str | None] | None = None,
) -> httpx.Client:
    def respond(request):
        if request.method == "POST":
            # Node Normalization gives each ID as its own preferred ID, unless preferred names another or None
            curies = json.loads(request.content)["curies"]
            ids = {curie: (preferred or {}).get(curie, curie) for curie in curies}
            return httpx.Response(
                200,
                json={
                    curie: {"id": {"identifier": id_}, "type": []} if id_ else None
                    for curie, id_ in ids.items()
                },
            )
        if asked is not None:
            asked.append(dict(request.url.params))
        return httpx.Response(200, json=hits_by_name.get(request.url.params["string"], []))

    return httpx.Client(transport=httpx.MockTransport(respond))


def pick(
    graph: TopicGraph,
    settings: SetSettings,
    table=TABLE,
    retriever: httpx.Client | None = None,
    nameres: httpx.Client | None = None,
    avoid_ids: frozenset[str] = frozenset(),
    avoid_text: str = "",
) -> tuple[list[Slot], list[str]]:
    logged: list[str] = []
    plans = pick_plans(
        settings,
        graph,
        set(avoid_ids),
        avoid_text,
        table,
        retriever or fake_retriever(),
        nameres or fake_nameres({}),
        logged.append,
    )
    return plans, logged


def dev_settings(count: int, seed: int, first: int = 1) -> SetSettings:
    return SetSettings(count=count, split="dev", seed=seed, first=first)


@pytest.mark.parametrize(
    ("ranks", "topics"),
    [
        (
            (0, 10),
            {
                "Disease": [
                    Topic(id="MONDO:0004976", name="amyotrophic lateral sclerosis"),
                    Topic(id="MONDO:9900001", name="made-up disease 1"),
                    Topic(id="MONDO:9900002", name="made-up disease 2"),
                ],
                "ChemicalEntity": [Topic(id="CHEBI:5855", name="ibuprofen")],
                "Gene": [Topic(id="NCBIGene:672", name="BRCA1"), Topic(id="NCBIGene:7157", name="TP53")],
                "PhenotypicFeature": [Topic(id="MONDO:9900001", name="made-up disease 1")],
            },
        ),
        (
            (1, 2),
            {
                "Disease": [Topic(id="MONDO:9900001", name="made-up disease 1")],
                "ChemicalEntity": [],
                "Gene": [Topic(id="NCBIGene:7157", name="TP53")],
                "PhenotypicFeature": [],
            },
        ),
    ],
)
def test_open_graph_ranks_topics_by_links(tmp_path, ranks, topics):
    nodes = [
        ALS,
        ("MONDO:9900001", "made-up disease 1", ["biolink:Disease", "biolink:PhenotypicFeature"]),
        ("MONDO:9900002", "made-up disease 2", ["biolink:Disease"]),
        ("MONDO:9900003", None, ["biolink:Disease"]),
        ("CHEBI:5855", "ibuprofen", ["biolink:ChemicalEntity", "biolink:Drug"]),
        ("NCBIGene:7157", "TP53", ["biolink:Gene"]),
        ("NCBIGene:672", "BRCA1", ["biolink:Gene"]),
        ("NCBIGene:9900001", "Made-up gene", ["biolink:Gene"]),
        ("HGNC:9900002", "MADEUP2", ["biolink:Gene"]),
    ]
    # Counted with subclass_of, made-up disease 2 would rank above made-up disease 1
    edges = [
        ("NCBIGene:7157", "gene_associated_with_condition", "MONDO:0004976"),
        ("NCBIGene:672", "gene_associated_with_condition", "MONDO:0004976"),
        ("CHEBI:5855", "treats", "MONDO:9900001"),
        ("MONDO:9900002", "subclass_of", "MONDO:0004976"),
        ("MONDO:9900002", "subclass_of", "MONDO:9900001"),
        ("MONDO:9900002", "subclass_of", "MONDO:9900003"),
    ]
    write_graph(tmp_path, nodes, edges)
    assert open_graph(tmp_path, ranks).topics == topics


def test_open_graph_leaves_out_groups_of_chemicals(tmp_path):
    chemical, disease = ["biolink:ChemicalEntity"], ["biolink:Disease"]
    nodes = [
        ("CHEBI:9900001", "made-up group", chemical),
        ("CHEBI:9900002", "made-up chemical", chemical),
        ("MONDO:9900001", "made-up disease", disease),
    ]
    kinds = [("CHEBI:9900001", 20), ("CHEBI:9900002", 19), ("MONDO:9900001", 20)]
    edges = [(f"{id_}-kind-{n}", "subclass_of", id_) for id_, count in kinds for n in range(count)]
    # The same link from a second source is not one more kind
    edges += [("CHEBI:9900002-kind-0", "subclass_of", "CHEBI:9900002")]
    # A gene that the chemical touches is not a kind of it
    edges += [("NCBIGene:7157", "interacts_with", "CHEBI:9900002")]
    topics = small_graph(tmp_path, nodes, edges).topics
    assert topics["ChemicalEntity"] == [Topic(id="CHEBI:9900002", name="made-up chemical")]
    assert topics["Disease"] == [Topic(id="MONDO:9900001", name="made-up disease")]


def test_load_avoid_lists(tmp_path):
    (tmp_path / "used_ids.txt").write_text("MONDO:0004976\nCHEBI:5855\n\n")
    (tmp_path / "used_text.txt").write_text("My mom has ALS.\nCan Ibuprofen  help her?\n")
    assert load_avoid_lists(tmp_path) == (
        {"MONDO:0004976", "CHEBI:5855"},
        "my mom has als can ibuprofen help her",
    )


def test_same_seed_gives_the_same_plans(tmp_path):
    graph = small_graph(tmp_path, EVERY_KIND)
    first, _ = pick(graph, dev_settings(10, seed=5))
    again, _ = pick(graph, dev_settings(10, seed=5))
    other, _ = pick(graph, dev_settings(10, seed=6))
    assert first == again
    assert first != other


def test_plans_follow_the_mix_and_numbering(tmp_path):
    graph = small_graph(tmp_path, EVERY_KIND)
    plans, _ = pick(graph, dev_settings(10, seed=5, first=11))
    opus_5_5, opus_5_6 = ("claude-opus-5-5", "gpt-6.2-sol"), ("claude-opus-5-6", "gpt-6.3-astra")
    assert [plan.id for plan in plans] == [f"dev{number:03}" for number in range(11, 21)]
    assert [plan.kind for plan in plans] == ["answer"] * 8 + ["refuse"] * 2
    assert [len(plan.types) for plan in plans] == [1] * 5 + [2] * 3 + [0] * 2
    assert [plan.writers for plan in plans] == [opus_5_5, opus_5_6] * 5
    assert [plan.gold is None for plan in plans] == [False] * 8 + [True] * 2
    assert [plan.refuse_kind is None for plan in plans] == [True] * 8 + [False] * 2


def test_a_topic_is_used_once_in_a_set(tmp_path):
    graph = small_graph(tmp_path, EVERY_KIND)
    repeated = []
    for seed in range(10):
        plans, _ = pick(graph, dev_settings(10, seed))
        topic_ids = [plan.topic.id for plan in plans if plan.topic]
        repeated += [topic_id for topic_id in set(topic_ids) if topic_ids.count(topic_id) > 1]
    assert repeated == []


@pytest.mark.parametrize(
    ("avoid_ids", "avoid_text", "als_name"),
    [
        (frozenset({"MONDO:0004976"}), "", "amyotrophic lateral sclerosis"),
        (frozenset(), "my mom has amyotrophic lateral sclerosis and", "Amyotrophic  Lateral-Sclerosis"),
    ],
    ids=["by ID", "by name words"],
)
def test_avoided_topics_are_never_picked(tmp_path, avoid_ids, avoid_text, als_name):
    graph = small_graph(tmp_path, [("MONDO:0004976", als_name, ["biolink:Disease"]), MADE_UP_DISEASE])
    topics = set()
    for seed in range(10):
        plans, _ = pick(
            graph, dev_settings(1, seed), TREATS_DISEASE, avoid_ids=avoid_ids, avoid_text=avoid_text
        )
        topics.add(plans[0].topic)
    assert topics == {Topic(id="MONDO:9900001", name="made-up disease 1")}


def test_topic_with_too_few_answers_is_skipped(tmp_path):
    graph = small_graph(
        tmp_path, [ALS, MADE_UP_DISEASE, ("CHEBI:5855", "ibuprofen", ["biolink:ChemicalEntity"])]
    )
    answers = {
        "MONDO:0004976": ["CHEBI:9900001", "CHEBI:9900002"],
        "MONDO:9900001": ["MONDO:9900001", "CHEBI:5855", "CHEBI:9900001", "CHEBI:9900002", "CHEBI:9900003"],
    }
    retriever = fake_retriever(lambda topic_id, query_graph: answers[topic_id])
    plans, logged = pick(graph, dev_settings(1, seed=6), TREATS_DISEASE, retriever)
    assert plans == [
        Slot(
            id="dev001",
            split="dev",
            kind="answer",
            types=["treats_disease"],
            topic=Topic(id="MONDO:9900001", name="made-up disease 1"),
            gold=build_gold([TABLE["treats_disease"]], "MONDO:9900001", ["biolink:Disease"]),
            hint="an abbreviation",
            example_answers=["CHEBI:9900003", "CHEBI:9900001", "ibuprofen"],
            writers=("claude-opus-5-5", "gpt-6.2-sol"),
        )
    ]
    assert logged == ["treats_disease: 4 answers, try 2"]


def without_answers_for_applied_to_treat(topic_id, query_graph):
    predicates = [edge["predicates"] for edge in query_graph["edges"].values()]
    return [] if predicates == [["biolink:applied_to_treat"]] else four_answers(topic_id)


@pytest.mark.parametrize(
    ("als_answers", "failing"),
    [
        (lambda topic_id, query_graph: [f"CHEBI:99{n:05}" for n in range(501)], frozenset()),
        (lambda topic_id, query_graph: four_answers(topic_id), frozenset({"MONDO:0004976"})),
        (without_answers_for_applied_to_treat, frozenset()),
    ],
    ids=["too many answers", "Retriever failed", "a choice query without answers"],
)
def test_topic_failing_another_answer_check_is_skipped(tmp_path, als_answers, failing):
    graph = small_graph(tmp_path, [ALS, MADE_UP_DISEASE])

    def answers_of(topic_id, query_graph):
        return als_answers(topic_id, query_graph) if topic_id == ALS[0] else four_answers(topic_id)

    plans, logged = pick(graph, dev_settings(1, seed=6), TREATS_DISEASE, fake_retriever(answers_of, failing))
    assert [plan.topic for plan in plans] == [Topic(id="MONDO:9900001", name="made-up disease 1")]
    assert logged == ["treats_disease: 4 answers, try 2"]


@pytest.mark.parametrize("als_preferred", ["MONDO:9900099", None], ids=["another preferred ID", "unknown"])
def test_topic_that_node_normalization_does_not_prefer_is_skipped(tmp_path, als_preferred):
    graph = small_graph(tmp_path, [ALS, MADE_UP_DISEASE])
    nameres = fake_nameres({}, preferred={ALS[0]: als_preferred})
    plans, logged = pick(graph, dev_settings(1, seed=6), TREATS_DISEASE, nameres=nameres)
    assert [plan.topic for plan in plans] == [Topic(id="MONDO:9900001", name="made-up disease 1")]
    assert logged == ["treats_disease: 4 answers, try 2"]


@pytest.mark.parametrize(
    ("type_name", "category", "taken", "free", "searched_kind"),
    [
        (
            "binds_protein",
            "biolink:Gene",
            Topic(id="NCBIGene:7157", name="TP53"),
            Topic(id="NCBIGene:672", name="BRCA1"),
            {"biolink_type": "biolink:Gene", "only_taxa": "NCBITaxon:9606"},
        ),
        (
            "drug_binds",
            "biolink:ChemicalEntity",
            Topic(id="CHEBI:9900001", name="Made-up chemical 1"),
            Topic(id="CHEBI:5855", name="ibuprofen"),
            {},
        ),
    ],
    ids=["a gene among human genes", "a chemical among entries of any kind"],
)
def test_topic_whose_name_another_entry_has_is_skipped(
    tmp_path, type_name, category, taken, free, searched_kind
):
    graph = small_graph(tmp_path, [(topic.id, topic.name, [category]) for topic in (taken, free)])
    hits_by_name = {
        taken.name: [
            {"curie": taken.id, "label": taken.name},
            {"curie": "UMLS:C9900001", "label": taken.name.lower()},
        ],
        free.name: [
            {"curie": free.id, "label": free.name},
            {"curie": "UMLS:C9900002", "label": f"{free.name} product"},
        ],
    }
    asked: list[dict[str, str]] = []
    table = {type_name: TABLE[type_name]}
    plans, logged = pick(graph, dev_settings(1, seed=7), table, nameres=fake_nameres(hits_by_name, asked))
    assert [plan.topic for plan in plans] == [free]
    assert logged == [f"{type_name}: 4 answers, try 2"]
    search = {"limit": "10", "autocomplete": "false", **searched_kind}
    assert asked == [{"string": taken.name, **search}, {"string": free.name, **search}]


def test_two_hop_type_is_skipped_when_a_second_topic_shares_most_answers(tmp_path):
    graph = small_graph(tmp_path, EVERY_KIND)

    def answers_of(topic_id, query_graph):
        return four_answers("MONDO:shared") if topic_id.startswith("MONDO:") else four_answers(topic_id)

    plans, logged = pick(graph, dev_settings(10, seed=3), retriever=fake_retriever(answers_of))
    assert [line for line in logged if "skipped" in line] == [
        "disease_genes+binds_protein: a second topic gives mostly the same answers, type skipped",
        "symptoms+treats_disease: a second topic gives mostly the same answers, type skipped",
    ]
    assert [plan.types for plan in plans if len(plan.types) == 2] == TWO_HOP_WITHOUT_DISEASES


def test_two_hop_topic_whose_answers_are_mostly_neighbors_is_skipped(tmp_path):
    diseases = [node for node in EVERY_KIND if node[0].startswith("MONDO:")]
    edges = [(answer, "treats", node[0]) for node in diseases for answer in four_answers(node[0])[:3]]
    graph = small_graph(tmp_path, EVERY_KIND, edges)
    plans, logged = pick(graph, dev_settings(10, seed=3))
    assert [line for line in logged if "no topic" in line] == [
        "disease_genes+binds_protein: no topic in 200 tries",
        "symptoms+treats_disease: no topic in 200 tries",
    ]
    assert [plan.types for plan in plans if len(plan.types) == 2] == TWO_HOP_WITHOUT_DISEASES


@pytest.mark.parametrize(
    ("failing", "avoid_ids", "message"),
    [
        (frozenset({ALS[0]}), frozenset(), "no question type got a plan in a whole round of types"),
        (frozenset(), frozenset({ALS[0]}), "no Disease topic is left to pick"),
    ],
    ids=["Retriever fails every query", "every topic avoided"],
)
def test_picking_that_cannot_finish_stops(tmp_path, failing, avoid_ids, message):
    graph = small_graph(tmp_path, [ALS])
    with pytest.raises(ValueError, match=f"^{message}$"):
        pick(
            graph,
            dev_settings(1, seed=1),
            TREATS_DISEASE,
            fake_retriever(failing=failing),
            avoid_ids=avoid_ids,
        )
