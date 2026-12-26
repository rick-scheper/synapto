"""Carry out a build lesson's steps, as the learner would (ADR-0009, spec §5.8).

``synapto validate`` uses this to follow a lesson in a temp copy of the project,
and the hub uses the same matching rules to tell whether the learner's project
is ready for the lesson.
"""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from synapto.bundle.models import EditStep
from synapto.environment import interpreter_path, project_env, venv_root

GUARD_DIR = Path(__file__).resolve().parent / "guard"
SOLUTION_NOTES = "solution.md"
_IGNORED = shutil.ignore_patterns("__pycache__", ".pytest_cache")
_MAX_OUTPUT_LINES = 30


class StepError(Exception):
    """Why a step can't be carried out on the files as they are."""


def anchor_lines(text: str, anchor: str) -> list[int]:
    """Where ``anchor`` occurs in ``text`` as whole lines: the index of each match's first line.

    Trailing whitespace doesn't count, because the learner can't see it.
    """
    lines = [line.rstrip() for line in text.splitlines()]
    wanted = [line.rstrip() for line in anchor.strip("\r\n").splitlines()]
    return [i for i in range(len(lines) - len(wanted) + 1) if lines[i:i + len(wanted)] == wanted]


def apply_edit(root: Path, step: EditStep) -> None:
    """Make the edit in the project at ``root``. Raises ``StepError`` if it doesn't fit."""
    path = root / step.file
    if not path.resolve().is_relative_to(root.resolve()):
        raise StepError(f"{step.file} is reached through a link that leaves the project copy")
    if step.action == "create":
        if path.exists():
            raise StepError(f"creates {step.file}, which already exists; use insert_after, replace or append")
        path.parent.mkdir(parents=True, exist_ok=True)
        lines = step.code_lines
    else:
        if not path.is_file():
            raise StepError(f"edits {step.file}, which doesn't exist yet; add it to start/ or create it "
                            "in an earlier step")
        text = path.read_text(encoding="utf-8")
        lines = text.splitlines()
        if step.action == "append":
            lines += step.code_lines
        else:
            assert step.anchor is not None  # the model requires it for these actions
            found = anchor_lines(text, step.anchor)
            if len(found) != 1:
                raise StepError(_anchor_problem(step, text, len(found)))
            start = found[0]
            end = start + len(step.anchor.strip("\r\n").splitlines())
            lines[end if step.action == "insert_after" else start:end] = step.code_lines
    with path.open("w", encoding="utf-8", newline="\n") as file:
        file.write("".join(f"{line}\n" for line in lines))


def _anchor_problem(step: EditStep, text: str, n: int) -> str:
    if n > 1:
        return f"anchor matches {n} places in {step.file}; add neighbouring lines until it matches one"
    if step.anchor and step.anchor.strip() in text:
        return (f"anchor is in {step.file} only as part of a line, or with other indentation; "
                "it must be whole lines, copied with their indentation")
    return f"anchor is not in {step.file} at this point in the lesson"


def files_under(root: Path) -> Iterator[PurePosixPath]:
    """The relative paths of the files under ``root``, caches aside, in order. Empty if it doesn't exist."""
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root)
        if path.is_file() and not {"__pycache__", ".pytest_cache"} & set(rel.parts):
            yield PurePosixPath(rel.as_posix())


def copy_start(bundle: Path, root: Path) -> None:
    """Fill ``root`` with the project as it is when the lesson begins; no ``start/`` means empty."""
    if (bundle / "start").is_dir():
        shutil.copytree(bundle / "start", root, dirs_exist_ok=True, ignore=_IGNORED)


def solution_files(bundle: Path) -> list[PurePosixPath]:
    """The project-relative files of the extension's answer."""
    return [p for p in files_under(bundle / "extension" / "solution") if str(p) != SOLUTION_NOTES]


def apply_solution(bundle: Path, root: Path) -> None:
    for rel in solution_files(bundle):
        target = root / rel
        if not target.resolve().is_relative_to(root.resolve()):
            raise StepError(f"{rel} is reached through a link that leaves the project copy")
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(bundle / "extension" / "solution" / rel, target)


def write_end_state(bundle: Path, edits: Sequence[EditStep], target: Path) -> None:
    """Write ``start/`` + the steps + the solution to ``target``: the next lesson's ``start/``."""
    target.mkdir(parents=True, exist_ok=True)
    copy_start(bundle, target)
    for step in edits:
        apply_edit(target, step)
    apply_solution(bundle, target)


def link_requires(project: Path, root: Path, requires: Sequence[str]) -> None:
    for rel in requires:
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(project / rel, target, target_is_directory=(project / rel).is_dir())


def run_env(python: str | os.PathLike[str], root: Path, extra_sys_path: Sequence[str],
            shadowed: Path | None = None, requires: Sequence[str] = ()) -> dict[str, str]:
    """The environment for code that runs against the project at ``root``.

    ``SYNAPTO_PROJECT`` is ``root``, for tests that need a file of the project.
    ``shadowed`` is the learner's real project when ``root`` is a temp copy of it;
    the guard then keeps an installed version of it from being imported instead,
    except for the ``requires`` paths.
    """
    python = interpreter_path(python)
    env = project_env(python)
    path = [str(root / p) for p in extra_sys_path]
    if shadowed is not None:
        path.append(str(GUARD_DIR))
        env["SYNAPTO_SHADOWED_PROJECT"] = str(shadowed)
        env["SYNAPTO_REQUIRED"] = os.pathsep.join(str(shadowed / rel) for rel in requires)
        # `uv run` in the copy uses the project's venv as it is, and never changes it.
        env.update(UV_NO_SYNC="1", UV_FROZEN="1", UV_OFFLINE="1")
        if venv := venv_root(python):
            env["UV_PROJECT_ENVIRONMENT"] = str(venv)
    env["PYTHONPATH"] = os.pathsep.join(path)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["SYNAPTO_PROJECT"] = str(root)
    return env


@dataclass(frozen=True)
class CommandResult:
    exit_code: int | None
    """None if it didn't finish in time."""
    output: str
    """stdout and stderr, interleaved."""

    @property
    def tail(self) -> str:
        lines = self.output.strip().splitlines()
        return "\n".join(["...", *lines[-_MAX_OUTPUT_LINES:]] if len(lines) > _MAX_OUTPUT_LINES else lines)


def run_command(command: str, root: Path, env: dict[str, str], timeout: float) -> CommandResult:
    """Run a shell command in ``root``, and then stop whatever it left running in the background."""
    proc = subprocess.Popen(command, shell=True, cwd=root, env=env, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            encoding="utf-8", errors="replace", start_new_session=os.name != "nt")
    try:
        output, _ = proc.communicate(timeout=timeout)
        _kill_group(proc)
        return CommandResult(proc.returncode, output)
    except subprocess.TimeoutExpired:
        _kill_group(proc)
        output, _ = proc.communicate()
        return CommandResult(None, output)


def _kill_group(proc: subprocess.Popen[str]) -> None:
    if os.name == "nt":
        proc.kill()
        return
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass  # nothing is left
