import { ArrowDown, ArrowUp } from "lucide-react";
import { number } from "../lib/format.js";
import { cx } from "./kit.jsx";

// Dense results table: sticky header and first column, sortable headers, selection.
// The first column's cell contains the control that opens the row.
export function Grid({ label, columns, rows, rowKey, selected, onSelect, onOpen, openKey, sort, onSort }) {
  const keys = rows.map(rowKey);
  const all = keys.length > 0 && keys.every(key => selected.has(key));
  const some = !all && keys.some(key => selected.has(key));
  function toggle(key) {
    const next = new Set(selected);
    if (!next.delete(key)) next.add(key);
    onSelect(next);
  }
  return (
    <div className="min-h-0 flex-1 overflow-auto">
      <table className="w-full border-separate border-spacing-0 text-[13px]" aria-label={label}>
        <thead>
          <tr>
            <th scope="col" className={cx(HEAD, "left-0 z-20 w-11 min-w-11 pl-4 pr-0")}>
              <input type="checkbox" aria-label="Select every row on this page" checked={all} ref={node => { if (node) node.indeterminate = some; }}
                onChange={() => onSelect(new Set(all ? [] : keys))} className={BOX} />
            </th>
            {columns.map((column, index) => {
              const direction = sort === column.sort ? "ascending" : sort === `-${column.sort}` ? "descending" : undefined;
              return (
                <th key={column.key} scope="col" aria-sort={column.sort ? direction || "none" : undefined} className={cx(HEAD, index === 0 && "left-11 z-20")}>
                  {column.sort ? (
                    // Ascending, then descending, then back to the default order.
                    <button type="button" onClick={() => onSort(!direction ? column.sort : direction === "ascending" ? `-${column.sort}` : "")}
                      className="group/sort -mx-1 inline-flex max-w-56 items-center gap-1 rounded px-1 py-1 hover:text-ink">
                      <span className="truncate">{column.label}</span>
                      {direction === "descending" ? <ArrowDown className="size-3 text-ink" aria-hidden="true" /> : <ArrowUp className={cx("size-3", direction ? "text-ink" : "opacity-0 group-hover/sort:opacity-60")} aria-hidden="true" />}
                    </button>
                  ) : column.label}
                </th>
              );
            })}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, index) => {
            const key = keys[index];
            const tone = openKey === key || selected.has(key) ? "bg-raised" : "bg-canvas group-hover:bg-panel";
            return (
              <tr key={key} onClick={() => onOpen(row)} className="group cursor-pointer">
                <td className={cx(CELL, tone, "sticky left-0 z-[1] pl-4 pr-0")} onClick={event => event.stopPropagation()}>
                  <input type="checkbox" aria-label={`Select row ${index + 1}`} checked={selected.has(key)} onChange={() => toggle(key)} className={BOX} />
                </td>
                {columns.map((column, place) => <td key={column.key} className={cx(CELL, tone, place === 0 && "sm:sticky sm:left-11 sm:z-[1]", column.className)}>{column.render(row)}</td>)}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
const HEAD = "sticky top-0 z-10 h-9 whitespace-nowrap border-b border-line bg-panel px-3 text-left text-xs font-medium text-muted";
const CELL = "h-11 max-w-72 truncate border-b border-line px-3";
const BOX = "block size-4 accent-brand-600";

export function OpenCell({ onOpen, before, children }) {
  return (
    <span className="flex min-w-0 items-center gap-2">{before}
      <button type="button" onClick={event => { event.stopPropagation(); onOpen(); }} className="min-w-0 truncate text-left font-medium hover:underline">{children}</button>
    </span>
  );
}

export function StatusTabs({ counts, order, active, onChange, label }) {
  const shown = order.filter(status => counts[status] || active === status);
  const total = Object.values(counts).reduce((sum, value) => sum + value, 0);
  const tab = (key, text, count) => (
    <button key={key || "all"} type="button" aria-pressed={active === key} onClick={() => onChange(key)}
      className={cx("flex h-8 shrink-0 items-center gap-1.5 rounded-lg px-2.5 text-[13px] font-medium transition-colors", active === key ? "bg-raised text-ink" : "text-muted hover:text-ink")}>
      {text}<span className="text-xs tabular-nums text-muted">{number(count)}</span>
    </button>
  );
  return (
    <div role="group" aria-label="Filter by status" className="flex min-w-0 gap-1 overflow-x-auto">
      {tab("", "All", total)}
      {shown.map(status => tab(status, label(status), counts[status] || 0))}
    </div>
  );
}
