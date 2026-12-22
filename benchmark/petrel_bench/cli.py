import json
import os
import random
import signal
import sys
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path
from types import FrameType
from typing import Annotated, Literal

import click
import duckdb
import httpx
import typer
from openai import OpenAI
from pydantic import BaseModel, ValidationError
from rich.console import Console

from petrel_bench.questions.checks import annotate_answers, check_questions
from petrel_bench.questions.question import (
    Question,
    QuestionFileError,
    count_questions,
    counted,
    describe,
    load_questions,
    select_questions,
)
from petrel_bench.questions.question_types import QuestionType, check_types, load_question_types
from petrel_bench.runs.openrouter import OPENROUTER_URL, load_models
from petrel_bench.runs.replies import ask_questions
from petrel_bench.runs.score import Answer, NotAnnotatedError, Score, score_answers, summarize
from petrel_bench.screen import run_review, run_validate
from petrel_bench.sets.drafts import Slot
from petrel_bench.sets.prepare_set import prepare_set
from petrel_bench.sets.question_set import (
    SetSettings,
    find_sets,
    is_set,
    load_env_file,
    open_settings,
    other_sets,
    set_progress,
    used_topic_ids,
)
from petrel_bench.sets.random_topics import (
    TopicGraph,
    load_avoid_lists,
    open_graph,
    pick_new_plans,
    pick_plans,
)
from petrel_bench.sets.review import ReviewFolder, open_folder
from petrel_bench.sets.writers import ask_writer, codex_home
from petrel_core.retriever import QUERY_TIMEOUT_SECONDS, RETRIEVER_URL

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


def load_split(directory: Path, split: str) -> list[Question]:
    questions = [question for question in load_questions(directory) if question.split == split]
    if not questions:
        raise ValueError(f"no questions in the {split} split")
    return questions


@bench.command(help="Check a question set, compare it with the downloaded Sheet and write the files.")
def validate(
    question_set: Annotated[
        Path | None, typer.Argument(help="Question set to check. The current folder when left out.")
    ] = None,
    directory: Annotated[
        Path | None,
        typer.Option(
            "--dir",
            help="Check the question files in this folder instead, or in PETREL_QUESTIONS outside a set.",
        ),
    ] = None,
    types_file: TypesFile = TYPES_FILE,
) -> None:
    if question_set is None and directory is None and not is_set(Path.cwd()):
        # PETREL_QUESTIONS also serves the other commands, so it counts only where no set is meant
        directory = Path(setting) if (setting := os.environ.get("PETREL_QUESTIONS")) else None
    if directory is None:
        try:
            with exit_on_hang_up():
                valid = run_validate(
                    open_folder((question_set or Path()).resolve()),
                    Console(highlight=False),
                    typer.getchar,
                    lambda question: typer.confirm(question, default=True),
                    sys.stdin.isatty() and sys.stdout.isatty(),
                )
        except (OSError, ValueError) as error:
            typer.echo(str(error), err=True)
            raise typer.Exit(1) from error
        if not valid:
            raise typer.Exit(1)
        return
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


def choose_set(path: Path) -> ReviewFolder:
    path = path.resolve()
    if is_set(path):
        return open_folder(path)
    if not path.is_dir():
        raise ValueError(f"question set {path} does not exist")
    sets = find_sets(path)
    if not sets:
        raise ValueError("no question set here, make one with petrel bench prepare")
    for number, found in enumerate(sets, start=1):
        typer.echo(f"{number}  {found.name}  {set_progress(found)}")
    while True:
        chosen: int = typer.prompt("Set number", type=int)
        if 1 <= chosen <= len(sets):
            return sets[chosen - 1]


def ask_name() -> str:
    while True:
        name: str = typer.prompt("Your name")
        if name.strip():
            return name.strip()


@bench.command(help="Go through the rows of a question set and pick A, B, fix or drop.")
def review(
    folder: Annotated[
        Path, typer.Argument(help="Question set to go through, or the folder that holds the sets.")
    ] = Path(),
    by: Annotated[str | None, typer.Option(help="Who decides. Asked when left out.")] = None,
    blind: Annotated[
        bool, typer.Option("--blind", help="Hide the panel's reviews of a row until it is decided.")
    ] = False,
) -> None:
    try:
        with exit_on_hang_up():
            chosen = choose_set(folder)
            run_review(
                chosen,
                by if by is not None else ask_name(),
                Console(),
                typer.getchar,
                edit_in_editor,
                # Enter keeps the picks, because no throws them away
                lambda question: typer.confirm(question, default=True),
                blind,
            )
    except (OSError, ValueError) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from error


@bench.command(help="Run the gold queries of the question files on Retriever.")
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


def echo_stderr(line: str) -> None:
    typer.echo(line, err=True)


# Opens what a pick of topics needs: the graph, the topic IDs and text to avoid, with the topics of the
# other sets, and a Retriever client. The plans of a new set and the new plans for dropped rows share it.
@contextmanager
def topic_picking(
    folder: ReviewFolder, retriever: str
) -> Iterator[tuple[TopicGraph, set[str], str, httpx.Client]]:
    setting = os.environ.get("PETREL_GRAPH")
    if not setting:
        raise ValueError("PETREL_GRAPH is not set, it names the folder with the graph tables")
    graph_folder = Path(setting)
    with httpx.Client(base_url=retriever, timeout=QUERY_TIMEOUT_SECONDS) as client:
        # Any answer shows that Retriever is up, and this check comes before the slow load of the graph
        try:
            client.get("/")
        except httpx.TransportError:
            raise ValueError(f"no Retriever at {retriever}, start it or set PETREL_RETRIEVER") from None
        avoid_ids, avoid_text = load_avoid_lists(graph_folder)
        avoid_ids |= used_topic_ids(other_sets(folder))
        yield open_graph(graph_folder), avoid_ids, avoid_text, client


def pick_random_topics(
    folder: ReviewFolder,
    settings: SetSettings,
    table: dict[str, QuestionType],
    retriever: str,
    nameres: httpx.Client,
) -> list[Slot]:
    with topic_picking(folder, retriever) as (graph, avoid_ids, avoid_text, client):
        return pick_plans(settings, graph, avoid_ids, avoid_text, table, client, nameres, echo_stderr)


# Makes the new plans for the dropped rows of a set. They also avoid the topics of this set and of its
# dropped questions, which prepare_set passes in.
def pick_new_topics(
    folder: ReviewFolder,
    settings: SetSettings,
    table: dict[str, QuestionType],
    retriever: str,
    nameres: httpx.Client,
    dropped: list[tuple[Slot, int]],
    set_topic_ids: set[str],
) -> list[Slot]:
    with topic_picking(folder, retriever) as (graph, avoid_ids, avoid_text, client):
        return pick_new_plans(
            settings,
            graph,
            avoid_ids | set_topic_ids,
            avoid_text,
            table,
            client,
            nameres,
            echo_stderr,
            dropped,
        )


@bench.command("prepare", help="Make a question set: pick topics, write drafts, read them and review them.")
def prepare_command(
    folder: Annotated[Path, typer.Argument(help="Question set folder to make, or to finish after a stop.")],
    count: Annotated[int | None, typer.Option(min=1, help="Number of questions in a new set.")] = None,
    split: Annotated[Literal["dev", "test"] | None, typer.Option(help="Split of a new set.")] = None,
    retriever: RetrieverUrl = RETRIEVER_URL,
    types_file: TypesFile = TYPES_FILE,
    prompts: PromptsDir = PROMPTS_DIR,
) -> None:
    try:
        folder.mkdir(parents=True, exist_ok=True)
        # A set named "." needs its real name, which names its files
        question_set = ReviewFolder(folder.resolve())
        settings = open_settings(question_set, count, split, lambda: random.SystemRandom().randrange(2**31))
        table = load_question_types(types_file)
        codex_home()
        with exit_on_hang_up(), httpx.Client(timeout=QUERY_TIMEOUT_SECONDS) as nameres:
            reviewed = prepare_set(
                question_set,
                settings,
                lambda: pick_random_topics(question_set, settings, table, retriever, nameres),
                lambda dropped, set_topic_ids: pick_new_topics(
                    question_set, settings, table, retriever, nameres, dropped, set_topic_ids
                ),
                table,
                prompts,
                ask_writer,
                nameres,
                echo_stderr,
            )
    except (QuestionFileError, OSError, httpx.HTTPError, duckdb.Error, ValueError) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from error
    done = settings.count - reviewed
    typer.echo(
        f"Prepared {counted(reviewed, 'row')}, {done} {'was' if done == 1 else 'were'} already done.",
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
