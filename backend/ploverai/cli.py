import json
from pathlib import Path
from typing import Annotated

import typer

from ploverai.core.question import QuestionFileError, load_questions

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
    counts = {
        "questions": len(questions),
        "test": sum(q.split == "test" for q in questions),
        "dev": sum(q.split == "dev" for q in questions),
        "answer": sum(q.kind == "answer" for q in questions),
        "refuse": sum(q.kind == "refuse" for q in questions),
    }
    typer.echo(json.dumps(counts))
