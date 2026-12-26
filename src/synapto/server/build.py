"""Build lessons in the hub (ADR-0009, spec §9.1): the steps, and the extension with its locked answer.

The learner writes the code in their own editor, so the hub reads their project
and runs tests against it, but never writes to it. The answer to the extension
leaves the server only through ``extension_state``, and only once it's unlocked.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from synapto.bundle.build import SOLUTION_NOTES, anchor_lines, files_under, run_env, solution_files
from synapto.bundle.models import EditStep, Extension, Lesson, Step
from synapto.server.lessons import load_steps
from synapto.server.testrunner import TestRun, TestStatus, run_project_tests
from synapto.store import LessonStore

UNLOCK_AFTER = 3


class StartLockedError(Exception):
    """``start/`` holds an earlier lesson's answer, which the learner hasn't unlocked."""


class ReadyProblem(BaseModel):
    path: str
    problem: str


class BuildState(BaseModel):
    steps: list[Step]
    done: list[str]
    """Ids of the ticked steps."""
    problems: list[ReadyProblem]
    """Why the learner's project isn't ready for the first step. Empty once they've started."""
    has_start: bool
    """Whether there are reference files to compare the project with."""
    start_spoils: str | None
    """The earlier lesson whose still locked answer the reference files give away, if any."""


class ProjectFile(BaseModel):
    path: str
    content: str


class StartFiles(BaseModel):
    files: list[ProjectFile]


class CheckRecord(BaseModel):
    passed: bool
    n_passed: int
    n_total: int
    ran_at: str


class Answer(BaseModel):
    explanation: str
    files: list[ProjectFile]


class ExtensionState(BaseModel):
    title: str
    prompt: str
    interface: str
    files: list[str]
    difficulty: Literal["easy", "medium", "hard"]
    hints: list[str]
    """The hints shown so far."""
    n_hints: int
    approach: str
    checks: list[CheckRecord]
    """Every "Check my work", oldest first."""
    passed: bool
    gave_up: bool
    unlock_after: int
    """The number of checks that unlocks the answer."""
    answer: Answer | None
    """None while it's locked."""


class CheckTest(BaseModel):
    name: str
    status: TestStatus
    message: str


class CheckResult(BaseModel):
    tests: list[CheckTest]
    error: str | None
    passed: bool
    state: ExtensionState


def public_file(path: Path) -> bool:
    """Whether ``/files/`` may serve this bundle file of a build lesson.

    An allowlist: everything else is, or could contain, the answer to an extension.
    """
    return path == Path("explanation.md") or path.parts[0] == "diagrams"


def build_state(store: LessonStore, lesson: Lesson) -> BuildState:
    steps = load_steps(store, lesson.id).steps
    ticked = store.steps_done(lesson.id)
    done = [s.id for s in steps if s.id in ticked]
    start = store.lesson_dir(lesson.id) / "start"
    return BuildState(steps=steps, done=done, problems=[] if done else ready_problems(lesson, steps, start),
                      has_start=any(files_under(start)), start_spoils=_spoiled_lesson(store, lesson))


def ready_problems(lesson: Lesson, steps: list[Step], start: Path) -> list[ReadyProblem]:
    """What the learner's project lacks for the first step.

    Contents aren't compared: the learner's own extension of the previous lesson
    rightly differs from ours. What matters is that the steps can be carried out.
    """
    assert lesson.source is not None and lesson.environment is not None  # a build lesson has them
    project = Path(lesson.source.repo_path)
    if not project.is_dir():
        return [ReadyProblem(path=str(project), problem="The project folder doesn't exist.")]
    problems = {}
    if not Path(lesson.environment.python).is_file():
        problems[lesson.environment.python] = "The project's Python interpreter doesn't exist."
    for rel in lesson.requires:
        if not (project / rel).exists():
            problems[rel] = "This lesson needs it, and it isn't in your project."
    given = {str(p) for p in files_under(start)}
    for rel in sorted(given):
        if not (project / rel).is_file():
            problems[rel] = "An earlier lesson creates this file, and it isn't in your project."
    for step in steps:
        if not isinstance(step, EditStep) or step.file in problems:
            continue
        mine = project / step.file
        if mine.is_file() and step.code_lines and anchor_lines(_read(mine), step.code):
            continue  # they typed this step but didn't tick it yet
        if step.action == "create" and mine.exists():
            problems[step.file] = "This lesson creates this file, but your project already has it."
        elif step.anchor and step.file in given:
            # An anchor that isn't in start/ is code from an earlier step of this lesson.
            if len(anchor_lines(_read(start / step.file), step.anchor)) == 1:
                found = len(anchor_lines(_read(mine), step.anchor))
                if found != 1:
                    line = step.anchor.strip("\r\n").splitlines()[0].strip()
                    problems[step.file] = (f'The step "{step.title}" looks for `{line}`, which is in your file '
                                           f"{'nowhere' if found == 0 else f'{found} times'}.")
    return [ReadyProblem(path=path, problem=problem) for path, problem in problems.items()]


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def _spoiled_lesson(store: LessonStore, lesson: Lesson) -> str | None:
    """The latest earlier lesson in the series whose answer is still locked, by title."""
    if lesson.series is None:
        return None
    earlier = [other for other in map(store.load, store.lesson_ids())
               if other.series and other.series.id == lesson.series.id
               and other.series.number < lesson.series.number and not unlocked(store, other.id)]
    return max(earlier, key=lambda o: o.series.number if o.series else 0).title if earlier else None


def start_files(store: LessonStore, lesson: Lesson, spoil: bool) -> StartFiles:
    """The reference files the lesson starts from. ``spoil`` accepts seeing an earlier answer."""
    if not spoil and (title := _spoiled_lesson(store, lesson)):
        raise StartLockedError(f"these files contain the answer to {title!r}, which is still locked")
    return StartFiles(files=_project_files(store.lesson_dir(lesson.id) / "start"))


def _project_files(root: Path) -> list[ProjectFile]:
    return [ProjectFile(path=str(rel), content=_read(root / rel)) for rel in files_under(root)]


def unlocked(store: LessonStore, lesson_id: str) -> bool:
    checks = store.extension_checks(lesson_id)
    return len(checks) >= UNLOCK_AFTER or any(c.passed for c in checks) or store.gave_up(lesson_id)


def load_extension(store: LessonStore, lesson_id: str) -> Extension:
    path = store.lesson_dir(lesson_id) / "extension" / "extension.json"
    return Extension.model_validate_json(path.read_bytes())


def extension_state(store: LessonStore, lesson: Lesson) -> ExtensionState:
    extension = load_extension(store, lesson.id)
    checks = store.extension_checks(lesson.id)
    answer = None
    if unlocked(store, lesson.id):
        solution = store.lesson_dir(lesson.id) / "extension" / "solution"
        files = [ProjectFile(path=str(rel), content=_read(solution / rel))
                 for rel in solution_files(store.lesson_dir(lesson.id))]
        answer = Answer(explanation=_read(solution / SOLUTION_NOTES), files=files)
    return ExtensionState(
        title=extension.title, prompt=extension.prompt, interface=extension.interface, files=extension.files,
        difficulty=extension.difficulty, hints=extension.hints[:store.hints_shown(lesson.id)],
        n_hints=len(extension.hints), approach=store.approach(lesson.id),
        checks=[CheckRecord(passed=c.passed, n_passed=c.n_passed, n_total=c.n_total, ran_at=c.ran_at) for c in checks],
        passed=any(c.passed for c in checks), gave_up=store.gave_up(lesson.id), unlock_after=UNLOCK_AFTER, answer=answer,
    )


def show_hint(store: LessonStore, lesson: Lesson) -> ExtensionState:
    """Reveal the next hint, if there is one."""
    total = len(load_extension(store, lesson.id).hints)
    store.set_hints_shown(lesson.id, min(store.hints_shown(lesson.id) + 1, total))
    return extension_state(store, lesson)


def check_work(store: LessonStore, lesson: Lesson) -> CheckResult:
    """Grade the learner's real project with the extension's tests, and record the check.

    Tests that couldn't run graded nothing, so that isn't an attempt.
    """
    assert lesson.source is not None and lesson.environment is not None  # a build lesson has them
    project = Path(lesson.source.repo_path)
    python = lesson.environment.python
    if missing := next((p for p in (project, Path(python)) if not p.exists()), None):
        run = TestRun(error=f"{missing} doesn't exist")
    else:
        env = run_env(python, project, lesson.environment.extra_sys_path)
        tests = store.lesson_dir(lesson.id) / "extension" / "test_extension.py"
        run = run_project_tests(tests, python, env, load_extension(store, lesson.id).timeout)
        if run.error is None:
            store.record_check(lesson.id, run.passed, run.n_passed, len(run.results))
    return CheckResult(tests=[CheckTest(name=r.name, status=r.status, message=r.message) for r in run.results],
                       error=run.error, passed=run.passed, state=extension_state(store, lesson))
