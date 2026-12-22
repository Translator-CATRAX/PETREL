import json
import os
from pathlib import Path

import pytest

from petrel_bench.sets.question_set import (
    SetSettings,
    find_sets,
    load_env_file,
    next_first_number,
    open_settings,
    other_sets,
    question_mix,
    used_topic_ids,
)
from petrel_bench.sets.review import ReviewFolder


def write_plans(folder: Path, plans: list[dict]) -> ReviewFolder:
    folder.mkdir(parents=True)
    (folder / "question-plans.jsonl").write_text("".join(json.dumps(plan) + "\n" for plan in plans))
    return ReviewFolder(folder)


def plan(split: str, number: int, topic: dict | None) -> dict:
    return {"id": f"{split}{number:03}", "split": split, "topic": topic}


@pytest.mark.parametrize(
    ("count", "mix"),
    [(10, (5, 3, 2)), (150, (80, 40, 30)), (20, (11, 5, 4)), (4, (2, 1, 1)), (3, (2, 1, 0)), (1, (1, 0, 0))],
)
def test_question_mix(count, mix):
    assert question_mix(count) == mix


def test_new_set_starts_after_the_other_sets(tmp_path):
    write_plans(tmp_path / "first", [plan("dev", number, None) for number in range(1, 11)])
    write_plans(tmp_path / "second", [plan("test", 1, None)])
    folder = ReviewFolder(tmp_path / "third")
    folder.path.mkdir()
    settings = open_settings(folder, 10, "dev", lambda: 42)
    assert settings == SetSettings(count=10, split="dev", seed=42, first=11)
    assert json.loads(folder.settings.read_text()) == {"count": 10, "split": "dev", "seed": 42, "first": 11}


def test_a_set_with_only_its_settings_keeps_its_numbers(tmp_path):
    write_plans(tmp_path / "first", [plan("dev", number, None) for number in range(1, 11)])
    stopped = ReviewFolder(tmp_path / "stopped")
    stopped.path.mkdir()
    stopped.settings.write_text('{"count": 10, "split": "dev", "seed": 1, "first": 11}\n')
    # A settings.json of something else is not a set
    (tmp_path / "editor").mkdir()
    (tmp_path / "editor" / "settings.json").write_text('{"first": 90, "count": 10}\n')
    folder = ReviewFolder(tmp_path / "next")
    folder.path.mkdir()
    assert open_settings(folder, 5, "dev", lambda: 2).first == 21


def test_rerun_reads_the_settings(tmp_path):
    folder = ReviewFolder(tmp_path / "set")
    folder.path.mkdir()
    first = open_settings(folder, 10, "dev", lambda: 42)

    def fail() -> int:
        raise AssertionError("seed asked again")

    assert open_settings(folder, None, None, fail) == first


def test_rerun_with_another_count_stops(tmp_path):
    folder = ReviewFolder(tmp_path / "set")
    folder.path.mkdir()
    open_settings(folder, 10, "dev", lambda: 42)
    with pytest.raises(ValueError, match="this set was made with 10 dev questions, make a new set"):
        open_settings(folder, 12, "dev", lambda: 43)


def test_new_set_needs_count_and_split(tmp_path):
    folder = ReviewFolder(tmp_path / "set")
    folder.path.mkdir()
    with pytest.raises(ValueError, match="a new set needs --count and --split"):
        open_settings(folder, 10, None, lambda: 42)


def test_used_topic_ids(tmp_path):
    first = write_plans(
        tmp_path / "first",
        [plan("dev", 1, {"id": "NCBIGene:7157", "name": "TP53"}), plan("dev", 2, None)],
    )
    second = write_plans(tmp_path / "second", [plan("dev", 3, {"id": "CHEBI:5855", "name": "ibuprofen"})])
    assert used_topic_ids([first, second]) == {"NCBIGene:7157", "CHEBI:5855"}


def test_find_sets_lists_only_sets(tmp_path):
    write_plans(tmp_path / "b-set", [])
    (tmp_path / "a-set").mkdir()
    (tmp_path / "a-set" / "a-set.jsonl").write_text("")
    (tmp_path / "other").mkdir()
    (tmp_path / "other" / "notes.txt").write_text("x")
    (tmp_path / "file.txt").write_text("x")
    assert [found.name for found in find_sets(tmp_path)] == ["a-set", "b-set"]


def test_other_sets_leaves_out_the_folder_itself(tmp_path):
    write_plans(tmp_path / "one", [])
    two = write_plans(tmp_path / "two", [])
    assert [found.name for found in other_sets(two)] == ["one"]


def test_next_first_number_is_one_without_plans(tmp_path):
    assert next_first_number([write_plans(tmp_path / "one", [plan("test", 4, None)])], "dev") == 1


def test_load_env_file_keeps_values_already_set(tmp_path, monkeypatch):
    file = tmp_path / ".env"
    file.write_text("A=1\nB=2\n")
    monkeypatch.setenv("A", "0")
    monkeypatch.setenv("B", "x")
    monkeypatch.delenv("B")
    load_env_file(file)
    assert (os.environ["A"], os.environ["B"]) == ("0", "2")


def test_load_env_file_ignores_a_missing_file(tmp_path):
    load_env_file(tmp_path / "none.env")
