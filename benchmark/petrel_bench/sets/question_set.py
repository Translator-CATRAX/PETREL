import json
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

from dotenv import load_dotenv
from pydantic import Field

from petrel_bench.questions.question import Model
from petrel_bench.sets.review import ReviewFolder, read_items, rename_problem, replacing

MIX_SHARES = (80, 40, 30)


class SetSettings(Model):
    count: int = Field(ge=1)
    split: Literal["dev", "test"]
    seed: int
    first: int = Field(ge=1)


def question_mix(count: int) -> tuple[int, int, int]:
    total = sum(MIX_SHARES)
    parts = [count * share // total for share in MIX_SHARES]
    remainders = [count * share % total for share in MIX_SHARES]
    # sorted is stable, so equal remainders keep the order one-hop, two-hop, refuse
    for index in sorted(range(len(parts)), key=lambda index: -remainders[index])[: count - sum(parts)]:
        parts[index] += 1
    return parts[0], parts[1], parts[2]


def is_set(path: Path) -> bool:
    folder = ReviewFolder(path)
    return path.is_dir() and (folder.jsonl.exists() or folder.plans.exists())


def find_sets(path: Path) -> list[ReviewFolder]:
    return [ReviewFolder(child) for child in sorted(path.iterdir()) if is_set(child)]


def set_progress(folder: ReviewFolder) -> str:
    if problem := rename_problem(folder):
        return problem
    if folder.jsonl.exists():
        items = read_items(folder.jsonl)
        return f"{sum(item.decision is not None for item in items)} of {len(items)} decided"
    return f"0 of {len(read_plans(folder))} decided"


def sibling_folders(folder: ReviewFolder) -> list[ReviewFolder]:
    return [
        ReviewFolder(child)
        for child in sorted(folder.path.parent.iterdir())
        if child.is_dir() and child != folder.path
    ]


def other_sets(folder: ReviewFolder) -> list[ReviewFolder]:
    return [found for found in sibling_folders(folder) if is_set(found.path)]


def read_plans(folder: ReviewFolder) -> list[dict[str, Any]]:
    if not folder.plans.exists():
        return []
    with folder.plans.open(encoding="utf-8") as file:
        return [json.loads(line) for line in file if line.strip()]


def used_topic_ids(sets: list[ReviewFolder]) -> set[str]:
    return {plan["topic"]["id"] for found in sets for plan in read_plans(found) if plan.get("topic")}


def saved_settings(folder: ReviewFolder) -> SetSettings | None:
    try:
        return SetSettings.model_validate_json(folder.settings.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def next_first_number(folders: list[ReviewFolder], split: str) -> int:
    numbers = [
        int(plan["id"].removeprefix(split))
        for found in folders
        for plan in read_plans(found)
        if plan["split"] == split
    ]
    # A set whose pick failed has only its settings.json, and a rerun keeps its first number
    numbers += [
        settings.first + settings.count - 1
        for found in folders
        if (settings := saved_settings(found)) is not None and settings.split == split
    ]
    return max(numbers, default=0) + 1


def open_settings(
    folder: ReviewFolder, count: int | None, split: str | None, new_seed: Callable[[], int]
) -> SetSettings:
    if folder.settings.exists():
        settings = SetSettings.model_validate_json(folder.settings.read_text(encoding="utf-8"))
        if count not in (None, settings.count) or split not in (None, settings.split):
            raise ValueError(
                f"this set was made with {settings.count} {settings.split} questions, make a new set"
            )
        return settings
    if count is None or split is None:
        raise ValueError("a new set needs --count and --split")
    settings = SetSettings.model_validate(
        {
            "count": count,
            "split": split,
            "seed": new_seed(),
            "first": next_first_number(sibling_folders(folder), split),
        }
    )
    with replacing(folder.settings) as [temporary]:
        temporary.write_text(json.dumps(settings.model_dump(mode="json")) + "\n", encoding="utf-8")
    return settings


def load_env_file(path: Path) -> None:
    load_dotenv(path, override=False)
