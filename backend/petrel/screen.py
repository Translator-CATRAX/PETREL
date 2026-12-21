import json
from collections import Counter
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from typing import Literal, Self

from pydantic import ValidationError, model_validator
from rich import box
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from petrel.core.drafts import Slot
from petrel.core.prepare_set import parse_lines
from petrel.core.question import Model, describe
from petrel.core.review import (
    Decision,
    Item,
    PanelReview,
    Pick,
    Recommendation,
    ReviewFolder,
    clean,
    hold_lock,
    item_problems,
    read_items,
    unsaved_picks,
)
from petrel.core.save import (
    check_slots,
    copy_decisions,
    question_files,
    side_fields,
    write_questions,
    written_side,
)
from petrel.core.workbook import (
    PICK_COLORS,
    PICKS,
    Difference,
    check_folder,
    difference_line,
    differences,
    is_decision_column,
    read_workbook,
    sheet_problems,
    votes_text,
    write_pair,
    write_workbook,
)

TWO_COLUMNS_WIDTH = 120
FIELD_STYLES = {"question": "bold", "flags": "yellow"}
LABEL_STYLE = "cyan"
KEY_PICKS: dict[str, Pick] = {"a": "A", "b": "B", "d": "drop"}

Rows = list[tuple[str, Text]]


class Change(Model):
    id: str
    decision: Decision | None = None
    note: str | None = None

    @model_validator(mode="after")
    def check_one_change(self) -> Self:
        if (self.decision is None) == (self.note is None):
            raise ValueError("a line needs exactly one of decision and note")
        return self


def pick_label(pick: str) -> Text:
    # Black reads on the light pick colors in light and dark terminals. A span and not a base style,
    # so the color does not fill the rest of a table cell
    return Text.assemble((f" {pick} ", f"black on #{PICK_COLORS[pick]}"))


KEYS = Text.assemble(
    "a ",
    pick_label("A"),
    "   b ",
    pick_label("B"),
    "   f ",
    pick_label("fix"),
    "   d ",
    pick_label("drop"),
    "   n note   p previous   j next   q quit",
)


def field_rows(fields: Iterable[tuple[str, str]], prefix: str = "") -> Rows:
    # Text and not str, so brackets in a draft are not read as Rich markup
    return [(f"{prefix}{label}", Text(text, style=FIELD_STYLES.get(label, ""))) for label, text in fields]


def box_of(title: str | Text, rows: Rows) -> Panel:
    table = Table.grid(padding=(0, 2))
    table.add_column(style=LABEL_STYLE, overflow="fold")
    table.add_column(overflow="fold")
    for label, text in rows:
        table.add_row(Text(label), text)
    return Panel(table, title=title, title_align="left", box=box.ROUNDED)


def panel_table(panel: list[PanelReview]) -> Table:
    table = Table(title="panel", title_justify="left", title_style="bold", box=box.ROUNDED, expand=True)
    for name in ("reviewer", "first pick", "final pick"):
        table.add_column(name, header_style=LABEL_STYLE, overflow="fold")
    table.add_column("final reason", header_style=LABEL_STYLE, overflow="fold", ratio=1)
    for review in panel:
        table.add_row(
            Text(review.reviewer),
            pick_label(review.first.pick),
            pick_label(review.final.pick),
            Text(review.final.reason),
        )
    return table


def recommendation_box(recommendation: Recommendation) -> Panel:
    rows: Rows = [
        ("votes", Text(votes_text(recommendation.votes))),
        ("pick", pick_label(recommendation.pick)),
        ("reason", Text(recommendation.reason)),
    ]
    rows += field_rows((recommendation.fix or {}).items(), "fixed ")
    return box_of("recommendation", rows)


def decision_box(decision: Decision) -> Panel:
    rows: Rows = [("pick", pick_label(decision.pick)), ("by", Text(decision.by))]
    rows += field_rows((decision.fix or {}).items(), "fixed ")
    if decision.note:
        rows.append(("note", Text(decision.note)))
    return box_of("decision", rows)


def render(item: Item, number: int, total: int, decided: int, console: Console) -> None:
    console.print(Text.assemble((item.id, "bold"), f"   {number} of {total}   {decided} decided"))
    console.print(box_of("context", field_rows((field.label, field.text) for field in item.context)))
    sides = [
        box_of(pick_label(side), field_rows((field.label, field.text) for field in item.sides[side]))
        for side in ("A", "B")
    ]
    if console.width >= TWO_COLUMNS_WIDTH:
        columns = Table.grid(expand=True, padding=(0, 1))
        columns.add_column(ratio=1)
        columns.add_column(ratio=1)
        columns.add_row(*sides)
        console.print(columns)
    else:
        for side in sides:
            console.print(side)
    if item.panel:
        console.print(panel_table(item.panel))
    if item.recommendation is not None:
        console.print(recommendation_box(item.recommendation))
    if item.decision is not None:
        console.print(decision_box(item.decision))


def now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def apply(items: list[Item], notes: dict[str, str], change: Change) -> None:
    index = [item.id for item in items].index(change.id)
    item = items[index]
    if change.note is None:
        items[index] = item.model_copy(update={"decision": change.decision})
        notes.pop(item.id, None)
    elif item.decision is not None:
        items[index] = item.model_copy(
            update={"decision": item.decision.model_copy(update={"note": change.note})}
        )
    else:
        notes[item.id] = change.note


def record(folder: ReviewFolder, items: list[Item], notes: dict[str, str], change: Change) -> None:
    fields = {"id", "decision"} if change.note is None else {"id", "note"}
    with folder.recovery.open("a", encoding="utf-8") as file:
        file.write(json.dumps(change.model_dump(mode="json", include=fields), ensure_ascii=False) + "\n")
    apply(items, notes, change)


def restore(folder: ReviewFolder, items: list[Item], notes: dict[str, str]) -> None:
    with folder.recovery.open(encoding="utf-8") as file:
        for number, line in enumerate(file, start=1):
            where = f"{folder.recovery.name} line {number}"
            try:
                change = Change.model_validate_json(line)
            except ValidationError as error:
                raise ValueError(f"{where}: {describe(error)}") from error
            item = next((item for item in items if item.id == change.id), None)
            if item is None:
                raise ValueError(f"{where}: no item {change.id}")
            # The folder passed item_problems at the start, so only this decision can add a problem
            if change.decision is not None:
                problems = item_problems([item.model_copy(update={"decision": change.decision})])
                if problems:
                    raise ValueError(f"{where}: {', '.join(problems)}")
            apply(items, notes, change)


def parse_fix(text: str, labels: list[str]) -> dict[str, str]:
    headings = {f"## {label}": label for label in labels}
    lines: dict[str, list[str]] = {}
    current: list[str] | None = None
    for line in text.splitlines():
        if line.rstrip() in headings:
            current = lines.setdefault(headings[line.rstrip()], [])
        elif current is not None:
            current.append(line)
    problems = [f'The edited text has no "## {label}" line.' for label in labels if label not in lines]
    fix = {label: "\n".join(lines[label]).strip() for label in labels if label in lines}
    problems += [f"The {label} is empty." for label, text in fix.items() if not text]
    if problems:
        raise ValueError("\n".join(problems))
    return fix


def fix_decision(item: Item, by: str, note: str, edit: Callable[[str], str | None]) -> Decision:
    source: Literal["chair", "A", "B", "own"]
    start: dict[str, str]
    side = written_side(item)
    if item.recommendation is not None and item.recommendation.fix is not None:
        source, start = "chair", item.recommendation.fix
    elif side is not None:
        source, start = side, side_fields(item, side)
    else:
        source, start = "own", {}
    fields = {label: start.get(label, "") for label in item.editable}
    text = edit("\n\n".join(f"## {label}\n{value}" for label, value in fields.items()) + "\n")
    if text is None:
        raise ValueError("The editor was closed without saving.")
    fix = parse_fix(clean(text), item.editable)
    # Text written from nothing has no first version that could be edited
    edited = source != "own" and fix != {label: value.strip() for label, value in fields.items()}
    return Decision(by=by, pick="fix", fix=fix, fix_source=source, edited=edited, note=note, at=now())


def next_undecided(items: list[Item], index: int) -> int | None:
    for step in range(1, len(items) + 1):
        candidate = (index + step) % len(items)
        if items[candidate].decision is None:
            return candidate
    return None


def counts_line(items: list[Item]) -> str:
    counts = Counter(item.decision.pick for item in items if item.decision is not None)
    return f"{counts.total()} decided: " + ", ".join(f"{counts[pick]} {pick}" for pick in PICKS)


def review_items(
    folder: ReviewFolder,
    items: list[Item],
    notes: dict[str, str],
    by: str,
    console: Console,
    getchar: Callable[[], str],
    edit: Callable[[str], str | None],
) -> None:
    first = next_undecided(items, -1)
    index = 0 if first is None else first
    message = Text(f"Every item already has a decision. {counts_line(items)}" if first is None else "")
    while True:
        item = items[index]
        console.clear()
        render(item, index + 1, len(items), sum(other.decision is not None for other in items), console)
        if item.id in notes:
            console.print(Text.assemble(("note: ", LABEL_STYLE), notes[item.id]))
        console.print(message)
        console.print(KEYS)
        message = Text()
        key = getchar().lower()
        note = item.decision.note if item.decision is not None else notes.get(item.id, "")
        decision = None
        if key in KEY_PICKS:
            decision = Decision(by=by, pick=KEY_PICKS[key], note=note, at=now())
        elif key == "f":
            try:
                decision = fix_decision(item, by, note, edit)
            except ValueError as error:
                message = Text(f"{error}\nNothing is decided.", style="red")
        elif key == "n":
            if note:
                console.print(Text.assemble(("Current note: ", LABEL_STYLE), note))
            typed = clean(console.input("New note, or Enter to keep it: " if note else "Note: ")).strip()
            if typed:
                record(folder, items, notes, Change(id=item.id, note=typed))
        elif key in ("p", "j"):
            index = (index + (1 if key == "j" else -1)) % len(items)
        elif key == "q":
            return
        else:
            message = Text("Use one of these keys.")
        if decision is not None:
            was_undecided = item.decision is None
            record(folder, items, notes, Change(id=item.id, decision=decision))
            following = next_undecided(items, index)
            # Only the decision that leaves nothing undecided ends the session, so changing
            # decisions in a folder that was already done goes on until q
            if following is None and was_undecided:
                console.print(Text(f"All items are decided. {counts_line(items)}"))
                return
            index = (index + 1) % len(items) if following is None else following


def read_plans(folder: ReviewFolder) -> list[Slot]:
    data = folder.plans.read_bytes()
    if data and not data.endswith(b"\n"):
        raise ValueError(
            f"{folder.plans.name} ends in the middle of a line, run petrel bench prepare again to repair it"
        )
    return parse_lines(Slot, folder.plans, data.decode("utf-8"))


def run_review(
    folder: ReviewFolder,
    by: str,
    console: Console,
    getchar: Callable[[], str],
    edit: Callable[[str], str | None],
    confirm: Callable[[str], bool],
) -> None:
    if not by.strip():
        raise ValueError("the name is empty")
    if not folder.plans.exists():
        raise ValueError(
            f"{folder.plans.name} is missing in {folder.path}, make the set with petrel bench prepare"
        )
    with hold_lock(folder):
        check_folder(folder)
        items = read_items(folder.jsonl)
        if not items:
            raise ValueError(f"{folder.jsonl} has no items")
        check_slots(read_plans(folder), items)
        notes: dict[str, str] = {}
        if folder.recovery.exists():
            if confirm("Restore the unsaved picks from last time?"):
                restore(folder, items, notes)
            else:
                folder.recovery.unlink()
        try:
            review_items(folder, items, notes, by, console, getchar, edit)
        except (KeyboardInterrupt, EOFError):
            # Ctrl-C ends the session like q, and the recovery file already holds every pick
            console.print()
        if confirm("Save results?"):
            slots = read_plans(folder)
            check_slots(slots, items)
            question_files(slots, items)
            write_pair(items, folder)
            write_questions(folder, slots, items)
            console.print(Text(f"Saved {folder.jsonl.name} and {folder.xlsx.name}."))
            console.print(Text(f"Wrote the decided questions into {folder.questions.name}/."))
            unsaved = ", ".join(item.id for item in items if notes.get(item.id))
            if unsaved:
                console.print(
                    Text(f"The notes on {unsaved} were not saved, because those items have no decision.")
                )
        else:
            console.print(Text("Nothing was saved."))
        folder.recovery.unlink(missing_ok=True)


def show_differences(found: list[Difference], decided: set[str], console: Console) -> None:
    changes = [
        difference
        for difference in found
        if difference.id in decided and is_decision_column(difference.column)
    ]
    lines = [
        difference_line(difference)
        + ("" if is_decision_column(difference.column) else ", not copied, this text comes from the models")
        for difference in found
        if difference not in changes
    ]
    if changes:
        lines.append(
            "These rows already have a decision in the JSONL, and the sheet would change or remove it:"
        )
        lines += [difference_line(difference) for difference in changes]
    for line in lines:
        console.print(Text(line), soft_wrap=True)


def ids_to_copy(new: set[str], changed: set[str], confirm: Callable[[str], bool]) -> set[str]:
    if new and not confirm("Copy the new decisions into the JSONL?"):
        return set()
    # A sheet older than the JSONL shows a decision made since as removed, so a change needs its own yes
    question = "Also change or remove these decisions?" if new else "Change or remove these decisions?"
    return new | changed if changed and confirm(question) else new


def run_sync(folder: ReviewFolder, console: Console, confirm: Callable[[str], bool]) -> None:
    stop = f"Nothing was copied from {folder.xlsx.name}:"
    with hold_lock(folder):
        if unsaved := unsaved_picks(folder):
            raise ValueError(unsaved)
        items = read_items(folder.jsonl)
        try:
            rows = read_workbook(folder.xlsx)
        except ValueError as error:
            raise ValueError(f"{stop}\n{error}") from error
        problems = sheet_problems(items, rows)
        if problems:
            raise ValueError("\n".join([stop, *problems]))
        found = differences(items, rows)
        if not found:
            line = f"✓ {folder.name}: the JSONL and the spreadsheet match, nothing to copy"
            console.print(Text(line, style="green"), soft_wrap=True)
            return
        decided = {item.id for item in items if item.decision is not None}
        show_differences(found, decided, console)
        ids = {difference.id for difference in found if is_decision_column(difference.column)}
        if not ids:
            if confirm("Write the spreadsheet again from the JSONL? The edits in these cells will be lost."):
                write_workbook(items, folder.xlsx)
                console.print(Text(f"Wrote {folder.xlsx.name} again from the JSONL."))
            else:
                console.print(
                    Text("Nothing to copy. Change these cells back in the sheet and download it again.")
                )
            return
        at = now()
        try:
            # Every row the sheet changed is checked before the questions, also one whose change is declined
            copy_decisions(items, rows, ids, at)
        except ValueError as error:
            raise ValueError(f"{stop}\n{error}") from error
        copied = ids_to_copy(ids - decided, ids & decided, confirm)
        if not copied:
            console.print(Text("Nothing was copied."))
            return
        write_pair(copy_decisions(items, rows, copied, at), folder)
        declined = ids - copied
        kept = [item.id for item in items if item.id in declined]
        if kept:
            console.print(Text(f"Kept the JSONL's decision on {', '.join(kept)}."))
        console.print(
            Text(f"Copied the decisions into {folder.jsonl.name} and wrote {folder.xlsx.name} again.")
        )
