import random
import re
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import duckdb
import httpx

from petrel_bench.questions.checks import check_ids, read_answer_ids
from petrel_bench.questions.golds import choice_queries, gold_to_query
from petrel_bench.questions.question import Gold, RefuseKind
from petrel_bench.questions.question_types import QuestionType, build_gold
from petrel_bench.sets.drafts import Slot, Topic, Writer, has_words, plan_label
from petrel_bench.sets.question_set import SetSettings, question_mix
from petrel_core.nameres import lookup
from petrel_core.nodenorm import get_normalized_nodes, preferred_ids
from petrel_core.retriever import post_query

FEWEST, MOST = 3, 500
RANKS = (300, 3000)
# A chemical with this many direct kinds in the graph is usually a whole group. Almost no topic with a MeSH ID
# has kinds in the graph, so groups from MeSH stay in the list.
GROUP_SIZE = 20
CONDITION, CHEMICAL, GENE, SYMPTOM = "Disease", "ChemicalEntity", "Gene", "PhenotypicFeature"
KNOWN = {
    "treats_disease": CONDITION,
    "drug_used_for": CHEMICAL,
    "trials_for_disease": CONDITION,
    "drug_trials": CHEMICAL,
    "side_effects": CHEMICAL,
    "contraindicated": CHEMICAL,
    "symptoms": CONDITION,
    "diseases_with_symptom": SYMPTOM,
    "disease_genes": CONDITION,
    "gene_diseases": GENE,
    "less_active": GENE,
    "more_active": GENE,
    "binds_protein": GENE,
    "drug_binds": CHEMICAL,
    "touches_protein": GENE,
    "processes": GENE,
    "expressed_in": GENE,
}
# "disease_genes" then "expressed_in" is left out: almost any disease reaches the same ~310 body parts.
CHAINS = [
    ("disease_genes", "binds_protein"),
    ("disease_genes", "less_active"),
    ("disease_genes", "more_active"),
    ("disease_genes", "processes"),
    ("disease_genes", "touches_protein"),
    ("symptoms", "treats_disease"),
    ("symptoms", "disease_genes"),
    ("diseases_with_symptom", "disease_genes"),
    ("treats_disease", "side_effects"),
    ("treats_disease", "drug_binds"),
    ("trials_for_disease", "drug_binds"),
    ("side_effects", "treats_disease"),
    ("drug_used_for", "disease_genes"),
    ("drug_used_for", "symptoms"),
    ("drug_binds", "gene_diseases"),
    ("drug_binds", "processes"),
    ("drug_binds", "expressed_in"),
    ("gene_diseases", "treats_disease"),
    ("gene_diseases", "symptoms"),
    ("touches_protein", "gene_diseases"),
    ("touches_protein", "binds_protein"),
]
HINTS = {
    "lay words": (CONDITION, SYMPTOM),
    "an abbreviation": (CONDITION, GENE),
    "a brand name instead of the drug's name": (CHEMICAL,),
    "a misspelling a person would really make": (CONDITION, CHEMICAL, SYMPTOM),
    "a personal story around the question": (CONDITION, CHEMICAL, SYMPTOM),
    "an older or less common name": (CONDITION, CHEMICAL, GENE),
    "a direct question with an indirect wording of what is asked": (CONDITION, CHEMICAL, GENE, SYMPTOM),
}
REFUSE_TOPICS = {
    "other_meaning": None,
    "dose": CHEMICAL,
    "personal_advice": CHEMICAL,
    "counts": CONDITION,
    "not_in_graph": GENE,
    "lab_how_to": GENE,
}
PAIRS: list[tuple[Writer, Writer]] = [
    ("claude-opus-5-6", "gpt-6.3-astra"),
    ("claude-opus-5-5", "gpt-6.2-sol"),
]
SECOND_TOPIC_TRIES = 20
TOPIC_TRIES = 200
EXAMPLE_ANSWERS = 3
WORD = re.compile(r"\w+")

RANKED_TOPICS = """
SELECT id, name FROM nodes LEFT JOIN links ON node = id
WHERE list_contains(category, $category) AND name <> ''
    AND ($category <> 'biolink:Gene' OR (starts_with(id, 'NCBIGene:') AND name = upper(name)))
ORDER BY coalesce(links, 0) DESC, id
LIMIT $count OFFSET $first
"""
GROUPS = """
SELECT object FROM read_parquet($path) WHERE predicate = 'subclass_of'
GROUP BY object HAVING count(DISTINCT subject) >= $size
"""


@dataclass(frozen=True)
class TopicGraph:
    database: duckdb.DuckDBPyConnection
    topics: dict[str, list[Topic]]

    def names(self, ids: Collection[str]) -> dict[str, str]:
        rows = self.database.execute(
            "SELECT id, name FROM nodes WHERE id IN (SELECT unnest($ids)) AND name <> ''", {"ids": list(ids)}
        ).fetchall()
        return dict(rows)

    def neighbors(self, topic_id: str) -> set[str]:
        rows = self.database.execute(
            "SELECT object FROM edges WHERE subject = $id UNION SELECT subject FROM edges WHERE object = $id",
            {"id": topic_id},
        ).fetchall()
        return {neighbor for (neighbor,) in rows}


def open_graph(folder: Path, ranks: tuple[int, int] = RANKS) -> TopicGraph:
    database = duckdb.connect()
    database.execute(
        "CREATE TABLE nodes AS SELECT id, name, category FROM read_parquet($path)",
        {"path": str(folder / "nodes.parquet")},
    )
    database.execute(
        "CREATE TABLE edges AS SELECT subject, object FROM read_parquet($path) "
        "WHERE predicate <> 'subclass_of'",
        {"path": str(folder / "edges.parquet")},
    )
    database.execute(
        "CREATE TABLE links AS SELECT node, count(*) AS links "
        "FROM (SELECT subject AS node FROM edges UNION ALL SELECT object FROM edges) GROUP BY node"
    )
    first, last = ranks
    topics = {}
    for kind in (CONDITION, CHEMICAL, GENE, SYMPTOM):
        rows = database.execute(
            RANKED_TOPICS, {"category": f"biolink:{kind}", "first": first, "count": last - first}
        ).fetchall()
        topics[kind] = [Topic(id=topic_id, name=name) for topic_id, name in rows]
    # A question about the side effects of a whole group sounds like two steps: from the group to its members,
    # then to their side effects. The gold has one step, so a model that writes both would be marked wrong.
    groups = {
        group
        for (group,) in database.execute(
            GROUPS, {"path": str(folder / "edges.parquet"), "size": GROUP_SIZE}
        ).fetchall()
    }
    topics[CHEMICAL] = [topic for topic in topics[CHEMICAL] if topic.id not in groups]
    return TopicGraph(database, topics)


def words(text: str) -> str:
    return " ".join(WORD.findall(text.lower()))


def load_avoid_lists(folder: Path) -> tuple[set[str], str]:
    avoid_ids = set((folder / "used_ids.txt").read_text(encoding="utf-8").split())
    return avoid_ids, words((folder / "used_text.txt").read_text(encoding="utf-8"))


@dataclass(frozen=True)
class Answerable:
    topic: Topic
    gold: Gold
    answers: dict[str, str]


class PlanPicker:
    def __init__(
        self,
        settings: SetSettings,
        graph: TopicGraph,
        avoid_ids: set[str],
        avoid_text: str,
        table: dict[str, QuestionType],
        retriever: httpx.Client,
        nameres: httpx.Client,
        log: Callable[[str], None],
    ) -> None:
        self.settings = settings
        self.rng = random.Random(settings.seed)
        self.graph = graph
        self.used_ids = set(avoid_ids)
        # The avoid text never changes, so its check runs once per topic
        self.topics = {
            kind: [
                topic for topic in topics if (name := words(topic.name)) and not has_words(avoid_text, name)
            ]
            for kind, topics in graph.topics.items()
        }
        self.table = table
        self.retriever = retriever
        self.nameres = nameres
        self.log = log
        self.checked_pairs: set[tuple[str, ...]] = set()
        self.skipped_pairs: set[tuple[str, ...]] = set()
        self.plans: list[Slot] = []

    def pick_topic(self, kind: str, avoid_ids: set[str]) -> Topic:
        candidates = [topic for topic in self.topics[kind] if topic.id not in avoid_ids]
        if not candidates:
            raise ValueError(f"no {kind} topic is left to pick")
        return self.rng.choice(candidates)

    def answers(self, query: dict[str, Any], topic_id: str) -> dict[str, str]:
        reply = post_query(query, self.retriever)
        if reply["status"] != "Success":
            return {}
        answer_ids = read_answer_ids(reply, "answer") - {topic_id}
        names = self.graph.names(answer_ids)
        return {answer_id: names.get(answer_id, answer_id) for answer_id in answer_ids}

    # Tells if another entry of any kind has the topic's exact name. A drug can be in the graph a second time
    # as a protein, and a right ID can lead to that entry, which lacks the links the gold asks for.
    # A gene is compared with human genes only, because the same gene in other species has the same name.
    def shares_name(self, topic: Topic, kind: str) -> bool:
        name = topic.name.lower()
        hits = lookup(topic.name, self.nameres, "biolink:Gene" if kind == GENE else None)
        return any(hit["curie"] != topic.id and hit["label"].lower() == name for hit in hits)

    def gold_for(self, types: tuple[str, ...], topic: Topic) -> Gold:
        return build_gold([self.table[name] for name in types], topic.id, [f"biolink:{KNOWN[types[0]]}"])

    def try_topic(self, types: tuple[str, ...], topic: Topic) -> Answerable | None:
        gold = self.gold_for(types, topic)
        first, *others = [query for _, query in choice_queries(gold)]
        answers = self.answers(first, topic.id)
        if not FEWEST <= len(answers) <= MOST:
            return None
        if len(types) == 2 and len(answers.keys() & self.graph.neighbors(topic.id)) * 2 > len(answers):
            return None
        if not all(self.answers(query, topic.id) for query in others):
            return None
        if self.shares_name(topic, KNOWN[types[0]]):
            return None
        # The reader step stops on such an ID after every draft is paid. Last, so only a topic that
        # passed the other checks costs a lookup
        if check_ids(gold, preferred_ids(get_normalized_nodes(gold.pinned_ids, self.nameres))):
            return None
        return Answerable(topic, gold, answers)

    def find_answerable(self, types: tuple[str, ...]) -> Answerable | None:
        label = "+".join(types)
        for attempt in range(1, TOPIC_TRIES + 1):
            found = self.try_topic(types, self.pick_topic(KNOWN[types[0]], self.used_ids))
            if found:
                self.log(f"{label}: {len(found.answers)} answers, try {attempt}")
                return found
        self.log(f"{label}: no topic in {TOPIC_TRIES} tries")
        return None

    def depends_on_topic(self, types: tuple[str, ...], found: Answerable) -> bool:
        for _ in range(SECOND_TOPIC_TRIES):
            second = self.pick_topic(KNOWN[types[0]], self.used_ids | {found.topic.id})
            second_answers = self.answers(gold_to_query(self.gold_for(types, second)), second.id)
            if second_answers:
                shared = found.answers.keys() & second_answers.keys()
                return len(shared) * 2 <= min(len(found.answers), len(second_answers))
        return True

    def add(
        self,
        topic_kind: str | None,
        topic: Topic | None,
        types: tuple[str, ...] = (),
        gold: Gold | None = None,
        example_answers: Sequence[str] = (),
        refuse_kind: RefuseKind | None = None,
    ) -> None:
        number = self.settings.first + len(self.plans)
        self.plans.append(
            Slot(
                id=f"{self.settings.split}{number:03}",
                split=self.settings.split,
                kind="answer" if refuse_kind is None else "refuse",
                types=list(types),
                topic=topic,
                gold=gold,
                refuse_kind=refuse_kind,
                hint=self.pick_hint(topic_kind),
                example_answers=list(example_answers),
                writers=PAIRS[number % 2],
            )
        )
        if topic:
            self.used_ids.add(topic.id)

    # Picks a way to make the question hard that suits the kind of topic. A plan without a topic gets none
    def pick_hint(self, topic_kind: str | None) -> str:
        hints = [hint for hint, kinds in HINTS.items() if topic_kind in kinds]
        return self.rng.choice(hints) if hints else ""

    # Makes the plan that takes the place of a dropped one. It keeps the ID, the kind, the question types,
    # the refusal kind and the writers. It gets a new topic that passes the topic checks of a first pick,
    # a new hint and, for an answer, a new gold and example answers. The check of a two-hop type, whether
    # a second topic gives mostly the same answers, is left out: the type passed it when the set was made.
    # Its own seed makes the pick the same on a rerun after a stop, and the count of earlier replacements
    # of the ID makes a second replacement differ from the first.
    def new_plan(self, old: Slot, earlier: int) -> Slot:
        self.rng = random.Random(f"{self.settings.seed}:{old.id}:{earlier}")
        changes: dict[str, object]
        if old.refuse_kind is not None:
            topic_kind = REFUSE_TOPICS[old.refuse_kind]
            topic = self.pick_topic(topic_kind, self.used_ids) if topic_kind else None
            changes = {"topic": topic, "hint": self.pick_hint(topic_kind)}
        else:
            types = tuple(old.types)
            # The table can change after the set was made
            if unknown := [name for name in types if name not in self.table]:
                raise ValueError(f"no question type is named {unknown[0]}")
            found = self.find_answerable(types)
            if found is None:
                raise ValueError(f"no topic passed the checks in {TOPIC_TRIES} tries")
            examples = self.rng.sample(sorted(found.answers.values()), EXAMPLE_ANSWERS)
            topic = found.topic
            changes = {
                "topic": topic,
                "gold": found.gold,
                "hint": self.pick_hint(KNOWN[types[0]]),
                "example_answers": examples,
            }
        if topic:
            self.used_ids.add(topic.id)
        return Slot.model_validate(old.model_dump() | changes)

    def add_answerable(self, pool: Sequence[tuple[str, ...]], count: int) -> None:
        wanted = len(self.plans) + count
        while len(self.plans) < wanted:
            order = [types for types in pool if types not in self.skipped_pairs]
            self.rng.shuffle(order)
            before = len(self.plans)
            for types in order:
                if len(self.plans) == wanted:
                    break
                found = self.find_answerable(types)
                if found is None:
                    continue
                examples = self.rng.sample(sorted(found.answers.values()), EXAMPLE_ANSWERS)
                if len(types) == 2 and types not in self.checked_pairs:
                    self.checked_pairs.add(types)
                    if not self.depends_on_topic(types, found):
                        self.skipped_pairs.add(types)
                        self.log(
                            f"{'+'.join(types)}: a second topic gives mostly the same answers, type skipped"
                        )
                        continue
                self.add(KNOWN[types[0]], found.topic, types, found.gold, examples)
            # Without this, a Retriever that answers nothing keeps the loop asking it forever
            if len(self.plans) == before:
                raise ValueError("no question type got a plan in a whole round of types")

    def add_refusals(self, count: int) -> None:
        order: list[str] = []
        for _ in range(count):
            if not order:
                order = list(REFUSE_TOPICS)
                self.rng.shuffle(order)
            refuse_kind = order.pop(0)
            topic_kind = REFUSE_TOPICS[refuse_kind]
            topic = self.pick_topic(topic_kind, self.used_ids) if topic_kind else None
            self.add(topic_kind, topic, refuse_kind=RefuseKind(refuse_kind))


def pick_plans(
    settings: SetSettings,
    graph: TopicGraph,
    avoid_ids: set[str],
    avoid_text: str,
    table: dict[str, QuestionType],
    retriever: httpx.Client,
    nameres: httpx.Client,
    log: Callable[[str], None],
) -> list[Slot]:
    picker = PlanPicker(settings, graph, avoid_ids, avoid_text, table, retriever, nameres, log)
    one_hop, two_hop, refuse = question_mix(settings.count)
    picker.add_answerable([(name,) for name in table], one_hop)
    picker.add_answerable(CHAINS, two_hop)
    picker.add_refusals(refuse)
    return picker.plans


# Makes a new plan for each dropped one, in the given order. One picker makes them all, so a later plan
# never gets the topic that an earlier one just got. Each dropped plan comes with the count of its
# earlier replacements, which seeds its pick.
def pick_new_plans(
    settings: SetSettings,
    graph: TopicGraph,
    avoid_ids: set[str],
    avoid_text: str,
    table: dict[str, QuestionType],
    retriever: httpx.Client,
    nameres: httpx.Client,
    log: Callable[[str], None],
    dropped: list[tuple[Slot, int]],
) -> list[Slot]:
    picker = PlanPicker(settings, graph, avoid_ids, avoid_text, table, retriever, nameres, log)
    new_plans = []
    for old, earlier in dropped:
        try:
            new_plans.append(picker.new_plan(old, earlier))
        except ValueError as error:
            raise ValueError(f"cannot make a new {old.id} ({plan_label(old)}): {error}") from error
    return new_plans
