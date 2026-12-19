import json
from pathlib import Path
from typing import Annotated

import typer

from ploverai.core.question import QuestionFileError, count_questions, load_questions

app = typer.Typer(no_args_is_help=True)
bench = typer.Typer(no_args_is_help=True)
app.add_typer(bench, name="bench")

QuestionsDir = Annotated[
    Path,
    typer.Option("--dir", envvar="PLOVERAI_QUESTIONS", help="Folder with the question files."),
]


@bench.command()
def validate(directory: QuestionsDir) -> None:
    try:
        questions = load_questions(directory)
    except QuestionFileError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from error
    typer.echo(json.dumps(count_questions(questions)))
