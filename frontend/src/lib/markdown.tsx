
import { Fragment, type ReactNode } from 'react';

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
const isHr = (s: string) => /^(-{3,}|\*{3,}|_{3,})$/.test(s.trim());
const isListContinuation = (raw: string) =>
  /^\s{2,}\S/.test(raw) && !/^\s*[-*]\s+/.test(raw) && !/^\s*\d+\.\s+/.test(raw);

export function Markdown({ text, className }: { text: string; className?: string }) {
  const lines = (text || '').replace(/\r\n/g, '\n').split('\n');
  const blocks: ReactNode[] = [];
  let list: { ordered: boolean; items: string[] } | null = null;
  let key = 0;

  const flushList = () => {
    if (!list) return;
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

    if (isTableRow(trimmed) && i + 1 < lines.length && isTableSeparator(lines[i + 1])) {
      flushList();
      const header = splitRow(trimmed);
      const rows: string[][] = [];
      i += 2;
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
