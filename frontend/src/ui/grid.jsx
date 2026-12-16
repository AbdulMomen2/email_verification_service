import { cx } from "./kit.jsx";

// Dense results table: sticky header, optional selection, keyboard-reachable rows.
// The first column's cell should contain the link that opens the row.
export function Grid({ label, columns, rows, rowKey, selected, onSelect, onOpen, openKey, stale }) {
  const keys = rows.map(rowKey);
  const all = keys.length > 0 && keys.every(key => selected.has(key));
  const some = !all && keys.some(key => selected.has(key));
  function toggle(key) {
    const next = new Set(selected);
    if (!next.delete(key)) next.add(key);
    onSelect(next);
  }
  return (
    <div className={cx("min-h-0 flex-1 overflow-auto", stale && "opacity-60")} aria-busy={stale || undefined}>
      <table className="w-full border-separate border-spacing-0 text-[13px]" aria-label={label}>
        <thead>
          <tr>
            <th scope="col" className={cx(HEAD, "w-11 pl-4 pr-0")}>
              <input type="checkbox" aria-label="Select every row on this page" checked={all} ref={node => { if (node) node.indeterminate = some; }}
                onChange={() => onSelect(new Set(all ? [] : keys))} className={BOX} />
            </th>
            {columns.map(column => <th key={column.key} scope="col" className={HEAD}>{column.label}</th>)}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, index) => {
            const key = keys[index];
            return (
              <tr key={key} onClick={() => onOpen(row)} className={cx("group cursor-pointer", openKey === key || selected.has(key) ? "bg-raised" : "hover:bg-panel dark:hover:bg-panel")}>
                <td className={cx(CELL, "pl-4 pr-0")} onClick={event => event.stopPropagation()}>
                  <input type="checkbox" aria-label={`Select row ${index + 1}`} checked={selected.has(key)} onChange={() => toggle(key)} className={BOX} />
                </td>
                {columns.map(column => <td key={column.key} className={cx(CELL, column.className)}>{column.render(row)}</td>)}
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

// The cell that names the row and opens its details.
export function OpenCell({ onOpen, children }) {
  return <button type="button" onClick={event => { event.stopPropagation(); onOpen(); }} className="max-w-full truncate text-left font-medium hover:underline">{children}</button>;
}

export function StatusTabs({ counts, order, active, onChange, label }) {
  const shown = order.filter(status => counts[status] || active === status);
  const total = Object.values(counts).reduce((sum, value) => sum + value, 0);
  const tab = (key, text, count) => (
    <button key={key || "all"} type="button" aria-pressed={active === key} onClick={() => onChange(key)}
      className={cx("flex h-8 shrink-0 items-center gap-1.5 rounded-lg px-2.5 text-[13px] font-medium transition-colors", active === key ? "bg-raised text-ink" : "text-muted hover:text-ink")}>
      {text}<span className="text-xs tabular-nums text-muted">{count.toLocaleString()}</span>
    </button>
  );
  return (
    <div role="group" aria-label="Filter by status" className="flex min-w-0 gap-1 overflow-x-auto">
      {tab("", "All", total)}
      {shown.map(status => tab(status, label(status), counts[status] || 0))}
    </div>
  );
}

export function Toolbar({ children }) {
  return <div className="flex flex-wrap items-center gap-2 border-b border-line px-4 py-2">{children}</div>;
}

export function SelectionBar({ count, onClear, children }) {
  if (!count) return null;
  return (
    <div className="flex flex-wrap items-center gap-2 border-b border-line bg-brand-600/10 px-4 py-2 text-[13px]">
      <span className="mr-1 font-medium tabular-nums" aria-live="polite">{count.toLocaleString()} selected</span>
      {children}
      <button type="button" onClick={onClear} className="ml-auto h-8 px-2 text-muted hover:text-ink">Clear</button>
    </div>
  );
}
