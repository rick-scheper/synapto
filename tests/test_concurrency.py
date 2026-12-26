"""Several agents validate and publish at the same time (ADR-0009)."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from synapto.store import LessonStore

AGENTS = 10


def run_all(commands: list[list[str]], home: Path) -> list[tuple[int, str]]:
    env = {**os.environ, "SYNAPTO_HOME": str(home)}
    procs = [subprocess.Popen([sys.executable, "-c", "from synapto.cli import app; app()", *c], env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True) for c in commands]
    return [(p.communicate()[0], p.returncode)[::-1] for p in procs]


def test_ten_agents_publish_at_once(build_bundle: Path, tmp_path: Path) -> None:
    """The full command: each validates its own lesson, then publishes into one new store."""
    ids, bundles = [], []
    for n in range(1, AGENTS + 1):
        copy = shutil.copytree(build_bundle, tmp_path / f"agent-{n}")
        lesson = json.loads((copy / "lesson.json").read_text())
        lesson["id"] = f"2026-12-26-lesson-{n}"
        lesson["series"]["number"] = n
        (copy / "lesson.json").write_text(json.dumps(lesson))
        ids.append(lesson["id"])
        bundles.append(copy)

    results = run_all([["publish", str(b)] for b in bundles], tmp_path / "home")

    assert [code for code, _ in results] == [0] * AGENTS, results
    store = LessonStore(tmp_path / "home")
    assert sorted(store.lesson_ids()) == sorted(ids)
    assert sorted(p.name for p in store.lessons_dir.iterdir()) == sorted(ids)


def test_the_same_id_at_once_is_published_exactly_once(partial_bundle: Path, tmp_path: Path) -> None:
    results = run_all([["publish", str(partial_bundle)]] * 6, tmp_path / "home")

    assert sorted(code for code, _ in results) == [0, 1, 1, 1, 1, 1], results
    assert all("is already published" in out for code, out in results if code == 1), results
    store = LessonStore(tmp_path / "home")
    [lesson_id] = store.lesson_ids()
    assert (store.lesson_dir(lesson_id) / "quiz.json").is_file()
    assert [p.name for p in store.lessons_dir.iterdir()] == [lesson_id]
