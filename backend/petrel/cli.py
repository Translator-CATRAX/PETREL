import json
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Annotated, Literal

import httpx
import typer
from pydantic import BaseModel, ValidationError

from petrel.clients.retriever import QUERY_TIMEOUT_SECONDS
from petrel.core.checks import annotate_answers, check_questions
from petrel.core.question import (
    QuestionFileError,
    count_questions,
    describe,
    load_questions,
    select_questions,
)
from petrel.core.question_types import check_types, load_question_types
from petrel.core.score import Answer, NotAnnotatedError, Score, score_answers, summarize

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


def read_lines[T: BaseModel](model: type[T]) -> list[T]:
    items = []
    for number, line in enumerate(sys.stdin, start=1):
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
def annotate(directory: QuestionsDir) -> None:
    try:
        questions = load_questions(directory)
        answers = read_lines(Answer)
        with httpx.Client(timeout=QUERY_TIMEOUT_SECONDS) as client:
            for answer in annotate_answers(questions, answers, client):
                # model_dump_json would turn a NaN into null and stop at a lone surrogate
                typer.echo(json.dumps(answer.model_dump(), separators=(",", ":")))
    except (QuestionFileError, httpx.HTTPError, ValueError) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from error


@app.command("score")
def score_command(directory: QuestionsDir) -> None:
    try:
        scores = score_answers(load_questions(directory), read_lines(Answer))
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
        questions = [question for question in load_questions(directory) if question.split == split]
        if not questions:
            raise ValueError(f"no questions in the {split} split")
        summary = summarize(questions, read_lines(Score))
    except (QuestionFileError, ValueError) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from error
    typer.echo(summary.model_dump_json())
