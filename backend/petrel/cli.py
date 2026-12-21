import json
import os
import signal
import sys
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path
from types import FrameType
from typing import Annotated, Literal

import click
import httpx
import typer
from openai import OpenAI
from pydantic import BaseModel, ValidationError
from rich.console import Console
from rich.text import Text

from petrel.clients.openrouter import OPENROUTER_URL, load_models
from petrel.clients.retriever import QUERY_TIMEOUT_SECONDS, RETRIEVER_URL
from petrel.clients.writers import ask_writer, codex_home
from petrel.core.checks import annotate_answers, check_questions
from petrel.core.drafts import Draft, Reading, Slot, disagreements, draft_problems, read_drafts, write_drafts
from petrel.core.panel import build_items, prepare
from petrel.core.question import (
    Question,
    QuestionFileError,
    count_questions,
    describe,
    dump_question,
    load_questions,
    select_questions,
)
from petrel.core.question_set import load_env_file
from petrel.core.question_types import check_types, load_question_types
from petrel.core.replies import ask_questions
from petrel.core.review import hold_lock, open_folder, read_items, unsaved_picks
from petrel.core.save import saved_questions
from petrel.core.score import Answer, NotAnnotatedError, Score, score_answers, summarize
from petrel.core.workbook import check_folder, review_report, votes_text
from petrel.screen import run_review, run_sync

REPO = Path(__file__).parents[2]
MODELS_FILE = REPO / "benchmark" / "models.yaml"
TYPES_FILE = REPO / "benchmark" / "question_types.yaml"
PROMPTS_DIR = REPO / "benchmark" / "prompts"

load_env_file(Path(os.environ.get("PETREL_ENV_FILE", REPO / ".env")))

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
SlotsFile = Annotated[typer.FileText, typer.Option("--slots", help="File with the slots.")]
PromptsDir = Annotated[
    Path,
    typer.Option(
        "--prompts", envvar="PETREL_PROMPTS", exists=True, file_okay=False, help="Folder with the prompts."
    ),
]
RetrieverUrl = Annotated[
    str,
    typer.Option("--retriever", envvar="PETREL_RETRIEVER", help="Address of the Retriever server."),
]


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


def print_line(item: BaseModel) -> None:
    # model_dump_json would turn a NaN into null and stop at a lone surrogate
    typer.echo(json.dumps(item.model_dump(), separators=(",", ":")))


def counted(number: int, word: str) -> str:
    return f"{number} {word}" if number == 1 else f"{number} {word}s"


def load_split(directory: Path, split: str) -> list[Question]:
    questions = [question for question in load_questions(directory) if question.split == split]
    if not questions:
        raise ValueError(f"no questions in the {split} split")
    return questions


@bench.command()
def validate(
    folder: Annotated[
        Path | None, typer.Argument(help="Review folder to check. Question files are checked when left out.")
    ] = None,
    directory: Annotated[
        Path | None,
        typer.Option("--dir", envvar="PETREL_QUESTIONS", help="Folder with the question files."),
    ] = None,
    types_file: TypesFile = TYPES_FILE,
) -> None:
    if folder is not None:
        name, problems, summary = review_report(folder)
        if not problems:
            console = Console(highlight=False)
            line = f"✓ {name}: {summary}, the JSONL and the spreadsheet match"
            console.print(Text(line, style="green"), soft_wrap=True)
            return
        console = Console(stderr=True, highlight=False)
        console.print(Text(f"✗ {name}: {counted(len(problems), 'problem')}", style="red"), soft_wrap=True)
        for problem in problems:
            console.print(Text(problem), soft_wrap=True)
        raise typer.Exit(1)
    if directory is None:
        raise typer.BadParameter("give a review folder or --dir")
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


def hang_up(signal_number: int, frame: FrameType | None) -> None:
    raise SystemExit(128 + signal_number)


@contextmanager
def exit_on_hang_up() -> Iterator[None]:
    # A closed terminal sends SIGHUP, which would kill the process before hold_lock removes the lock
    previous = signal.signal(signal.SIGHUP, hang_up)
    try:
        yield
    finally:
        signal.signal(signal.SIGHUP, previous)


def edit_in_editor(text: str) -> str | None:
    edited = click.edit(text, extension=".md")
    # click gives back a str for a str
    assert edited is None or isinstance(edited, str)
    return edited


@bench.command()
def review(
    folder: Annotated[Path, typer.Argument(help="Review folder to go through.")],
    by: Annotated[str, typer.Option(help="Who decides.")],
) -> None:
    try:
        with exit_on_hang_up():
            run_review(
                open_folder(folder),
                by,
                Console(),
                typer.getchar,
                edit_in_editor,
                # Enter keeps the picks, because no throws them away
                lambda question: typer.confirm(question, default=True),
            )
    except (OSError, ValueError) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from error


@bench.command()
def sync(
    folder: Annotated[Path, typer.Argument(help="Review folder with the spreadsheet downloaded.")],
) -> None:
    try:
        with exit_on_hang_up():
            # Enter keeps the JSONL as it is, because yes changes the file to trust
            run_sync(open_folder(folder), Console(highlight=False), typer.confirm)
    except (OSError, ValueError) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from error


@bench.command()
def check(
    directory: QuestionsDir,
    ids: Annotated[list[str] | None, typer.Argument(help="Question IDs. All when left out.")] = None,
    types_file: TypesFile = TYPES_FILE,
    retriever: RetrieverUrl = RETRIEVER_URL,
) -> None:
    all_passed = True
    try:
        questions = load_questions(directory)
        if ids:
            questions = select_questions(questions, ids)
        table = load_question_types(types_file)
        with httpx.Client(base_url=retriever, timeout=QUERY_TIMEOUT_SECONDS) as client:
            for result in check_questions(questions, table, client):
                typer.echo(json.dumps(asdict(result)))
                all_passed = all_passed and not result.problems
    except (QuestionFileError, httpx.HTTPError, ValueError) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from error
    if not all_passed:
        raise typer.Exit(1)


@bench.command()
def write(
    done: Annotated[
        typer.FileText | None, typer.Option(help="File with earlier drafts, which are not asked again.")
    ] = None,
    types_file: TypesFile = TYPES_FILE,
    prompts: PromptsDir = PROMPTS_DIR,
) -> None:
    try:
        slots = read_lines(Slot, sys.stdin)
        slot_by_id = {slot.id: slot for slot in slots}
        done_drafts = {(draft.id, draft.writer) for draft in read_lines(Draft, done or [])}
        table = load_question_types(types_file)
        codex_home()
        for draft in write_drafts(slots, table, prompts, done_drafts):
            print_line(draft)
            for problem in draft_problems(slot_by_id[draft.id], draft):
                typer.echo(f"{draft.id}, {draft.writer}: {problem}", err=True)
    except (QuestionFileError, OSError, ValueError) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from error


@bench.command()
def read(
    slots_file: SlotsFile,
    done: Annotated[
        typer.FileText | None, typer.Option(help="File with earlier readings, which are not asked again.")
    ] = None,
    types_file: TypesFile = TYPES_FILE,
    prompts: PromptsDir = PROMPTS_DIR,
) -> None:
    try:
        slot_by_id = {slot.id: slot for slot in read_lines(Slot, slots_file)}
        drafts = read_lines(Draft, sys.stdin)
        done_readings = {(item.id, item.writer, item.reader) for item in read_lines(Reading, done or [])}
        table = load_question_types(types_file)
        codex_home()
        with httpx.Client(timeout=QUERY_TIMEOUT_SECONDS) as client:
            for reading in read_drafts(slot_by_id, drafts, table, prompts, done_readings, client):
                print_line(reading)
                for found in disagreements(slot_by_id[reading.id], reading):
                    typer.echo(f"{reading.id}, {reading.writer}, {reading.reader}: {found}", err=True)
    except (QuestionFileError, OSError, httpx.HTTPError, ValueError) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from error


@bench.command("prepare")
def prepare_command(
    folder: Annotated[Path, typer.Argument(help="Review folder to make, or to finish after a stop.")],
    slots_file: SlotsFile,
    drafts: Annotated[typer.FileText, typer.Option(help="File with the drafts.")],
    readings: Annotated[typer.FileText, typer.Option(help="File with the readings.")],
    types_file: TypesFile = TYPES_FILE,
    prompts: PromptsDir = PROMPTS_DIR,
) -> None:
    try:
        items = build_items(
            read_lines(Slot, slots_file),
            read_lines(Draft, drafts),
            read_lines(Reading, readings),
            load_question_types(types_file),
        )
        codex_home()
        reviewed = 0
        with exit_on_hang_up():
            for item in prepare(folder, items, ask_writer, prompts):
                # prepare yields only the items the panel has just reviewed
                assert item.recommendation is not None
                votes = votes_text(item.recommendation.votes)
                typer.echo(f"{item.id}: {item.recommendation.pick} ({votes})", err=True)
                reviewed += 1
    except (QuestionFileError, OSError, ValueError) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from error
    done = len(items) - reviewed
    typer.echo(
        f"Reviewed {counted(reviewed, 'item')}, {done} {'was' if done == 1 else 'were'} already done.",
        err=True,
    )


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
                print_line(answer)
    except (QuestionFileError, ValueError) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from error


@app.command()
def annotate(directory: QuestionsDir, retriever: RetrieverUrl = RETRIEVER_URL) -> None:
    try:
        questions = load_questions(directory)
        answers = read_lines(Answer, sys.stdin)
        with httpx.Client(base_url=retriever, timeout=QUERY_TIMEOUT_SECONDS) as client:
            for answer in annotate_answers(questions, answers, client):
                print_line(answer)
    except (QuestionFileError, httpx.HTTPError, ValueError) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from error


@app.command("score")
def score_command(directory: QuestionsDir) -> None:
    try:
        answers = read_lines(Answer, sys.stdin)
        babels = sorted(
            {babel for answer in answers if answer.services and (babel := answer.services.get("babel"))}
        )
        if len(babels) > 1:
            raise ValueError(
                f"the answers were normalized with different Babel versions: {', '.join(babels)}"
            )
        scores = score_answers(load_questions(directory), answers)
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
    folder: Annotated[Path, typer.Argument(help="Review folder with a decision on every row.")],
    slots_file: SlotsFile,
    out: Annotated[Path, typer.Option(file_okay=False, help="Folder for the question files.")],
) -> None:
    try:
        review_folder = open_folder(folder)
        with hold_lock(review_folder):
            if unsaved := unsaved_picks(review_folder):
                raise ValueError(unsaved)
            check_folder(review_folder)
            questions = saved_questions(read_lines(Slot, slots_file), read_items(review_folder.jsonl))
            paths = {id_: out / f"{id_}.yaml" for id_, question in questions.items() if question}
            for path in paths.values():
                if path.exists():
                    raise ValueError(f"{path} exists, so no file is written")
            out.mkdir(parents=True, exist_ok=True)
            for id_, question in questions.items():
                if question is None:
                    typer.echo(
                        f"{id_}: dropped, and both drafts were skipped, so no file is written", err=True
                    )
                else:
                    paths[id_].write_text(dump_question(question), encoding="utf-8")
    except (OSError, ValueError) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from error
