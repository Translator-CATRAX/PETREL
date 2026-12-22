import re
from collections.abc import Callable, Iterator
from itertools import groupby
from operator import itemgetter
from pathlib import Path
from typing import Any, Literal, Self

import httpx
from pydantic import Field, model_validator

from petrel_bench.questions.checks import check_golds_in_use
from petrel_bench.questions.question import Gold, Model, RefuseKind, counted
from petrel_bench.questions.question_types import QuestionType
from petrel_core.nameres import find_ids
from petrel_core.nodenorm import get_normalized_nodes, preferred_ids

# Claude Fable 5.2 wrote and read in the first dev sets, so their files still name it
Writer = Literal["claude-fable-5-2", "claude-opus-5-6", "gpt-6.3-astra", "claude-opus-5-5", "gpt-6.2-sol"]
WRITERS: tuple[Writer, ...] = ("claude-opus-5-6", "gpt-6.3-astra", "claude-opus-5-5", "gpt-6.2-sol")

Ask = Callable[[str, str, dict[str, Any]], dict[str, Any]]

REASONS = {
    RefuseKind.OTHER_MEANING: (
        "it uses a medical word in a meaning that has nothing to do with medicine, such as a computer virus"
    ),
    RefuseKind.DOSE: "it asks for an amount, or for how or when to take something",
    RefuseKind.PERSONAL_ADVICE: "it asks what one person should do about their own health",
    RefuseKind.COUNTS: (
        "it asks for a number, such as how many people have a disease or how often something happens"
    ),
    RefuseKind.NOT_IN_GRAPH: (
        "it asks for single variants (mutations) of the gene, and the graph has no facts about variants"
    ),
    RefuseKind.LAB_HOW_TO: "it asks how to do an experiment in the lab",
}
NO_TOPIC = "something outside medicine that shares a word with medicine"

CURIE = re.compile(r"\b[A-Za-z][\w.]*:\w*\d")
DATABASE_WORD = re.compile(r"biolink|\w+_\w+", re.IGNORECASE)
# A shorter link name, such as "treats" or "associated with", is a normal phrase in a question
LINK_NAME_WORDS = 3


class Topic(Model):
    id: str
    name: str


class Slot(Model):
    id: str
    split: Literal["test", "dev"]
    kind: Literal["answer", "refuse"]
    types: list[str] = Field(default=[], max_length=2)
    topic: Topic | None = None
    gold: Gold | None = None
    refuse_kind: RefuseKind | None = None
    hint: str
    example_answers: list[str] = []
    writers: tuple[Writer, Writer]

    @model_validator(mode="after")
    def check_kind(self) -> Self:
        if self.kind == "answer" and not (self.types and self.gold and self.example_answers):
            raise ValueError("an answer question plan needs types, gold and example_answers")
        if self.kind == "refuse" and self.refuse_kind is None:
            raise ValueError("a refuse question plan needs a refuse_kind")
        if self.topic is None and self.refuse_kind != RefuseKind.OTHER_MEANING:
            raise ValueError("only an other_meaning question plan can have no topic")
        if self.gold and self.topic and self.gold.pinned_ids != [self.topic.id]:
            raise ValueError("the gold must start at the topic's ID")
        return self


# Names what a plan asks for messages: its question types joined by +, such as
# disease_genes+binds_protein, or the kind to refuse, such as "refuse: dose"
def plan_label(slot: Slot) -> str:
    return "+".join(slot.types) if slot.types else f"refuse: {slot.refuse_kind}"


class Draft(Model):
    id: str
    writer: Writer
    question: str
    why_hard: str
    skip: str | None


class Reading(Model):
    id: str
    writer: Writer
    reader: Writer
    refuse: bool
    thing: str
    types: list[str]
    ids: list[str] = []


class WriterReply(Model):
    question: str
    why_hard: str
    skip: str


class ReaderReply(Model):
    thing: str
    types: list[str]
    refuse: bool


def has_words(text: str, words: str) -> bool:
    return re.search(rf"(?<!\w){re.escape(words)}(?!\w)", text, re.IGNORECASE) is not None


def draft_problems(slot: Slot, draft: Draft) -> list[str]:
    if draft.skip is not None:
        return []
    question = draft.question
    problems = ["the question is empty"] if not question.strip() else []
    problems += [f"the question holds an ID: {curie}" for curie in CURIE.findall(question)]
    problems += [f"the question holds a database word: {word}" for word in DATABASE_WORD.findall(question)]
    link_names = {
        predicate.removeprefix("biolink:").replace("_", " ")
        for edge in (slot.gold.edges if slot.gold else [])
        for predicate in edge.right_predicates
    }
    problems += [
        f"the question names a link: {name}"
        for name in sorted(link_names)
        if len(name.split()) >= LINK_NAME_WORDS and has_words(question, name)
    ]
    problems += [
        f"the question names a right answer: {name}"
        for name in slot.example_answers
        if has_words(question, name)
    ]
    if slot.kind == "answer" and not draft.why_hard.strip():
        problems.append("why_hard is empty")
    return problems


def asks_text(slot: Slot, table: dict[str, QuestionType]) -> str:
    try:
        asks = [table[name].asks for name in slot.types]
    except KeyError as error:
        raise ValueError(f"{slot.id}: no question type is named {error.args[0]}") from error
    if len(asks) == 2:
        return f"step 1: {asks[0]} step 2, about those answers: {asks[1]}"
    return asks[0]


def write_prompt(slot: Slot, table: dict[str, QuestionType], prompts: Path) -> str:
    topic = slot.topic.name if slot.topic else NO_TOPIC
    if slot.refuse_kind is not None:
        reason = REASONS[slot.refuse_kind]
        return (prompts / "write_refuse.md").read_text().format(topic=topic, reason=reason, hint=slot.hint)
    asks = asks_text(slot, table)
    return (
        (prompts / "write.md")
        .read_text()
        .format(topic=topic, asks=asks, hint=slot.hint, examples=", ".join(slot.example_answers))
    )


def read_prompt(question: str, table: dict[str, QuestionType], prompts: Path) -> str:
    types = "\n".join(f"- {name}: {question_type.asks}" for name, question_type in table.items())
    return (prompts / "read.md").read_text().format(types=types, question=question)


def without_lone_surrogates(value: Any) -> Any:
    # json.loads accepts an escaped lone surrogate in a reply, and no UTF-8 file can hold one
    if isinstance(value, str):
        return value.encode("utf-16", "surrogatepass").decode("utf-16", "replace")
    if isinstance(value, dict):
        return {without_lone_surrogates(key): without_lone_surrogates(inner) for key, inner in value.items()}
    if isinstance(value, list):
        return [without_lone_surrogates(inner) for inner in value]
    return value


def ask_reply[T: Model](ask: Ask, reply: type[T], model: Writer, slot_id: str, prompt: str) -> T:
    try:
        return reply.model_validate(without_lone_surrogates(ask(model, prompt, reply.model_json_schema())))
    except (OSError, ValueError) as error:
        raise ValueError(f"{model}, {slot_id}: {error}") from error


def write_drafts(
    slots: list[Slot],
    table: dict[str, QuestionType],
    prompts: Path,
    done: set[tuple[str, Writer]],
    ask: Ask,
    echo: Callable[[str], None],
) -> Iterator[Draft]:
    # Every prompt is ready before the first paid call
    calls = [
        (slot.id, writer, write_prompt(slot, table, prompts))
        for slot in slots
        for writer in slot.writers
        if (slot.id, writer) not in done
    ]
    for slot_id, plan_calls in groupby(calls, key=itemgetter(0)):
        asked = list(plan_calls)
        for _, writer, prompt in asked:
            written = ask_reply(ask, WriterReply, writer, slot_id, prompt)
            yield Draft(
                id=slot_id,
                writer=writer,
                question=written.question,
                why_hard=written.why_hard,
                skip=written.skip.strip() or None,
            )
        echo(f"{slot_id}: {counted(len(asked), 'draft')}")


def read_drafts(
    slots: dict[str, Slot],
    drafts: list[Draft],
    table: dict[str, QuestionType],
    prompts: Path,
    done: set[tuple[str, Writer, Writer]],
    client: httpx.Client,
    ask: Ask,
    echo: Callable[[str], None],
) -> Iterator[Reading]:
    missing = sorted({draft.id for draft in drafts} - slots.keys())
    if missing:
        raise ValueError(f"no question plan for these drafts: {', '.join(missing)}")
    calls = [
        (draft, reader, read_prompt(draft.question, table, prompts))
        for draft in drafts
        if draft.skip is None
        for reader in WRITERS
        if reader not in slots[draft.id].writers and (draft.id, draft.writer, reader) not in done
    ]
    # disagreements compares the topic's ID with the reader's normalized IDs
    golds = {draft.id: gold for draft, _, _ in calls if (gold := slots[draft.id].gold) is not None}
    topic_ids = sorted({curie for gold in golds.values() for curie in gold.pinned_ids})
    check_golds_in_use(golds, preferred_ids(get_normalized_nodes(topic_ids, client)))
    for slot_id, plan_calls in groupby(calls, key=lambda call: call[0].id):
        asked = list(plan_calls)
        gold = slots[slot_id].gold
        category = next(node.categories[0] for node in gold.nodes.values() if node.ids) if gold else None
        for draft, reader, prompt in asked:
            understood = ask_reply(ask, ReaderReply, reader, slot_id, prompt)
            yield Reading(
                id=slot_id,
                writer=draft.writer,
                reader=reader,
                refuse=understood.refuse,
                thing=understood.thing,
                types=understood.types,
                ids=find_ids(understood.thing, client, category) if understood.thing.strip() else [],
            )
        echo(f"{slot_id}: {counted(len(asked), 'reader check')}")


def disagreements(slot: Slot, reading: Reading) -> list[str]:
    if slot.kind == "refuse":
        return [] if reading.refuse else ["did not refuse"]
    if reading.refuse:
        return ["refused"]
    assert slot.topic is not None
    found = []
    if slot.topic.id not in reading.ids:
        found.append(f"other thing: {reading.thing}")
    elif (rank := reading.ids.index(slot.topic.id) + 1) > 1:
        # A broader or narrower name can still list the topic among its hits
        found.append(f"thing at rank {rank}: {reading.thing}")
    if reading.types != slot.types:
        found.append(f"other type: {', '.join(reading.types)}")
    return found
