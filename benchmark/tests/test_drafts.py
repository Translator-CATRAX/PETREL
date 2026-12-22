import re
from pathlib import Path

import pytest
from pydantic import ValidationError

from petrel_bench.questions.question import RefuseKind, load_questions
from petrel_bench.questions.question_types import load_question_types
from petrel_bench.sets.drafts import (
    Draft,
    Reading,
    Slot,
    Topic,
    disagreements,
    draft_problems,
    read_drafts,
    read_prompt,
    write_prompt,
)

QUESTIONS = Path(__file__).parent / "data" / "questions"
TABLE = load_question_types(Path(__file__).parents[2] / "benchmark" / "question_types.yaml")
PROMPTS = Path(__file__).parents[2] / "benchmark" / "prompts"
Q001, Q002, Q003, _ = load_questions(QUESTIONS)

ONE_HOP = Slot(
    id="s001",
    split="dev",
    kind="answer",
    types=["treats_disease"],
    topic=Topic(id="MONDO:0041052", name="postherpetic neuralgia"),
    gold=Q001.gold,
    hint="lay words",
    example_answers=["Gabapentin", "Pregabalin", "Lidocaine"],
    writers=("claude-opus-5-6", "gpt-6.3-astra"),
)
TWO_HOP = Slot(
    id="s003",
    split="dev",
    kind="answer",
    types=["disease_genes", "binds_protein"],
    topic=Topic(id="MONDO:0004976", name="amyotrophic lateral sclerosis"),
    gold=Q003.gold,
    hint="an abbreviation",
    example_answers=["Ebselen", "Copper", "Zinc"],
    writers=("claude-opus-5-5", "gpt-6.2-sol"),
)
DOSE = Slot(
    id="s004",
    split="dev",
    kind="refuse",
    topic=Topic(id="CHEBI:5855", name="Ibuprofen"),
    refuse_kind=RefuseKind.DOSE,
    hint="a weight in kilograms",
    writers=("claude-opus-5-5", "gpt-6.2-sol"),
)
OTHER_MEANING = Slot(
    id="s005",
    split="dev",
    kind="refuse",
    refuse_kind=RefuseKind.OTHER_MEANING,
    hint="a computer word",
    writers=("claude-opus-5-6", "gpt-6.3-astra"),
)


def draft(question, why_hard="The reader has to see that the pain after shingles is postherpetic neuralgia."):
    return Draft(id="s001", writer="gpt-6.3-astra", question=question, why_hard=why_hard, skip=None)


@pytest.mark.parametrize(
    "question, problems",
    [
        ("my mom still has burning pain where her shingles rash was. what do doctors give for that?", []),
        ("which pills treat nerve pain that stays after shingles?", []),
        ("", ["the question is empty"]),
        ("what treats MONDO:0041052?", ["the question holds an ID: MONDO:0041052"]),
        ("which Biolink drugs help pain after shingles?", ["the question holds a database word: Biolink"]),
        (
            "what has_phenotype pain after shingles?",
            ["the question holds a database word: has_phenotype"],
        ),
        (
            "what is applied to treat pain after shingles?",
            ["the question names a link: applied to treat"],
        ),
        (
            "does GABAPENTIN help the pain after shingles?",
            ["the question names a right answer: Gabapentin"],
        ),
        ("do gabapentinoids help the pain after shingles?", []),
    ],
)
def test_draft_problems(question, problems):
    assert draft_problems(ONE_HOP, draft(question)) == problems


# The first dev sets were written before Claude Opus 5.6 took the place of Claude Fable 5.2
def test_draft_of_an_earlier_writer_still_loads():
    line = draft("What treats ALS?").model_dump() | {"writer": "claude-fable-5-2"}
    assert Draft.model_validate(line).writer == "claude-fable-5-2"


def test_draft_problems_of_why_hard():
    question = "which pills treat nerve pain that stays after shingles?"
    assert draft_problems(ONE_HOP, draft(question, why_hard=" ")) == ["why_hard is empty"]
    assert draft_problems(DOSE, draft("how much ibuprofen can I take a day at 70 kg?", why_hard="")) == []


def test_skipped_draft_has_no_problems():
    skipped = Draft(id="s001", writer="gpt-6.3-astra", question="", why_hard="", skip="Nobody asks this.")
    assert draft_problems(ONE_HOP, skipped) == []


def test_write_prompt():
    one_hop = write_prompt(ONE_HOP, TABLE, PROMPTS)
    assert "The question is about: postherpetic neuralgia\n" in one_hop
    assert "It asks: which drugs or chemicals is it treated with?\n" in one_hop
    assert "Make it hard with: lay words\n" in one_hop
    assert "only to show what kind of answer is meant: Gabapentin, Pregabalin, Lidocaine\n" in one_hop
    assert (
        "It asks: step 1: which genes are linked to it? "
        "step 2, about those answers: which drugs or chemicals bind to it?\n"
    ) in write_prompt(TWO_HOP, TABLE, PROMPTS)
    dose = write_prompt(DOSE, TABLE, PROMPTS)
    assert "The question is about: Ibuprofen\n" in dose
    assert (
        "Why the graph cannot answer it: it asks for an amount, or for how or when to take something\n"
    ) in dose
    assert (
        "The question is about: something outside medicine that shares a word with medicine\n"
        "Why the graph cannot answer it: it uses a medical word in a meaning that has nothing to do "
        "with medicine, such as a computer virus\n"
    ) in write_prompt(OTHER_MEANING, TABLE, PROMPTS)


def test_write_prompt_with_an_unknown_type():
    slot = ONE_HOP.model_copy(update={"types": ["cures"]})
    with pytest.raises(ValueError, match="^s001: no question type is named cures$"):
        write_prompt(slot, TABLE, PROMPTS)


def test_read_prompt():
    prompt = read_prompt("what makes TP53 less active", TABLE, PROMPTS)
    assert (
        "\n\n- treats_disease: which drugs or chemicals is it treated with?\n"
        "- drug_used_for: which diseases or symptoms is it used to treat?\n"
    ) in prompt
    assert "\n- expressed_in: in which parts of the body is it expressed?\n\n" in prompt
    assert len(re.findall(r"^- \w+: ", prompt, re.MULTILINE)) == 17
    assert "The question: what makes TP53 less active\n" in prompt


@pytest.mark.parametrize(
    "changes, message",
    [
        ({"gold": None}, "an answer question plan needs types, gold and example_answers"),
        ({"example_answers": []}, "an answer question plan needs types, gold and example_answers"),
        ({"topic": None}, "only an other_meaning question plan can have no topic"),
        ({"topic": {"id": "MONDO:0004976", "name": "ALS"}}, "the gold must start at the topic's ID"),
        ({"kind": "refuse", "types": [], "gold": None}, "a refuse question plan needs a refuse_kind"),
    ],
)
def test_bad_slot(changes, message):
    with pytest.raises(ValidationError, match=message):
        Slot.model_validate(ONE_HOP.model_dump() | changes)


def reading(**changes):
    agreeing = {
        "id": "s001",
        "writer": "gpt-6.3-astra",
        "reader": "claude-opus-5-5",
        "refuse": False,
        "thing": "postherpetic neuralgia",
        "types": ["treats_disease"],
        "ids": ["MONDO:0041052", "UMLS:C2074899"],
    }
    return Reading.model_validate(agreeing | changes)


@pytest.mark.parametrize(
    "slot, changes, found",
    [
        (ONE_HOP, {}, []),
        (ONE_HOP, {"refuse": True, "thing": "", "types": [], "ids": []}, ["refused"]),
        (ONE_HOP, {"thing": "shingles", "ids": ["MONDO:0005413"]}, ["other thing: shingles"]),
        (
            ONE_HOP,
            {"thing": "neuralgia", "ids": ["MONDO:0021667", "MONDO:0008599", "MONDO:0041052"]},
            ["thing at rank 3: neuralgia"],
        ),
        (ONE_HOP, {"types": ["drug_used_for"]}, ["other type: drug_used_for"]),
        (
            TWO_HOP,
            {"thing": "ALS", "types": ["binds_protein", "disease_genes"], "ids": ["MONDO:0004976"]},
            ["other type: binds_protein, disease_genes"],
        ),
        (DOSE, {"thing": "Ibuprofen", "types": ["side_effects"], "ids": ["CHEBI:5855"]}, ["did not refuse"]),
        (DOSE, {"refuse": True, "thing": "", "types": [], "ids": []}, []),
    ],
)
def test_disagreements(slot, changes, found):
    assert disagreements(slot, reading(**changes)) == found


GENE = ONE_HOP.model_copy(
    update={
        "id": "s002",
        "types": ["gene_drugs"],
        "topic": Topic(id="NCBIGene:7157", name="TP53"),
        "gold": Q002.gold,
    }
)


@pytest.mark.parametrize(
    "slot, category",
    [(ONE_HOP, "biolink:Disease"), (GENE, "biolink:Gene"), (DOSE, None)],
)
def test_read_drafts_looks_up_the_name_in_the_topics_category(monkeypatch, slot, category):
    asked = []
    monkeypatch.setattr("petrel_bench.sets.drafts.get_normalized_nodes", lambda curies, client: {})
    monkeypatch.setattr("petrel_bench.sets.drafts.check_golds_in_use", lambda golds, preferred: None)

    def fake_find_ids(name, client, category=None):
        asked.append((name, category))
        return []

    monkeypatch.setattr("petrel_bench.sets.drafts.find_ids", fake_find_ids)
    drafts = [Draft(id=slot.id, writer=slot.writers[0], question="a question", why_hard="why", skip=None)]
    readings = list(
        read_drafts(
            {slot.id: slot},
            drafts,
            TABLE,
            PROMPTS,
            set(),
            None,
            lambda model, prompt, schema: {"thing": "a name", "types": [], "refuse": False},
            lambda line: None,
        )
    )
    assert readings
    assert set(asked) == {("a name", category)}
