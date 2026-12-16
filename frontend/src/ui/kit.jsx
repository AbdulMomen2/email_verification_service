import { Check, ChevronLeft, ChevronRight, CircleAlert, Copy, X } from "lucide-react";
import { createPortal } from "react-dom";
import { createContext, useCallback, useContext, useEffect, useId, useLayoutEffect, useRef, useState } from "react";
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
      "inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-xs font-medium ring-1 ring-inset whitespace-nowrap",
      TONES[tone] || TONES.slate, className)}>
      {children}
    </span>
  );
}

const BUTTONS = {
  primary: "bg-brand-600 text-white hover:bg-brand-700",
  secondary: "border border-line bg-canvas text-ink hover:bg-raised dark:bg-panel dark:hover:bg-raised",
  ghost: "text-muted hover:bg-raised hover:text-ink",
  danger: "bg-rose-600 text-white hover:bg-rose-700",
};
const buttonClass = (variant, size, className) => cx(
  "inline-flex shrink-0 items-center justify-center gap-1.5 whitespace-nowrap rounded-lg font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-50",
  size === "sm" ? "h-8 px-2.5 text-[13px]" : "h-9 px-3.5 text-sm", BUTTONS[variant], className);

export function Button({ variant = "secondary", size = "md", busy, icon: Icon, className, children, ...props }) {
  return (
    <button type="button" {...props} disabled={busy || props.disabled} aria-busy={busy || undefined} className={buttonClass(variant, size, className)}>
      {busy ? <Spinner className="size-4" /> : Icon && <Icon className="size-4" aria-hidden="true" />}
      {children}
    </button>
  );
}

export function IconButton({ label, icon: Icon, className, ...props }) {
  return (
    <button type="button" aria-label={label} title={label} {...props}
      className={cx("inline-flex size-8 shrink-0 items-center justify-center rounded-lg text-muted transition-colors hover:bg-raised hover:text-ink disabled:opacity-50", className)}>
      <Icon className="size-4" aria-hidden="true" />
    </button>
  );
}

export function CopyButton({ value, label = "Copy" }) {
  const [done, setDone] = useState(false);
  const toast = useToast();
  async function copy(event) {
    event.stopPropagation();
    try {
      await navigator.clipboard.writeText(value);
      setDone(true);
      setTimeout(() => setDone(false), 1500);
    } catch {
      toast.error("The browser blocked copying. Select the text and copy it yourself.");
    }
  }
  return <IconButton label={done ? "Copied" : label} icon={done ? Check : Copy} onClick={copy} />;
}

export function LinkButton({ href, variant = "secondary", size = "md", icon: Icon, className, children }) {
  return <a href={href} className={buttonClass(variant, size, className)}>{Icon && <Icon className="size-4" aria-hidden="true" />}{children}</a>;
}

export function Spinner({ className = "size-5" }) {
  return (
    <svg className={cx("animate-spin text-current", className)} viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <circle cx="12" cy="12" r="10" stroke="currentColor" strokeOpacity=".25" strokeWidth="4" />
      <path d="M22 12a10 10 0 0 0-10-10" stroke="currentColor" strokeWidth="4" strokeLinecap="round" />
    </svg>
  );
}

const inputClass = "block rounded-lg border border-line bg-canvas px-3 text-sm text-ink placeholder:text-muted/70 aria-invalid:border-rose-500 disabled:opacity-60 dark:bg-panel";

export function Field({ label, hint, error, children, className }) {
  const id = useId();
  const child = typeof children === "function" ? children(id) : children;
  return (
    <div className={cx("space-y-1.5", className)}>
      {label && <label htmlFor={id} className="block text-[13px] font-medium text-ink">{label}</label>}
      {child}
      {hint && !error && <p className="text-xs text-slate-500 dark:text-slate-400">{hint}</p>}
      {error && <p role="alert" className="text-xs text-rose-600 dark:text-rose-400">{error}</p>}
    </div>
  );
}

// Full width by default; pass a width class (w-auto, w-40, max-w-xs…) to override.
const width = className => (/(^|\s)w-/.test(className || "") ? "" : "w-full");
export const Input = ({ className, ...props }) => <input {...props} className={cx(inputClass, "h-9", width(className), className)} />;
export const Textarea = ({ className, ...props }) => <textarea rows={3} {...props} className={cx(inputClass, "py-2", width(className), className)} />;
export function Select({ className, children, ...props }) {
  return <select {...props} className={cx(inputClass, "h-9 pr-8", width(className), className)}>{children}</select>;
}

export function Card({ title, subtitle, actions, children, className, padded = true }) {
  return (
    <section className={cx("min-w-0 rounded-xl border border-line bg-canvas dark:bg-panel", className)}>
      {(title || actions) && (
        <header className="flex flex-wrap items-start justify-between gap-3 border-b border-line px-5 py-3.5">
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
        <h1 className="truncate text-xl font-semibold text-ink">{title}</h1>
        {description && <p className="mt-1 max-w-2xl text-sm text-slate-500 dark:text-slate-400">{description}</p>}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </div>
  );
}

export function Stat({ label, value, hint, tone, href }) {
  const body = (
    <>
      <p className="text-[13px] text-muted">{label}</p>
      <p className={cx("mt-1 text-2xl font-semibold tabular-nums",
        tone === "green" && "text-emerald-600 dark:text-emerald-400",
        tone === "amber" && "text-amber-600 dark:text-amber-400",
        tone === "red" && "text-rose-600 dark:text-rose-400")}>
        {typeof value === "number" ? number(value) : String(value ?? "—")}
      </p>
      {hint && <p className="mt-1 text-xs text-muted">{hint}</p>}
    </>
  );
  const className = "block rounded-xl border border-line bg-canvas p-4 dark:bg-panel";
  return href ? <a href={href} className={cx(className, "transition-colors hover:bg-raised")}>{body}</a> : <div className={className}>{body}</div>;
}

export function Progress({ value, max, tone = "brand" }) {
  const width = max ? Math.min(100, (value / max) * 100) : 0;
  return (
    <div className="h-2 w-full overflow-hidden rounded-full bg-slate-100 dark:bg-slate-800" role="progressbar"
      aria-valuenow={value} aria-valuemin={0} aria-valuemax={max}>
      <div className={cx("h-full rounded-full transition-[width]",
        tone === "brand" ? "bg-brand-500" : tone === "green" ? "bg-emerald-500" : tone === "amber" ? "bg-amber-500" : "bg-rose-500")}
        style={{ width: `${width}%` }} />
    </div>
  );
}

export function Empty({ title, children, action }) {
  return (
    <div className="flex flex-col items-center px-6 py-14 text-center">
      <h3 className="text-sm font-semibold text-ink">{title}</h3>
      {children && <p className="mt-1 max-w-md text-sm text-pretty text-muted">{children}</p>}
      {action && <div className="mt-4">{action}</div>}
    </div>
  );
}

export function Loading({ label = "Loading…" }) {
  return <div className="flex items-center gap-2 px-5 py-10 text-sm text-muted" role="status"><Spinner />{label}</div>;
}

export function ErrorNote({ error, onRetry }) {
  if (!error) return null;
  return (
    <div role="alert" className="flex items-center justify-between gap-3 rounded-xl bg-rose-50 px-4 py-3 text-sm text-rose-800 ring-1 ring-rose-200 dark:bg-rose-500/10 dark:text-rose-200 dark:ring-rose-500/30">
      <span className="flex min-w-0 items-start gap-2"><CircleAlert className="mt-0.5 size-4 shrink-0" aria-hidden="true" />{error.message || String(error)}</span>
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
      className={cx("m-auto w-[calc(100%-2rem)] rounded-xl border border-line bg-canvas p-0 text-ink shadow-2xl dark:bg-panel",
        wide ? "max-w-3xl" : "max-w-lg")}>
      {open && (
        <div>
          <div className="flex items-start justify-between gap-4 border-b border-slate-100 px-6 py-4 dark:border-slate-800">
            <div>
              <h2 className="text-base font-semibold">{title}</h2>
              {description && <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">{description}</p>}
            </div>
            <IconButton label="Close" icon={X} onClick={onClose} />
          </div>
          <div className="max-h-[70vh] overflow-y-auto overscroll-contain px-6 py-5">{children}</div>
          {footer && <div className="flex flex-wrap justify-end gap-2 border-t border-slate-100 px-6 py-3 dark:border-slate-800">{footer}</div>}
        </div>
      )}
    </dialog>
  );
}

// Confirmation for destructive actions. A failure stays in the dialog so it can be retried.
export function Confirm({ open, title, children, confirmLabel = "Delete", onConfirm, onClose, danger = true }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  useEffect(() => { if (open) setError(null); }, [open]);
  async function run() {
    setBusy(true);
    setError(null);
    try {
      await onConfirm();
      onClose();
    } catch (failure) {
      setError(failure);
    } finally {
      setBusy(false);
    }
  }
  return (
    <Dialog open={open} onClose={onClose} title={title}
      footer={<><Button onClick={onClose}>Cancel</Button><Button variant={danger ? "danger" : "primary"} busy={busy} onClick={run}>{confirmLabel}</Button></>}>
      <div className="space-y-3 text-sm text-muted">{children}<ErrorNote error={error} /></div>
    </Dialog>
  );
}

export function Tabs({ tabs, active, hrefFor }) {
  return (
    <nav className="mb-5 flex gap-1 overflow-x-auto border-b border-slate-200 dark:border-slate-800" aria-label="Sections">
      {tabs.map(([key, label, count]) => (
        <a key={key} href={hrefFor(key)} aria-current={active === key ? "page" : undefined}
          className={cx("-mb-px whitespace-nowrap border-b-2 px-3 py-2 text-sm font-medium transition-colors",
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
    <div className="relative overflow-x-auto">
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
              <th key={column.key} scope="col" className={cx("whitespace-nowrap px-4 py-2.5 text-left text-xs font-medium text-muted", column.className)}>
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
                className={cx(onRowClick && "cursor-pointer", "transition-colors hover:bg-brand-50/40 dark:hover:bg-slate-800/60", selected?.has(key) && "bg-brand-50/60 dark:bg-brand-500/10")}>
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
    <nav aria-label="Pages" className="flex items-center justify-between gap-3 border-t border-line px-4 py-2 text-[13px] text-muted">
      <span className="tabular-nums">{total ? `${number(first)}–${number(Math.min(page * size, total))} of ${number(total)}` : "0 rows"}</span>
      <div className="flex items-center gap-1">
        <IconButton label="Previous page" icon={ChevronLeft} disabled={page <= 1} onClick={() => onPage(page - 1)} />
        <span className="px-1 tabular-nums">{number(page)} / {number(pages)}</span>
        <IconButton label="Next page" icon={ChevronRight} disabled={page >= pages} onClick={() => onPage(page + 1)} />
      </div>
    </nav>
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
      className={cx("flex flex-col items-center justify-center rounded-xl border-2 border-dashed px-6 py-8 text-center transition-colors",
        over ? "border-brand-400 bg-brand-50 dark:bg-brand-500/10" : "border-slate-300 dark:border-slate-700")}>
      <p className="text-sm font-medium text-slate-700 dark:text-slate-200">{file ? file.name : "Drop a file here"}</p>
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
  const push = useCallback((tone, message, action) => {
    const id = Math.random().toString(36).slice(2);
    setToasts(list => [...list, { id, tone, message, action }]);
    setTimeout(() => setToasts(list => list.filter(item => item.id !== id)), tone === "error" || action ? 8000 : 4000);
  }, []);
  const value = useRef(null);
  value.current ||= { success: (message, action) => push("success", message, action), error: (message, action) => push("error", message, action), info: (message, action) => push("info", message, action) };
  return (
    <ToastContext.Provider value={value.current}>
      {children}
      <div aria-live="polite" className="pointer-events-none fixed bottom-28 left-1/2 z-50 flex w-[min(24rem,calc(100%-2rem))] -translate-x-1/2 flex-col gap-2 lg:bottom-28">
        {toasts.map(toast => (
          <div key={toast.id} role={toast.tone === "error" ? "alert" : "status"}
            className="pointer-events-auto flex items-start gap-2.5 rounded-xl border border-line bg-canvas py-2.5 pl-3.5 pr-2 text-sm text-ink shadow-lg dark:bg-raised">
            {toast.tone === "error" ? <CircleAlert className="mt-1 size-4 shrink-0 text-rose-500" aria-hidden="true" /> : <Check className="mt-1 size-4 shrink-0 text-emerald-500" aria-hidden="true" />}
            <span className="min-w-0 flex-1 break-words py-0.5">{toast.message}</span>
            {toast.action && <a href={toast.action.href} className="shrink-0 py-0.5 font-medium text-link hover:underline">{toast.action.label}</a>}
            <IconButton label="Dismiss" icon={X} className="size-6" onClick={() => setToasts(list => list.filter(item => item.id !== toast.id))} />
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
  useEffect(() => {
    window.addEventListener("oikko:reconnected", reload);
    return () => window.removeEventListener("oikko:reconnected", reload);
  }, [reload]);
  const shouldPoll = typeof poll === "function" ? poll(state.data) : poll;
  useEffect(() => {
    if (!shouldPoll) return undefined;
    const timer = setInterval(reload, 2500);
    return () => clearInterval(timer);
  }, [shouldPoll, reload]);
  return { ...state, reload, setData: data => setState(current => ({ ...current, data })) };
}

// ----- menus, drawers and filters ---------------------------------------------

// A panel anchored to its button. It is drawn at the end of the page in a fixed position,
// so scrolling lists and tables never cut it off.
export function Popover({ trigger, label, role = "dialog", className, children }) {
  const [open, setOpen] = useState(false);
  const [place, setPlace] = useState(null);
  const anchor = useRef(null);
  const panel = useRef(null);
  const close = useCallback((refocus = false) => {
    setOpen(false);
    setPlace(null);
    if (refocus) anchor.current?.querySelector("button")?.focus();
  }, []);
  useLayoutEffect(() => {
    if (!open) return;
    const button = anchor.current.firstElementChild.getBoundingClientRect();
    const { width, height } = panel.current.getBoundingClientRect();
    const below = window.innerHeight - button.bottom - 12;
    const up = height > below && button.top > below;
    setPlace({
      left: Math.max(8, Math.min(button.right - width, window.innerWidth - width - 8)),
      maxHeight: (up ? button.top : below) - 6,
      ...(up ? { bottom: window.innerHeight - button.top + 6 } : { top: button.bottom + 6 }),
    });
  }, [open]);
  const placed = Boolean(place);
  useEffect(() => {
    if (placed) panel.current.querySelector("[role=menuitem]:not(:disabled), input, button")?.focus({ preventScroll: true });
  }, [placed]);
  useEffect(() => {
    if (!open) return undefined;
    const outside = event => { if (!panel.current?.contains(event.target) && !anchor.current?.contains(event.target)) close(); };
    const moved = event => { if (!panel.current?.contains(event.target)) close(); };
    document.addEventListener("pointerdown", outside);
    window.addEventListener("scroll", moved, true);
    const resized = () => close();
    window.addEventListener("resize", resized);
    return () => {
      document.removeEventListener("pointerdown", outside);
      window.removeEventListener("scroll", moved, true);
      window.removeEventListener("resize", resized);
    };
  }, [open, close]);
  function keys(event) {
    if (event.key === "Escape") {
      event.stopPropagation();
      event.nativeEvent.stopImmediatePropagation();
      close(true);
    }
    if (role === "menu" && event.key === "Tab") close();
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      const options = [...panel.current.querySelectorAll("[role=menuitem]:not(:disabled), input[type=checkbox], input[type=radio]")];
      if (!options.length || document.activeElement.type === "radio") return;
      event.preventDefault();
      options.at((options.indexOf(document.activeElement) + (event.key === "ArrowDown" ? 1 : -1)) % options.length)?.focus();
    }
  }
  return (
    <>
      <span ref={anchor} className="contents">{trigger({ "aria-haspopup": role, "aria-expanded": open, onClick: event => { event.stopPropagation(); event.preventDefault(); if (open) close(); else setOpen(true); } })}</span>
      {open && createPortal(
        <div ref={panel} role={role} aria-label={label} onKeyDown={keys} onClick={event => event.stopPropagation()} style={{ ...place, visibility: place ? "visible" : "hidden" }}
          className={cx("fixed z-50 overflow-y-auto overscroll-contain rounded-xl border border-line bg-canvas p-1 shadow-xl dark:bg-raised", className)}>
          {typeof children === "function" ? children(close) : children}
        </div>, document.body)}
    </>
  );
}

export function Menu({ label, icon, iconOnly, variant = "secondary", size = "sm", items, busy, className, children }) {
  return (
    <Popover role="menu" label={label} className="min-w-52" trigger={state => (children ? children(state)
      : iconOnly ? <IconButton label={label} icon={icon} className={className} {...state} />
        : <Button variant={variant} size={size} icon={icon} busy={busy} className={className} {...state}>{label}</Button>)}>
      {close => items.filter(Boolean).map(item => item.heading ? (
        <div key={item.heading} className="px-2.5 py-2 text-xs text-muted">{item.heading}{item.detail && <p className="truncate">{item.detail}</p>}</div>
      ) : item.href ? (
        <a key={item.label} role="menuitem" href={item.href} onClick={() => close()} className={MENU_ITEM}>{item.icon && <item.icon className="size-4 text-muted" aria-hidden="true" />}{item.label}</a>
      ) : (
        <button key={item.label} type="button" role="menuitem" disabled={item.disabled} onClick={() => { close(true); item.onSelect(); }}
          className={cx(MENU_ITEM, item.danger && "text-rose-600 dark:text-rose-400")}>
          {item.icon && <item.icon className="size-4 opacity-70" aria-hidden="true" />}<span className="flex-1">{item.label}</span>
          {item.count !== undefined && <span className="text-xs tabular-nums text-muted">{number(item.count)}</span>}
        </button>
      ))}
    </Popover>
  );
}
const MENU_ITEM = "flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-left text-[13px] hover:bg-raised disabled:opacity-50 dark:hover:bg-slate-700";

export function readSetting(key, fallback) {
  try { return JSON.parse(localStorage.getItem(`oikko.${key}`)) ?? fallback; } catch { return fallback; }
}
// A view preference kept in this browser.
export function useSetting(key, fallback) {
  const [value, setValue] = useState(() => readSetting(key, fallback));
  const save = useCallback(next => {
    setValue(next);
    try { localStorage.setItem(`oikko.${key}`, JSON.stringify(next)); } catch { /* storage is blocked */ }
  }, [key]);
  return [value, save];
}

// Details beside the table (the shell's #side slot), so the list stays usable while it is
// open. On smaller screens it covers the page.
export function Drawer({ label, onClose, children, footer }) {
  const panel = useRef(null);
  // The slot is in the DOM only after the shell's first render (a link to an open result).
  const [slot, setSlot] = useState(null);
  useEffect(() => { setSlot(document.getElementById("side")); }, []);
  useEffect(() => {
    if (!slot) return undefined;
    const returnTo = document.activeElement;
    panel.current?.focus();
    const close = event => { if (event.key === "Escape" && !document.querySelector("dialog[open]")) onClose(); };
    document.addEventListener("keydown", close);
    return () => {
      document.removeEventListener("keydown", close);
      if (returnTo?.isConnected) returnTo.focus();
    };
    // Focus moves only when the drawer opens, not on every render.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [slot]);
  if (!slot) return null;
  return createPortal(
    <aside ref={panel} tabIndex={-1} role="dialog" aria-label={label}
      className="fixed inset-0 z-40 flex flex-col bg-canvas outline-none sm:left-auto sm:w-[420px] sm:border-l sm:border-line sm:shadow-2xl xl:static xl:z-auto xl:shrink-0 xl:shadow-none dark:bg-panel">
      <div className="flex h-14 shrink-0 items-center justify-between gap-2 border-b border-line pl-5 pr-3">
        <h2 className="truncate text-sm font-semibold">{label}</h2>
        <IconButton label="Close" icon={X} onClick={onClose} />
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-5 py-4">{children}</div>
      {footer && <div className="flex shrink-0 flex-wrap gap-2 border-t border-line px-5 py-3">{footer}</div>}
    </aside>,
    slot,
  );
}

// A search box that keeps up with typing and updates the query once typing pauses.
export function SearchBox({ value, onChange, label, className }) {
  const [text, setText] = useState(value);
  const sent = useRef(value);
  useEffect(() => { if (value !== sent.current) { sent.current = value; setText(value); } }, [value]);
  useEffect(() => {
    if (text === sent.current) return undefined;
    const timer = setTimeout(() => { sent.current = text; onChange(text); }, 300);
    return () => clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [text]);
  return <Input type="search" aria-label={label} placeholder={`${label}…`} autoComplete="off" spellCheck={false} value={text} onChange={event => setText(event.target.value)} className={cx("h-8 text-[13px]", className)} />;
}

export function Skeleton({ rows = 8 }) {
  return (
    <div role="status" aria-label="Loading" className="divide-y divide-line">
      {Array.from({ length: rows }, (_, index) => (
        <div key={index} className="flex h-11 items-center gap-6 px-4">
          <span className="h-3 w-1/3 animate-pulse rounded bg-raised" /><span className="h-3 w-16 animate-pulse rounded bg-raised" /><span className="h-3 w-24 animate-pulse rounded bg-raised" />
        </div>
      ))}
    </div>
  );
}
