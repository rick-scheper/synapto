"""``synapto validate``: check a lesson bundle before it is published (spec §8).

The validator reports every problem it can find in one pass, so the agent
writing the bundle can fix them all before re-running. Each issue reads
``file:location: message``, where ``location`` is a JSON path
(``questions[2].correct``), a notebook cell (``cells[4]``), a line number or a
test name.

A bundle holds only the parts listed in ``lesson.json`` ``parts`` (ADR-0007):
each listed part's file must exist, and a file of an unlisted part is an error,
so a forgotten file or a forgotten ``parts`` entry is caught either way. A
decision lesson (ADR-0008) has the ``options`` part instead of looking back on
built code, so it has nothing to run. A build lesson (ADR-0009) is followed the
way the learner will: its edits are made in a temp copy of ``start/``, its
checkpoints run there, and the extension's tests must fail before the solution
is applied and pass after it.

Static checks always run. With ``execute=True`` (the default, and what the CLI
does) the validator also checks the project interpreter, runs the notebook top
to bottom in a fresh kernel (ADR-0001) and runs each exercise's tests against
``solution.py`` and ``stub.py`` (ADR-0004). Without a notebook or rebuild part
there is nothing to run, so the interpreter isn't checked.
"""

from __future__ import annotations

import ast
import asyncio
import json
import re
import shutil
import subprocess
import tempfile
import textwrap
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Literal, TypeVar

import nbformat
from pydantic import BaseModel, ValidationError

from synapto.bundle.build import (
    SOLUTION_NOTES,
    StepError,
    apply_edit,
    apply_solution,
    copy_start,
    files_under,
    link_requires,
    run_command,
    run_env,
    solution_files,
)
from synapto.bundle.models import (
    PARTS,
    RUNNABLE_PARTS,
    CellMeta,
    CheckpointStep,
    EditStep,
    Exercise,
    Extension,
    Lesson,
    Options,
    Part,
    Quiz,
    Steps,
    source_ref_path,
)
from synapto.environment import REQUIRED_MODULES, check_interpreter
from synapto.server.kernels import KernelConfig, KernelError, LessonKernel
from synapto.server.testrunner import TestRun, run_project_tests, run_tests

PART_FILES: dict[Part, str] = {
    "explain": "explanation.md",
    "decisions": "decisions.md",
    "options": "options.json",
    "notebook": "notebook.ipynb",
    "quiz": "quiz.json",
    "rebuild": "exercises",
    "build": "steps.json",
    "extend": "extension",
}
FOLDER_PARTS: tuple[Part, ...] = ("rebuild", "extend")
MAX_LINES_WITHOUT_NOTES = 25
MAX_STEPS_WITHOUT_CHECKPOINT = 5
MAX_FIXTURES_BYTES = 5 * 1024 * 1024
MIN_EXERCISES, MAX_EXERCISES = 1, 3
SLOW_CELL_SECONDS = 30.0
CELL_TIMEOUT = 300.0
_TRACEBACK_LINES = 20

_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_DIAGRAM_REF = re.compile(r"\]\(\s*<?(diagrams/[^)\s>]+)|src=[\"'](diagrams/[^\"']+)")
# Built by `npm run build` in web/ from the Mermaid the hub renders with.
MERMAID_CHECKER = Path(__file__).resolve().parent.parent / "web" / "mermaid-check.mjs"
_MERMAID = re.compile(r"^```mermaid[ \t]*\n(.*?)^```", re.MULTILINE | re.DOTALL)

M = TypeVar("M", bound=BaseModel)


@dataclass(frozen=True)
class Issue:
    file: str
    location: str | None
    message: str
    severity: Literal["error", "warning"] = "error"

    def __str__(self) -> str:
        where = f"{self.file}:{self.location}" if self.location else self.file
        prefix = "warning: " if self.severity == "warning" else ""
        return f"{where}: {prefix}{self.message}"


@dataclass
class ValidationReport:
    bundle: Path
    issues: list[Issue] = field(default_factory=list)
    executed: bool = False  # whether the notebook and exercise tests were run

    @property
    def errors(self) -> list[Issue]:
        return [i for i in self.issues if i.severity == "error"]

    @property
    def warnings(self) -> list[Issue]:
        return [i for i in self.issues if i.severity == "warning"]

    @property
    def ok(self) -> bool:
        return not self.errors


def validate_bundle(bundle: Path, execute: bool = True) -> ValidationReport:
    """Check the bundle at ``bundle``; ``execute=False`` skips everything that runs code."""
    return _Validator(Path(bundle).resolve(), execute).run()


def json_path(loc: Sequence[int | str]) -> str:
    out = ""
    for part in loc:
        out += f"[{part}]" if isinstance(part, int) else (f".{part}" if out else str(part))
    return out


def pydantic_message(err: Any) -> str:
    kind, msg = err["type"], err["msg"]
    if kind == "missing":
        return "required field is missing"
    if kind == "extra_forbidden":
        return "unknown field; remove it or fix its spelling"
    if kind == "value_error":
        return msg.removeprefix("Value error, ")
    value = err.get("input")
    if kind != "json_invalid" and (value is None or isinstance(value, (str, int, float, bool))):
        return f"{msg} (got {json.dumps(value)})"
    return msg


class MermaidUnchecked(Exception):
    """Why Mermaid blocks could not be checked."""


def parse_mermaid(sources: list[str]) -> list[str | None]:
    """Parse each Mermaid source with the hub's own Mermaid, run in Node.

    Returns, per source, None when it parses or Mermaid's error message when it
    doesn't. Raises MermaidUnchecked when Node or the checker is missing.
    """
    node = shutil.which("node")
    if node is None:
        raise MermaidUnchecked("node is not on PATH")
    if not MERMAID_CHECKER.is_file():
        raise MermaidUnchecked(f"{MERMAID_CHECKER} is missing; run `npm run build` in web/")
    try:
        proc = subprocess.run([node, str(MERMAID_CHECKER)], input=json.dumps(sources),
                              capture_output=True, text=True, encoding="utf-8", timeout=60)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise MermaidUnchecked(str(exc)) from exc
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip().splitlines()
        raise MermaidUnchecked(f"the checker failed: {detail[0] if detail else proc.returncode}")
    return json.loads(proc.stdout)


def _indent(text: str) -> str:
    return textwrap.indent(text.rstrip(), "    ")


def _top_level_function(tree: ast.Module, name: str) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
            return node
    return None


def _signature(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    returns = f" -> {ast.unparse(fn.returns)}" if fn.returns else ""
    return f"({ast.unparse(fn.args)}){returns}"


def _imports_candidate(tree: ast.Module) -> bool:
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "candidate":
            return True
        if isinstance(node, ast.Import) and any(a.name == "candidate" for a in node.names):
            return True
    return False


def _syntax_error(path: Path, python: Path | None) -> tuple[int | None, str] | None:
    """The line and message of a Python file's syntax error, or None if it parses.

    ``python`` is the project's interpreter. It may know newer syntax than ours, so it has the last word.
    """
    try:
        ast.parse(path.read_bytes(), filename=path.name)
        return None
    except SyntaxError as exc:
        problem = exc.lineno, exc.msg
    except ValueError as exc:
        problem = None, str(exc)
    if python is not None:
        parse = "import ast, sys; ast.parse(open(sys.argv[1], 'rb').read())"
        if subprocess.run([str(python), "-I", "-c", parse, str(path)], capture_output=True).returncode == 0:
            return None
    return problem


class _Validator:
    def __init__(self, bundle: Path, execute: bool) -> None:
        self.bundle = bundle
        self.execute = execute
        self.report = ValidationReport(bundle)
        self.project_python: Path | None = None
        """The project's interpreter, if it may be run and exists."""

    def error(self, file: str, location: str | None, message: str) -> None:
        self.report.issues.append(Issue(file, location, message))

    def warn(self, file: str, location: str | None, message: str) -> None:
        self.report.issues.append(Issue(file, location, message, "warning"))

    # --- driver ------------------------------------------------------------

    def run(self) -> ValidationReport:
        if not self.bundle.is_dir():
            self.error(str(self.bundle), None, "bundle is not a directory")
            return self.report

        if not (self.bundle / "lesson.json").is_file():
            self.error("lesson.json", None, "required file is missing")
        lesson = self.load_json("lesson.json", Lesson)
        parts = self.check_parts(lesson)
        if self.execute and lesson is not None and lesson.environment is not None:
            python = Path(lesson.environment.python)
            self.project_python = python if python.is_file() else None

        quiz = self.load_json("quiz.json", Quiz) if "quiz" in parts else None
        if "options" in parts:
            self.load_json("options.json", Options)
        for part in ("explain", "decisions"):
            if part in parts:
                self.check_markdown(PART_FILES[part])
        cells = self.load_notebook() if "notebook" in parts else None
        exercises = self.load_exercises() if "rebuild" in parts else []
        steps = self.load_steps() if "build" in parts else None
        extension = self.load_extension() if "extend" in parts else None
        self.check_fixtures()

        if lesson is not None:
            self.check_data_slots(lesson)
            self.check_source_refs(lesson, quiz, cells, exercises)

        runnable = any(p in parts for p in RUNNABLE_PARTS)
        if lesson is not None and lesson.kind == "build":
            run = self.execute and self.check_environment(lesson)
            self.report.executed = run
            if self.check_requires(lesson, steps) and steps is not None:
                self.follow_lesson(lesson, steps, extension, run)
        elif self.execute and lesson is not None and (not runnable or self.check_environment(lesson)):
            self.report.executed = True
            if cells is not None:
                asyncio.run(self.run_notebook(lesson, cells))
            for folder, exercise in exercises:
                if exercise is not None:
                    self.run_exercise(lesson, folder, exercise)
        return self.report

    def check_parts(self, lesson: Lesson | None) -> set[Part]:
        """The parts to check: those in ``lesson.json``, else those whose file is present."""
        if lesson is None:
            # Without a valid parts list, check what's there and don't guess what's missing.
            return {p for p in PARTS if (self.bundle / PART_FILES[p]).exists()}
        parts = set(lesson.parts)
        for part, name in PART_FILES.items():
            present = (self.bundle / name).exists()
            if part in parts and not present:
                kind = "folder" if part in FOLDER_PARTS else "file"
                self.error(name, None, f"required {kind} is missing; lesson.json parts lists {part!r}")
            elif part not in parts and present:
                self.error(name, None, f"is present, but lesson.json parts doesn't list {part!r}; "
                           f"add {part!r} to parts or delete {name}")
        return parts

    # --- loading -----------------------------------------------------------

    def load_json(self, name: str, model: type[M], path: Path | None = None) -> M | None:
        path = path or self.bundle / name
        if not path.is_file():
            return None
        try:
            return model.model_validate_json(path.read_bytes())
        except ValidationError as exc:
            for err in exc.errors():
                self.error(name, json_path(err["loc"]) or None, pydantic_message(err))
            return None

    def load_notebook(self) -> list[tuple[int, Any, CellMeta]] | None:
        """The notebook's cells with their parsed ``synapto`` metadata, or None if unusable."""
        name = "notebook.ipynb"
        path = self.bundle / name
        if not path.is_file():
            return None
        try:
            nb = nbformat.reads(path.read_text(encoding="utf-8"), as_version=nbformat.NO_CONVERT)
        except Exception as exc:  # nbformat raises several unrelated types for bad input
            self.error(name, None, f"not a readable notebook: {exc}")
            return None
        if nb.get("nbformat") != 4:
            self.error(name, "nbformat", f"must be 4, got {nb.get('nbformat')!r}")
            return None
        try:
            nbformat.validate(nb)
        except nbformat.ValidationError as exc:
            where = json_path(list(exc.absolute_path)) or None
            self.error(name, where, f"does not match the nbformat 4 schema: {exc.message}")
            return None

        cells: list[tuple[int, Any, CellMeta]] = []
        ok = True
        for i, cell in enumerate(nb.cells):
            raw = cell.metadata.get("synapto")
            if raw is None:
                self.error(name, f"cells[{i}]", "metadata.synapto is missing; every cell needs "
                           "a role (setup, function, demo or explain)")
                ok = False
                continue
            try:
                meta = CellMeta.model_validate(raw)
            except ValidationError as exc:
                for err in exc.errors():
                    where = json_path([f"cells[{i}]", "metadata", "synapto", *err["loc"]])
                    self.error(name, where, pydantic_message(err))
                ok = False
                continue
            want = "markdown" if meta.role == "explain" else "code"
            if cell.cell_type != want:
                self.error(name, f"cells[{i}]", f"role {meta.role!r} needs a {want} cell, "
                           f"but this is a {cell.cell_type} cell")
                ok = False
                continue
            cells.append((i, cell, meta))
        if not ok:
            return None

        self.check_dissection(cells)
        return cells

    def load_exercises(self) -> list[tuple[str, Exercise | None]]:
        root = self.bundle / "exercises"
        if not root.is_dir():
            return []
        folders = sorted(
            p for p in root.iterdir() if p.is_dir() and not p.name.startswith((".", "__"))
        )
        if not MIN_EXERCISES <= len(folders) <= MAX_EXERCISES:
            self.error("exercises", None, f"has {len(folders)} exercise folders; "
                       f"need {MIN_EXERCISES} to {MAX_EXERCISES}")

        loaded = []
        for folder in folders:
            loaded.append((folder.name, self.load_exercise(folder)))
        return loaded

    def load_exercise(self, folder: Path) -> Exercise | None:
        """Load one exercise and check its files statically. None if it can't be run."""
        rel = f"exercises/{folder.name}"
        missing = [
            f for f in ("exercise.json", "stub.py", "solution.py", "test_exercise.py")
            if not (folder / f).is_file()
        ]
        for f in missing:
            self.error(f"{rel}/{f}", None, "required file is missing")

        exercise = self.load_json(f"{rel}/exercise.json", Exercise, folder / "exercise.json")
        if exercise is not None and exercise.id != folder.name:
            self.error(f"{rel}/exercise.json", "id", f"is {exercise.id!r} but the folder is "
                       f"named {folder.name!r}; they must match")

        trees: dict[str, ast.Module] = {}
        for f in ("stub.py", "solution.py", "test_exercise.py"):
            if (folder / f).is_file():
                try:
                    trees[f] = ast.parse((folder / f).read_text(encoding="utf-8"), filename=f)
                except SyntaxError as exc:
                    self.error(f"{rel}/{f}", str(exc.lineno), f"syntax error: {exc.msg}")
        if exercise is None or missing or len(trees) < 3:
            return None

        ok = True
        if not _imports_candidate(trees["test_exercise.py"]):
            self.error(f"{rel}/test_exercise.py", None, "never imports from 'candidate'; use "
                       f"'from candidate import {exercise.function}' so the tests run against "
                       "the learner's code")
            ok = False
        fns = {f: _top_level_function(trees[f], exercise.function) for f in ("stub.py", "solution.py")}
        for f, fn in fns.items():
            if fn is None:
                self.error(f"{rel}/{f}", None, f"defines no top-level function "
                           f"{exercise.function!r} (named in exercise.json)")
                ok = False
        stub, solution = fns["stub.py"], fns["solution.py"]
        if stub and solution and _signature(stub) != _signature(solution):
            self.error(f"{rel}/stub.py", str(stub.lineno), f"signature of {exercise.function} "
                       f"differs from solution.py: {_signature(stub)} vs {_signature(solution)}")
        return exercise if ok else None

    def load_steps(self) -> Steps | None:
        steps = self.load_json("steps.json", Steps)
        if steps is None:
            return None
        since_checkpoint = 0
        for i, step in enumerate(steps.steps):
            if isinstance(step, EditStep):
                n = len(step.code_lines)
                if n > MAX_LINES_WITHOUT_NOTES and not step.notes:
                    self.warn("steps.json", f"steps[{i}].notes", f"step {step.id!r} has {n} lines of code "
                              "and no notes; explain it piece by piece, or split the step")
            since_checkpoint = 0 if isinstance(step, CheckpointStep) else since_checkpoint + 1
            if since_checkpoint == MAX_STEPS_WITHOUT_CHECKPOINT + 1:
                self.warn("steps.json", f"steps[{i}]", f"more than {MAX_STEPS_WITHOUT_CHECKPOINT} steps "
                          "without a checkpoint; let the learner run something sooner")
        if isinstance(steps.steps[-1], EditStep):
            self.warn("steps.json", f"steps[{len(steps.steps) - 1}]", "no checkpoint runs after this edit, "
                      "so nothing shows that it works; end with a checkpoint")
        return steps

    def load_extension(self) -> Extension | None:
        """Load the extension and check its files statically. None if it can't be run."""
        root = self.bundle / "extension"
        if not root.is_dir():
            return None
        ok = True
        for name in ("extension.json", "test_extension.py", f"solution/{SOLUTION_NOTES}"):
            if not (root / name).is_file():
                self.error(f"extension/{name}", None, "required file is missing")
                ok = False
        extension = self.load_json("extension/extension.json", Extension)
        python_files = ["test_extension.py", *(f"solution/{p}" for p in solution_files(self.bundle) if p.suffix == ".py")]
        for name in python_files:
            if (root / name).is_file() and not self.check_syntax(root / name, f"extension/{name}"):
                ok = False
        if extension is not None:
            listed, present = set(extension.files), {str(p) for p in solution_files(self.bundle)}
            for name in sorted(listed - present):
                self.error("extension/extension.json", "files", f"lists {name}, which is not in extension/solution/")
            for name in sorted(present - listed):
                self.error(f"extension/solution/{name}", None, "is not listed in extension.json files")
            ok = ok and listed == present
        return extension if ok else None

    def check_syntax(self, path: Path, name: str) -> bool:
        if problem := _syntax_error(path, self.project_python):
            line, message = problem
            self.error(name, str(line) if line else None, f"syntax error: {message}")
        return problem is None

    # --- static checks -------------------------------------------------------

    def check_markdown(self, name: str) -> None:
        path = self.bundle / name
        if not path.is_file():
            return
        text = path.read_text(encoding="utf-8")
        if not text.strip():
            self.error(name, None, "is empty" + (
                "; if no architectural decisions were made, say so in one line"
                if name == "decisions.md" else ""))
            return
        for lineno, line in enumerate(text.splitlines(), 1):
            for match in _DIAGRAM_REF.finditer(line):
                ref = match[1] or match[2]
                if not (self.bundle / ref).is_file():
                    self.error(name, str(lineno), f"references {ref}, which does not exist")
        self.check_mermaid(name, text)

    def check_mermaid(self, name: str, text: str) -> None:
        blocks = list(_MERMAID.finditer(text))
        if not blocks:
            return
        try:
            results = parse_mermaid([block[1] for block in blocks])
        except MermaidUnchecked as exc:
            self.warn(name, None, f"Mermaid blocks not checked: {exc}")
            return
        for block, error in zip(blocks, results):
            if error is not None:
                lineno = text.count("\n", 0, block.start()) + 1
                self.warn(name, str(lineno), "Mermaid block does not parse:\n" + _indent(error))

    def check_dissection(self, cells: list[tuple[int, Any, CellMeta]]) -> None:
        """Each function cell defines its function and is followed by a demo cell."""
        for pos, (i, cell, meta) in enumerate(cells):
            if meta.role != "function":
                continue
            try:
                tree = ast.parse(cell.source)
            except SyntaxError:
                tree = None  # IPython syntax, or an error that execution will report
            if tree is not None and _top_level_function(tree, meta.function or "") is None:
                self.error("notebook.ipynb", f"cells[{i}]", f"function cell for "
                           f"{meta.function!r} has no top-level 'def {meta.function}'")
            demo_follows = False
            for _, _, later in cells[pos + 1:]:
                if later.role == "function":
                    break
                demo_follows = demo_follows or later.role == "demo"
            if not demo_follows:
                self.error("notebook.ipynb", f"cells[{i}]", f"function cell for "
                           f"{meta.function!r} has no demo cell after it; add a demo cell that "
                           "calls it before the next function cell")

    def check_fixtures(self) -> None:
        root = self.bundle / "fixtures"
        if not root.is_dir():
            return
        files = [p for p in root.rglob("*") if p.is_file()]
        total = sum(p.stat().st_size for p in files)
        if total > MAX_FIXTURES_BYTES:
            largest = sorted(files, key=lambda p: p.stat().st_size, reverse=True)[:3]
            names = ", ".join(
                f"{p.relative_to(self.bundle).as_posix()} ({p.stat().st_size / 1e6:.1f} MB)"
                for p in largest
            )
            self.error("fixtures", None, f"is {total / 1e6:.1f} MB; the limit is "
                       f"{MAX_FIXTURES_BYTES / 1e6:.0f} MB. Largest: {names}. Generate smaller "
                       "samples with code")

    def check_only_lesson_files(self) -> bool:
        """A build lesson holds nothing but its own files, so a required file can't slip in anywhere."""
        ok = True
        for path in files_under(self.bundle):
            name = str(path)
            known = (name in ("lesson.json", "explanation.md", "steps.json", "extension/extension.json",
                              "extension/test_extension.py")
                     or name.startswith(("start/", "extension/solution/"))
                     or (name.startswith("diagrams/") and path.suffix in (".svg", ".mmd")))
            if not known:
                self.error(name, None, "doesn't belong in a build lesson. Delete it; list files the code needs "
                           "in lesson.json requires")
                ok = False
        return ok

    def check_requires(self, lesson: Lesson, steps: Steps | None) -> bool:
        """``requires`` paths exist in the project, and nothing in the bundle holds or changes them."""
        ok = self.check_only_lesson_files()

        def required(path: PurePosixPath | str) -> str | None:
            return next((r for r in lesson.requires if PurePosixPath(path).is_relative_to(r)
                         or PurePosixPath(r).is_relative_to(path)), None)

        assert lesson.source is not None  # a build lesson has it
        for i, rel in enumerate(lesson.requires):
            if self.execute and not (Path(lesson.source.repo_path) / rel).exists():
                self.error("lesson.json", f"requires[{i}]", f"{rel} is not in {lesson.source.repo_path}")
                ok = False
        for path in sorted(self.bundle.rglob("*")):
            if path.is_symlink():
                self.error(path.relative_to(self.bundle).as_posix(), None, "is a link, and publishing would copy "
                           "what it points at into the bundle. Delete it; list what the code needs in "
                           "lesson.json requires")
                ok = False
        for folder in ("start", "extension/solution"):
            for path in files_under(self.bundle / folder):
                if rel := required(path):
                    self.error(f"{folder}/{path}", None, f"is under {rel}, which lesson.json requires lists: "
                               "it must never be in a bundle. Delete it")
                    ok = False
        for i, step in enumerate(steps.steps if steps else ()):
            if isinstance(step, EditStep) and (rel := required(step.file)):
                self.error("steps.json", f"steps[{i}].file", f"step {step.id!r} edits {step.file}, but "
                           f"lesson.json requires lists {rel}, which the learner already has")
                ok = False
        return ok

    def check_data_slots(self, lesson: Lesson) -> None:
        for i, slot in enumerate(lesson.data_slots):
            if slot.kind not in ("file", "dir") or slot.default is None:
                continue
            assert isinstance(slot.default, str)
            path = (self.bundle / slot.default).resolve()
            where = f"data_slots[{i}].default"
            if not path.is_relative_to(self.bundle):
                self.error("lesson.json", where, f"{slot.default} points outside the bundle")
            elif slot.kind == "file" and not path.is_file():
                self.error("lesson.json", where, f"{slot.default} is not a file in the bundle")
            elif slot.kind == "dir" and not path.is_dir():
                self.error("lesson.json", where, f"{slot.default} is not a folder in the bundle")

    def check_source_refs(
        self,
        lesson: Lesson,
        quiz: Quiz | None,
        cells: list[tuple[int, Any, CellMeta]] | None,
        exercises: list[tuple[str, Exercise | None]],
    ) -> None:
        listed = {f.path for f in lesson.source.files} if lesson.source else set()
        refs: list[tuple[str, str, str]] = []
        if quiz is not None:
            refs += [("quiz.json", f"questions[{i}].source_ref", q.source_ref)
                     for i, q in enumerate(quiz.questions) if q.source_ref]
        if cells is not None:
            refs += [("notebook.ipynb", f"cells[{i}].metadata.synapto.source_ref", m.source_ref)
                     for i, _, m in cells if m.source_ref]
        refs += [(f"exercises/{folder}/exercise.json", "source_ref", ex.source_ref)
                 for folder, ex in exercises if ex is not None]
        for file, where, ref in refs:
            path = source_ref_path(ref)
            if path not in listed:
                self.error(file, where, f"{ref} points to {path}, which is not in lesson.json "
                           "source.files")

    # --- execution -----------------------------------------------------------

    def check_environment(self, lesson: Lesson) -> bool:
        env = lesson.environment
        assert env is not None  # Lesson requires it with a runnable part
        required = ("pytest",) if lesson.kind == "build" else REQUIRED_MODULES
        report = check_interpreter(env.python, required)
        ok = True
        if report.error:
            self.error("lesson.json", "environment.python", report.error)
            ok = False
        elif report.missing:
            self.error("lesson.json", "environment.python", f"{env.python} lacks "
                       f"{', '.join(report.missing)}. Fix: {report.fix_command()}")
            ok = False
        cwd = Path(env.cwd)
        if not cwd.is_dir():
            self.error("lesson.json", "environment.cwd", f"{env.cwd} is not a directory")
            return False
        for i, entry in enumerate(env.extra_sys_path):
            # In a build lesson the learner may still have to create it.
            if lesson.kind != "build" and not (cwd / entry).is_dir():
                self.error("lesson.json", f"environment.extra_sys_path[{i}]",
                           f"{cwd / entry} is not a directory")
                ok = False
        return ok

    def follow_lesson(self, lesson: Lesson, steps: Steps, extension: Extension | None, run: bool) -> None:
        """Do what the learner will do, in a temp copy; without ``run``, only make the edits."""
        assert lesson.environment is not None and lesson.source is not None
        environment, project = lesson.environment, Path(lesson.source.repo_path)
        for path in files_under(self.bundle / "start"):
            if path.suffix == ".py":
                self.check_syntax(self.bundle / "start" / path, f"start/{path}")
        with tempfile.TemporaryDirectory(prefix="synapto-build-", ignore_cleanup_errors=True) as tmp:
            root = Path(tmp).resolve() / project.name
            root.mkdir()
            copy_start(self.bundle, root)
            if run:
                link_requires(project, root, lesson.requires)
            env = run_env(environment.python, root, environment.extra_sys_path, project, lesson.requires)

            for i, step in enumerate(steps.steps):
                where, name = f"steps[{i}]", f"step {step.id!r}"
                if isinstance(step, EditStep):
                    try:
                        apply_edit(root, step)
                    except (StepError, OSError, UnicodeDecodeError) as exc:
                        skipped = len(steps.steps) - i - 1
                        self.error("steps.json", where, f"{name}: {exc}"
                                   + (f"\n    ({skipped} later step(s) and the extension were not checked)"
                                      if skipped else "\n    (the extension was not checked)"))
                        return
                elif isinstance(step, CheckpointStep):
                    if self.check_project_syntax(root, steps.steps[:i], where, name) and run:
                        self.run_checkpoint(step, where, root, env)
            if not self.check_project_syntax(root, steps.steps, "steps", "the last step"):
                return
            if extension is None:
                return
            if run:
                self.check_extension(extension, "steps", self.run_extension(extension, environment.python, env))
            try:
                apply_solution(self.bundle, root)
            except (StepError, OSError) as exc:
                self.error("extension/solution", None, f"can't be applied to the project after the steps: {exc}")
                return
            if run:
                self.check_extension(extension, "solution", self.run_extension(extension, environment.python, env))

    def check_project_syntax(self, root: Path, steps: Sequence[Any], where: str, name: str) -> bool:
        """Whether every Python file edited so far parses, now that the learner is about to run it."""
        for file in dict.fromkeys(s.file for s in steps if isinstance(s, EditStep) and s.file.endswith(".py")):
            if problem := _syntax_error(root / file, self.project_python):
                line, message = problem
                at = f" line {line}" if line else ""
                self.error("steps.json", where, f"at {name}, {file}{at} has a syntax error: {message}")
                return False
        return True

    def run_checkpoint(self, step: CheckpointStep, where: str, root: Path, env: dict[str, str]) -> None:
        name = f"checkpoint {step.id!r}"
        if step.manual is not None:
            self.warn("steps.json", where, f"{name} was not run: {step.manual}")
            return
        result = run_command(step.run, root, env, step.timeout)
        problems = []
        if result.exit_code is None:
            problems.append(f"did not finish within {step.timeout}s")
        else:
            if result.exit_code != step.expect.exit_code:
                problems.append(f"exited with {result.exit_code}, expected {step.expect.exit_code}")
            problems += [f"its output lacks {text!r}" for text in step.expect.contains if text not in result.output]
        if problems:
            self.error("steps.json", where, f"{name} ({step.run}): {'; '.join(problems)}. Output:\n"
                       + _indent(result.tail or "(none)"))

    def run_extension(self, extension: Extension, python: str, env: dict[str, str]) -> TestRun:
        return run_project_tests(self.bundle / "extension" / "test_extension.py", python, env, extension.timeout)

    def check_extension(self, extension: Extension, state: Literal["steps", "solution"], run: TestRun) -> None:
        tests = "extension/test_extension.py"
        if state == "solution":
            if run.error:
                self.error(tests, None, f"could not run against the solution: {run.error}")
            for result in run.results:
                if result.status != "passed":
                    self.error(tests, result.name, f"{result.status} against the solution:\n{_indent(result.message)}")
        elif run.error:
            self.error(tests, None, "could not run before the solution is applied, so the learner would see no "
                       f"per-test results; import new names inside the tests: {run.error}")
        elif run.passed:
            self.error(tests, None, "every test passes before the solution is applied, so the tests don't "
                       "check the extension; assert on behaviour the steps don't give yet")
        else:
            for result in run.results:
                if result.status == "passed":
                    self.warn(tests, result.name, "passes before the solution is applied, so it doesn't "
                              "check the extension")

    async def run_notebook(self, lesson: Lesson, cells: list[tuple[int, Any, CellMeta]]) -> None:
        kernel = LessonKernel(KernelConfig.for_lesson(lesson, self.bundle))
        try:
            await kernel.start()
        except KernelError as exc:
            self.error("lesson.json", "environment.python", str(exc))
            return
        try:
            code_cells = [(i, cell) for i, cell, _ in cells if cell.cell_type == "code"]
            for pos, (i, cell) in enumerate(code_cells):
                started = time.monotonic()
                events = await kernel.run(cell.source, timeout=CELL_TIMEOUT)
                elapsed = time.monotonic() - started
                if events[-1]["status"] != "ok":
                    self.cell_failed(i, events, skipped=len(code_cells) - pos - 1)
                    return
                if elapsed > SLOW_CELL_SECONDS:
                    self.warn("notebook.ipynb", f"cells[{i}]", f"took {elapsed:.0f}s to run; "
                              "keep cells fast by using smaller fixtures")
        finally:
            await kernel.shutdown()

    def cell_failed(self, index: int, events: list[dict[str, Any]], skipped: int) -> None:
        errors = [e for e in events if e["type"] == "error"]
        if errors:
            first = errors[0]
            message = f"raised {first['ename']}: {first['evalue']}"
            traceback = _ANSI.sub("", "\n".join(first["traceback"])).strip().splitlines()
            if len(traceback) > 1:
                message += "\n" + _indent("\n".join(traceback[-_TRACEBACK_LINES:]))
        else:
            message = f"failed with status {events[-1]['status']!r}"
        if skipped:
            message += f"\n    ({skipped} later code cell(s) were not run)"
        self.error("notebook.ipynb", f"cells[{index}]", message)

    def run_exercise(self, lesson: Lesson, folder: str, exercise: Exercise) -> None:
        env = lesson.environment
        assert env is not None
        root = self.bundle / "exercises" / folder
        tests = root / "test_exercise.py"
        rel = f"exercises/{folder}"

        def run(name: str):
            code = (root / name).read_text(encoding="utf-8")
            return run_tests(code, tests, env.python, Path(env.cwd), env.extra_sys_path)

        solution = run("solution.py")
        if solution.error:
            self.error(f"{rel}/test_exercise.py", None,
                       f"could not run against solution.py: {solution.error}")
        for result in solution.results:
            if result.status != "passed":
                self.error(f"{rel}/test_exercise.py", result.name,
                           f"{result.status} against solution.py:\n{_indent(result.message)}")

        stub = run("stub.py")
        if stub.error:
            self.error(f"{rel}/stub.py", None, f"tests could not run against stub.py: {stub.error}")
        elif stub.passed:
            self.error(f"{rel}/test_exercise.py", None, "every test passes against stub.py, so "
                       f"the tests don't check the implementation; assert on what "
                       f"{exercise.function} returns")
        else:
            for result in stub.results:
                if result.status == "passed":
                    self.warn(f"{rel}/test_exercise.py", result.name,
                              "passes against stub.py, so it doesn't check the implementation")
