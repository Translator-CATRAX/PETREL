import json
import sys
from pathlib import Path
from typing import Annotated, Literal

import typer
from pydantic import BaseModel, ValidationError

from ploverai.core.question import QuestionFileError, count_questions, describe, load_questions
from ploverai.core.score import Answer, NotAnnotatedError, Score, score_answers, summarize

app = typer.Typer(no_args_is_help=True)
bench = typer.Typer(no_args_is_help=True)
app.add_typer(bench, name="bench")

QuestionsDir = Annotated[
    Path,
    typer.Option("--dir", envvar="PLOVERAI_QUESTIONS", help="Folder with the question files."),
]


def read_lines[T: BaseModel](model: type[T]) -> list[T]:
    items = []
    for number, line in enumerate(sys.stdin, start=1):
        try:
            items.append(model.model_validate_json(line))
        except ValidationError as error:
            raise ValueError(f"line {number}: {describe(error)}") from error
    return items


@bench.command()
def validate(directory: QuestionsDir) -> None:
    try:
        questions = load_questions(directory)
    except QuestionFileError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from error
    typer.echo(json.dumps(count_questions(questions)))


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
        summary = summarize(questions, read_lines(Score))
    except (QuestionFileError, ValueError) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from error
    typer.echo(summary.model_dump_json())
