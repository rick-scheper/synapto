"""Pydantic models for the files in a lesson bundle (spec §5).

Every model forbids unknown fields, so a misspelt key is reported instead of
silently ignored. Rules that only need one file are checked here; rules that
span files (references, fixtures, execution) live in ``validator``.
"""

from __future__ import annotations

import re
from collections import Counter
from pathlib import PurePosixPath
from typing import Annotated, Literal

from pydantic import AfterValidator, AwareDatetime, BaseModel, ConfigDict, Field, model_validator

SCHEMA_VERSION = 1

_SOURCE_REF = re.compile(r"^(?P<path>[^:\s]+):(?P<start>\d+)(?:-(?P<end>\d+))?$")


def _non_empty(value: str) -> str:
    if not value.strip():
        raise ValueError("must not be empty")
    return value


def _relative_path(value: str) -> str:
    path = PurePosixPath(value)
    if "\\" in value or path.is_absolute() or ".." in path.parts or not path.parts:
        raise ValueError(f"must be a relative POSIX path inside the tree, got {value!r}")
    return value


def _absolute_path(value: str) -> str:
    # Accept Windows paths too, so a bundle written on Windows reads the same.
    if not (value.startswith("/") or re.match(r"^[A-Za-z]:[\\/]", value)):
        raise ValueError(f"must be an absolute path, got {value!r}")
    return value


def _source_ref(value: str) -> str:
    match = _SOURCE_REF.match(value)
    if match is None:
        raise ValueError(f"must look like 'path/to/file.py:12' or 'path/to/file.py:12-30', got {value!r}")
    _relative_path(match["path"])
    start, end = int(match["start"]), int(match["end"] or match["start"])
    if start < 1 or end < start:
        raise ValueError(f"line range {start}-{end} is invalid; lines start at 1 and end >= start")
    return value


PARTS = ("explain", "decisions", "options", "build", "extend", "notebook", "quiz", "rebuild")
"""The parts a lesson can have, in the order the hub shows them."""
Part = Literal["explain", "decisions", "options", "build", "extend", "notebook", "quiz", "rebuild"]
DEBRIEF_PARTS: tuple[Part, ...] = ("explain", "decisions", "notebook", "quiz", "rebuild")
"""The parts a debrief lesson can have, and its default."""
DECISION_PARTS: tuple[Part, ...] = ("explain", "options", "quiz")
"""The parts a decision lesson can have (ADR-0008), and its default."""
BUILD_PARTS: tuple[Part, ...] = ("explain", "build", "extend")
"""The parts of a build lesson (ADR-0009); it always has all of them."""
KIND_PARTS: dict[str, tuple[Part, ...]] = {
    "debrief": DEBRIEF_PARTS, "decision": DECISION_PARTS, "build": BUILD_PARTS,
}
RUNNABLE_PARTS: tuple[Part, ...] = ("notebook", "rebuild", "build", "extend")
"""The parts whose code runs in the project interpreter."""

NonEmptyStr = Annotated[str, AfterValidator(_non_empty)]
RelativePath = Annotated[str, AfterValidator(_relative_path)]
AbsolutePath = Annotated[str, AfterValidator(_absolute_path)]
SourceRef = Annotated[str, AfterValidator(_source_ref)]
Identifier = Annotated[str, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")]
Slug = Annotated[str, Field(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")]


def source_ref_path(ref: str) -> str:
    """The file part of a valid source ref: ``'src/a.py:3-9'`` -> ``'src/a.py'``."""
    return ref.rsplit(":", 1)[0]


def _duplicates(values: list[str]) -> list[str]:
    return sorted(v for v, n in Counter(values).items() if n > 1)


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --- lesson.json -------------------------------------------------------------


class SourceFile(_Model):
    path: RelativePath
    sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class Source(_Model):
    repo_path: AbsolutePath
    remote: str | None = None
    branch: str | None = None
    base_commit: str | None = None
    head_commit: str | None = None
    includes_uncommitted: bool = False
    files: list[SourceFile]
    """Every file a ``source_ref`` points into; at least one in a debrief lesson."""

    @model_validator(mode="after")
    def _unique_paths(self) -> Source:
        if dupes := _duplicates([f.path for f in self.files]):
            raise ValueError(f"files lists these paths more than once: {', '.join(dupes)}")
        return self


class Environment(_Model):
    python: AbsolutePath
    python_version: NonEmptyStr
    cwd: AbsolutePath
    extra_sys_path: list[RelativePath] = []


class DataSlot(_Model):
    name: Identifier
    kind: Literal["file", "dir", "string", "number"]
    description: NonEmptyStr
    default: str | int | float | None = None
    required: bool = False

    @model_validator(mode="after")
    def _default_matches_kind(self) -> DataSlot:
        value = self.default
        if value is None:
            return self
        if self.kind == "number":
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"default of a number slot must be a JSON number, got {value!r}")
        elif not isinstance(value, str):
            raise ValueError(f"default of a {self.kind} slot must be a string, got {value!r}")
        elif self.kind in ("file", "dir"):
            try:
                _relative_path(value)
            except ValueError:
                raise ValueError(
                    f"default of a {self.kind} slot must be a path inside the bundle "
                    f"(e.g. 'fixtures/sample.csv'), got {value!r}"
                ) from None
        return self


class Series(_Model):
    """The course a build lesson belongs to."""

    id: Slug
    title: NonEmptyStr
    number: Annotated[int, Field(ge=1)]
    """The lesson's place in the course, from 1."""


class Lesson(_Model):
    schema_version: Literal[1]
    kind: Literal["debrief", "decision", "build"] = "debrief"
    """``debrief`` looks back on built code; ``decision`` teaches a choice before it's built
    (ADR-0008); in a ``build`` lesson the learner writes the code (ADR-0009)."""
    id: Annotated[str, Field(pattern=r"^\d{4}-\d{2}-\d{2}-[a-z0-9]+(?:-[a-z0-9]+)*$")]
    title: NonEmptyStr
    summary: NonEmptyStr
    created_at: AwareDatetime
    difficulty: Literal["beginner", "intermediate", "advanced"]
    concepts: Annotated[list[NonEmptyStr], Field(min_length=1)]
    prerequisites: list[NonEmptyStr] = []
    question: NonEmptyStr | None = None
    """A decision lesson's question, in the developer's words."""
    mode: Literal["guided", "open"] | None = None
    """A decision lesson's mode: lead to the recommendation, or let the developer decide."""
    series: Series | None = None
    """The course a build lesson belongs to."""
    requires: list[RelativePath] = []
    """Project-relative paths a build lesson's code needs but the bundle must not contain."""
    source: Source | None = None
    """Required in a debrief lesson; a decision lesson may have no repo yet."""
    environment: Environment | None = None
    """Required when the lesson has a runnable part."""
    data_slots: list[DataSlot] = []
    parts: Annotated[list[Part], Field(min_length=1)]
    """The parts the developer chose; each has its own file(s) in the bundle.

    Defaults to every part of the lesson's kind.
    """

    @model_validator(mode="before")
    @classmethod
    def _default_parts(cls, data: object) -> object:
        if isinstance(data, dict) and "parts" not in data:
            data = {**data, "parts": list(KIND_PARTS.get(str(data.get("kind")), DEBRIEF_PARTS))}
        return data

    @model_validator(mode="after")
    def _consistent(self) -> Lesson:
        if dupes := _duplicates([s.name for s in self.data_slots]):
            raise ValueError(f"data_slots has duplicate names: {', '.join(dupes)}")
        if dupes := _duplicates(list(self.parts)):
            raise ValueError(f"parts lists these more than once: {', '.join(dupes)}")
        allowed = KIND_PARTS[self.kind]
        if wrong := [p for p in self.parts if p not in allowed]:
            raise ValueError(f"a {self.kind} lesson can't have the part(s) {', '.join(wrong)}; "
                             f"its parts are {', '.join(allowed)}")
        if self.kind == "decision":
            missing = [f for f in ("question", "mode") if getattr(self, f) is None]
            if missing:
                raise ValueError(f"a decision lesson needs {' and '.join(missing)}")
            if "options" not in self.parts:
                raise ValueError("a decision lesson needs the 'options' part")
        else:
            if self.question is not None or self.mode is not None:
                raise ValueError("question and mode belong to decision lessons; remove them, "
                                 "or set kind to 'decision'")
        if self.kind == "build":
            self._check_build()
        elif self.series is not None or self.requires:
            raise ValueError("series and requires belong to build lessons; remove them, "
                             "or set kind to 'build'")
        if self.kind == "debrief":
            if self.source is None:
                raise ValueError("a debrief lesson needs source")
            if not self.source.files:
                raise ValueError("source.files must list at least one file in a debrief lesson")
        if self.environment is None and any(p in self.parts for p in RUNNABLE_PARTS):
            raise ValueError("environment is required when parts has notebook or rebuild")
        return self

    def _check_build(self) -> None:
        if missing := [p for p in BUILD_PARTS if p not in self.parts]:
            raise ValueError(f"a build lesson needs the part(s) {', '.join(missing)}")
        if self.source is None or self.environment is None:
            raise ValueError("a build lesson needs source and environment")
        if self.source.files:
            raise ValueError("source.files must be [] in a build lesson; the learner writes the files")
        if self.environment.cwd != self.source.repo_path:
            raise ValueError("environment.cwd must equal source.repo_path in a build lesson: "
                             "every path in it is relative to the project root")
        if self.data_slots:
            raise ValueError("data_slots feed a notebook; a build lesson has none")
        paths = [PurePosixPath(p) for p in self.requires]
        for i, path in enumerate(paths):
            if any(path.is_relative_to(other) for j, other in enumerate(paths) if i != j):
                raise ValueError(f"requires lists {path} twice, or also lists a folder that holds it")


# --- options.json (decision lessons) ------------------------------------------


class Criterion(_Model):
    id: Slug
    name: NonEmptyStr
    description: NonEmptyStr
    weight: Annotated[int, Field(ge=1, le=3)]


class Link(_Model):
    title: NonEmptyStr
    url: Annotated[str, Field(pattern=r"^https?://\S+$")]


class Candidate(_Model):
    id: Slug
    name: NonEmptyStr
    summary: NonEmptyStr
    strengths: Annotated[list[NonEmptyStr], Field(min_length=1)]
    weaknesses: Annotated[list[NonEmptyStr], Field(min_length=1)]
    fits_when: NonEmptyStr
    scores: dict[str, Annotated[int, Field(ge=1, le=5)]]
    """Criterion id -> 1 (poor) to 5 (excellent)."""
    links: list[Link] = []


class Recommendation(_Model):
    option: NonEmptyStr
    why: NonEmptyStr
    trade_offs: NonEmptyStr
    would_change_if: NonEmptyStr


class Options(_Model):
    criteria: Annotated[list[Criterion], Field(min_length=2, max_length=8)]
    options: Annotated[list[Candidate], Field(min_length=2, max_length=5)]
    recommendation: Recommendation

    @model_validator(mode="after")
    def _references(self) -> Options:
        criteria = [c.id for c in self.criteria]
        if dupes := _duplicates(criteria):
            raise ValueError(f"duplicate criterion ids: {', '.join(dupes)}")
        ids = [o.id for o in self.options]
        if dupes := _duplicates(ids):
            raise ValueError(f"duplicate option ids: {', '.join(dupes)}")
        for option in self.options:
            if missing := [c for c in criteria if c not in option.scores]:
                raise ValueError(f"option {option.id!r} has no score for: {', '.join(missing)}")
            if unknown := sorted(set(option.scores) - set(criteria)):
                raise ValueError(f"option {option.id!r} scores unknown criteria: {', '.join(unknown)}")
        if self.recommendation.option not in ids:
            raise ValueError(f"recommendation.option {self.recommendation.option!r} is not one of "
                             f"the option ids ({', '.join(ids)})")
        return self


# --- a review verdict (``synapto decision verdict``) ---------------------------


class Challenge(_Model):
    question: NonEmptyStr
    response: NonEmptyStr


class Verdict(_Model):
    final_option: NonEmptyStr
    """The option the developer settled on in the review; may differ from their recorded choice."""
    challenges: Annotated[list[Challenge], Field(min_length=1)]
    opinion: NonEmptyStr


# --- steps.json (build lessons) -------------------------------------------------

_LINES = re.compile(r"^(\d+)(?:-(\d+))?$")


class Note(_Model):
    """Explains some lines of a step's code."""

    lines: Annotated[str, Field(pattern=_LINES.pattern)]
    """``"3"`` or ``"3-5"``, counted from 1 within the step's ``code``."""
    text: NonEmptyStr


class Expect(_Model):
    """What the learner should see after running a command."""

    shows: NonEmptyStr
    """For the learner: what to look for in the output."""
    exit_code: int = 0
    contains: list[NonEmptyStr] = []
    """Strings that must all be in the output (stdout and stderr together)."""


class _Step(_Model):
    id: Slug
    title: NonEmptyStr
    why: NonEmptyStr
    """Markdown: what this step is for, read before the code."""


class EditStep(_Step):
    """Code the learner types into a file of their project."""

    kind: Literal["edit"]
    file: RelativePath
    action: Literal["create", "insert_after", "replace", "append"]
    anchor: NonEmptyStr | None = None
    """The whole line(s) that ``insert_after`` goes below or ``replace`` replaces."""
    code: str
    """Empty only to ``create`` an empty file, such as ``__init__.py``."""
    notes: list[Note] = []

    @property
    def code_lines(self) -> list[str]:
        return self.code.rstrip().split("\n") if self.code.strip() else []

    @model_validator(mode="after")
    def _consistent(self) -> EditStep:
        needs_anchor = self.action in ("insert_after", "replace")
        if needs_anchor and self.anchor is None:
            raise ValueError(f"action {self.action!r} needs an anchor: the whole line(s) it applies to")
        if not needs_anchor and self.anchor is not None:
            raise ValueError(f"action {self.action!r} takes no anchor")
        if self.action != "create" and not self.code_lines:
            raise ValueError("code must not be empty; only create can make an empty file")
        total = len(self.code_lines)
        for note in self.notes:
            match = _LINES.match(note.lines)
            assert match is not None  # the field's pattern
            start, end = int(match[1]), int(match[2] or match[1])
            if not 1 <= start <= end <= total:
                raise ValueError(f"note lines {note.lines!r} are outside the code, which has {total} line(s)")
        return self


class CommandStep(_Step):
    """A command that prepares the learner's project, such as ``uv add``. Validation doesn't run it."""

    kind: Literal["command"]
    run: NonEmptyStr
    expect: Expect | None = None


class CheckpointStep(_Step):
    """A command that shows the code so far works. Validation runs it."""

    kind: Literal["checkpoint"]
    run: NonEmptyStr
    expect: Expect
    timeout: Annotated[int, Field(ge=1, le=600)] = 60
    manual: NonEmptyStr | None = None
    """Why validation can't run it, e.g. it makes a paid API call."""

    @model_validator(mode="after")
    def _checkable(self) -> CheckpointStep:
        if self.manual is None and not self.expect.contains:
            raise ValueError("expect.contains must name at least one string from the output, "
                             "so validation can tell that the checkpoint works")
        return self


Step = Annotated[EditStep | CommandStep | CheckpointStep, Field(discriminator="kind")]


class Steps(_Model):
    steps: Annotated[list[Step], Field(min_length=2)]

    @model_validator(mode="after")
    def _complete(self) -> Steps:
        if dupes := _duplicates([s.id for s in self.steps]):
            raise ValueError(f"duplicate step ids: {', '.join(dupes)}")
        for kind in ("edit", "checkpoint"):
            if not any(s.kind == kind for s in self.steps):
                raise ValueError(f"needs at least one {kind} step")
        return self


# --- extension/extension.json (build lessons) -------------------------------------


class Extension(_Model):
    title: NonEmptyStr
    prompt: NonEmptyStr
    interface: NonEmptyStr
    """Markdown: the names, arguments and behaviour the tests rely on."""
    files: Annotated[list[RelativePath], Field(min_length=1)]
    """The files the learner is expected to add or change; the ones in ``solution/``."""
    difficulty: Literal["easy", "medium", "hard"]
    hints: Annotated[list[NonEmptyStr], Field(min_length=1)]
    """From gentle to nearly the answer."""
    timeout: Annotated[int, Field(ge=1, le=600)] = 60
    """Seconds the tests may take."""


# --- quiz.json -----------------------------------------------------------------


class QuizOption(_Model):
    id: NonEmptyStr
    text: NonEmptyStr


class QuizQuestion(_Model):
    id: NonEmptyStr
    prompt: NonEmptyStr
    options: list[QuizOption]
    correct: str
    explanation: NonEmptyStr
    concept: NonEmptyStr | None = None
    source_ref: SourceRef | None = None

    @model_validator(mode="after")
    def _options(self) -> QuizQuestion:
        ids = [o.id for o in self.options]
        if len(ids) < 3:
            raise ValueError(f"needs at least 3 options, has {len(ids)}")
        if dupes := _duplicates(ids):
            raise ValueError(f"duplicate option ids: {', '.join(dupes)}")
        if self.correct not in ids:
            raise ValueError(f"correct {self.correct!r} is not one of the option ids ({', '.join(ids)})")
        return self


class Quiz(_Model):
    questions: Annotated[list[QuizQuestion], Field(min_length=5, max_length=10)]

    @model_validator(mode="after")
    def _unique_ids(self) -> Quiz:
        if dupes := _duplicates([q.id for q in self.questions]):
            raise ValueError(f"duplicate question ids: {', '.join(dupes)}")
        return self


# --- exercises/<id>/exercise.json ----------------------------------------------


class Exercise(_Model):
    id: Annotated[str, Field(pattern=r"^\d{2}-[a-z0-9]+(?:-[a-z0-9]+)*$")]
    title: NonEmptyStr
    function: Identifier
    prompt: NonEmptyStr
    difficulty: Literal["easy", "medium", "hard"]
    hints: list[NonEmptyStr] = []
    source_ref: SourceRef


# --- notebook.ipynb cell metadata (``metadata.synapto``) -----------------------


class CellMeta(_Model):
    role: Literal["setup", "function", "demo", "explain"]
    function: Identifier | None = None
    source_ref: SourceRef | None = None
    hidden: bool = False
    editable: bool = True

    @model_validator(mode="after")
    def _function_fields(self) -> CellMeta:
        if self.role == "function" and (self.function is None or self.source_ref is None):
            raise ValueError("a function cell needs both 'function' and 'source_ref'")
        return self
