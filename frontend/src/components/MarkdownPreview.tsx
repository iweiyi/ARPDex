import type { ReactNode } from 'react';
import { useI18n } from '../i18n';

function renderInline(text: string): ReactNode[] {
  const tokens = text.split(/(\*\*[^*]+\*\*|`[^`]+`)/g);
  return tokens.map((token, index) => {
    if (token.startsWith('**') && token.endsWith('**') && token.length > 4) {
      return (
        <strong key={index} className="font-semibold text-slate-900 dark:text-slate-100">
          {token.slice(2, -2)}
        </strong>
      );
    }
    if (token.startsWith('`') && token.endsWith('`') && token.length > 2) {
      return (
        <code
          key={index}
          className="rounded-md bg-slate-100 dark:bg-slate-800 px-1.5 py-0.5 text-[0.85em] font-mono text-indigo-700 dark:text-cyan-300"
        >
          {token.slice(1, -1)}
        </code>
      );
    }
    return token;
  });
}

function splitFrontmatter(markdown: string): { frontmatter: string | null; body: string } {
  if (!markdown.startsWith('---\n')) {
    return { frontmatter: null, body: markdown };
  }
  const end = markdown.indexOf('\n---\n', 4);
  if (end === -1) {
    return { frontmatter: null, body: markdown };
  }
  return {
    frontmatter: markdown.slice(4, end),
    body: markdown.slice(end + 5),
  };
}

export function MarkdownPreview({ markdown }: { markdown: string }) {
  const { m } = useI18n();
  const { frontmatter, body } = splitFrontmatter(markdown);
  const lines = body.split(/\r?\n/);
  const blocks: ReactNode[] = [];

  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    const trimmed = line.trim();
    if (!trimmed) {
      i += 1;
      continue;
    }

    if (trimmed.startsWith('### ')) {
      blocks.push(
        <h3 key={i} className="mt-5 mb-2 text-base font-semibold text-slate-900 dark:text-slate-100">
          {renderInline(trimmed.slice(4))}
        </h3>,
      );
      i += 1;
      continue;
    }

    if (trimmed.startsWith('## ')) {
      blocks.push(
        <h2
          key={i}
          className="mt-6 mb-2.5 pb-1.5 border-b border-slate-200 dark:border-slate-800 text-lg font-semibold text-slate-900 dark:text-slate-100"
        >
          {renderInline(trimmed.slice(3))}
        </h2>,
      );
      i += 1;
      continue;
    }

    if (trimmed.startsWith('# ')) {
      blocks.push(
        <h1 key={i} className="text-xl font-bold text-slate-950 dark:text-white mb-3">
          {renderInline(trimmed.slice(2))}
        </h1>,
      );
      i += 1;
      continue;
    }

    if (trimmed.startsWith('> ')) {
      const quotes: string[] = [];
      while (i < lines.length && lines[i].trim().startsWith('> ')) {
        quotes.push(lines[i].trim().slice(2));
        i += 1;
      }
      blocks.push(
        <blockquote
          key={`q-${i}`}
          className="my-3 border-l-3 border-indigo-400 dark:border-cyan-500 bg-indigo-50/50 dark:bg-indigo-950/30 px-3.5 py-2 text-xs text-slate-600 dark:text-slate-300 rounded-r-lg"
        >
          {quotes.map((q, idx) => (
            <p key={idx}>{renderInline(q)}</p>
          ))}
        </blockquote>,
      );
      continue;
    }

    if (trimmed.startsWith('- ')) {
      const items: string[] = [];
      while (i < lines.length && lines[i].trim().startsWith('- ')) {
        items.push(lines[i].trim().slice(2));
        i += 1;
      }
      blocks.push(
        <ul key={`ul-${i}`} className="my-2.5 list-disc pl-5 space-y-1.5 text-sm text-slate-700 dark:text-slate-300">
          {items.map((item, idx) => (
            <li key={idx} className="leading-relaxed">
              {renderInline(item)}
            </li>
          ))}
        </ul>,
      );
      continue;
    }

    if (trimmed.startsWith('|') && i + 1 < lines.length && lines[i + 1].trim().startsWith('|')) {
      const headerCells = trimmed
        .split('|')
        .slice(1, -1)
        .map((c) => c.trim());
      i += 2;
      const rows: string[][] = [];
      while (i < lines.length && lines[i].trim().startsWith('|')) {
        rows.push(
          lines[i]
            .trim()
            .split('|')
            .slice(1, -1)
            .map((c) => c.trim()),
        );
        i += 1;
      }
      blocks.push(
        <div key={`tbl-${i}`} className="my-3 overflow-x-auto rounded-xl border border-slate-200 dark:border-slate-800">
          <table className="w-full text-xs text-left">
            <thead className="bg-slate-50 dark:bg-slate-800/80 text-slate-600 dark:text-slate-300">
              <tr>
                {headerCells.map((cell, idx) => (
                  <th key={idx} className="px-3 py-2 font-medium">
                    {cell}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
              {rows.map((row, rIdx) => (
                <tr key={rIdx}>
                  {row.map((cell, cIdx) => (
                    <td key={cIdx} className="px-3 py-2 text-slate-700 dark:text-slate-300 tabular-nums">
                      {renderInline(cell)}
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

    const paragraph: string[] = [];
    while (
      i < lines.length &&
      lines[i].trim() &&
      !lines[i].trim().startsWith('#') &&
      !lines[i].trim().startsWith('- ') &&
      !lines[i].trim().startsWith('> ') &&
      !lines[i].trim().startsWith('|')
    ) {
      paragraph.push(lines[i].trim());
      i += 1;
    }
    blocks.push(
      <p key={`p-${i}`} className="my-2 text-sm leading-relaxed text-slate-700 dark:text-slate-300">
        {renderInline(paragraph.join(' '))}
      </p>,
    );
  }

  return (
    <div className="space-y-1">
      {frontmatter && (
        <details className="mb-4 rounded-xl border border-slate-200 dark:border-slate-800 bg-slate-50 dark:bg-slate-950/60 px-3.5 py-2.5 text-xs">
          <summary className="cursor-pointer font-medium text-slate-500 dark:text-slate-400">
            {m.markdown.frontmatter}
          </summary>
          <pre className="mt-2 whitespace-pre-wrap font-mono text-[11px] text-slate-600 dark:text-slate-300">
            {frontmatter}
          </pre>
        </details>
      )}
      {blocks}
    </div>
  );
}
