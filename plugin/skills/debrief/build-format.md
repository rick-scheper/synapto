# Build lessons

A **build lesson** has the learner write the code themselves, in their own editor. The hub shows three tabs:

1. **Explain**: what we build in this lesson, in plain terms.
2. **Build**: every step the learner types or runs, each with its reason.
3. **Extend**: a short extension they work out alone. The **answer** exists, but the hub's server keeps it back until they pass, check three times, or give up.

You need no conversation to follow this file: a brief is enough. Work through steps 1–6; the format reference comes after them. `synapto validate` follows your lesson in a temp copy of the project, so a step that doesn't work is caught there.

## 1. Brief

Collect, from the brief, the arguments, the conversation and the project itself:

- **what to teach**, and what works at the end of the lesson that didn't before;
- the **project root**, the learner's real project;
- the **series** (`id`, `title`, `number`), if the lesson is part of a course;
- the **start state**: the project's source files as they are when the lesson begins. Lesson 1 of an empty project starts from nothing. Lesson *n+1* starts from the folder that `--emit` wrote for lesson *n* (step 5);
- the **required paths**: files the code needs but a bundle must never hold, such as licensed data, secrets, model weights or vendored binaries.

If you can ask the developer, ask once for whatever is missing. If you can't, choose the most reasonable value and name it in your report.

**Done when** you have all five, and what to teach fits in one sitting: about 5–12 steps plus the extension. Propose to split anything larger.

## 2. Environment

In the project root, run `synapto doctor` (add `--python PATH` if the venv isn't `.venv`, `venv` or `$VIRTUAL_ENV`). A build lesson needs `pytest` in that venv; if only `ipykernel` is missing, ignore doctor's error and its `Fix:` line. Everything the lesson's code imports must be installed there too, because validation doesn't run `command` steps such as `uv add`.

If something is missing, show the install command and get permission before running it: it changes the learner's venv. If nobody can answer, stop and report it.

**Done when** you have the interpreter's path and version, and it has `pytest` and every package the lesson imports.

## 3. Write the code first

Create a working directory with `mktemp -d` and do everything in it. The learner's project is read-only for you.

Copy the start state to a scratch folder there. Build the lesson's code in it and run it. Write the extension's tests and see them fail, then add the answer and see them pass: `PYTHONPATH=<scratch>:<scratch>/src SYNAPTO_PROJECT=<scratch> <python> -m pytest <test file>`. Then cut the finished code into steps. Steps cut from code that works fit together; steps written from imagination don't.

**Done when** the code after the last step runs, the extension works, and you know the real output of every checkpoint.

## 4. Write the bundle

Write it to `<working dir>/<lesson id>/`, following the format below.

**Done when** every file in the tree exists and you have checked the lesson against each line of the [quality bar](#quality-bar).

## 5. Validate

Run `synapto validate <bundle>`. Each error reads `file:location: message`. Fix them all in the bundle and run it again, up to 5 times. Several agents can validate at the same time, so a checkpoint or test that needs a port asks for a free one (port 0).

Treat each warning as an error, except that a `manual` checkpoint always gives one.

If another lesson follows, add `--emit <new or empty folder>` to the last run. If the bundle is valid, it also writes the project as it is at the end of the lesson (start state + steps + answer): the next lesson's `start/`.

**Done when** the output says `<bundle>: valid`. After 5 failing runs, stop, and report the remaining errors and the bundle's path.

## 6. Publish

Run `synapto publish <bundle>`, unless the brief says to leave that to somebody else. If the id is taken, use the free id that the error suggests. Use `--force` only when asked to replace that lesson.

**Done when** publish prints `Lesson URL:`. The URL opens once the hub runs (`synapto serve`). Report the URL, the bundle's path, the emitted folder if there is one, and anything you chose yourself in step 1. Keep the extension's answer out of the report, because the learner may read it.

---

## Format

`synapto validate` enforces every **must** below. Unknown JSON fields are errors, so copy key names exactly.

```
<lesson-id>/
├── lesson.json              metadata, series, requires, source, environment
├── explanation.md           Explain: the overview, with at least one diagram
├── diagrams/                optional: .svg / .mmd files the Markdown refers to
├── steps.json               Build: the steps, in order
├── start/                   the start state; leave it out if the lesson starts from nothing
└── extension/               Extend
    ├── extension.json       prompt, interface, files, hints
    ├── test_extension.py    grades the learner's project
    └── solution/            the answer: each changed or new file in full, at its project path,
        ├── solution.md      plus the reasoning behind it
        └── src/pkg/thing.py
```

The bundle holds exactly these files: anything else in it, or a link, is an error. Every path in it is relative to the project root and uses `/`.

### lesson.json

```json
{
  "schema_version": 1,
  "kind": "build",
  "id": "2026-12-26-chat-history",
  "title": "Keep a conversation in memory",
  "summary": "One or two sentences on what the learner builds.",
  "created_at": "2026-12-26T14:00:00+01:00",
  "difficulty": "beginner",
  "concepts": ["context window", "tokens"],
  "prerequisites": ["python classes"],
  "parts": ["explain", "build", "extend"],
  "series": {"id": "context-basics", "title": "Context basics", "number": 2},
  "requires": ["data/transcript.txt"],
  "source": {"repo_path": "/abs/path/to/project", "files": []},
  "environment": {
    "python": "/abs/path/to/project/.venv/bin/python",
    "python_version": "3.12.4",
    "cwd": "/abs/path/to/project",
    "extra_sys_path": ["src"]
  }
}
```

- `id` is `<today's date>-<kebab-slug>`; the bundle folder has the same name.
- `created_at` has a timezone. `difficulty` is `beginner`, `intermediate` or `advanced`.
- `parts` is always these three. A build lesson has no quiz.
- `series` is `null` for a lesson on its own. Lessons of one course share `id` and `title` exactly, and count `number` from 1.
- `requires` lists the required paths, files or folders. They must exist in the project. Validation links them into its temp copy, and they can be imported from there (list `vendor` in `extra_sys_path` if it's an import root), so **code that writes to a required path changes the learner's real file**.
- `source.files` is always `[]`: the learner is meant to change the files.
- `environment.python` and `python_version` are what doctor prints. `cwd` equals `source.repo_path`.
- `extra_sys_path` holds the import roots: `["src"]` for a src layout, `[]` if the modules are in the project root, which the extension's tests can always import from. Validation and grading use it, but the learner's terminal doesn't. In a src layout the learner's own project must therefore be installed in its venv (as `uv sync` does for a package). If no earlier lesson did that, make it a `command` step before the first checkpoint.

### explanation.md

In this order:

1. **What we build**: what will work at the end that doesn't now.
2. **The idea**: the concepts, before any code, with at least one diagram in a ```` ```mermaid ```` fence.
3. **How it fits together**: the pieces the learner is about to write, and what each is for.

### steps.json

```json
{
  "steps": [
    {
      "id": "estimate-tokens",
      "title": "Let a message estimate its size",
      "kind": "edit",
      "why": "Counting exactly needs the model's own tokenizer. A rough estimate is enough to know when a conversation gets too long.",
      "file": "src/chatbuf/message.py",
      "action": "insert_after",
      "anchor": "    text: str",
      "code": "\n    @property\n    def tokens(self) -> int:\n        return len(self.text) // 4 + 1",
      "notes": [
        {"lines": "2-3", "text": "`@property` lets you write `message.tokens` without parentheses."},
        {"lines": "4", "text": "`//` divides and rounds down."}
      ]
    },
    {
      "id": "check-tokens",
      "title": "See the estimate",
      "kind": "checkpoint",
      "why": "Check it on a text whose length you know.",
      "run": "python -c \"from chatbuf.message import Message; print(Message('user', 'x' * 40).tokens)\"",
      "expect": {"shows": "The number 11: ten groups of four characters, plus one.", "contains": ["11"]}
    },
    {
      "id": "commit",
      "title": "Save your work",
      "kind": "command",
      "why": "Commit now, so you can get back to this point during the extension.",
      "run": "git add -A && git commit -m \"Estimate tokens\""
    }
  ]
}
```

Every step has a unique `id` (lowercase letters, digits, `-`), a `title`, a `kind` and a `why` (Markdown, shown before the code).

**`edit`**: code the learner types.

| `action` | what the learner does with `code` | `anchor` |
|---|---|---|
| `create` | types it into a new file, which must not exist yet | none |
| `append` | adds it at the end of the file | none |
| `insert_after` | adds it directly below the anchor | required |
| `replace` | types it instead of the anchor | required |

- `anchor` is one or more **whole lines**, copied with their indentation. It must match exactly once in the file as it is at that step. If it matches twice, add neighbouring lines.
- `code` may be empty only with `create`, for a file such as `__init__.py`.
- A blank line before the new code is part of `code`: start it with `\n`. It then counts as line 1 for `notes`.
- `notes[].lines` is `"3"` or `"3-5"`, counted within `code`. Code of more than 25 lines without notes gives a warning; prefer to split it.
- **Never anchor on, quote or replace code from an earlier lesson's answer.** The learner's version of it differs from yours, so the step wouldn't fit, and the hub would show them an answer that may still be locked. Anchor on code that earlier steps had them type.

**`checkpoint`**: a command that shows that the code so far works. Validation runs it with `sh` in the project root, with the venv active. Use relative paths: an absolute path into the project would reach the learner's real files. The learner pastes the same command in their own terminal.

- `expect.shows` tells the learner what to look for. `expect.contains` lists strings that must all be in the output (stdout and stderr together); name at least one. Leave out parts that vary, such as times and paths. `expect.exit_code` is 0 unless you set it.
- `timeout` is in seconds: 60 by default, at most 600.
- `manual` is for a command that can't run unattended, such as a paid API call or a window that opens. Set it to the reason; validation then skips the checkpoint and warns. Pair it with a checkpoint that does run, for example with a fake client.
- Every `.py` file edited so far must parse at each checkpoint, and again after the last step.

**`command`**: anything else the learner runs, such as `uv add` or `git commit`. Its `expect` is optional. Validation **doesn't run it**. If it changes a file that the lesson depends on, such as `pyproject.toml`, use an `edit` step for that file, followed by a command such as `uv sync`.

### extension/

```json
{
  "title": "Make the conversation fit",
  "prompt": "Markdown: the problem to solve, and the question to think through first.",
  "interface": "Markdown: the exact names, arguments and behaviour the tests rely on.",
  "files": ["src/chatbuf/history.py"],
  "difficulty": "medium",
  "hints": ["A gentle nudge.", "A stronger one.", "Nearly the answer."],
  "timeout": 60
}
```

- `difficulty` is `easy`, `medium` or `hard`.
- `files` must be exactly the files in `solution/`, apart from `solution.md`. The learner sees this list as "Work in", but may change other files too. If where the change belongs is part of the puzzle, choose another puzzle.
- `interface` states everything a test asserts. The learner's design differs from yours, so test through the outermost function: `History.fit(budget)` returns the right messages, not which helper picks them. The names and outcomes are fixed; how to get there is the learner's decision.
- `test_extension.py` imports project code **inside** the tests or their helpers. An import at the top that fails leaves the learner with one error instead of a result per test. Every test must pass with the answer applied and should fail after the last step; one that passes too early gives a warning, and all of them is an error. To protect behaviour that already works, assert it in the same test as something new.
- The tests run from an empty temp directory, against the learner's **real project**. Write only to `tmp_path`. If a test needs a file of the project, read it under `os.environ["SYNAPTO_PROJECT"]`.
- `solution.md` explains the reasoning: the decision, why this way, and what it costs.

## Quality bar

**Explain**

- Plain language. Explain each new term where it first appears.
- It says what will work at the end that didn't before.

**Build**

- Each step adds one idea, usually in 3–15 lines. An import goes in the step that first uses it; if that means editing the top of the file, make it a small step of its own or import it early with a note that says what for.
- `why` gives the reason for the step: what goes wrong without it, or why this way. The notes explain what the code does.
- The learner runs something every 3–5 steps, and the last code step is followed by a checkpoint.
- Every checkpoint's output would look different if the code before it were wrong.

**Extend**

- It needs a real decision, and the prompt poses that decision as a question.
- It uses only what this lesson and the ones before it taught.
- It takes the learner roughly 15 to 45 minutes.
- The answer stays in `solution/`. The overview, steps, prompt and interface say *what* must hold; only the last hint comes close to *how*. Reread them as a learner who wants a shortcut, and remove what gives it away.
