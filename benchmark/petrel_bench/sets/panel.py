import random
from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from typing import Any

from petrel_bench.questions.question_types import QuestionType
from petrel_bench.sets.drafts import (
    REASONS,
    WRITERS,
    Ask,
    Draft,
    Reading,
    Slot,
    asks_text,
    disagreements,
    draft_problems,
    without_lone_surrogates,
)
from petrel_bench.sets.review import (
    Field,
    Item,
    Opinion,
    PanelReview,
    Recommendation,
    ReviewFolder,
    Side,
    clean,
    fix_problems,
    read_items,
    write_items,
)
from petrel_bench.sets.workbook import PICKS, write_pair

CLAUDE_SEATS = ("claude-opus-5-5", "claude-fable-5-2", "claude-sonnet-5-5")
GPT_SEATS = ("gpt-6.2-sol", "gpt-6.3-astra")
CHAIRS = ("claude-opus-5-5", "claude-fable-5-2")
SIDES: tuple[Side, Side] = ("A", "B")
EDITABLE = ["question", "why hard"]


def seats(authors: Iterable[str]) -> tuple[list[str], str]:
    wrote = set(authors)
    claude = [model for model in CLAUDE_SEATS if model not in wrote][:2]
    gpt = [model for model in GPT_SEATS if model not in wrote][:1]
    chairs = [model for model in CHAIRS if model not in wrote]
    if len(claude) < 2 or not gpt or not chairs:
        raise ValueError(f"cannot fill the panel: {' and '.join(sorted(wrote))} wrote the drafts")
    return claude + gpt, chairs[0]


def draft_flags(slot: Slot, draft: Draft, readings: list[Reading]) -> list[str]:
    if draft.skip is not None:
        return [f"skipped: {draft.skip}"]
    read_by = {reading.reader for reading in readings}
    missing = [reader for reader in WRITERS if reader not in slot.writers and reader not in read_by]
    if missing:
        raise ValueError(f"{slot.id}: {', '.join(missing)} did not read the draft of {draft.writer}")
    return draft_problems(slot, draft) + [
        f"{reading.reader}: {found}" for reading in readings for found in disagreements(slot, reading)
    ]


def slot_context(slot: Slot) -> dict[str, str]:
    texts = {
        "topic": f"{slot.topic.name} ({slot.topic.id})" if slot.topic else "",
        "hard with": slot.hint,
        "example answers": "\n".join(slot.example_answers),
    }
    # save compares these texts with the row, so the row and the comparison get the same cleaned text
    return {label: clean(text) for label, text in texts.items()}


def build_items(
    slots: list[Slot], drafts: list[Draft], readings: list[Reading], table: dict[str, QuestionType]
) -> list[Item]:
    drafts_by_writer = {(draft.id, draft.writer): draft for draft in drafts}
    readings_by_writer: defaultdict[tuple[str, str], list[Reading]] = defaultdict(list)
    for reading in readings:
        readings_by_writer[reading.id, reading.writer].append(reading)
    items = []
    for slot in slots:
        # A is not always the Claude draft, and the seed keeps each slot's order the same on every run
        swapped = random.Random(f"petrel-sides:{slot.id}").random() < 0.5
        writers = slot.writers[::-1] if swapped else slot.writers
        sides: dict[Side, list[Field]] = {}
        for side, writer in zip(SIDES, writers, strict=True):
            draft = drafts_by_writer.get((slot.id, writer))
            if draft is None:
                raise ValueError(f"{slot.id}: no draft from {writer}")
            flags = draft_flags(slot, draft, readings_by_writer[slot.id, writer])
            written = draft.skip is None
            sides[side] = [
                Field(label="question", text=clean(draft.question) if written else ""),
                Field(label="why hard", text=clean(draft.why_hard) if written else ""),
                Field(label="flags", text=clean("\n".join(flags))),
            ]
        asks = REASONS[slot.refuse_kind] if slot.refuse_kind is not None else asks_text(slot, table)
        texts = slot_context(slot)
        context = [
            Field(label="topic", text=texts["topic"]),
            Field(label="asks", text=clean(asks)),
            Field(label="hard with", text=texts["hard with"]),
            Field(label="example answers", text=texts["example answers"]),
        ]
        items.append(
            Item(
                id=slot.id,
                kind="question_pair",
                context=context,
                sides=sides,
                editable=EDITABLE,
                authors=dict(zip(SIDES, writers, strict=True)),
            )
        )
    return items


def fields_text(fields: list[Field]) -> str:
    lines = []
    for field in fields:
        values = field.text.splitlines()
        if len(values) == 1:
            lines.append(f"{field.label}: {values[0]}")
        else:
            lines += [f"{field.label}:", *(f"- {value}" for value in values)]
    return "\n".join(lines)


def item_text(item: Item) -> str:
    drafts = [f"## Draft {side}\n\n{fields_text(item.sides[side])}" for side in SIDES]
    text = "\n\n".join([fields_text(item.context), *drafts])
    # The flags name the models that read each draft, and a prompt names no model
    readers = [writer for writer in WRITERS if writer not in item.authors.values()]
    for number, reader in enumerate(readers, start=1):
        text = text.replace(reader, f"reader {number}")
    return text


def opinion_text(opinion: Opinion) -> str:
    lines = [f"pick: {opinion.pick}", f"reason: {opinion.reason}"]
    lines += [f"fixed {label}: {text}" for label, text in (opinion.fix or {}).items()]
    return "\n".join(lines)


def numbered(opinions: list[Opinion]) -> dict[str, str]:
    return {f"reviewer_{number}": opinion_text(opinion) for number, opinion in enumerate(opinions, start=1)}


def opinion_schema(editable: list[str]) -> dict[str, Any]:
    # OpenAI's strict schemas need every key required and no open object, so fix has one key per field
    text = {"type": "string"}
    return {
        "type": "object",
        "properties": {
            "pick": {"type": "string", "enum": list(PICKS)},
            "reason": text,
            "fix": {
                "type": "object",
                "properties": dict.fromkeys(editable, text),
                "required": editable,
                "additionalProperties": False,
            },
        },
        "required": ["pick", "reason", "fix"],
        "additionalProperties": False,
    }


def ask_opinion(ask: Ask, model: str, item: Item, prompt: str) -> Opinion:
    try:
        reply = Opinion.model_validate(
            without_lone_surrogates(ask(model, prompt, opinion_schema(item.editable)))
        )
        # The schema makes every reply carry fix text, which only a fix keeps
        fix = reply.fix if reply.pick == "fix" else None
        opinion = Opinion(
            pick=reply.pick,
            reason=clean(reply.reason),
            fix=None if fix is None else {label: clean(text) for label, text in fix.items()},
        )
        if problems := fix_problems("pick", opinion.pick, opinion.fix, item.editable):
            raise ValueError(", ".join(problems))
    except (OSError, ValueError) as error:
        raise ValueError(f"{model}, {item.id}: {error}") from error
    return opinion


def review_item(item: Item, ask: Ask, prompts: Path) -> Item:
    try:
        reviewers, chair = seats(item.authors.values())
    except ValueError as error:
        raise ValueError(f"{item.id}: {error}") from error
    review_prompt = (prompts / "review.md").read_text().format(item=item_text(item))
    again = (prompts / "review_again.md").read_text()
    first = {reviewer: ask_opinion(ask, reviewer, item, review_prompt) for reviewer in reviewers}
    final = {}
    for reviewer in reviewers:
        others = [first[other] for other in reviewers if other != reviewer]
        prompt = again.format(review=review_prompt, own=opinion_text(first[reviewer]), **numbered(others))
        final[reviewer] = ask_opinion(ask, reviewer, item, prompt)
    finals = [final[reviewer] for reviewer in reviewers]
    chair_prompt = (prompts / "chair.md").read_text().format(review=review_prompt, **numbered(finals))
    verdict = ask_opinion(ask, chair, item, chair_prompt)
    votes = {pick: sum(opinion.pick == pick for opinion in finals) for pick in PICKS}
    panel = [
        PanelReview(reviewer=reviewer, first=first[reviewer], final=final[reviewer]) for reviewer in reviewers
    ]
    recommendation = Recommendation(
        by=chair, votes=votes, pick=verdict.pick, reason=verdict.reason, fix=verdict.fix
    )
    return item.model_copy(update={"panel": panel, "recommendation": recommendation})


def panel_input(item: Item) -> dict[str, Any]:
    return item.model_dump(include={"context", "sides", "authors", "editable"})


def prepare(
    folder: ReviewFolder, items: list[Item], ask: Ask, prompts: Path, echo: Callable[[str], None]
) -> Iterator[Item]:
    earlier = read_items(folder.jsonl) if folder.jsonl.exists() else []
    building = {item.id: item for item in items}
    dropped = [item.id for item in earlier if item.id not in building]
    if dropped:
        raise ValueError(
            f"{folder.jsonl.name} has rows that are not in the question plans: {', '.join(dropped)}"
        )
    finished = {item.id: item for item in earlier if item.recommendation is not None}
    changed = [id_ for id_, item in finished.items() if panel_input(item) != panel_input(building[id_])]
    undecided = [id_ for id_ in changed if finished[id_].decision is None]
    if undecided:
        raise ValueError(
            f"these rows changed after their panel review: {', '.join(undecided)}, "
            "make a new set to redo them"
        )
    if changed:
        # A decided row needs no panel review, so it stays as validate or the person left it
        echo(
            "these rows changed after their panel review, for example in the Sheet, "
            f"and already have a decision, so they are kept as they are: {', '.join(changed)}"
        )
    # A row decided before its panel review keeps its decision
    decisions = {item.id: item.decision for item in earlier}
    prepared = [
        finished[item.id]
        if item.id in finished
        else item.model_copy(update={"decision": decisions.get(item.id)})
        for item in items
    ]
    to_review = any(item.recommendation is None for item in prepared)
    for number, item in enumerate(prepared):
        if item.recommendation is None:
            prepared[number] = review_item(item, ask, prompts)
            write_items(prepared, folder.jsonl)
            yield prepared[number]
    # A run with nothing to review writes neither file, so a spreadsheet changed since the last run is kept
    if to_review or not folder.xlsx.exists():
        write_pair(prepared, folder)
