import json
import os
import sys
from collections.abc import Iterable
from dataclasses import asdict
from pathlib import Path
from typing import Annotated, Literal

import httpx
import typer
from openai import OpenAI
from pydantic import BaseModel, ValidationError

from petrel.clients.openrouter import OPENROUTER_URL, load_models
from petrel.clients.retriever import QUERY_TIMEOUT_SECONDS
from petrel.core.checks import annotate_answers, check_questions
from petrel.core.drafts import Slot
from petrel.core.question import (
    Question,
    QuestionFileError,
    count_questions,
    describe,
    dump_question,
    load_questions,
    select_questions,
)
from petrel.core.question_types import check_types, load_question_types
from petrel.core.replies import ask_questions
from petrel.core.score import Answer, NotAnnotatedError, Score, score_answers, summarize
from petrel.core.sheet import read_sheet, reviewed_questions

MODELS_FILE = Path(__file__).parents[2] / "benchmark" / "models.yaml"

app = typer.Typer(no_args_is_help=True)
bench = typer.Typer(no_args_is_help=True)
app.add_typer(bench, name="bench")

QuestionsDir = Annotated[
    Path,
    typer.Option("--dir", envvar="PETREL_QUESTIONS", help="Folder with the question files."),
]
TypesFile = Annotated[
    Path,
    typer.Option(
        "--types",
        envvar="PETREL_QUESTION_TYPES",
        exists=True,
        dir_okay=False,
        help="The table of question types.",
    ),
]
SlotsFile = Annotated[typer.FileText, typer.Option("--slots", help="The slots, one JSON object per line.")]


def read_lines[T: BaseModel](model: type[T], lines: Iterable[str]) -> list[T]:
    items = []
    for number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            # model_validate_json refuses a lone surrogate, and one such answer would stop the run
            items.append(model.model_validate(json.loads(line)))
        except json.JSONDecodeError as error:
            raise ValueError(f"line {number}: {error.msg}") from error
        except ValidationError as error:
            raise ValueError(f"line {number}: {describe(error)}") from error
    return items


def print_answer(answer: Answer) -> None:
    # model_dump_json would turn a NaN into null and stop at a lone surrogate
    typer.echo(json.dumps(answer.model_dump(), separators=(",", ":")))


def load_split(directory: Path, split: str) -> list[Question]:
    questions = [question for question in load_questions(directory) if question.split == split]
    if not questions:
        raise ValueError(f"no questions in the {split} split")
    return questions


@bench.command()
def validate(directory: QuestionsDir, types_file: TypesFile) -> None:
    try:
        questions = load_questions(directory)
        table = load_question_types(types_file)
    except QuestionFileError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from error
    problems = [f"{question.id}: {text}" for question in questions for text in check_types(question, table)]
    if problems:
        typer.echo("\n".join(problems), err=True)
        raise typer.Exit(1)
    typer.echo(json.dumps(count_questions(questions)))


@bench.command()
def check(
    directory: QuestionsDir,
    types_file: TypesFile,
    ids: Annotated[list[str] | None, typer.Argument(help="Question IDs. All when left out.")] = None,
) -> None:
    all_passed = True
    try:
        questions = load_questions(directory)
        if ids:
            questions = select_questions(questions, ids)
        table = load_question_types(types_file)
        with httpx.Client(timeout=QUERY_TIMEOUT_SECONDS) as client:
            for result in check_questions(questions, table, client):
                typer.echo(json.dumps(asdict(result)))
                all_passed = all_passed and not result.problems
    except (QuestionFileError, httpx.HTTPError, ValueError) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from error
    if not all_passed:
        raise typer.Exit(1)


@app.command()
def run(
    directory: QuestionsDir,
    model: Annotated[str, typer.Option(help="Short name of a model in benchmark/models.yaml.")],
    prompt: Annotated[
        list[Path],
        typer.Option(exists=True, dir_okay=False, help="Text to put before the question. Can be repeated."),
    ],
    repeat: Annotated[int, typer.Option(min=1, max=3, help="Number of this repeat.")],
    split: Annotated[Literal["test", "dev"], typer.Option(help="Which questions to ask.")],
    done: Annotated[
        typer.FileText | None, typer.Option(help="File with earlier answers, which are not asked again.")
    ] = None,
    max_cost: Annotated[
        float | None, typer.Option(help="Stop when the calls of this run cost this many dollars.")
    ] = None,
) -> None:
    try:
        models = load_models(MODELS_FILE)
        if model not in models:
            raise ValueError(f"no model {model}, use one of: {', '.join(models)}")
        setup = "+".join(path.stem for path in prompt)
        this_run = (models[model].model, setup, repeat)
        done_ids = {
            answer.id
            for answer in read_lines(Answer, done or [])
            if answer.run and (answer.run.model, answer.run.setup, answer.run.repeat) == this_run
        }
        questions = [question for question in load_split(directory, split) if question.id not in done_ids]
        instructions = "\n\n".join(path.read_text().strip() for path in prompt)
        # Without a key here the SDK would send OPENAI_API_KEY to OpenRouter
        api_key = os.environ.get("OPENROUTER_API_KEY")
        if not api_key:
            raise ValueError("OPENROUTER_API_KEY is not set")
        # A repeated call can be billed without being counted in --max-cost
        with OpenAI(api_key=api_key, base_url=OPENROUTER_URL, max_retries=0) as client:
            for answer in ask_questions(
                questions, models[model], instructions, setup, repeat, max_cost, client
            ):
                print_answer(answer)
    except (QuestionFileError, ValueError) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from error


@app.command()
def annotate(directory: QuestionsDir) -> None:
    try:
        questions = load_questions(directory)
        answers = read_lines(Answer, sys.stdin)
        with httpx.Client(timeout=QUERY_TIMEOUT_SECONDS) as client:
            for answer in annotate_answers(questions, answers, client):
                print_answer(answer)
    except (QuestionFileError, httpx.HTTPError, ValueError) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from error


@app.command("score")
def score_command(directory: QuestionsDir) -> None:
    try:
        scores = score_answers(load_questions(directory), read_lines(Answer, sys.stdin))
    except (QuestionFileError, NotAnnotatedError, ValueError) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from error
    for item in scores:
        typer.echo(item.model_dump_json())


@app.command("summarize")
def summarize_command(
    directory: QuestionsDir,
    split: Annotated[Literal["test", "dev"], typer.Option(help="Which questions to count.")] = "test",
) -> None:
    try:
        summary = summarize(load_split(directory, split), read_lines(Score, sys.stdin))
    except (QuestionFileError, ValueError) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from error
    typer.echo(summary.model_dump_json())


@bench.command()
def save(
    slots: SlotsFile,
    by: Annotated[str, typer.Option(help="Who reviewed the sheet.")],
    out: Annotated[Path, typer.Option(file_okay=False, help="Folder for the question files.")],
) -> None:
    try:
        rows = read_sheet(sys.stdin.buffer.read().decode("utf-8"))
        questions = reviewed_questions(read_lines(Slot, slots), rows, by)
        paths = {id_: out / f"{id_}.yaml" for id_, question in questions.items() if question}
        for path in paths.values():
            if path.exists():
                raise ValueError(f"{path} exists, so no file is written")
    except ValueError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from error
    out.mkdir(parents=True, exist_ok=True)
    for id_, question in questions.items():
        if question is None:
            typer.echo(f"{id_}: dropped, and both drafts were skipped, so no file is written", err=True)
        else:
            paths[id_].write_text(dump_question(question), encoding="utf-8")
