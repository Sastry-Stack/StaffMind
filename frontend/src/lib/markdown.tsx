// A tiny, safe Markdown renderer for AI-authored briefs (Ask StaffMind, Call Prep,
// the Deal Coach's read). No external dependency and no dangerouslySetInnerHTML —
// it parses a small, predictable subset into plain React nodes, so it can never
// inject markup. Supported: # / ## / ### headings, - / * and 1. lists,
// **bold** / *italic* / `code` inline, > blockquotes, GFM | tables |, and
// paragraphs. Anything it doesn't recognise renders as text.

import { Fragment, type ReactNode } from 'react';

// Inline: **bold**, *italic*, `code`. Splits on the markers, emits nodes.
function renderInline(text: string, keyBase: string): ReactNode[] {
  const nodes: ReactNode[] = [];
  const re = /(\*\*([^*]+)\*\*|\*([^*]+)\*|`([^`]+)`)/g;
  let last = 0;
  let m: RegExpExecArray | null;
  let i = 0;
  while ((m = re.exec(text)) !== null) {
    if (m.index > last) nodes.push(text.slice(last, m.index));
    if (m[2] !== undefined) {
      nodes.push(<strong key={`${keyBase}-b${i}`}>{m[2]}</strong>);
    } else if (m[3] !== undefined) {
      nodes.push(<em key={`${keyBase}-i${i}`}>{m[3]}</em>);
    } else if (m[4] !== undefined) {
      nodes.push(
        <code key={`${keyBase}-c${i}`} className="rounded bg-muted px-1 py-0.5 text-[0.85em] font-mono">
          {m[4]}
        </code>,
      );
    }
    last = re.lastIndex;
    i += 1;
  }
  if (last < text.length) nodes.push(text.slice(last));
  return nodes;
}

// Split a GFM table row `| a | b |` into trimmed cells.
function splitRow(line: string): string[] {
  return line
    .trim()
    .replace(/^\|/, '')
    .replace(/\|$/, '')
    .split('|')
    .map((c) => c.trim());
}

const isTableRow = (s: string) => /^\|.*\|$/.test(s.trim());
const isTableSeparator = (s: string) => /^\|?[\s:|-]*-[\s:|-]*\|?$/.test(s.trim()) && s.includes('-');
const isBlockquote = (s: string) => /^>\s?/.test(s.trim());
//: A thematic break (`---`, `***`, `___`). Without this it fell through to the
//: paragraph branch and the literal dashes were printed to the user — visible
//: in the AGT-14 shortfall brief, which separates every section with `---`.
//: Only consulted for a STANDALONE line, so it can't steal a `|---|---|` table
//: separator (that is matched while parsing the header row above).
const isHr = (s: string) => /^(-{3,}|\*{3,}|_{3,})$/.test(s.trim());
//: An indented, non-empty line directly under a list item is a CONTINUATION of
//: that item (CommonMark). Previously it fell to the paragraph branch, which
//: flushed the open list — so the next `1.`/`2.` opened a FRESH <ol> and the
//: AGT-14 brief rendered "1. … 1. … 1." instead of 1, 2, 3.
const isListContinuation = (raw: string) =>
  /^\s{2,}\S/.test(raw) && !/^\s*[-*]\s+/.test(raw) && !/^\s*\d+\.\s+/.test(raw);

export function Markdown({ text, className }: { text: string; className?: string }) {
  const lines = (text || '').replace(/\r\n/g, '\n').split('\n');
  const blocks: ReactNode[] = [];
  let list: { ordered: boolean; items: string[] } | null = null;
  let key = 0;

  const flushList = () => {
    if (!list) return;
    // The list marker comes from the parent <ol>/<ul> (list-decimal / list-disc).
    // Do NOT put list-disc on the <li> — it overrides the parent's decimal
    // marker, so ordered lists would render as bullets.
    const items = list.items.map((it, idx) => (
      <li key={`li-${key}-${idx}`} className="ml-1">
        {renderInline(it, `li-${key}-${idx}`)}
      </li>
    ));
    blocks.push(
      list.ordered
        ? <ol key={`ol-${key}`} className="my-1 list-decimal space-y-0.5 pl-4">{items}</ol>
        : <ul key={`ul-${key}`} className="my-1 list-disc space-y-0.5 pl-4">{items}</ul>,
    );
    key += 1;
    list = null;
  };

  let i = 0;
  while (i < lines.length) {
    const line = lines[i].trimEnd();
    const trimmed = line.trim();

    if (trimmed === '') { flushList(); i += 1; continue; }

    // Continuation BEFORE every block check: an indented line under an open
    // list item joins that item rather than ending the list.
    if (list && list.items.length > 0 && isListContinuation(line)) {
      list.items[list.items.length - 1] += ` ${trimmed}`;
      i += 1;
      continue;
    }

    if (isHr(trimmed)) {
      flushList();
      blocks.push(<hr key={`hr-${key++}`} className="my-3 border-border" />);
      i += 1;
      continue;
    }

    // GFM table: a header row immediately followed by a |---|---| separator.
    if (isTableRow(trimmed) && i + 1 < lines.length && isTableSeparator(lines[i + 1])) {
      flushList();
      const header = splitRow(trimmed);
      const rows: string[][] = [];
      i += 2; // consume header + separator
      while (i < lines.length && isTableRow(lines[i])) {
        rows.push(splitRow(lines[i]));
        i += 1;
      }
      const tKey = key++;
      blocks.push(
        <div key={`tbl-${tKey}`} className="my-2 overflow-x-auto">
          <table className="w-full border-collapse text-xs">
            <thead>
              <tr>
                {header.map((h, hi) => (
                  <th
                    key={`th-${tKey}-${hi}`}
                    className="border border-border bg-muted/50 px-2.5 py-1.5 text-left font-semibold"
                  >
                    {renderInline(h, `th-${tKey}-${hi}`)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((r, ri) => (
                <tr key={`tr-${tKey}-${ri}`} className="even:bg-muted/20">
                  {header.map((_, ci) => (
                    <td key={`td-${tKey}-${ri}-${ci}`} className="border border-border px-2.5 py-1.5 align-top tabular-nums">
                      {renderInline(r[ci] ?? '', `td-${tKey}-${ri}-${ci}`)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>,
      );
      continue;
    }

    // Blockquote: one or more consecutive `>` lines.
    if (isBlockquote(trimmed)) {
      flushList();
      const quote: string[] = [];
      while (i < lines.length && isBlockquote(lines[i])) {
        quote.push(lines[i].trim().replace(/^>\s?/, ''));
        i += 1;
      }
      const qKey = key++;
      blocks.push(
        <blockquote
          key={`bq-${qKey}`}
          className="my-1.5 border-l-2 border-primary/40 pl-3 text-muted-foreground"
        >
          {quote.map((q, qi) => (
            <p key={`bq-${qKey}-${qi}`} className={q === '' ? 'h-2' : 'leading-relaxed'}>
              {renderInline(q, `bq-${qKey}-${qi}`)}
            </p>
          ))}
        </blockquote>,
      );
      continue;
    }

    const heading = /^(#{1,3})\s+(.*)$/.exec(trimmed);
    if (heading) {
      flushList();
      const level = heading[1].length;
      const cls = level === 1
        ? 'mt-2 mb-1 text-sm font-semibold'
        : level === 2
          ? 'mt-2 mb-0.5 text-sm font-semibold'
          : 'mt-1 text-xs font-semibold uppercase tracking-wide text-muted-foreground';
      blocks.push(<p key={`h-${key++}`} className={cls}>{renderInline(heading[2], `h-${key}`)}</p>);
      i += 1;
      continue;
    }

    const bullet = /^[-*]\s+(.*)$/.exec(trimmed);
    if (bullet) {
      if (!list || list.ordered) { flushList(); list = { ordered: false, items: [] }; }
      list.items.push(bullet[1]);
      i += 1;
      continue;
    }
    const numbered = /^\d+\.\s+(.*)$/.exec(trimmed);
    if (numbered) {
      if (!list || !list.ordered) { flushList(); list = { ordered: true, items: [] }; }
      list.items.push(numbered[1]);
      i += 1;
      continue;
    }

    flushList();
    blocks.push(
      <p key={`p-${key++}`} className="my-1 leading-relaxed">
        {renderInline(trimmed, `p-${key}`)}
      </p>,
    );
    i += 1;
  }
  flushList();

  return <div className={className}>{blocks.map((b, i2) => <Fragment key={i2}>{b}</Fragment>)}</div>;
}
