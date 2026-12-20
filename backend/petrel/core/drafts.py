from typing import Literal, Self

from pydantic import Field, model_validator

from petrel.core.question import Gold, Model, RefuseKind

Writer = Literal["claude-fable-5-2", "gpt-6.3-astra", "claude-opus-5-5", "gpt-6.2-sol"]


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
            raise ValueError("an answer slot needs types, gold and example_answers")
        if self.kind == "refuse" and self.refuse_kind is None:
            raise ValueError("a refuse slot needs a refuse_kind")
        if self.topic is None and self.refuse_kind != RefuseKind.OTHER_MEANING:
            raise ValueError("only an other_meaning slot can have no topic")
        return self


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
