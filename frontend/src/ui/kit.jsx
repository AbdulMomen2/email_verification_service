import { JellyBlobMascot } from "feral-blob";
import { createContext, useCallback, useContext, useEffect, useId, useRef, useState } from "react";
import { TextMorph } from "torph/react";
import { number } from "../lib/format.js";

export const cx = (...parts) => parts.filter(Boolean).join(" ");

const TONES = {
  green: "bg-emerald-50 text-emerald-700 ring-emerald-600/20 dark:bg-emerald-500/10 dark:text-emerald-300",
  amber: "bg-amber-50 text-amber-800 ring-amber-600/20 dark:bg-amber-500/10 dark:text-amber-300",
  red: "bg-rose-50 text-rose-700 ring-rose-600/20 dark:bg-rose-500/10 dark:text-rose-300",
  blue: "bg-sky-50 text-sky-700 ring-sky-600/20 dark:bg-sky-500/10 dark:text-sky-300",
  violet: "bg-brand-50 text-brand-700 ring-brand-600/20 dark:bg-brand-500/15 dark:text-brand-200",
  slate: "bg-slate-100 text-slate-600 ring-slate-500/20 dark:bg-slate-500/15 dark:text-slate-300",
};

export function Badge({ tone = "slate", children, title, className }) {
  return (
    <span title={title} className={cx(
      "inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium ring-1 ring-inset whitespace-nowrap",
      TONES[tone] || TONES.slate, className)}>
      {children}
    </span>
  );
}

const BUTTONS = {
  primary: "bg-brand-600 text-white shadow-sm hover:bg-brand-700 disabled:bg-brand-300 dark:disabled:bg-brand-900",
  secondary: "bg-white text-slate-800 ring-1 ring-inset ring-slate-300 hover:bg-slate-50 dark:bg-slate-900 dark:text-slate-100 dark:ring-slate-700 dark:hover:bg-slate-800",
  ghost: "text-slate-600 hover:bg-slate-100 hover:text-slate-900 dark:text-slate-300 dark:hover:bg-slate-800 dark:hover:text-white",
  danger: "bg-rose-600 text-white shadow-sm hover:bg-rose-700 disabled:bg-rose-300",
};

export function Button({ variant = "secondary", size = "md", busy, className, children, ...props }) {
  return (
    <button
      type="button"
      {...props}
      disabled={busy || props.disabled}
      className={cx(
        "inline-flex items-center justify-center gap-2 rounded-lg font-medium transition disabled:cursor-not-allowed disabled:opacity-70",
        size === "sm" ? "px-2.5 py-1.5 text-xs" : "px-3.5 py-2 text-sm",
        BUTTONS[variant], className)}
    >
      {busy && <Spinner className="size-4" />}
      {children}
    </button>
  );
}

export function LinkButton({ href, variant = "secondary", className, children }) {
  return (
    <a href={href} className={cx(
      "inline-flex items-center justify-center gap-2 rounded-lg px-3.5 py-2 text-sm font-medium transition",
      BUTTONS[variant], className)}>{children}</a>
  );
}

export function Spinner({ className = "size-5" }) {
  return (
    <svg className={cx("animate-spin text-current", className)} viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <circle cx="12" cy="12" r="10" stroke="currentColor" strokeOpacity=".25" strokeWidth="4" />
      <path d="M22 12a10 10 0 0 0-10-10" stroke="currentColor" strokeWidth="4" strokeLinecap="round" />
    </svg>
  );
}

const inputClass = "block rounded-lg border-0 bg-white px-3 py-2 text-sm text-slate-900 shadow-sm ring-1 ring-inset ring-slate-300 placeholder:text-slate-400 focus:ring-2 focus:ring-brand-500 dark:bg-slate-900 dark:text-slate-100 dark:ring-slate-700";

export function Field({ label, hint, error, children, className }) {
  const id = useId();
  const child = typeof children === "function" ? children(id) : children;
  return (
    <div className={cx("space-y-1.5", className)}>
      {label && <label htmlFor={id} className="block text-sm font-medium text-slate-700 dark:text-slate-200">{label}</label>}
      {child}
      {hint && !error && <p className="text-xs text-slate-500 dark:text-slate-400">{hint}</p>}
      {error && <p className="text-xs text-rose-600 dark:text-rose-400">{error}</p>}
    </div>
  );
}

// Full width by default; pass a width class (w-auto, w-40, max-w-xs…) to override.
const width = className => (/(^|\s)w-/.test(className || "") ? "" : "w-full");
export const Input = ({ className, ...props }) => <input {...props} className={cx(inputClass, width(className), className)} />;
export const Textarea = ({ className, ...props }) => <textarea rows={3} {...props} className={cx(inputClass, width(className), className)} />;
export function Select({ className, children, ...props }) {
  return <select {...props} className={cx(inputClass, "pr-8", width(className), className)}>{children}</select>;
}

export function Card({ title, subtitle, actions, children, className, padded = true }) {
  return (
    <section className={cx("min-w-0 rounded-2xl bg-white shadow-sm ring-1 ring-slate-200 dark:bg-slate-900 dark:ring-slate-800", className)}>
      {(title || actions) && (
        <header className="flex flex-wrap items-start justify-between gap-3 border-b border-slate-100 px-5 py-4 dark:border-slate-800">
          <div>
            <h2 className="text-sm font-semibold text-slate-900 dark:text-white">{title}</h2>
            {subtitle && <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">{subtitle}</p>}
          </div>
          {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
        </header>
      )}
      <div className={padded ? "p-5" : ""}>{children}</div>
    </section>
  );
}

export function PageHeader({ title, description, actions, back }) {
  return (
    <div className="mb-6 flex flex-wrap items-end justify-between gap-4">
      <div className="min-w-0">
        {back && <a href={back.href} className="mb-1 inline-block text-xs font-medium text-brand-600 hover:underline dark:text-brand-300">← {back.label}</a>}
        <h1 className="truncate font-display text-2xl font-semibold tracking-tight text-slate-900 dark:text-white">{title}</h1>
        {description && <p className="mt-1 max-w-2xl text-sm text-slate-500 dark:text-slate-400">{description}</p>}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </div>
  );
}

// Animated counter using Torph text morphing.
export function Stat({ label, value, hint, tone, href }) {
  const body = (
    <>
      <p className="text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400">{label}</p>
      <TextMorph as="p" className={cx("mt-1 text-2xl font-semibold tabular-nums",
        tone === "green" && "text-emerald-600 dark:text-emerald-400",
        tone === "amber" && "text-amber-600 dark:text-amber-400",
        tone === "red" && "text-rose-600 dark:text-rose-400")}>
        {typeof value === "number" ? number(value) : String(value ?? "—")}
      </TextMorph>
      {hint && <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">{hint}</p>}
    </>
  );
  const className = "block rounded-2xl bg-white p-4 shadow-sm ring-1 ring-slate-200 dark:bg-slate-900 dark:ring-slate-800";
  return href ? <a href={href} className={cx(className, "transition hover:ring-brand-300")}>{body}</a> : <div className={className}>{body}</div>;
}

export function Progress({ value, max, tone = "brand" }) {
  const width = max ? Math.min(100, (value / max) * 100) : 0;
  return (
    <div className="h-2 w-full overflow-hidden rounded-full bg-slate-100 dark:bg-slate-800" role="progressbar"
      aria-valuenow={value} aria-valuemin={0} aria-valuemax={max}>
      <div className={cx("h-full rounded-full transition-all",
        tone === "brand" ? "bg-brand-500" : tone === "green" ? "bg-emerald-500" : tone === "amber" ? "bg-amber-500" : "bg-rose-500")}
        style={{ width: `${width}%` }} />
    </div>
  );
}

export function Empty({ title, children, action, mood = "curious" }) {
  return (
    <div className="flex flex-col items-center px-6 py-12 text-center">
      <div className="size-28"><JellyBlobMascot mood={mood} eyeStyle="v2" /></div>
      <h3 className="mt-2 text-base font-semibold text-slate-900 dark:text-white">{title}</h3>
      {children && <p className="mt-1 max-w-md text-sm text-slate-500 dark:text-slate-400">{children}</p>}
      {action && <div className="mt-4">{action}</div>}
    </div>
  );
}

export function Loading({ label = "Loading…" }) {
  return <div className="flex items-center gap-2 px-5 py-10 text-sm text-slate-500"><Spinner />{label}</div>;
}

export function ErrorNote({ error, onRetry }) {
  if (!error) return null;
  return (
    <div role="alert" className="flex items-center justify-between gap-3 rounded-xl bg-rose-50 px-4 py-3 text-sm text-rose-800 ring-1 ring-rose-200 dark:bg-rose-500/10 dark:text-rose-200 dark:ring-rose-500/30">
      <span>{error.message || String(error)}</span>
      {onRetry && <Button size="sm" onClick={onRetry}>Try again</Button>}
    </div>
  );
}

export function Notice({ tone = "blue", title, children, action }) {
  const tones = {
    blue: "bg-sky-50 text-sky-900 ring-sky-200 dark:bg-sky-500/10 dark:text-sky-100 dark:ring-sky-500/30",
    amber: "bg-amber-50 text-amber-900 ring-amber-200 dark:bg-amber-500/10 dark:text-amber-100 dark:ring-amber-500/30",
    green: "bg-emerald-50 text-emerald-900 ring-emerald-200 dark:bg-emerald-500/10 dark:text-emerald-100 dark:ring-emerald-500/30",
    red: "bg-rose-50 text-rose-900 ring-rose-200 dark:bg-rose-500/10 dark:text-rose-100 dark:ring-rose-500/30",
  };
  return (
    <div className={cx("flex flex-wrap items-start justify-between gap-3 rounded-xl px-4 py-3 text-sm ring-1", tones[tone])}>
      <div>{title && <p className="font-semibold">{title}</p>}<div className={title ? "mt-0.5 opacity-90" : ""}>{children}</div></div>
      {action}
    </div>
  );
}

export function Dialog({ open, onClose, title, description, children, footer, wide }) {
  const ref = useRef(null);
  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    if (open && !dialog.open) dialog.showModal();
    if (!open && dialog.open) dialog.close();
  }, [open]);
  return (
    <dialog ref={ref} onClose={onClose} onCancel={event => { event.preventDefault(); onClose(); }}
      className={cx("m-auto w-[calc(100%-2rem)] rounded-2xl bg-white p-0 text-slate-900 shadow-2xl ring-1 ring-slate-200 dark:bg-slate-900 dark:text-slate-100 dark:ring-slate-800",
        wide ? "max-w-3xl" : "max-w-lg")}>
      {open && (
        <div>
          <div className="flex items-start justify-between gap-4 border-b border-slate-100 px-6 py-4 dark:border-slate-800">
            <div>
              <h2 className="text-base font-semibold">{title}</h2>
              {description && <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">{description}</p>}
            </div>
            <button type="button" onClick={onClose} aria-label="Close" className="rounded-md p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700 dark:hover:bg-slate-800">✕</button>
          </div>
          <div className="max-h-[70vh] overflow-y-auto px-6 py-5">{children}</div>
          {footer && <div className="flex flex-wrap justify-end gap-2 border-t border-slate-100 bg-slate-50 px-6 py-3 dark:border-slate-800 dark:bg-slate-950/40">{footer}</div>}
        </div>
      )}
    </dialog>
  );
}

// Confirmation for destructive actions; the blob looks worried.
export function Confirm({ open, title, children, confirmLabel = "Delete", onConfirm, onClose, danger = true }) {
  const [busy, setBusy] = useState(false);
  const toast = useToast();
  async function run() {
    setBusy(true);
    try {
      await onConfirm();
      onClose();
    } catch (error) {
      toast.error(error.message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <Dialog open={open} onClose={onClose} title={title}
      footer={<><Button onClick={onClose}>Keep it</Button><Button variant={danger ? "danger" : "primary"} busy={busy} onClick={run}>{confirmLabel}</Button></>}>
      <div className="flex items-center gap-4">
        <div className="size-20 shrink-0"><JellyBlobMascot mood={danger ? "sad" : "hmm"} eyeStyle="v2" /></div>
        <div className="text-sm text-slate-600 dark:text-slate-300">{children}</div>
      </div>
    </Dialog>
  );
}

export function Tabs({ tabs, active, hrefFor }) {
  return (
    <nav className="mb-5 flex gap-1 overflow-x-auto border-b border-slate-200 dark:border-slate-800" aria-label="Sections">
      {tabs.map(([key, label, count]) => (
        <a key={key} href={hrefFor(key)} aria-current={active === key ? "page" : undefined}
          className={cx("-mb-px whitespace-nowrap border-b-2 px-3 py-2 text-sm font-medium transition",
            active === key ? "border-brand-600 text-brand-700 dark:text-brand-300" : "border-transparent text-slate-500 hover:text-slate-800 dark:hover:text-slate-200")}>
          {label}{count !== undefined && <span className="ml-1.5 rounded-full bg-slate-100 px-1.5 py-0.5 text-xs text-slate-600 dark:bg-slate-800 dark:text-slate-300">{number(count)}</span>}
        </a>
      ))}
    </nav>
  );
}

export function Table({ columns, rows, rowKey, empty, onRowClick, selectable, selected, onSelect }) {
  const all = rows.length > 0 && rows.every(row => selected?.has(rowKey(row)));
  return (
    <div className="overflow-x-auto">
      <table className="min-w-full divide-y divide-slate-200 text-sm dark:divide-slate-800">
        <thead className="bg-slate-50 dark:bg-slate-950/40">
          <tr>
            {selectable && (
              <th className="w-10 px-4 py-2.5">
                <input type="checkbox" aria-label="Select all on this page" checked={all}
                  onChange={() => onSelect(all ? new Set() : new Set(rows.map(rowKey)))}
                  className="size-4 rounded border-slate-300 text-brand-600" />
              </th>
            )}
            {columns.map(column => (
              <th key={column.key} scope="col" className={cx("whitespace-nowrap px-4 py-2.5 text-left text-xs font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400", column.className)}>
                {column.label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100 bg-white dark:divide-slate-800 dark:bg-slate-900">
          {rows.map(row => {
            const key = rowKey(row);
            return (
              <tr key={key} onClick={onRowClick ? () => onRowClick(row) : undefined}
                className={cx(onRowClick && "cursor-pointer", "transition hover:bg-brand-50/40 dark:hover:bg-slate-800/60", selected?.has(key) && "bg-brand-50/60 dark:bg-brand-500/10")}>
                {selectable && (
                  <td className="px-4 py-2.5" onClick={event => event.stopPropagation()}>
                    <input type="checkbox" aria-label="Select row" checked={selected.has(key)}
                      onChange={() => {
                        const next = new Set(selected);
                        if (next.has(key)) next.delete(key); else next.add(key);
                        onSelect(next);
                      }}
                      className="size-4 rounded border-slate-300 text-brand-600" />
                  </td>
                )}
                {columns.map(column => (
                  <td key={column.key} className={cx("px-4 py-2.5 align-top text-slate-700 dark:text-slate-200", column.cellClassName)}>
                    {column.render ? column.render(row) : row[column.key]}
                  </td>
                ))}
              </tr>
            );
          })}
        </tbody>
      </table>
      {rows.length === 0 && empty}
    </div>
  );
}

export function Pagination({ page, size, total, onPage }) {
  const pages = Math.max(1, Math.ceil(total / size));
  const first = total ? (page - 1) * size + 1 : 0;
  return (
    <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-100 px-4 py-3 text-sm text-slate-500 dark:border-slate-800">
      <span>{number(first)}–{number(Math.min(page * size, total))} of {number(total)}</span>
      <div className="flex items-center gap-2">
        <Button size="sm" disabled={page <= 1} onClick={() => onPage(page - 1)}>Previous</Button>
        <span className="tabular-nums">Page {number(page)} / {number(pages)}</span>
        <Button size="sm" disabled={page >= pages} onClick={() => onPage(page + 1)}>Next</Button>
      </div>
    </div>
  );
}

export function FilePicker({ accept = ".csv,text/csv", onFile, file, hint }) {
  const [over, setOver] = useState(false);
  const input = useRef(null);
  return (
    <div
      onDragOver={event => { event.preventDefault(); setOver(true); }}
      onDragLeave={() => setOver(false)}
      onDrop={event => { event.preventDefault(); setOver(false); const dropped = event.dataTransfer.files?.[0]; if (dropped) onFile(dropped); }}
      className={cx("flex flex-col items-center justify-center rounded-xl border-2 border-dashed px-6 py-8 text-center transition",
        over ? "border-brand-400 bg-brand-50 dark:bg-brand-500/10" : "border-slate-300 dark:border-slate-700")}>
      <p className="text-sm font-medium text-slate-700 dark:text-slate-200">{file ? file.name : "Drop a CSV file here"}</p>
      <p className="mt-1 text-xs text-slate-500">{file ? `${(file.size / 1024 / 1024).toFixed(2)} MB` : hint || "UTF-8 CSV with a header row"}</p>
      <Button size="sm" className="mt-3" onClick={() => input.current?.click()}>{file ? "Choose another file" : "Browse files"}</Button>
      <input ref={input} type="file" accept={accept} className="sr-only" onChange={event => { const chosen = event.target.files?.[0]; if (chosen) onFile(chosen); event.target.value = ""; }} />
    </div>
  );
}

export function KeyValue({ items }) {
  return (
    <dl className="grid grid-cols-1 gap-x-6 gap-y-3 sm:grid-cols-2">
      {items.filter(Boolean).map(([label, value]) => (
        <div key={label}>
          <dt className="text-xs font-medium text-slate-500 dark:text-slate-400">{label}</dt>
          <dd className="mt-0.5 break-words text-sm text-slate-900 dark:text-slate-100">{value ?? "—"}</dd>
        </div>
      ))}
    </dl>
  );
}

// ----- toasts -----------------------------------------------------------------

const ToastContext = createContext(null);

export function ToastProvider({ children }) {
  const [toasts, setToasts] = useState([]);
  const push = useCallback((tone, message) => {
    const id = Math.random().toString(36).slice(2);
    setToasts(list => [...list, { id, tone, message }]);
    setTimeout(() => setToasts(list => list.filter(item => item.id !== id)), tone === "error" ? 7000 : 4000);
  }, []);
  const value = useRef(null);
  value.current ||= { success: message => push("success", message), error: message => push("error", message), info: message => push("info", message) };
  return (
    <ToastContext.Provider value={value.current}>
      {children}
      <div aria-live="polite" className="fixed bottom-4 right-4 z-50 flex w-[min(24rem,calc(100%-2rem))] flex-col gap-2">
        {toasts.map(toast => (
          <div key={toast.id} role={toast.tone === "error" ? "alert" : "status"}
            className={cx("rounded-xl px-4 py-3 text-sm shadow-lg ring-1",
              toast.tone === "error" ? "bg-rose-600 text-white ring-rose-700" : toast.tone === "success" ? "bg-slate-900 text-white ring-slate-800 dark:bg-white dark:text-slate-900" : "bg-white text-slate-800 ring-slate-200 dark:bg-slate-800 dark:text-slate-100 dark:ring-slate-700")}>
            {toast.tone === "success" && "✓ "}{toast.message}
          </div>
        ))}
      </div>
    </ToastContext.Provider>
  );
}

export const useToast = () => useContext(ToastContext);

// ----- data loading -----------------------------------------------------------

export function useLoad(loader, deps, { poll } = {}) {
  const [state, setState] = useState({ data: null, error: null, loading: true });
  const [tick, setTick] = useState(0);
  const reload = useCallback(() => setTick(value => value + 1), []);
  useEffect(() => {
    let active = true;
    setState(current => ({ ...current, loading: true }));
    loader().then(
      data => active && setState({ data, error: null, loading: false }),
      error => active && setState(current => ({ data: current.data, error, loading: false })),
    );
    return () => { active = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, tick]);
  const shouldPoll = typeof poll === "function" ? poll(state.data) : poll;
  useEffect(() => {
    if (!shouldPoll) return undefined;
    const timer = setInterval(reload, 2500);
    return () => clearInterval(timer);
  }, [shouldPoll, reload]);
  return { ...state, reload, setData: data => setState(current => ({ ...current, data })) };
}
