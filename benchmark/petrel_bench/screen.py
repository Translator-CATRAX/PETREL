import json
from collections import Counter
from collections.abc import Callable, Iterable
from contextlib import nullcontext
from dataclasses import dataclass
from typing import Literal, Self

from pydantic import ValidationError, model_validator
from rich import box
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from petrel_bench.questions.question import Model, counted, describe
from petrel_bench.sets.drafts import Slot
from petrel_bench.sets.prepare_set import parse_lines
from petrel_bench.sets.review import (
    Decision,
    Item,
    PanelReview,
    Pick,
    Recommendation,
    ReviewFolder,
    clean,
    hold_lock,
    item_problems,
    now,
    other_files,
    read_items,
    unsaved_picks,
)
from petrel_bench.sets.save import (
    check_slots,
    question_files,
    saved_question,
    side_fields,
    write_questions,
    written_side,
)
from petrel_bench.sets.workbook import (
    PICK_COLORS,
    PICK_COLUMNS,
    PICKS,
    Difference,
    Version,
    apply_row,
    check_folder,
    differences,
    folder_report,
    row_suggestion,
    rows_summary,
    votes_text,
    write_pair,
)

TWO_COLUMNS_WIDTH = 120
FIELD_STYLES = {"question": "bold", "flags": "yellow"}
LABEL_STYLE = "cyan"
KEY_PICKS: dict[str, Pick] = {"a": "A", "b": "B", "d": "drop"}
VERSION_KEYS: dict[str, Version] = {"j": "jsonl", "s": "sheet"}
VERSION_NAMES: dict[Version, str] = {"jsonl": "JSONL", "sheet": "Sheet"}
ENTER = ("\r", "\n")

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
VERSION_KEYS_LINE = Text("j JSONL version   s Sheet version   Enter suggestion   q quit without writing")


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


def render(
    item: Item, number: int, total: int, decided: int, console: Console, hide_panel: bool = False
) -> None:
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
    if hide_panel:
        console.print(Text("The panel's reviews are hidden until you decide.", style=LABEL_STYLE))
    else:
        if item.panel:
            console.print(panel_table(item.panel))
        if item.recommendation is not None:
            console.print(recommendation_box(item.recommendation))
    if item.decision is not None:
        console.print(decision_box(item.decision))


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


# The editor starts from the chair's fixed text when the chair made one. With hide_panel it starts from a
# draft, because the chair's text would show what the chair picked.
def fix_decision(
    item: Item, by: str, note: str, edit: Callable[[str], str | None], hide_panel: bool
) -> Decision:
    source: Literal["chair", "A", "B", "own"]
    start: dict[str, str]
    side = written_side(item)
    if not hide_panel and item.recommendation is not None and item.recommendation.fix is not None:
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
    slots: list[Slot],
    notes: dict[str, str],
    by: str,
    console: Console,
    getchar: Callable[[], str],
    edit: Callable[[str], str | None],
    blind: bool,
) -> None:
    slots_by_id = {slot.id: slot for slot in slots}
    first = next_undecided(items, -1)
    index = 0 if first is None else first
    message = Text(f"Every item already has a decision. {counts_line(items)}" if first is None else "")
    while True:
        item = items[index]
        hide_panel = blind and item.decision is None
        console.clear()
        decided = sum(other.decision is not None for other in items)
        render(item, index + 1, len(items), decided, console, hide_panel)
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
                decision = fix_decision(item, by, note, edit, hide_panel)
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
            # The save makes the same question file, so a pick it cannot save is refused here
            try:
                saved_question(slots_by_id[item.id], item, decision)
            except ValueError as error:
                message = Text(f"{error}\nNothing is decided.", style="red")
                decision = None
        if decision is not None:
            was_undecided = item.decision is None
            record(folder, items, notes, Change(id=item.id, decision=decision))
            chair = item.recommendation.pick if item.recommendation is not None else decision.pick
            if hide_panel and chair != decision.pick:
                # The row stays open once, so that the person can weigh the panel's reasons
                message = Text(f"You picked {decision.pick} and the chair {chair}. Pick again or press j.")
                continue
            following = next_undecided(items, index)
            # Only the decision that leaves nothing undecided ends the session, so changing
            # decisions in a folder that was already done goes on until q
            if following is None and was_undecided:
                console.print(Text(f"All items are decided. {counts_line(items)}"))
                return
            index = (index + 1) % len(items) if following is None else following


def read_plans(folder: ReviewFolder) -> list[Slot]:
    if not folder.plans.exists():
        raise ValueError(
            f"{folder.plans.name} is missing in {folder.path}, make the set with petrel bench prepare"
        )
    data = folder.plans.read_bytes()
    if data and not data.endswith(b"\n"):
        # prepare writes the plans only as a whole file, at the first pick and when it replaces a dropped
        # question, so it cannot repair a cut last line
        raise ValueError(
            f"{folder.plans.name} does not end with a newline, so its last question plan may be cut. "
            "If that line is whole, add the newline. "
            "If it is cut, put the file back from a copy or make a new set"
        )
    return parse_lines(Slot, folder.plans, data.decode("utf-8"))


def run_review(
    folder: ReviewFolder,
    by: str,
    console: Console,
    getchar: Callable[[], str],
    edit: Callable[[str], str | None],
    confirm: Callable[[str], bool],
    blind: bool = False,
) -> None:
    if not by.strip():
        raise ValueError("the name is empty")
    with hold_lock(folder):
        check_folder(folder)
        items = read_items(folder.jsonl)
        if not items:
            raise ValueError(f"{folder.jsonl} has no items")
        slots = read_plans(folder)
        check_slots(slots, items)
        notes: dict[str, str] = {}
        if folder.recovery.exists():
            if confirm("Restore the unsaved picks from last time?"):
                restore(folder, items, notes)
            else:
                folder.recovery.unlink()
        try:
            review_items(folder, items, slots, notes, by, console, getchar, edit, blind)
        except (KeyboardInterrupt, EOFError):
            # Ctrl-C ends the session like q, and the recovery file already holds every pick
            console.print()
        if confirm("Save results?"):
            try:
                save_set(folder, items, console)
            except (OSError, ValueError) as error:
                if not folder.recovery.exists():
                    raise
                raise ValueError(
                    f"{error}\nThe picks are kept in {folder.recovery}, "
                    "and the next petrel bench review offers to restore them"
                ) from error
            unsaved = ", ".join(item.id for item in items if notes.get(item.id))
            if unsaved:
                console.print(
                    Text(f"The notes on {unsaved} were not saved, because those items have no decision.")
                )
        else:
            console.print(Text("Nothing was saved."))
        folder.recovery.unlink(missing_ok=True)


def cell_text(column: str, text: str) -> Text:
    if column.rstrip("0123456789 ") in PICK_COLUMNS and text in PICK_COLORS:
        return pick_label(text)
    return Text(text)


def difference_table(found: list[Difference]) -> Table:
    table = Table(box=box.ROUNDED, expand=True)
    table.add_column("column", header_style=LABEL_STYLE, overflow="fold")
    for name in VERSION_NAMES.values():
        table.add_column(name, header_style=LABEL_STYLE, overflow="fold", ratio=1)
    for difference in found:
        table.add_row(
            Text(difference.column),
            cell_text(difference.column, difference.jsonl),
            cell_text(difference.column, difference.sheet),
        )
    return table


@dataclass(frozen=True)
class DifferingRow:
    found: list[Difference]
    # The JSONL version, and the Sheet version when it can be kept
    versions: dict[Version, Item]
    refusals: list[str]
    suggestion: Version | None


def set_problems(folder: ReviewFolder) -> tuple[list[str], list[Item], list[dict[str, str]], list[Slot]]:
    problems, items, rows = folder_report(folder)
    if unsaved := unsaved_picks(folder):
        problems.append(unsaved)
    slots: list[Slot] = []
    try:
        slots = read_plans(folder)
        check_slots(slots, items)
        question_files(slots, items)
    except ValueError as error:
        problems.append(str(error))
    return problems, items, rows, slots


def sheet_version(
    item: Item, row: dict[str, str], slots: list[Slot], at: str
) -> tuple[Item | None, list[str]]:
    try:
        sheet = apply_row(item, row, at)
    except ValueError as error:
        return None, str(error).splitlines()
    try:
        check_slots(slots, [sheet])
    except ValueError:
        # The JSONL row matches the plans, so only a context text that the sheet changed breaks the match
        changed = [
            new.label for new, old in zip(sheet.context, item.context, strict=True) if new.text != old.text
        ]
        return None, [
            f"{item.id}, {label}: the question plans set this text, so it cannot change" for label in changed
        ]
    try:
        question_files(slots, [sheet])
    except ValueError as error:
        return None, [str(error)]
    return sheet, []


def differing_rows(items: list[Item], rows: list[dict[str, str]], slots: list[Slot]) -> list[DifferingRow]:
    differing = []
    at = now()
    for item, row in zip(items, rows, strict=True):
        found = differences([item], [row])
        if not found:
            continue
        # Each Sheet version is checked before the first question, so a version the person picks can be saved
        sheet, refusals = sheet_version(item, row, slots, at)
        versions: dict[Version, Item] = {"jsonl": item} if sheet is None else {"jsonl": item, "sheet": sheet}
        suggestion: Version | None = "jsonl" if refusals else row_suggestion(item, row)
        differing.append(DifferingRow(found, versions, refusals, suggestion))
    return differing


def print_refusals(row: DifferingRow, console: Console) -> None:
    for reason in row.refusals:
        console.print(Text(f"the Sheet version can't be kept: {reason}"), soft_wrap=True)


def ask_version(row: DifferingRow, console: Console, getchar: Callable[[], str]) -> Version | None:
    while True:
        key = getchar().lower()
        if key == "q":
            return None
        version = VERSION_KEYS.get(key, row.suggestion if key in ENTER else None)
        if version in row.versions:
            return version
        if version == "sheet":
            print_refusals(row, console)
        else:
            console.print(
                Text(
                    "There is no suggestion here, so choose j or s."
                    if key in ENTER
                    else "Use one of these keys."
                )
            )


def choose_versions(
    folder: ReviewFolder,
    items: list[Item],
    differing: list[DifferingRow],
    console: Console,
    getchar: Callable[[], str],
    interactive: bool,
) -> list[Item] | None:
    console.print(
        Text(f"{folder.name}: the JSONL and the spreadsheet differ in {counted(len(differing), 'row')}"),
        soft_wrap=True,
    )
    chosen: dict[str, Item] = {}
    for number, row in enumerate(differing, start=1):
        item_id = row.versions["jsonl"].id
        console.print(Text.assemble((item_id, "bold"), f"   {number} of {len(differing)}"))
        console.print(difference_table(row.found))
        print_refusals(row, console)
        if row.suggestion is None:
            console.print(Text("No suggestion"))
        else:
            console.print(Text(f"Suggestion: keep the {VERSION_NAMES[row.suggestion]} version"))
        if not interactive:
            continue
        console.print(VERSION_KEYS_LINE)
        version = ask_version(row, console, getchar)
        if version is None:
            console.print(Text("Nothing was written."))
            return None
        console.print(Text(f"Chose the {VERSION_NAMES[version]} version of {item_id}."))
        chosen[item_id] = row.versions[version]
    if not interactive:
        line = (
            f"✗ {folder.name}: run petrel bench validate in a terminal "
            "to keep the JSONL or the Sheet version of each row"
        )
        console.print(Text(line, style="red"), soft_wrap=True)
        return None
    return [chosen.get(item.id, item) for item in items]


def save_set(folder: ReviewFolder, items: list[Item], console: Console) -> None:
    slots = read_plans(folder)
    check_slots(slots, items)
    # Making every question file first means a row that cannot be saved changes no file
    question_files(slots, items)
    write_pair(items, folder)
    write_questions(folder, slots, items)
    console.print(Text(f"Saved {folder.jsonl.name} and {folder.xlsx.name}."))
    console.print(Text(f"Wrote the decided questions into {folder.questions.name}/."))


def question_file_lines(folder: ReviewFolder, files: dict[str, str]) -> list[str]:
    # The benchmark reads only the .yaml files, so a file such as .DS_Store does not count
    on_disk = {path.name: path.read_bytes() for path in folder.questions.glob("*.yaml")}
    lines = []
    for name in sorted(files.keys() | on_disk.keys()):
        if name not in on_disk:
            lines.append(f"{folder.questions.name}/{name} is missing")
        elif name not in files:
            lines.append(f"{folder.questions.name}/{name} is extra")
        elif on_disk[name] != files[name].encode("utf-8"):
            lines.append(f"{folder.questions.name}/{name} differs from the JSONL")
    return lines


def run_validate(
    folder: ReviewFolder,
    console: Console,
    getchar: Callable[[], str],
    confirm: Callable[[str], bool],
    interactive: bool,
) -> bool:
    # Only a run that can ask can write. Its lock from the first read on keeps a review from saving
    # between the read and the write
    with hold_lock(folder) if interactive else nullcontext():
        problems, items, rows, slots = set_problems(folder)
        if problems:
            console.print(Text(f"✗ {folder.name}: {counted(len(problems), 'problem')}", style="red"))
            for problem in problems:
                console.print(Text(problem), soft_wrap=True)
        # Without the JSONL, the problems already name every other spreadsheet
        spreadsheets = other_files(folder, (".xlsx",)) if folder.jsonl.exists() else []
        for name in spreadsheets:
            line = f"found {name}. If it is the download, save it as {folder.xlsx.name}. "
            console.print(Text(line + "If not, move it out of the folder"), soft_wrap=True)
        # The comparison reads only <set>.xlsx, so it would not compare a download saved under another name
        if problems or spreadsheets:
            return False
        if differing := differing_rows(items, rows, slots):
            chosen = choose_versions(folder, items, differing, console, getchar, interactive)
            if chosen is None:
                return False
            problems = item_problems(chosen)
            if problems:
                raise ValueError("\n".join(problems))
            save_set(folder, chosen, console)
            items = chosen
        elif lines := question_file_lines(folder, question_files(slots, items)):
            for line in lines:
                console.print(Text(line), soft_wrap=True)
            if not interactive:
                line = (
                    f"✗ {folder.name}: run petrel bench validate in a terminal "
                    f"to write {folder.questions.name}/ again"
                )
                console.print(Text(line, style="red"), soft_wrap=True)
                return False
            if not confirm(f"Write {folder.questions.name}/ again from the JSONL?"):
                console.print(Text(f"{folder.questions.name}/ was not changed."))
                return False
            write_questions(folder, slots, items)
            console.print(Text(f"Wrote the decided questions into {folder.questions.name}/."))
        line = f"✓ {folder.name}: {rows_summary(items)}, the JSONL and the spreadsheet match"
        console.print(Text(line, style="green"), soft_wrap=True)
        return True
