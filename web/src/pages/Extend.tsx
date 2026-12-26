// Extend tab (spec §12, ADR-0009): the learner extends what they built, in their
// own editor. "Check my work" runs the extension's tests against their project.
// The answer isn't in any response until the server unlocks it.

import { useEffect, useRef, useState } from "react";
import { api, useLoad, type CheckResult, type ExtensionState } from "../api";
import { Markdown } from "../components/Markdown";
import { Badge, Button, Callout, Status, TestResult } from "../components/ui";
import { plural, timeAgo } from "../format";
import { Files } from "./Build";

const SAVE_DELAY_MS = 800;

export function ExtendTab({ lessonId, onProgress }: { lessonId: string; onProgress: () => void }) {
  const loaded = useLoad(() => api.extension(lessonId), [lessonId]);
  const [updated, setUpdated] = useState<ExtensionState>();
  const [result, setResult] = useState<CheckResult>();
  const [checking, setChecking] = useState(false);
  const [error, setError] = useState<Error>();
  const [showAnswer, setShowAnswer] = useState(false);

  const state = updated ?? loaded.data;
  if (!state) return <Status error={loaded.error} />;

  const attempt = async (action: () => Promise<void>) => {
    try {
      setError(undefined);
      await action();
    } catch (err) {
      setError(err as Error);
    }
  };
  const check = async () => {
    setChecking(true);
    await attempt(async () => {
      const outcome = await api.checkWork(lessonId);
      setResult(outcome);
      setUpdated(outcome.state);
      onProgress();
    });
    setChecking(false);
  };
  const giveUp = () => {
    if (!window.confirm("Show the answer now? You can still finish the extension yourself afterwards.")) return;
    attempt(async () => {
      setUpdated(await api.giveUp(lessonId));
      setShowAnswer(true);
    });
  };

  const left = state.unlock_after - state.checks.length;

  return (
    <div className="with-sidebar notebook-layout">
      <div className="notebook rebuild">
        <section className="stack-2">
          <div className="row-2">
            <span className="overline">On your own</span>
            <Badge>{state.difficulty}</Badge>
            {state.passed && <Badge tone="success">Passed</Badge>}
          </div>
          <h2 className="h2">{state.title}</h2>
          <div className="rebuild-prompt">
            <Markdown text={state.prompt} lessonId={lessonId} />
          </div>
        </section>

        <section className="panel stack-4">
          <div className="stack-2">
            <h3 className="overline ink">What the check relies on</h3>
            <Markdown text={state.interface} lessonId={lessonId} />
          </div>
          <div className="row-2">
            <span className="small muted">Work in</span>
            {state.files.map((f) => (
              <code key={f} className="md-code">
                {f}
              </code>
            ))}
          </div>
        </section>

        <Approach lessonId={lessonId} initial={state.approach} />

        <section className="stack-2" aria-label="Hints">
          {state.hints.map((hint, i) => (
            <Callout key={i} title={`Hint ${i + 1} of ${state.n_hints}`}>
              <Markdown text={hint} lessonId={lessonId} inline />
            </Callout>
          ))}
          {state.hints.length < state.n_hints && (
            <div>
              <Button
                variant="ghost"
                size="sm"
                onClick={() => attempt(async () => setUpdated(await api.showHint(lessonId)))}
              >
                {state.hints.length === 0 ? "Show a hint" : "Show next hint"}
              </Button>
            </div>
          )}
        </section>

        <section className="stack-4">
          <div className="rebuild-actions">
            <Button variant="primary" icon="▶" onClick={check} disabled={checking}>
              {checking ? "Checking…" : "Check my work"}
            </Button>
            <span className="caption muted">Save your files first. This tests your project and doesn't change it.</span>
          </div>
          {error && <Status error={error} />}
          {result &&
            (result.error ? (
              <Callout tone="danger" title="The tests couldn't run against your project">
                <pre className="sy-test-msg">{result.error}</pre>
              </Callout>
            ) : (
              <TestResult tests={result.tests} glow={result.passed} />
            ))}
          {result?.passed && (
            <Callout tone="success" title="Every test passes: your extension works.">
              Compare your reasoning with the worked answer below.
            </Callout>
          )}
        </section>

        <section className="stack-4 extend-answer" aria-label="The answer">
          <h3 className="overline ink">The answer</h3>
          {state.answer ? (
            showAnswer ? (
              <>
                <Markdown text={state.answer.explanation} lessonId={lessonId} />
                <Files files={state.answer.files} lessonId={lessonId} />
                <div>
                  <Button size="sm" variant="ghost" onClick={() => setShowAnswer(false)}>
                    Hide the answer
                  </Button>
                </div>
              </>
            ) : (
              <div className="rebuild-actions">
                <Button onClick={() => setShowAnswer(true)}>Show the answer</Button>
                <span className="caption muted">Unlocked. It's one good way to do it, not the only one.</span>
              </div>
            )
          ) : (
            <div className="rebuild-actions">
              <span className="small muted grow">
                There is a worked answer. It unlocks when your work passes, or after{" "}
                {plural(left, state.checks.length ? "more check" : "check")}.
              </span>
              <Button variant="ghost" onClick={giveUp}>
                I give up, show me
              </Button>
            </div>
          )}
        </section>
      </div>
      {state.checks.length > 0 && (
        <aside className="sidebar">
          <section className="question-list" aria-label="Checks">
            <h2 className="overline ink">Checks</h2>
            {state.checks
              .map((c, i) => ({ c, n: i + 1 }))
              .reverse()
              .map(({ c, n }) => (
                <div key={n} className="attempt-row">
                  <span className="grow">
                    Check {n} · {timeAgo(c.ran_at)}
                  </span>
                  <span className={`caption strong ${c.passed ? "ok" : "bad"}`}>
                    {c.passed ? "✓" : "✕"} {c.n_passed} of {c.n_total}
                  </span>
                </div>
              ))}
          </section>
        </aside>
      )}
    </div>
  );
}

/** Optional and never graded; saved while the learner types. */
function Approach({ lessonId, initial }: { lessonId: string; initial: string }) {
  const [text, setText] = useState(initial);
  const [status, setStatus] = useState(initial ? "Saved" : "");
  const pending = useRef<{ timer: number; save: () => void } | undefined>(undefined);

  const edit = (value: string) => {
    setText(value);
    setStatus("");
    window.clearTimeout(pending.current?.timer);
    const save = () => {
      pending.current = undefined;
      api.saveApproach(lessonId, value).then(
        () => setStatus("Saved"),
        (err: Error) => setStatus(`Not saved: ${err.message}`),
      );
    };
    pending.current = { timer: window.setTimeout(save, SAVE_DELAY_MS), save };
  };

  // Don't lose what was typed just before leaving the tab.
  useEffect(
    () => () => {
      window.clearTimeout(pending.current?.timer);
      pending.current?.save();
    },
    [],
  );

  return (
    <label className="sy-field approach">
      <span className="sy-field-label">How would you approach this?</span>
      <textarea
        className="sy-input textarea"
        rows={4}
        value={text}
        onChange={(e) => edit(e.target.value)}
        placeholder="Optional. Think it through in your own words before you type any code."
      />
      <span className="sy-field-hint" aria-live="polite">
        {status || "Only for you; it isn't graded."}
      </span>
    </label>
  );
}
