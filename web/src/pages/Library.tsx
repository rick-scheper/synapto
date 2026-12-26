// Library (spec §12): lesson cards grouped by repo, concept filters, progress
// rings and staleness badges.

import { ArrowRight } from "lucide-react";
import { Link, useSearchParams } from "react-router-dom";
import { api, completable, useLoad, type LessonSummary } from "../api";
import { Badge, ProgressRing, Status } from "../components/ui";
import { capitalise, difficultyLabel, formatDate, plural, repoName, shortCommit } from "../format";

const MAX_CHIPS = 6;
const MAX_CARD_CONCEPTS = 4;

export function Library() {
  const [params, setParams] = useSearchParams();
  const concept = params.get("concept") ?? undefined;
  const query = (params.get("q") ?? "").trim().toLowerCase();

  const lessons = useLoad(() => api.lessons(concept), [concept]);
  const totals = useLoad(api.progress, []);

  const pickConcept = (name?: string) => {
    const next = new URLSearchParams(params);
    if (name) next.set("concept", name);
    else next.delete("concept");
    setParams(next, { replace: true });
  };

  if (!lessons.data || !totals.data) return <main className="page"><Status error={lessons.error ?? totals.error} /></main>;
  const t = totals.data;
  if (t.lessons === 0) return <EmptyLibrary />;

  const shown = lessons.data.filter(
    (l) =>
      !query ||
      l.title.toLowerCase().includes(query) ||
      l.summary.toLowerCase().includes(query) ||
      l.concepts.some((c) => c.toLowerCase().includes(query)),
  );
  const chips = t.concepts.slice(0, MAX_CHIPS).map((c) => c.name);
  if (concept && !chips.includes(concept)) chips.push(concept);
  const repos = new Set(lessons.data.map((l) => l.repo_path).filter(Boolean)).size;
  const resume = continueWith(lessons.data);

  return (
    <main className="page library">
      <section className="library-head">
        <div className="stack-1">
          <div className="overline">Library</div>
          <h1 className="h1">Lessons</h1>
          <p className="muted small">
            {[
              repos ? `${plural(t.lessons, "lesson")} across ${plural(repos, "repo")}` : plural(t.lessons, "lesson"),
              t.in_progress && `${t.in_progress} in progress`,
              t.stale && `${t.stale} stale`,
            ]
              .filter(Boolean)
              .join(" · ")}
          </p>
        </div>
        <div className="chips" role="group" aria-label="Filter by concept">
          <span className="muted small">Concept</span>
          <Chip on={!concept} onClick={() => pickConcept()}>
            All
          </Chip>
          {chips.map((name) => (
            <Chip key={name} on={concept === name} onClick={() => pickConcept(name)}>
              {name}
            </Chip>
          ))}
        </div>
      </section>

      {resume && !concept && !query && <ContinueBanner lesson={resume} />}

      {shown.length === 0 && <p className="muted">No lessons match. Clear the search or pick another concept.</p>}

      {groupByRepo(shown).map(([repoPath, group]) => (
        <section key={repoPath ?? ""} className="repo-group">
          <div className="repo-head">
            <h2 className="overline ink">{repoPath ? repoName(repoPath) : "Not yet built"}</h2>
            {repoPath && <span className="mono-sm muted">{repoPath}</span>}
            <span className="grow" />
            <span className="caption muted">{plural(group.length, "lesson")}</span>
          </div>
          {bySeries(group).map(([title, lessons]) => (
            <div key={title ?? ""} className="stack-4">
              {title && <h3 className="h-card series-title">{title}</h3>}
              <div className="card-grid">
                {lessons.map((lesson) => (
                  <LessonCard key={lesson.id} lesson={lesson} />
                ))}
              </div>
            </div>
          ))}
        </section>
      ))}
    </main>
  );
}

function Chip({ on, onClick, children }: { on: boolean; onClick: () => void; children: string }) {
  return (
    <button type="button" className={`chip${on ? " is-on" : ""}`} aria-pressed={on} onClick={onClick}>
      {children}
    </button>
  );
}

function LessonCard({ lesson }: { lesson: LessonSummary }) {
  const extra = lesson.concepts.length - MAX_CARD_CONCEPTS;
  const foot = [lesson.branch, shortCommit(lesson.head_commit)].filter(Boolean).join(" · ");
  return (
    <Link to={`/lessons/${lesson.id}`} className="sy-card sy-lesson">
      <div className="sy-lesson-top">
        <div>
          <div className="sy-overline">
            {lesson.series ? `Lesson ${lesson.series.number}` : formatDate(lesson.created_at)} · {difficultyLabel(lesson.difficulty)}
          </div>
          <h3 className="sy-h3 sy-lesson-title">{lesson.title}</h3>
        </div>
        {completable(lesson.progress) && <ProgressRing value={lesson.progress.value} />}
      </div>
      <p className="sy-lesson-summary">{lesson.summary}</p>
      <div className="sy-lesson-chips">
        {lesson.concepts.slice(0, MAX_CARD_CONCEPTS).map((c) => (
          <Badge key={c} tone="accent">
            {c}
          </Badge>
        ))}
        {extra > 0 && <Badge>+{extra}</Badge>}
        {lesson.kind === "decision" && <Badge>{lesson.mode === "open" ? "Open decision" : "Decision"}</Badge>}
        {lesson.kind === "build" && <Badge>Build</Badge>}
        {lesson.staleness.stale && <Badge tone="warning">Stale</Badge>}
      </div>
      {foot && <div className="sy-lesson-repo">{foot}</div>}
    </Link>
  );
}

function ContinueBanner({ lesson }: { lesson: LessonSummary }) {
  const { quiz, exercises, review, build } = lesson.progress;
  const quizOpen = quiz.answered < quiz.total;
  const next = quizOpen ? "quiz" : build ? (build.steps < build.total ? "build" : "extend") : undefined;
  const counts = [
    build && `${build.steps} of ${build.total} steps done`,
    build && (build.extended ? "Extension passed" : "Extension to do"),
    quiz.total > 0 && `${quiz.answered} of ${quiz.total} answered`,
    exercises.total > 0 && `Rebuild ${exercises.passed} of ${exercises.total} passed`,
    review.total > 0 && (review.reviewed ? "Reviewed" : "Review pending"),
  ]
    .filter(Boolean)
    .join(" · ");
  return (
    <section className="continue panel" aria-label="Continue">
      <ProgressRing value={lesson.progress.value} size={56} stroke={5} />
      <div className="continue-text">
        <div className="overline">Continue where you left off</div>
        <div className="h-card">{lesson.title}</div>
        <div className="muted small">
          {next && `Next: ${capitalise(next)} · `}
          {counts}
        </div>
      </div>
      <Link to={`/lessons/${lesson.id}${next ? `/${next}` : ""}`} className="sy-btn sy-btn-primary">
        Continue lesson <ArrowRight size={14} strokeWidth={2} aria-hidden />
      </Link>
    </section>
  );
}

function EmptyLibrary() {
  return (
    <main className="page empty">
      <span className="logo-tile">
        <img src="/synapto-logo-lockup.png" alt="Synapto" />
      </span>
      <h1 className="h2">No lessons yet</h1>
      <p className="muted">
        After the agent builds something, run <code className="md-code">/debrief</code> in Claude Code. Facing a
        choice before building, such as which database to use? Run <code className="md-code">/decide</code>. Want
        to write the code yourself? Run <code className="md-code">/debrief build</code>. The lesson shows up here once it's published.
      </p>
    </main>
  );
}

/** The most recently opened lesson that isn't finished. */
function continueWith(lessons: LessonSummary[]): LessonSummary | undefined {
  return lessons
    .filter((l) => l.opened_at && completable(l.progress) && l.progress.value < 1)
    .sort((a, b) => b.opened_at!.localeCompare(a.opened_at!))[0];
}

/** A repo's courses, each in lesson order, then its other lessons (title null) as they came. */
function bySeries(lessons: LessonSummary[]): [string | null, LessonSummary[]][] {
  const courses = new Map<string, LessonSummary[]>();
  for (const l of lessons) if (l.series) courses.set(l.series.id, [...(courses.get(l.series.id) ?? []), l]);
  const groups: [string | null, LessonSummary[]][] = [...courses.values()].map((course) => [
    course[0].series!.title,
    course.sort((a, b) => a.series!.number - b.series!.number),
  ]);
  const others = lessons.filter((l) => !l.series);
  return others.length ? [...groups, [null, others]] : groups;
}

/** Lessons by repo; those without one ("Not yet built", key null) come last. */
function groupByRepo(lessons: LessonSummary[]): [string | null, LessonSummary[]][] {
  const groups = new Map<string | null, LessonSummary[]>();
  for (const lesson of lessons) groups.set(lesson.repo_path, [...(groups.get(lesson.repo_path) ?? []), lesson]);
  return [...groups].sort(([a], [b]) => Number(a === null) - Number(b === null));
}
