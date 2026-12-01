"""DatasetSpec: a declarative description of how to clean raw tables. See docs/adr/0006.

A spec is data. The build stage compiles it into SQL with quoted identifiers and escaped literals,
so a manipulated proposal cannot run code. Columns that the raw profile marked sensitive stay
hidden whatever the spec says.
"""

import functools
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from da_agent.ingestion.layout_spec import LayoutSpec
from da_agent.ingestion.raw import slug
from da_agent.ingestion.report import IngestReport

Identifier = str
IDENTIFIER_PATTERN = r"^[A-Za-z][A-Za-z0-9_]{0,62}$"
# Raw column names that SQL can use unquoted. Clean tables keep them, because documents written for
# an upload use its own names.
SOURCE_NAME = re.compile(IDENTIFIER_PATTERN)
# `_cell` is only in tables a layout made: the sheet range each record came from.
META_COLUMNS = ("_source", "_row", "_cell")

ColumnType = Literal[
    "text", "integer", "number", "money", "quantity", "date", "datetime", "boolean"
]
DateFormat = Literal["dmy", "mdy", "ymd", "dm", "excel_serial", "vi_text"]
DATE_FORMAT_NAMES = ("dmy", "mdy", "ymd", "dm", "excel_serial", "vi_text")
# Pattern names from the raw profile, which models tend to copy into date_formats.
PATTERN_FORMATS = {"date_dmy": "dmy", "date_text_vi": "vi_text"}
ISO_PATTERNS = {"date_iso", "datetime_iso", "iso"}


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


StatusLabel = Literal["completed", "in_progress", "cancelled", "returned", "other"]


class ColumnSpec(_Model):
    source: str = Field(description="Raw column name, exactly as in the profile.")
    name: Identifier = Field(
        pattern=IDENTIFIER_PATTERN,
        description="Clean name. A source name that is already an identifier is kept instead.",
    )
    type: ColumnType = "text"
    date_formats: list[DateFormat] = Field(default_factory=list, max_length=5)
    true_values: list[str] = Field(default_factory=list, max_length=20)
    sensitive: bool = False
    description: str = Field(default="", max_length=300)
    # Set only by the user: a text column whose spellings code must not merge (ADR 0056).
    keep_spellings: bool = False
    # Value -> label for a transaction status column, set by the status step or the user, never
    # by a spec proposal (docs/design/2026-11-29-status-groups.md).
    status_groups: dict[str, StatusLabel] = Field(default_factory=dict)


ConditionOp = Literal["blank", "not_blank", "equals", "starts_with", "contains"]
TEXT_OPS = ("equals", "starts_with", "contains")


class RowCondition(_Model):
    """One test on a raw cell, trimmed and case-insensitive. No regex, so no pattern runs away."""

    column: str = Field(description="Raw column name, exactly as in the profile.")
    op: ConditionOp
    value: str = Field(default="", max_length=200)

    @model_validator(mode="after")
    def _text_ops_need_a_value(self) -> "RowCondition":
        if self.op in TEXT_OPS and not self.value.strip():
            raise ValueError(f"op {self.op!r} needs a value")
        return self


class RowRule(_Model):
    """Rows matching every condition are moved to `_excluded`, such as subtotal or note rows."""

    when: list[RowCondition] = Field(min_length=1, max_length=5)
    reason: str = Field(default="", max_length=200)


class OverlapDrop(_Model):
    """Rows of one stored file that repeat rows of older files are moved to `_excluded`. An empty
    key compares whole rows; else rows match when their key columns are equal and not blank."""

    file: str = Field(min_length=1, max_length=255, description="Stored name of the newer file.")
    against: list[str] = Field(
        min_length=1, max_length=20, description="Stored names of the files it repeats."
    )
    key: list[str] = Field(default_factory=list, max_length=5, description="Raw column names.")


class TableSpec(_Model):
    source: str = Field(description="Raw table name, exactly as in the profile.")
    name: Identifier = Field(pattern=IDENTIFIER_PATTERN)
    description: str = Field(default="", max_length=500)
    columns: list[ColumnSpec] = Field(default_factory=list, max_length=300)
    fill_down: list[str] = Field(
        default_factory=list,
        description="Raw columns whose blank cells repeat the value above, within one source.",
    )
    dedupe: Literal["none", "exact"] = "none"
    exclude_rows: list[RowRule] = Field(
        default_factory=list,
        max_length=10,
        description="Rules for rows that are not records, tested on raw values before fill_down.",
    )
    drop_overlap: list[OverlapDrop] = Field(default_factory=list, max_length=20)


class MeasureRole(_Model):
    column: Identifier = Field(pattern=IDENTIFIER_PATTERN)
    label: str = Field(min_length=1, max_length=40)


class InsightRoles(_Model):
    """What insight cards are computed on: one table, its date, the measure summed over rows, the
    columns to split by, and the status groups that count in one group column. Set by the roles
    step or the user, never by a spec proposal (docs/design/2026-12-01-insight-cards.md)."""

    table: Identifier = Field(pattern=IDENTIFIER_PATTERN)
    date: Identifier = Field(pattern=IDENTIFIER_PATTERN)
    measure: MeasureRole
    dimensions: list[Identifier] = Field(default_factory=list, max_length=4)
    counted: list[StatusLabel] = Field(default_factory=list, max_length=5)
    # The status group column `counted` filters on (ADR 0057); a table can have more than one.
    group_column: Identifier | None = Field(default=None, pattern=IDENTIFIER_PATTERN)


class Relationship(_Model):
    from_table: Identifier = Field(pattern=IDENTIFIER_PATTERN)
    from_column: Identifier = Field(pattern=IDENTIFIER_PATTERN)
    to_table: Identifier = Field(pattern=IDENTIFIER_PATTERN)
    to_column: Identifier = Field(pattern=IDENTIFIER_PATTERN)


class DatasetSpec(_Model):
    tables: list[TableSpec] = Field(max_length=200)
    relationships: list[Relationship] = Field(default_factory=list, max_length=200)
    notes: list[str] = Field(default_factory=list, max_length=50)
    # How raw tables were read from sheets that are not "one header row, then records". Set by
    # code from the layout stage, approved with the spec, and reused by every rebuild.
    layout: LayoutSpec | None = None
    # Column roles for insight cards; see InsightRoles.
    insight_roles: InsightRoles | None = None


def check_spec(spec: DatasetSpec, report: IngestReport) -> list[str]:
    """Problems a model can fix: unknown sources, duplicate names, dangling relationships."""
    problems: list[str] = []
    raw = {t.name: {c.name for c in t.columns} - set(META_COLUMNS) for t in report.tables}
    clean: dict[str, set[str]] = {}
    for table in spec.tables:
        if table.source not in raw:
            problems.append(f"table {table.source!r} is not in the raw profile")
            continue
        if table.name in clean:
            problems.append(f"table name {table.name!r} is used twice")
        names: set[str] = set(META_COLUMNS)
        for column in table.columns:
            if column.source not in raw[table.source]:
                problems.append(f"{table.source}: column {column.source!r} is not in the raw table")
            if column.name in names:
                problems.append(f"{table.name}: column name {column.name!r} is used twice")
            names.add(column.name)
            if {"dmy", "mdy"} <= set(column.date_formats):
                problems.append(
                    f"{table.name}.{column.name}: both dmy and mdy make 01/02/2025 ambiguous; "
                    "choose the one the samples show"
                )
        for source in table.fill_down:
            if source not in raw[table.source]:
                problems.append(f"{table.source}: fill_down column {source!r} is not in the table")
        for rule in table.exclude_rows:
            for condition in rule.when:
                if condition.column not in raw[table.source]:
                    problems.append(
                        f"{table.source}: exclude_rows column {condition.column!r} "
                        "is not in the table"
                    )
        clean[table.name] = names
    for link in spec.relationships:
        for table, column in ((link.from_table, link.from_column), (link.to_table, link.to_column)):
            if column not in clean.get(table, set()):
                problems.append(f"relationship refers to unknown column {table}.{column}")
    return problems


def _first_error(error: ValidationError) -> str:
    detail = error.errors()[0]
    where = ".".join(str(part) for part in detail["loc"])
    return f"{where}: {detail['msg']}"


def as_identifier(name: str) -> str:
    """The name itself when it is an identifier, else its ASCII slug ("Số phiếu" -> so_phieu)."""
    if SOURCE_NAME.fullmatch(name):
        return name
    plain = slug(name)
    plain = plain if plain[:1].isalpha() else f"c_{plain}"
    return plain[:63]


def parse_spec_lenient(data: object) -> tuple[DatasetSpec, list[str]]:
    """Keep every valid table, column, and relationship, and list what was dropped and why.

    One bad field then costs one column, not the whole proposal, and the repair loop fixes the rest.
    """
    if not isinstance(data, dict):
        return DatasetSpec(tables=[]), ["the reply must be a JSON object with a 'tables' list"]
    problems: list[str] = []
    tables: list[TableSpec] = []
    for position, raw_table in enumerate(data.get("tables") or [], start=1):
        if not isinstance(raw_table, dict):
            problems.append(f"table {position} is not an object")
            continue
        columns: list[ColumnSpec] = []
        for raw_column in raw_table.get("columns") or []:
            if isinstance(raw_column, dict) and isinstance(raw_column.get("date_formats"), list):
                # Models often copy the profile's pattern names. ISO needs no format.
                formats = [
                    PATTERN_FORMATS.get(f, f)
                    for f in raw_column["date_formats"]
                    if f not in ISO_PATTERNS
                ]
                raw_column = {**raw_column, "date_formats": formats}
                unknown = [f for f in formats if f not in DATE_FORMAT_NAMES]
                if unknown:
                    problems.append(
                        f"{raw_table.get('name')} column {raw_column.get('source')!r}: date "
                        f"formats {unknown} ignored; ISO dates are always accepted"
                    )
                    raw_column = {
                        **raw_column,
                        "date_formats": [f for f in formats if f in DATE_FORMAT_NAMES],
                    }
            if isinstance(raw_column, dict) and isinstance(raw_column.get("name"), str):
                # Models often copy the raw name ("Tổng tiền") as the clean name; fix it here.
                raw_column = {**raw_column, "name": as_identifier(raw_column["name"])}
            try:
                columns.append(ColumnSpec.model_validate(raw_column))
            except ValidationError as error:
                source = raw_column.get("source") if isinstance(raw_column, dict) else raw_column
                label = raw_table.get("name") or raw_table.get("source")
                problems.append(f"{label} column {source!r} dropped: {_first_error(error)}")
        rules: list[RowRule] = []
        raw_rules = raw_table.get("exclude_rows") or []
        for position, raw_rule in enumerate(raw_rules if isinstance(raw_rules, list) else []):
            try:
                rules.append(RowRule.model_validate(raw_rule))
            except ValidationError as error:
                label = raw_table.get("name") or raw_table.get("source")
                problems.append(
                    f"{label} exclude_rows {position + 1} dropped: {_first_error(error)}"
                )
        try:
            tables.append(
                TableSpec.model_validate({**raw_table, "columns": columns, "exclude_rows": rules})
            )
        except ValidationError as error:
            problems.append(f"table {raw_table.get('source')!r} dropped: {_first_error(error)}")
    relationships: list[Relationship] = []
    for position, raw_link in enumerate(data.get("relationships") or [], start=1):
        try:
            relationships.append(Relationship.model_validate(raw_link))
        except ValidationError as error:
            problems.append(f"relationship {position} dropped: {_first_error(error)}")
    notes = [str(note)[:500] for note in (data.get("notes") or [])][:50]
    return DatasetSpec(tables=tables, relationships=relationships, notes=notes), problems


def keep_source_names(spec: DatasetSpec) -> DatasetSpec:
    """Name each column by its raw name when that is already an identifier, unless another column
    has that name ignoring case, which SQL treats as the same. Relationships follow the rename."""
    tables, renamed = [], {}
    for table in spec.tables:
        keep = {c.source for c in table.columns if SOURCE_NAME.fullmatch(c.source)}
        taken = {m.lower() for m in META_COLUMNS} | {
            c.name.lower() for c in table.columns if c.source not in keep
        }
        columns = []
        for column in table.columns:
            name = column.name
            if column.source in keep and column.source.lower() not in taken:
                name = column.source
            elif name.lower() in taken and column.source in keep:
                name = _unique_name(name, taken)
            taken.add(name.lower())
            renamed[table.name, column.name] = name
            columns.append(column.model_copy(update={"name": name}))
        tables.append(table.model_copy(update={"columns": columns}))
    relationships = [
        link.model_copy(
            update={
                "from_column": renamed.get((link.from_table, link.from_column), link.from_column),
                "to_column": renamed.get((link.to_table, link.to_column), link.to_column),
            }
        )
        for link in spec.relationships
    ]
    return spec.model_copy(update={"tables": tables, "relationships": relationships})


def _unique_name(base: str, taken: set[str]) -> str:
    name, suffix = base, 2
    while name in taken:
        name, suffix = f"{base[:58]}_{suffix}", suffix + 1
    return name


def _raw_column(column: str, raw_columns: set[str], by_clean: dict[str, str]) -> str:
    return column if column in raw_columns else by_clean.get(column, column)


def sanitize_spec(spec: DatasetSpec, report: IngestReport) -> tuple[DatasetSpec, list[str]]:
    """Drop or rename what check_spec would reject, so the rest of the spec can still be built.

    Sources given as a file label, such as "Orders.xlsx#Sheet1", map to the table holding it.
    Only model proposals pass here, so a column's `sensitive` is set from the raw profile: code
    decides what is personal data, and only the user hides more, on approval (ADR 0053).
    Likewise only the user turns off spelling merges (ADR 0056).
    """
    problems: list[str] = []
    raw = {t.name: {c.name for c in t.columns} - set(META_COLUMNS) for t in report.tables}
    personal = {t.name: {c.name for c in t.columns if c.profile.sensitive} for t in report.tables}
    by_label = {s.source: t.name for t in report.tables for s in t.sources}
    by_label.update({s.source.split("#", 1)[0]: t.name for t in report.tables for s in t.sources})
    tables: list[TableSpec] = []
    table_names: set[str] = set()
    for table in spec.tables:
        source = table.source if table.source in raw else by_label.get(table.source)
        if source is None:
            problems.append(f"table {table.source!r} is not in the raw profile; dropped")
            continue
        names: set[str] = set(META_COLUMNS)
        columns = []
        for column in table.columns:
            if column.source not in raw[source]:
                problems.append(f"{source}: column {column.source!r} is not in the table; dropped")
                continue
            name = _unique_name(column.name, names)
            if name != column.name:
                problems.append(f"{table.name}: column name {column.name!r} used twice; renamed")
            formats = list(column.date_formats)
            if {"dmy", "mdy"} <= set(formats):
                later = "mdy" if formats.index("dmy") < formats.index("mdy") else "dmy"
                formats.remove(later)
                problems.append(
                    f"{table.name}.{name}: dmy and mdy together are ambiguous; kept the first"
                )
            names.add(name)
            sensitive = column.source in personal[source]
            # Only the user keeps a column's spellings as written (ADR 0056), and only the
            # status step or the user labels states.
            update = {
                "name": name,
                "date_formats": formats,
                "sensitive": sensitive,
                "keep_spellings": False,
                "status_groups": {},
            }
            columns.append(column.model_copy(update=update))
        # Models often name a column by its clean name here; map it back to the raw column. An
        # undeclared column's clean name is its slug, as the build names it.
        by_clean = {slug(c): c for c in sorted(raw[source])}
        by_clean.update({c.name: c.source for c in table.columns})
        raw_name = functools.partial(_raw_column, raw_columns=raw[source], by_clean=by_clean)
        fill_down = [raw_name(c) for c in table.fill_down if raw_name(c) in raw[source]]
        for missing in sorted({c for c in table.fill_down if raw_name(c) not in raw[source]}):
            problems.append(f"{source}: fill_down column {missing!r} is not in the table; dropped")
        rules = []
        for rule in table.exclude_rows:
            when = [c.model_copy(update={"column": raw_name(c.column)}) for c in rule.when]
            unknown = [c.column for c in when if c.column not in raw[source]]
            if unknown:
                problems.append(
                    f"{source}: exclude_rows column {unknown[0]!r} is not in the table; "
                    "rule dropped"
                )
            else:
                rules.append(rule.model_copy(update={"when": when}))
        name = _unique_name(table.name, table_names)
        table_names.add(name)
        update = {
            "source": source,
            "name": name,
            "columns": columns,
            "fill_down": fill_down,
            "exclude_rows": rules,
        }
        tables.append(table.model_copy(update=update))
    clean = {t.name: {c.name for c in t.columns} | set(META_COLUMNS) for t in tables}
    relationships = []
    for link in spec.relationships:
        ends = ((link.from_table, link.from_column), (link.to_table, link.to_column))
        missing = [f"{t}.{c}" for t, c in ends if c not in clean.get(t, set())]
        if missing:
            problems.append(f"relationship refers to unknown column {missing[0]}; dropped")
        else:
            relationships.append(link)
    sanitized = spec.model_copy(update={"tables": tables, "relationships": relationships})
    return keep_source_names(sanitized), problems
