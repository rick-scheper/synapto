// Read-only code with line numbers, and notes beside it that point at line ranges.
// It has no copy button on purpose: in a build lesson the learner types the code.

import { highlightPython } from "./highlight";
import { Markdown } from "./Markdown";

/** The longest line that still fits when the notes are beside the code. */
const MAX_BESIDE = 50;

export function CodeListing({
  code,
  file,
  notes = [],
  lessonId,
  label,
}: {
  code: string;
  /** Its extension picks the highlighting; only Python has any. */
  file: string;
  notes?: { lines: string; text: string }[];
  lessonId: string;
  label: string;
}) {
  const source = code.trimEnd();
  const lines = source.split("\n");
  const count = lines.length;
  // The learner has to type every character, so long lines get the full width and the notes go below.
  const beside = notes.length > 0 && Math.max(...lines.map((l) => l.length)) <= MAX_BESIDE;
  return (
    <div className={`listing${beside ? " notes-beside" : ""}`}>
      <div className="listing-code" role="region" aria-label={label} tabIndex={0}>
        <pre className="listing-gutter" aria-hidden>
          {Array.from({ length: count }, (_, i) => i + 1).join("\n")}
        </pre>
        <pre>
          <code>{file.endsWith(".py") ? highlightPython(source) : source}</code>
        </pre>
      </div>
      {notes.length > 0 && (
        <ol className="listing-notes">
          {notes.map((note, i) => (
            <li key={i}>
              <span className="listing-lines">
                {note.lines.includes("-") ? "Lines" : "Line"} {note.lines.replace("-", "–")}
              </span>
              <span>
                <Markdown text={note.text} lessonId={lessonId} inline />
              </span>
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}
