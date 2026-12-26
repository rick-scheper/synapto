"""Build lessons (ADR-0009): following the steps in ``synapto validate``, and the hub's locked answer.

The example lives in ``tests/example/build``: lesson 2 of a small course, about
a package ``chatbuf``. The ``build_bundle`` fixture sets up a learner's project
next to it that is ready for the first step.
"""

import json
import os
import shutil
import time
from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from synapto.bundle.build import anchor_lines, apply_edit, run_command, run_env, write_end_state
from synapto.bundle.models import EditStep, Lesson, Steps
from synapto.bundle.validator import validate_bundle
from synapto.cli import app as cli
from synapto.server.app import create_app
from synapto.server.testrunner import TestRun, run_project_tests
from synapto.store import LessonStore

LESSON_ID = "2026-12-26-chat-history"
BASE = f"/api/lessons/{LESSON_ID}"
HISTORY = "src/chatbuf/history.py"


def edit_json(path: Path, change: Callable[[dict], object]) -> None:
    data = json.loads(path.read_text())
    change(data)
    path.write_text(json.dumps(data, indent=1))


def edit_text(path: Path, old: str, new: str) -> None:
    text = path.read_text()
    assert old in text, f"{old!r} not in {path}"
    path.write_text(text.replace(old, new))


def messages(bundle: Path, execute: bool = False) -> list[str]:
    return [str(issue) for issue in validate_bundle(bundle, execute=execute).issues]


def edits(bundle: Path) -> list[EditStep]:
    steps = Steps.model_validate_json((bundle / "steps.json").read_bytes()).steps
    return [s for s in steps if isinstance(s, EditStep)]


def project_of(bundle: Path) -> Path:
    return Path(json.loads((bundle / "lesson.json").read_text())["source"]["repo_path"])


def snapshot(root: Path) -> dict[str, tuple[bytes, int]]:
    return {str(p.relative_to(root)): (p.read_bytes(), p.stat().st_mtime_ns) for p in root.rglob("*") if p.is_file()}


# --- validation ------------------------------------------------------------------


def test_example_is_valid_and_leaves_the_project_alone(build_bundle: Path) -> None:
    before = snapshot(project_of(build_bundle))
    result = CliRunner().invoke(cli, ["validate", str(build_bundle)])
    assert result.exit_code == 0, result.output
    assert result.output.strip() == f"{build_bundle}: valid"
    assert snapshot(project_of(build_bundle)) == before


def step(index: int, **changes: object) -> Callable[[Path], None]:
    return lambda b: edit_json(b / "steps.json", lambda d: d["steps"][index].update(changes))


def lesson(**changes: object) -> Callable[[Path], None]:
    return lambda b: edit_json(b / "lesson.json", lambda d: d.update(changes))


def write(name: str, text: str = "x = 1\n") -> Callable[[Path], None]:
    def change(b: Path) -> None:
        (b / name).parent.mkdir(parents=True, exist_ok=True)
        (b / name).write_text(text)
    return change


STATIC_VARIANTS: dict[str, tuple[Callable[[Path], object], str]] = {
    "anchor missing": (
        step(2, anchor="    body: str"),
        "steps.json:steps[2]: step 'estimate-tokens': anchor is not in src/chatbuf/message.py at this point",
    ),
    "anchor without its indentation": (step(2, anchor="text: str"), "only as part of a line, or with other indentation"),
    "anchor ambiguous": (
        lambda b: (b / "start/src/chatbuf/message.py").write_text("class A:\n    text: str\nclass B:\n    text: str\n"),
        "step 'estimate-tokens': anchor matches 2 places in src/chatbuf/message.py",
    ),
    "create an existing file": (
        step(0, file="src/chatbuf/message.py"),
        "step 'history-class': creates src/chatbuf/message.py, which already exists",
    ),
    "edit a missing file": (step(3, file="src/chatbuf/nope.py"), "edits src/chatbuf/nope.py, which doesn't exist yet"),
    "syntax error at a checkpoint": (
        step(0, code="class History(:\n    pass\n", notes=[]),
        "steps.json:steps[1]: at step 'check-add', src/chatbuf/history.py line 1 has a syntax error",
    ),
    "note outside the code": (
        step(2, notes=[{"lines": "4-9", "text": "?"}]),
        "note lines '4-9' are outside the code, which has 4 line(s)",
    ),
    "checkpoint without a check": (step(1, expect={"shows": "Something."}), "expect.contains must name at least one string"),
    "duplicate step id": (step(1, id="history-class"), "steps.json: duplicate step ids: history-class"),
    "edits a required path": (step(5, file="data/transcript.txt"), "steps.json:steps[5].file: step 'show-script' edits"),
    "bundle holds a required path": (
        write("start/data/transcript.txt"),
        "start/data/transcript.txt: is under data/transcript.txt, which lesson.json requires lists",
    ),
    "required file elsewhere in the bundle": (
        write("diagrams/data/transcript.txt"), "diagrams/data/transcript.txt: doesn't belong in a build lesson"),
    "syntax error in start": (write("start/src/chatbuf/old.py", "def ("), "start/src/chatbuf/old.py:1: syntax error"),
    "empty code": (step(3, code=""), "only create can make an empty file"),
    "solution below a file": (
        lambda b: (
            write("extension/solution/src/chatbuf/message.py/x.py")(b),
            edit_json(b / "extension/extension.json", lambda d: d["files"].append("src/chatbuf/message.py/x.py")),
        ),
        "extension/solution: can't be applied to the project after the steps",
    ),
    "bundle links to a required path": (
        lambda b: (b / "start/data").symlink_to(project_of(b) / "data"),
        "start/data: is a link, and publishing would copy what it points at",
    ),
    "answer without its notes": (
        lambda b: (b / "extension/solution/solution.md").unlink(),
        "extension/solution/solution.md: required file is missing",
    ),
    "unlisted solution file": (write("extension/solution/src/extra.py"), "extension/solution/src/extra.py: is not listed"),
    "missing part": (lesson(parts=["explain", "build"]), "a build lesson needs the part(s) extend"),
    "quiz": (lesson(parts=["explain", "build", "extend", "quiz"]), "a build lesson can't have the part(s) quiz"),
    "source files": (
        lambda b: edit_json(b / "lesson.json", lambda d: d["source"].update(files=[{"path": "a.py", "sha256": "0" * 64}])),
        "source.files must be [] in a build lesson",
    ),
    "series in a debrief lesson": (lesson(kind="debrief", parts=["explain"]), "series and requires belong to build lessons"),
    "path outside the project": (step(0, file="../evil.py"), "must be a relative POSIX path inside the tree"),
}


@pytest.mark.parametrize("name", STATIC_VARIANTS)
def test_broken_variants_are_caught_without_running_code(build_bundle: Path, name: str) -> None:
    change, expected = STATIC_VARIANTS[name]
    change(build_bundle)
    assert any(expected in m for m in messages(build_bundle)), messages(build_bundle)


SOLUTION = f"extension/solution/{HISTORY}"

RUN_VARIANTS: dict[str, tuple[Callable[[Path], object], str]] = {
    "checkpoint output": (
        step(6, expect={"shows": "?", "contains": ["5 messages"]}),
        "steps.json:steps[6]: checkpoint 'check-script' (python scripts/show.py): its output lacks '5 messages'",
    ),
    "checkpoint exit code": (
        step(6, run="python -c 'print(\"4 messages, 24 tokens\"); raise SystemExit(3)'"),
        "exited with 3, expected 0",
    ),
    "extension tests pass too early": (
        write("extension/test_extension.py", "def test_nothing():\n    from chatbuf.history import History\n"),
        "extension/test_extension.py: every test passes before the solution is applied",
    ),
    "solution fails": (
        lambda b: edit_text(b / SOLUTION, "system + recent[::-1]", "system + recent"),
        "extension/test_extension.py:test_everything_fits: failed against the solution",
    ),
    "tests import new names at the top": (
        lambda b: edit_text(b / "extension/test_extension.py", "import pytest\n", "import pytest\nfrom chatbuf.fit import x\n"),
        "could not run before the solution is applied",
    ),
    "requires path missing from the project": (
        lambda b: (project_of(b) / "data/transcript.txt").unlink(),
        "lesson.json:requires[0]: data/transcript.txt is not in",
    ),
}


@pytest.mark.parametrize("name", RUN_VARIANTS)
def test_broken_variants_caught_by_running(build_bundle: Path, name: str) -> None:
    change, expected = RUN_VARIANTS[name]
    change(build_bundle)
    assert any(expected in m for m in messages(build_bundle, execute=True)), messages(build_bundle, execute=True)


def test_timeout_stops_everything_the_checkpoint_started(build_bundle: Path) -> None:
    step(6, run="sleep 30 | cat", timeout=1)(build_bundle)
    started = time.monotonic()
    assert any("did not finish within 1s" in m for m in messages(build_bundle, execute=True))
    assert time.monotonic() - started < 25


def test_manual_checkpoint_is_skipped_with_a_warning(build_bundle: Path) -> None:
    step(6, run="exit 9", manual="It makes a paid API call.")(build_bundle)
    report = validate_bundle(build_bundle)
    assert report.ok
    assert [str(w) for w in report.warnings] == [
        "steps.json:steps[6]: warning: checkpoint 'check-script' was not run: It makes a paid API call."]


def test_warnings_about_long_and_unchecked_steps(build_bundle: Path) -> None:
    long = "\n".join(f"x{i} = {i}" for i in range(30))
    edit_json(build_bundle / "steps.json", lambda d: d["steps"].append(
        {"id": "long", "title": "Long", "kind": "edit", "why": "?", "file": "x.py", "action": "create", "code": long}))
    found = messages(build_bundle)
    assert any("step 'long' has 30 lines of code and no notes" in m for m in found)
    assert any("no checkpoint runs after this edit" in m for m in found)


@pytest.mark.parametrize("style", ["pth", "setuptools finder"])
def test_the_learners_installed_project_cannot_stand_in_for_the_copy(
    build_bundle: Path, tmp_path: Path, style: str) -> None:
    """The learner's own, editable-installed project has code that the lesson forgot to write."""
    import subprocess
    import sys
    import sysconfig

    project = project_of(build_bundle)
    venv = project / ".venv"
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(venv)], check=True)
    site = next(venv.glob("lib/python*/site-packages"))
    (site / "borrow-dev-venv.pth").write_text(sysconfig.get_paths()["purelib"] + "\n")
    # The whole package exists only in the learner's project, so nothing in the copy shadows it.
    installed = project / "src" / "forgotten"
    installed.mkdir()
    (installed / "__init__.py").write_text("")
    if style == "pth":
        (site / "_editable_impl_forgotten.pth").write_text(f"{project / 'src'}\n")
    else:
        (site / "__editable___forgotten_finder.py").write_text(
            "import sys, importlib.util\n"
            f"MAPPING = {{'forgotten': {str(installed)!r}}}\n"
            "class Finder:\n"
            "    @classmethod\n"
            "    def find_spec(cls, name, path=None, target=None):\n"
            "        if name in MAPPING:\n"
            "            return importlib.util.spec_from_file_location(name, MAPPING[name] + '/__init__.py')\n"
            "def install():\n    sys.meta_path.append(Finder)\n")
        (site / "__editable__.forgotten.pth").write_text("import __editable___forgotten_finder as f; f.install()\n")
    python = venv / "bin" / "python"
    assert subprocess.run([python, "-c", "import forgotten"], cwd=tmp_path).returncode == 0
    edit_json(build_bundle / "lesson.json", lambda d: d["environment"].update(python=str(python)))
    assert messages(build_bundle, execute=True) == []

    step(6, run="python -c 'import forgotten; print(\"4 messages, 24 tokens\")'")(build_bundle)
    assert any("No module named 'forgotten'" in m for m in messages(build_bundle, execute=True))


def test_emit_writes_the_next_lessons_start(build_bundle: Path, tmp_path: Path) -> None:
    target = tmp_path / "next"
    result = CliRunner().invoke(cli, ["validate", str(build_bundle), "--emit", str(target)])
    assert result.exit_code == 0, result.output
    assert sorted(str(p.relative_to(target)) for p in target.rglob("*") if p.is_file()) == [
        "scripts/show.py", "src/chatbuf/__init__.py", HISTORY, "src/chatbuf/message.py"]
    assert (target / HISTORY).read_bytes() == (build_bundle / SOLUTION).read_bytes()

    again = CliRunner().invoke(cli, ["validate", str(build_bundle), "--emit", str(target)])
    assert again.exit_code == 2 and "isn't an empty folder" in again.output


def test_anchors_are_whole_lines_and_ignore_trailing_space_and_line_endings() -> None:
    text = "a = 1  \r\nab = 1\r\n    a = 1\r\n"
    assert anchor_lines(text, "a = 1") == [0]
    assert anchor_lines(text, "a = 1\nab = 1\n") == [0]
    assert anchor_lines(text, "b = 1") == []


def test_edit_does_not_follow_a_link_out_of_the_copy(tmp_path: Path) -> None:
    (tmp_path / "real").mkdir()
    root = tmp_path / "copy"
    root.mkdir()
    (root / "linked").symlink_to(tmp_path / "real")
    edit = EditStep(id="x", title="x", why="x", kind="edit", file="linked/a.py", action="create", code="x = 1")
    with pytest.raises(Exception, match="leaves the project copy"):
        apply_edit(root, edit)
    assert list((tmp_path / "real").iterdir()) == []


# --- the hub ---------------------------------------------------------------------


@pytest.fixture
def store(tmp_path: Path, build_bundle: Path) -> LessonStore:
    store = LessonStore(tmp_path / "home")
    publish(store, build_bundle)
    return store


def publish(store: LessonStore, bundle: Path) -> None:
    store.publish(bundle, Lesson.model_validate_json((bundle / "lesson.json").read_bytes()))


@pytest.fixture
def client(store: LessonStore, tmp_path: Path) -> TestClient:
    return TestClient(create_app(store, tmp_path / "no-web"), base_url="http://127.0.0.1")


@pytest.fixture
def project(build_bundle: Path) -> Path:
    return project_of(build_bundle)


def type_steps(bundle: Path, project: Path) -> None:
    for edit in edits(bundle):
        apply_edit(project, edit)


def test_steps_are_ticked_and_counted(client: TestClient) -> None:
    state = client.get(f"{BASE}/build").json()
    assert (state["done"], state["problems"], state["has_start"]) == ([], [], True)
    assert len(state["steps"]) == 8

    client.put(f"{BASE}/build/steps/check-add", json={"done": True})
    state = client.put(f"{BASE}/build/steps/history-class", json={"done": True}).json()
    assert state["done"] == ["history-class", "check-add"]
    progress = client.get(BASE).json()["progress"]
    assert progress["build"] == {"steps": 2, "total": 8, "extended": False}
    assert progress["value"] == pytest.approx(2 / 9)

    assert client.put(f"{BASE}/build/steps/check-add", json={"done": False}).json()["done"] == ["history-class"]
    assert client.put(f"{BASE}/build/steps/nope", json={"done": True}).status_code == 404


def test_never_stale(client: TestClient, project: Path, build_bundle: Path) -> None:
    type_steps(build_bundle, project)
    fresh = {"stale": False, "repo_missing": False, "changed": []}
    assert client.get(BASE).json()["staleness"] == fresh
    shutil.rmtree(project)
    assert client.get("/api/lessons").json()[0]["staleness"] == fresh


def test_ready_check(client: TestClient, project: Path) -> None:
    (project / "data/transcript.txt").unlink()
    (project / HISTORY).write_text("mine = True\n")
    (project / "src/chatbuf/message.py").write_text("class Message:\n    body: str\n")
    (project / "src/chatbuf/__init__.py").unlink()

    problems = {p["path"]: p["problem"] for p in client.get(f"{BASE}/build").json()["problems"]}

    assert "isn't in your project" in problems["data/transcript.txt"]
    assert "already has it" in problems[HISTORY]
    assert "`text: str`, which is in your file nowhere" in problems["src/chatbuf/message.py"]
    assert "An earlier lesson creates this file" in problems["src/chatbuf/__init__.py"]
    # Once the learner has started, their project is supposed to differ.
    assert client.put(f"{BASE}/build/steps/history-class", json={"done": True}).json()["problems"] == []


SECRET = "recent[::-1]"  # only in the solution
NOTES_SECRET = "without its question"  # only in solution.md


def bundle_paths(store: LessonStore) -> list[str]:
    root = store.lesson_dir(LESSON_ID)
    return [str(p.relative_to(root)) for p in root.rglob("*") if p.is_file()]


def everything_the_hub_says(client: TestClient, store: LessonStore) -> str:
    """The body of every GET route for the lesson, plus every bundle file through ``/files/``."""
    routes = [r.path for r in client.app.routes if "GET" in (getattr(r, "methods", None) or ())]
    urls = [r.replace("{lesson_id}", LESSON_ID) for r in routes
            if r.startswith("/api/") and "{" not in r.replace("{lesson_id}", "")]
    assert f"{BASE}/extension" in urls and f"{BASE}/build/start" in urls
    urls += [f"{BASE}/build/start?spoil=true"]
    for path in bundle_paths(store):
        urls += [f"{BASE}/files/{path}", f"{BASE}/files/diagrams/%2e%2e/{path}", f"{BASE}/files/./{path}",
                 f"{BASE}/files/diagrams%2f..%2f{path}"]
    return "\n".join(client.get(url).text for url in urls)


def test_answer_is_unreachable_until_unlocked(client: TestClient, store: LessonStore) -> None:
    said = everything_the_hub_says(client, store)
    assert "Give the conversation a home" in said  # the steps are there
    assert SECRET not in said and NOTES_SECRET not in said
    assert "Set the system message aside" not in said  # nor is a hint nobody asked for
    for path in bundle_paths(store):
        expected = 200 if path == "explanation.md" else 404
        assert client.get(f"{BASE}/files/{path}").status_code == expected, path

    state = client.post(f"{BASE}/extension/give-up").json()
    assert state["gave_up"] and not state["passed"]
    assert SECRET in state["answer"]["files"][0]["content"] and NOTES_SECRET in state["answer"]["explanation"]
    # Unlocking doesn't open the raw files.
    assert client.get(f"{BASE}/files/{SOLUTION}").status_code == 404
    # Giving up isn't passing.
    assert client.get(BASE).json()["progress"]["build"]["extended"] is False


def test_check_my_work_grades_the_real_project_and_leaves_it_untouched(
    client: TestClient, project: Path, build_bundle: Path, store: LessonStore) -> None:
    type_steps(build_bundle, project)
    before = snapshot(project)
    result = client.post(f"{BASE}/extension/check").json()
    assert result["passed"] is False and result["error"] is None
    assert {t["status"] for t in result["tests"]} == {"failed"} and len(result["tests"]) == 5
    assert result["state"]["answer"] is None and SECRET not in json.dumps(result)

    # The learner's own version, not ours.
    with (project / HISTORY).open("a") as file:
        file.write("\n    def fit(self, budget):\n        return list(self.messages)\n")
    result = client.post(f"{BASE}/extension/check").json()
    assert {t["name"]: t["status"] for t in result["tests"]}["test_everything_fits"] == "passed"
    assert result["passed"] is False

    shutil.copyfile(build_bundle / SOLUTION, project / HISTORY)
    after = snapshot(project)
    result = client.post(f"{BASE}/extension/check").json()
    assert result["passed"] is True and result["state"]["answer"] is not None
    assert snapshot(project) == after
    assert set(after) == set(before)

    for s in client.get(f"{BASE}/build").json()["steps"]:
        client.put(f"{BASE}/build/steps/{s['id']}", json={"done": True})
    assert client.get("/api/progress").json()["completed"] == 1


def test_required_code_can_be_imported(build_bundle: Path) -> None:
    vendor = project_of(build_bundle) / "vendor"
    vendor.mkdir()
    (vendor / "vlib.py").write_text("x = 1\n")
    lesson(requires=["data/transcript.txt", "vendor"])(build_bundle)
    edit_json(build_bundle / "lesson.json", lambda d: d["environment"].update(extra_sys_path=["src", "vendor"]))
    step(6, run="python -c 'import vlib' && python scripts/show.py")(build_bundle)
    assert messages(build_bundle, execute=True) == []


def test_a_step_can_create_an_empty_file(tmp_path: Path) -> None:
    apply_edit(tmp_path, EditStep(id="x", title="x", why="x", kind="edit", file="a/__init__.py", action="create", code=""))
    assert (tmp_path / "a/__init__.py").read_bytes() == b""


def test_nothing_a_checkpoint_started_keeps_running(tmp_path: Path) -> None:
    result = run_command("sleep 60 >/dev/null 2>&1 & echo $!", tmp_path, dict(os.environ), 10)
    stat = Path(f"/proc/{result.output.strip()}/stat")
    time.sleep(0.2)
    assert not stat.exists() or stat.read_text().split()[2] == "Z"


def test_a_typed_but_unticked_step_is_not_a_problem(client: TestClient, project: Path, build_bundle: Path) -> None:
    type_steps(build_bundle, project)
    assert client.get(f"{BASE}/build").json()["problems"] == []


def test_a_check_without_test_results_does_not_count(
    client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("synapto.server.build.run_project_tests", lambda *_: TestRun(error="No module named pytest"))
    for _ in range(3):
        state = client.post(f"{BASE}/extension/check").json()["state"]
    assert state["checks"] == [] and state["answer"] is None


def test_a_failed_republish_keeps_the_old_lesson(
    store: LessonStore, build_bundle: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rename = Path.rename

    def fail_for_new(self: Path, target: Path) -> Path:
        if self.name == "new":
            raise OSError("disk full")
        return rename(self, target)

    monkeypatch.setattr(Path, "rename", fail_for_new)
    parsed = Lesson.model_validate_json((build_bundle / "lesson.json").read_bytes())
    with pytest.raises(OSError, match="disk full"):
        store.publish(build_bundle, parsed, force=True)
    assert (store.lesson_dir(LESSON_ID) / "steps.json").is_file()


def test_a_project_without_a_src_folder_can_be_graded(tmp_path: Path, project_python: Path) -> None:
    root = tmp_path / "flat"
    root.mkdir()
    (root / "calc.py").write_text("x = 1\n")
    tests = tmp_path / "test_extension.py"
    tests.write_text("def test_x():\n    import calc\n    assert calc.x == 1\n")
    assert run_project_tests(tests, project_python, run_env(project_python, root, [])).passed


def test_three_failed_checks_unlock_the_answer(client: TestClient) -> None:
    states = [client.post(f"{BASE}/extension/check").json()["state"] for _ in range(3)]
    assert [s["answer"] is not None for s in states] == [False, False, True]
    assert states[-1]["passed"] is False


def test_a_check_that_cannot_run_does_not_count(client: TestClient, project: Path) -> None:
    shutil.rmtree(project)
    result = client.post(f"{BASE}/extension/check").json()
    assert "doesn't exist" in result["error"]
    assert result["state"]["checks"] == []


def test_hints_and_approach_are_remembered(client: TestClient) -> None:
    assert client.get(f"{BASE}/extension").json()["hints"] == []
    shown = [len(client.post(f"{BASE}/extension/hint").json()["hints"]) for _ in range(4)]
    assert shown == [1, 2, 3, 3]
    client.put(f"{BASE}/extension/approach", json={"text": "Drop the oldest."})
    state = client.get(f"{BASE}/extension").json()
    assert (state["approach"], len(state["hints"]), state["n_hints"]) == ("Drop the oldest.", 3, 3)


def test_start_files_warn_about_an_earlier_locked_answer(
    client: TestClient, store: LessonStore, build_bundle: Path) -> None:
    later = "2026-12-27-next"
    end = build_bundle.parent / "end"
    write_end_state(build_bundle, edits(build_bundle), end)
    shutil.rmtree(build_bundle / "start")
    end.rename(build_bundle / "start")
    edit_json(build_bundle / "lesson.json", lambda d: (d.update(id=later, title="Next"), d["series"].update(number=3)))
    publish(store, build_bundle)
    url = f"/api/lessons/{later}/build"

    assert client.get(f"{url}").json()["start_spoils"] == "Keep a conversation in memory"
    refused = client.get(f"{url}/start")
    assert refused.status_code == 409 and SECRET not in refused.text
    assert SECRET in client.get(f"{url}/start?spoil=true").text

    client.post(f"{BASE}/extension/give-up")
    assert client.get(url).json()["start_spoils"] is None
    assert SECRET in client.get(f"{url}/start").text


def test_removing_the_lesson_forgets_what_the_learner_did(client: TestClient, store: LessonStore, build_bundle: Path) -> None:
    client.put(f"{BASE}/build/steps/history-class", json={"done": True})
    client.put(f"{BASE}/extension/approach", json={"text": "x"})
    client.post(f"{BASE}/extension/hint")
    client.post(f"{BASE}/extension/give-up")
    client.delete(BASE)
    publish(store, build_bundle)
    state = client.get(f"{BASE}/extension").json()
    assert (state["approach"], state["hints"], state["answer"]) == ("", [], None)
    assert client.get(f"{BASE}/build").json()["done"] == []


def test_other_lessons_have_no_build_routes(client: TestClient, store: LessonStore, bundle: Path) -> None:
    publish(store, bundle)
    other = "/api/lessons/2026-10-03-voxel-downsampling"
    assert client.get(f"{other}/build").status_code == 404
    assert client.get(f"{other}/extension").status_code == 404
    assert client.get(f"{other}/files/quiz.json").status_code == 200
