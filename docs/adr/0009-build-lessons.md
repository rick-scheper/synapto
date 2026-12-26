# ADR-0009: Build lessons, in which the learner writes the code

- **Status:** Accepted
- **Date:** 2026-12-26

## Context

Debrief lessons look back on code an agent wrote, and decision lessons ([ADR-0008](0008-decision-lessons.md)) teach a choice before code exists. The developer also wants lessons in which they **write the code themselves** in their own editor, one lesson at a time, as a course. Per lesson: an overview in plain terms, every step to type with an explanation, and then a short extension they work out alone, whose answer exists but isn't visible right away.

The current format can't hold this. A debrief lesson needs hashes of files that already exist and goes stale as soon as the learner types. Rebuild grades one function typed in the browser, not the learner's project. And its solution is hidden only in the UI: `GET /api/lessons/{id}/files/…/solution.py` always serves it.

Agents will write these lessons in bulk, so a typing step that doesn't work has to be caught by `synapto validate`, not by the learner.

## Options considered

**Format**

1. **A third lesson kind, `build`**, with its own parts. Existing kinds keep their rules. The cost is a third branch in the validator, server and UI.
2. **New parts for debrief lessons.** No new kind, but a debrief lesson's rules (source hashes, staleness, code refs) would each need an exception.

**Entry point**

1. **`/debrief build <what to teach>`**: the command the developer asked for. `debrief/SKILL.md` branches to a separate `build-format.md`.
2. **A separate skill**, as `/decide` is.

**When the answer unlocks**

1. **After 3 checks, a pass, or an explicit give-up.** Nobody gets stuck, and seeing the answer is always a deliberate act.
2. **After a pass or 3 checks only.** Stricter, but a learner who can't start has to run three pointless checks.

**Quiz:** optional, required or absent.

## Decision

As decided by the developer: **option 1 for each, and no quiz.** Typing the code and working out the extension are what test understanding here.

### Format

- `kind: "build"`, with exactly the parts `explain`, `build` and `extend`, in that order. `schema_version` stays 1, and existing bundles stay valid.
- `lesson.json` gets, for build lessons only, `series` (`{id, title, number}`) and `requires` (project-relative paths the code needs but the bundle must not contain, such as a ROM). A bundle that contains a `requires` path is an error.
- `source.repo_path` and `environment` are required. `source.files` must be empty, so a build lesson is never stale.
- `build` is `steps.json` plus `start/`, the project's source files when the lesson begins. A step is an `edit` (`create`, `insert_after`, `replace` or `append`, located by an `anchor` that matches exactly once), a `command` or a `checkpoint`.
- `extend` is `extension/`: `extension.json`, `test_extension.py` and `solution/` with the changed files and `solution.md`.
- A checkpoint's `expect` has a machine-checked half (exit code and strings the output must contain) and a sentence for the learner. Output that varies can't be compared exactly.
- A checkpoint that can't run unattended, such as a paid LLM call, sets `manual` to the reason. The validator skips it with a warning.

### Validation

`synapto validate` copies `start/` to a temp directory, links `requires` in, applies the edits in order, runs the checkpoints, and checks that the extension tests fail before `solution/` is applied and pass after it.

- **`command` steps are not run.** Commands like `uv add` change the learner's venv. Whatever a lesson installs must be in the project venv before validation, and any file a command changes needs an edit step.
- **The learner's installed project is kept out.** Putting the temp copy first on `PYTHONPATH` isn't enough: if it lacks a package, or a package lacks `__init__.py`, Python silently imports the editable install instead (reproduced on 2026-12-26). Validation therefore adds a `sitecustomize.py` that drops the project's own paths from `sys.path` in every Python process it starts. The `requires` paths are the exception: they are linked into the copy and may be imported.
- **`uv run` works in checkpoints**, pointed at the project venv with syncing turned off.
- `synapto validate --emit <dir>` writes the end state (`start/` + steps + solution), to use as the next lesson's `start/`.

### Hub

- The hub **never writes to the learner's project**. "Check my work" runs the tests from a temp directory with the project on `PYTHONPATH`.
- For build lessons, `/files/` serves **only `explanation.md` and `diagrams/`**. An allowlist can't leak a file somebody adds later. The extension's hints, answer and unlock state have their own route, which returns the answer only once it's unlocked.
- `start/` of lesson *n+1* contains the answer to lesson *n*. The hub serves it only through its own route, which refuses while the previous lesson's answer is locked, unless the learner confirms a warning.
- "Ready to start?" checks the learner's project before the first step: every `start/` file and `requires` path exists, every anchor in a `start/` file matches once, and no file the lesson creates is already there. It doesn't compare contents, because the learner's own extension will differ from ours.
- Ticked steps, the approach text, checks and unlocks are learner state, in new SQLite tables. Progress counts ticked steps and the passed extension. Giving up unlocks the answer but doesn't count as a pass.

## Consequences

- Validation proves that following the steps works. It can't prove the explanations are good; the quality bar for those is in `build-format.md`.
- Tests the validator and the hub run have the developer's permissions, as everywhere in Synapto. The hub doesn't write to the project, but the learner's own code could, and `requires` links point at the real files.
- `debrief` can't be invoked by a model, so `build-format.md` must work for an agent that only reads the file.
- The project venv needs `pytest`, but not `ipykernel`.
- Rebuild's solution stays readable through `/files/` in debrief lessons. Fixing that is a separate change.
- Reversibility: moderate. The kind, parts and tables are additive, so removing them means deleting code, not migrating bundles.
