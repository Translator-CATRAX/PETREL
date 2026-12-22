from pathlib import Path

import pytest
from ruamel.yaml import YAML

from petrel_bench.questions.question import (
    QuestionFileError,
    RefuseKind,
    Review,
    dump_question,
    load_questions,
    select_questions,
)

DATA = Path(__file__).parent / "data" / "questions"


def test_load_examples():
    questions = load_questions(DATA)
    assert [q.id for q in questions] == ["q001", "q002", "q003", "q004"]
    assert questions[2].gold.pinned_ids == ["MONDO:0004976"]
    assert questions[3].refuse_kind == RefuseKind.DOSE


@pytest.mark.parametrize(
    "change, reason",
    [
        (lambda q: q.pop("gold"), "gold"),
        (lambda q: q.update(hops=2), "hops"),
        (lambda q: q.pop("types"), "an answer question needs one type per hop"),
        (lambda q: q.pop("why_hard"), "an answer question needs why_hard"),
        (lambda q: q.update(why_hard="  "), "an answer question needs why_hard"),
        (lambda q: q.update(hard=["lay_words"]), "hard: Extra inputs"),
        (lambda q: q["gold"]["nodes"]["answer"].update(ids=["CHEBI:1"]), "pinned"),
        (lambda q: q["gold"]["edges"][0].update(subject="nowhere"), "nowhere"),
        (lambda q: q.update(refuse_kind="dose"), "refuse_kind"),
    ],
)
def test_bad_question_names_file(tmp_path, change, reason):
    yaml = YAML(typ="safe")
    record = yaml.load(DATA / "q001.yaml")
    change(record)
    yaml.dump(record, tmp_path / "q001.yaml")
    with pytest.raises(QuestionFileError, match=rf"q001\.yaml: .*{reason}"):
        load_questions(tmp_path)


def test_two_hops_need_two_types(tmp_path):
    yaml = YAML(typ="safe")
    record = yaml.load(DATA / "q003.yaml")
    record["types"] = ["disease_genes"]
    yaml.dump(record, tmp_path / "q003.yaml")
    with pytest.raises(QuestionFileError, match=r"q003\.yaml: .*one type per hop"):
        load_questions(tmp_path)


def test_refuse_question_cannot_have_types(tmp_path):
    (tmp_path / "q004.yaml").write_text((DATA / "q004.yaml").read_text() + "types: [side_effects]\n")
    with pytest.raises(QuestionFileError, match=r"q004\.yaml: .*cannot have gold, hops or types"):
        load_questions(tmp_path)


@pytest.mark.parametrize(
    "refuse_kind, reason",
    [("not_in_graph", None), ("money_and_history", "refuse_kind")],
)
def test_refuse_kind(tmp_path, refuse_kind, reason):
    yaml = YAML(typ="safe")
    record = yaml.load(DATA / "q004.yaml")
    record["refuse_kind"] = refuse_kind
    yaml.dump(record, tmp_path / "q004.yaml")
    if reason is None:
        assert load_questions(tmp_path)[0].refuse_kind == RefuseKind.NOT_IN_GRAPH
    else:
        with pytest.raises(QuestionFileError, match=rf"q004\.yaml: .*{reason}"):
            load_questions(tmp_path)


def test_refuse_question_may_have_why_hard(tmp_path):
    yaml = YAML(typ="safe")
    record = yaml.load(DATA / "q004.yaml")
    sentence = "It sounds like a dose question but it asks about one person."
    record["why_hard"] = sentence
    yaml.dump(record, tmp_path / "q004.yaml")
    assert load_questions(tmp_path)[0].why_hard == sentence


def test_refuse_question_why_hard_cannot_be_spaces(tmp_path):
    yaml = YAML(typ="safe")
    record = yaml.load(DATA / "q004.yaml")
    record["why_hard"] = "  "
    yaml.dump(record, tmp_path / "q004.yaml")
    with pytest.raises(QuestionFileError, match=r"q004\.yaml: .*why_hard"):
        load_questions(tmp_path)


@pytest.mark.parametrize(
    "change, reason",
    [
        (lambda q: q["gold"]["nodes"]["start"].update(ids=["NCBIGene:7157", "HGNC:11998"]), "ids"),
        (lambda q: q["gold"]["edges"][0]["qualifiers"][1].update(object_aspect="activity"), "object_aspect"),
        (
            lambda q: q["gold"]["edges"][0]["qualifiers"][1].update(
                {"biolink:qualified_predicate": "causes"}
            ),
            "biolink:qualified_predicate must start with biolink: causes",
        ),
        (lambda q: q["gold"]["edges"][0]["qualifiers"].append({}), "qualifiers"),
        (
            lambda q: q["gold"]["edges"][0].update(
                qualifiers={"biolink:object_direction_qualifier": "decreased"}
            ),
            "qualifiers: Input should be a valid list",
        ),
    ],
)
def test_bad_qualified_edge(tmp_path, change, reason):
    yaml = YAML(typ="safe")
    record = yaml.load(DATA / "q002.yaml")
    change(record)
    yaml.dump(record, tmp_path / "q002.yaml")
    with pytest.raises(QuestionFileError, match=rf"q002\.yaml: .*{reason}"):
        load_questions(tmp_path)


def test_pinned_node_in_the_middle(tmp_path):
    yaml = YAML(typ="safe")
    record = yaml.load(DATA / "q003.yaml")
    nodes = record["gold"]["nodes"]
    nodes["middle"]["ids"] = nodes["start"].pop("ids")
    yaml.dump(record, tmp_path / "q003.yaml")
    with pytest.raises(QuestionFileError, match=r"q003\.yaml"):
        load_questions(tmp_path)


def test_symmetric_predicate_may_have_end_qualifiers(tmp_path):
    yaml = YAML(typ="safe")
    record = yaml.load(DATA / "q003.yaml")
    qualifiers = [{"biolink:object_form_or_variant_qualifier": "genetic_variant_form"}]
    record["gold"]["edges"][1]["qualifiers"] = qualifiers
    yaml.dump(record, tmp_path / "q003.yaml")
    assert load_questions(tmp_path)[0].gold.edges[1].qualifiers == qualifiers


@pytest.mark.parametrize("decision, ids", [("kept", ["q001", "q004"]), ("dropped", ["q001"])])
def test_dropped_question_is_left_out(tmp_path, decision, ids):
    (tmp_path / "q001.yaml").write_text((DATA / "q001.yaml").read_text())
    review = f"review:\n  by: example\n  decision: {decision}\n"
    (tmp_path / "q004.yaml").write_text((DATA / "q004.yaml").read_text() + review)
    assert [question.id for question in load_questions(tmp_path)] == ids


def test_file_name_must_match_id(tmp_path):
    (tmp_path / "q005.yaml").write_text((DATA / "q001.yaml").read_text())
    with pytest.raises(QuestionFileError, match=r"q005\.yaml"):
        load_questions(tmp_path)


def test_field_written_twice(tmp_path):
    (tmp_path / "q001.yaml").write_text((DATA / "q001.yaml").read_text() + "split: dev\n")
    with pytest.raises(QuestionFileError, match=r"q001\.yaml"):
        load_questions(tmp_path)


@pytest.mark.parametrize("folder", ["missing", "empty"])
def test_folder_without_question_files(tmp_path, folder):
    directory = tmp_path / folder
    if folder == "empty":
        directory.mkdir()
    with pytest.raises(QuestionFileError, match=rf"{folder}: no .*\.yaml"):
        load_questions(directory)


def test_select_questions():
    selected = select_questions(load_questions(DATA), ["q003", "q001"])
    assert [question.id for question in selected] == ["q001", "q003"]


@pytest.mark.parametrize("name", ["q001", "q002", "q003", "q004"])
def test_dump_question_writes_the_style_of_the_example_files(name):
    question = next(question for question in load_questions(DATA) if question.id == name)
    assert dump_question(question) == (DATA / f"{name}.yaml").read_text()


@pytest.mark.parametrize(
    "text",
    [
        "no",
        "1.5",
        "null",
        "key: value",
        "C# and #1",
        'it\'s "T2D"',
        "line one\nline two",
        "🧬 gene 😷",
        "- dash",
    ],
)
@pytest.mark.parametrize("name", ["q001", "q004"])
def test_dump_question_keeps_the_text(tmp_path, name, text):
    question = next(question for question in load_questions(DATA) if question.id == name).model_copy(
        update={
            "writer": text,
            "question": text,
            "why_hard": text,
            "review": Review(by=text, decision="fixed", note=text),
        }
    )
    (tmp_path / f"{name}.yaml").write_text(dump_question(question), encoding="utf-8")
    assert load_questions(tmp_path) == [question]
