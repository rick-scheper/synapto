// Build tab (spec §12, ADR-0009): the steps the learner carries out in their own
// editor. Each says why, where the code goes and what it does; ticks are saved.
// Before the first tick, "Ready to start?" compares the project with what the
// lesson needs.

import { Copy, FilePlus2, FilePen, Flag, Terminal } from "lucide-react";
import { useRef, useState } from "react";
import { api, useLoad, type BuildState, type EditStep, type ProjectFile, type RunStep, type Step } from "../api";
import { CodeListing } from "../components/CodeListing";
import { Markdown } from "../components/Markdown";
import { Badge, Button, Callout, CopyButton, Status } from "../components/ui";

export function BuildTab({ lessonId, onProgress }: { lessonId: string; onProgress: () => void }) {
  const loaded = useLoad(() => api.build(lessonId), [lessonId]);
  const [ticked, setTicked] = useState<BuildState>();
  const [reopened, setReopened] = useState<string[]>([]);
  const [error, setError] = useState<Error>();
  const cards = useRef<Record<string, HTMLElement | null>>({});

  const state = ticked ?? loaded.data;
  if (!state) return <Status error={loaded.error} />;
  const current = state.steps.find((s) => !state.done.includes(s.id));

  const tick = async (step: Step, done: boolean) => {
    try {
      setTicked(await api.tickStep(lessonId, step.id, done));
      setReopened((ids) => ids.filter((id) => id !== step.id));
      setError(undefined);
      onProgress();
    } catch (err) {
      setError(err as Error);
    }
  };
  const show = (step: Step) => {
    setReopened((ids) => [...ids, step.id]);
    cards.current[step.id]?.scrollIntoView({ block: "start" });
  };

  return (
    <div className="with-sidebar notebook-layout">
      <div className="notebook build-steps">
        {state.done.length === 0 && (
          <Ready
            lessonId={lessonId}
            state={state}
            onRecheck={() => {
              setTicked(undefined);
              loaded.reload();
            }}
          />
        )}
        {error && <Status error={error} />}
        {state.steps.map((step, i) => {
          const done = state.done.includes(step.id);
          return (
            <section
              key={step.id}
              ref={(el) => void (cards.current[step.id] = el)}
              className={`panel build-step${done ? " is-done" : ""}${step === current ? " is-current" : ""}`}
              aria-label={`Step ${i + 1}: ${step.title}`}
            >
              <header className="build-step-head">
                <div className="stack-1 grow">
                  <span className="overline">
                    Step {i + 1} of {state.steps.length} · {KIND_LABEL[step.kind]}
                  </span>
                  <h2 className="h-card">{step.title}</h2>
                </div>
                {done && !reopened.includes(step.id) && (
                  <Button variant="ghost" size="sm" onClick={() => setReopened((ids) => [...ids, step.id])}>
                    Show again
                  </Button>
                )}
                <label className="build-tick">
                  <input type="checkbox" checked={done} onChange={(e) => tick(step, e.target.checked)} />
                  Done
                </label>
              </header>
              {(!done || reopened.includes(step.id)) && (
                <>
                  <Markdown text={step.why} lessonId={lessonId} />
                  {step.kind === "edit" ? <Edit step={step} lessonId={lessonId} /> : <Run step={step} lessonId={lessonId} />}
                </>
              )}
            </section>
          );
        })}
        {!current && (
          <Callout tone="success" title="The basis stands.">
            Now it's your turn: extend it on your own in the next part.
          </Callout>
        )}
      </div>
      <aside className="sidebar nb-sidebar">
        <nav className="question-list" aria-label="Steps">
          <h2 className="overline ink">Steps</h2>
          {state.steps.map((step) => {
            const done = state.done.includes(step.id);
            return (
              <button
                key={step.id}
                type="button"
                className={`question-row${step === current ? " is-current" : ""}${done ? " is-done" : ""}`}
                onClick={() => show(step)}
              >
                <span className={`question-mark ${done ? "ok" : ""}`} aria-hidden>
                  {done ? "✓" : step === current ? "•" : ""}
                </span>
                <span className="grow">{step.title}</span>
              </button>
            );
          })}
        </nav>
      </aside>
    </div>
  );
}

const KIND_LABEL: Record<Step["kind"], string> = { edit: "Type", command: "Run", checkpoint: "Checkpoint" };

const PLACE: Record<EditStep["action"], string> = {
  create: "Create this file and type:",
  append: "At the end of the file, add:",
  insert_after: "Directly below that, add:",
  replace: "Replace that with:",
};

function Edit({ step, lessonId }: { step: EditStep; lessonId: string }) {
  const isNew = step.action === "create";
  return (
    <div className="stack-2">
      <div className="build-file">
        {isNew ? <FilePlus2 size={16} strokeWidth={1.5} aria-hidden /> : <FilePen size={16} strokeWidth={1.5} aria-hidden />}
        <span className="mono-sm">{step.file}</span>
        <Badge tone={isNew ? "accent" : "neutral"}>{isNew ? "New file" : "Change"}</Badge>
      </div>
      {step.anchor && (
        <>
          <p className="small muted">Find this in the file:</p>
          <pre className="md-pre build-anchor">{step.anchor.replace(/^[\r\n]+|\s+$/g, "")}</pre>
        </>
      )}
      {step.code.trim() ? (
        <>
          <p className="small muted">{PLACE[step.action]}</p>
          <CodeListing code={step.code} file={step.file} notes={step.notes} lessonId={lessonId} label={`Code for ${step.file}`} />
        </>
      ) : (
        <p className="small muted">Create this file and leave it empty.</p>
      )}
    </div>
  );
}

function Run({ step, lessonId }: { step: RunStep; lessonId: string }) {
  const Icon = step.kind === "checkpoint" ? Flag : Terminal;
  return (
    <div className="stack-2">
      <div className="build-file">
        <Icon size={16} strokeWidth={1.5} aria-hidden />
        <span className="small muted grow">In the terminal, in your project folder with its venv active:</span>
        <CopyButton text={step.run} icon={<Copy size={14} strokeWidth={1.5} />}>
          Copy command
        </CopyButton>
      </div>
      <pre className="md-pre">{step.run}</pre>
      {step.expect && (
        <Callout title="What you should see">
          <Markdown text={step.expect.shows} lessonId={lessonId} inline />
          {step.expect.contains.length > 0 && (
            <pre className="build-output">{step.expect.contains.join("\n")}</pre>
          )}
        </Callout>
      )}
    </div>
  );
}

function Ready({ lessonId, state, onRecheck }: { lessonId: string; state: BuildState; onRecheck: () => void }) {
  const [files, setFiles] = useState<ProjectFile[]>();
  const [error, setError] = useState<Error>();
  const ready = state.problems.length === 0;

  const showFiles = async () => {
    const spoils = state.start_spoils;
    if (
      spoils &&
      !window.confirm(`These files contain the answer to the extension of "${spoils}", which you haven't unlocked yet. Show them anyway?`)
    )
      return;
    try {
      setFiles((await api.startFiles(lessonId, spoils !== null)).files);
    } catch (err) {
      setError(err as Error);
    }
  };

  return (
    <section className="stack-4" aria-label="Ready to start?">
      <Callout
        tone={ready ? "success" : "warning"}
        title={ready ? "Ready to start: your project has what this lesson needs." : "Not ready to start yet"}
        action={
          !ready && (
            <Button size="sm" onClick={onRecheck}>
              Check again
            </Button>
          )
        }
      >
        {!ready && (
          <ul className="ready-list">
            {state.problems.map((p) => (
              <li key={p.path}>
                <span className="mono-sm">{p.path}</span>
                <span>
                  <Markdown text={p.problem} lessonId={lessonId} inline />
                </span>
              </li>
            ))}
          </ul>
        )}
      </Callout>
      {!ready && state.has_start && !files && (
        <div className="row-2">
          <Button size="sm" onClick={showFiles}>
            Show the reference files
          </Button>
          <span className="caption muted">
            The project as this lesson expects it, to compare with yours.
            {state.start_spoils && ` Contains the answer to "${state.start_spoils}".`}
          </span>
        </div>
      )}
      {error && <Status error={error} />}
      {files && <Files files={files} lessonId={lessonId} />}
    </section>
  );
}

/** Whole files, one below the other. */
export function Files({ files, lessonId }: { files: ProjectFile[]; lessonId: string }) {
  return (
    <div className="stack-4">
      {files.map((file) => (
        <div key={file.path} className="stack-2">
          <span className="mono-sm">{file.path}</span>
          <CodeListing code={file.content} file={file.path} lessonId={lessonId} label={file.path} />
        </div>
      ))}
    </div>
  );
}
