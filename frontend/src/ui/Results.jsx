import { Columns3, ListFilter, X } from "lucide-react";
import { useEffect, useState } from "react";
import { api } from "../lib/api.js";
import { number } from "../lib/format.js";
import { setQuery } from "../lib/router.js";
import { providerLabel, STATUS_ORDER, statusMeta } from "../lib/verdict.js";
import { Grid, StatusTabs } from "./grid.jsx";
import { Button, cx, Empty, ErrorNote, Pagination, Popover, SearchBox, Skeleton, useLoad, useSetting } from "./kit.jsx";

const DAYS = { 1: "Last 24 hours", 7: "Last 7 days", 30: "Last 30 days" };
const NAMES = { status: "Status", provider: "Provider", gateway: "Security gateway", days: "Checked" };
const valueLabel = (name, value) => (name === "status" ? statusMeta(value).label : name === "days" ? DAYS[value] || `Last ${value} days` : value === "none" ? (name === "gateway" ? "No gateway" : "No mail server") : providerLabel(value));
const split = value => (value ? value.split(",") : []);

// Filters, sort, page and selection of one results table. Everything except the selection
// lives in the URL.
export function useResults(route, { path, facets, extra = {}, size, deps = [] }) {
  const { status = "", provider = "", gateway = "", days = "", q = "", sort = "" } = route.query;
  const filters = { status, provider, gateway, days, q };
  const page = Math.max(1, Number(route.query.page) || 1);
  const view = JSON.stringify([path, extra, filters]);
  const list = useLoad(() => api(path, { query: { ...extra, ...filters, sort, offset: (page - 1) * size, limit: size } }), [view, sort, page, ...deps]);
  const counts = useLoad(() => api(facets, { query: { ...extra, ...filters } }), [view, ...deps]);
  const [selected, setSelected] = useState(new Set());
  const [everything, setEverything] = useState(false);
  const rows = list.data?.rows || list.data?.lookups || [];
  const total = list.data?.total || 0;
  useEffect(() => { setSelected(new Set()); setEverything(false); }, [view, sort, page]);
  // Removing the last rows of the last page must not leave an empty page behind.
  useEffect(() => {
    if (list.data && !list.loading && page > 1 && !rows.length) setQuery({ page: Math.max(1, Math.ceil(total / size)) });
  }, [list.data, list.loading, page, rows.length, total, size]);
  const given = Object.fromEntries(Object.entries(filters).filter(([, value]) => value));
  return {
    list, rows, total, page, size, sort, filters, given, facets: counts.data || { status: {}, provider: {}, gateway: {} },
    selected, everything, count: everything ? total : selected.size,
    // What an action applies to, as the API expects it.
    matching: { ...given, ...(days && { days: Number(days) }) },
    select: keys => { setEverything(false); setSelected(keys); },
    selectEverything: () => setEverything(true),
    clear: () => { setEverything(false); setSelected(new Set()); },
    reload: () => { list.reload(); counts.reload(); },
    filter: patch => setQuery({ ...patch, page: "", open: "" }),
    clearFilters: () => setQuery({ status: "", provider: "", gateway: "", days: "", q: "", page: "", open: "" }),
  };
}

function FilterGroup({ name, counts, chosen, onChange }) {
  const values = Object.keys(counts).concat(chosen.filter(value => !(value in counts)));
  const ordered = name === "status" ? STATUS_ORDER.filter(value => values.includes(value)) : values.sort((a, b) => (counts[b] || 0) - (counts[a] || 0));
  if (!ordered.length) return null;
  return (
    <fieldset className="border-t border-line px-1.5 py-2 first:border-t-0">
      <legend className="float-left mb-1 w-full px-1 text-xs font-medium text-muted">{NAMES[name]}</legend>
      <div className="clear-both">
        {ordered.map(value => (
          <label key={value} className="flex cursor-pointer items-center gap-2.5 rounded-lg px-1 py-1.5 text-[13px] hover:bg-raised dark:hover:bg-slate-700">
            <input type="checkbox" className="size-4 accent-brand-600" checked={chosen.includes(value)} onChange={() => onChange(chosen.includes(value) ? chosen.filter(item => item !== value) : [...chosen, value])} />
            <span className="flex-1 truncate">{valueLabel(name, value)}</span><span className="text-xs tabular-nums text-muted">{number(counts[value] || 0)}</span>
          </label>
        ))}
      </div>
    </fieldset>
  );
}

function FilterMenu({ view }) {
  const active = ["status", "provider", "gateway", "days"].filter(name => view.filters[name]).length;
  return (
    <Popover label="Filter results" className="w-64" trigger={state => <Button size="sm" icon={ListFilter} {...state}>Filter{active > 0 && <span className="rounded bg-brand-600 px-1.5 text-xs text-white">{active}</span>}</Button>}>
      {["status", "provider", "gateway"].map(name => <FilterGroup key={name} name={name} counts={view.facets[name]} chosen={split(view.filters[name])} onChange={values => view.filter({ [name]: values.join() })} />)}
      <fieldset className="border-t border-line px-1.5 py-2">
        <legend className="float-left mb-1 w-full px-1 text-xs font-medium text-muted">Checked</legend>
        <div className="clear-both">
          {[["", "Any time"], ...Object.entries(DAYS)].map(([value, label]) => (
            <label key={value} className="flex cursor-pointer items-center gap-2.5 rounded-lg px-1 py-1.5 text-[13px] hover:bg-raised dark:hover:bg-slate-700">
              <input type="radio" name="checked-within" className="size-4 accent-brand-600" checked={view.filters.days === value} onChange={() => view.filter({ days: value })} />{label}
            </label>
          ))}
        </div>
      </fieldset>
    </Popover>
  );
}

function ColumnMenu({ columns, hidden, onChange }) {
  return (
    <Popover label="Columns" className="w-56" trigger={state => <Button size="sm" icon={Columns3} {...state}><span className="sr-only sm:not-sr-only">Columns</span></Button>}>
      {columns.map(column => (
        <label key={column.key} className={cx("flex items-center gap-2.5 rounded-lg px-2 py-1.5 text-[13px]", column.fixed ? "opacity-50" : "cursor-pointer hover:bg-raised dark:hover:bg-slate-700")}>
          <input type="checkbox" className="size-4 accent-brand-600" disabled={column.fixed} checked={!hidden.includes(column.key)} onChange={() => onChange(hidden.includes(column.key) ? hidden.filter(key => key !== column.key) : [...hidden, column.key])} />
          <span className="truncate">{column.label}</span>
        </label>
      ))}
    </Popover>
  );
}

// `actions` are the buttons for the current selection; `tools` sit at the right of the toolbar.
export function Results({ view, name, label, searchLabel, columns, rowKey, openKey, onOpen, actions, tools, empty, children }) {
  const [hidden, setHidden] = useSetting(`columns.${name}`, columns.filter(column => column.optional).map(column => column.key));
  const shown = columns.filter(column => column.fixed || !hidden.includes(column.key));
  const { list, rows, total, filters, selected } = view;
  const chips = ["status", "provider", "gateway", "days"].flatMap(key => split(filters[key]).map(value => [key, value]));
  const single = split(filters.status).length < 2;
  const pageFull = rows.length > 0 && rows.every(row => selected.has(rowKey(row)));
  return (
    <>
      <div className="flex flex-wrap items-center gap-2 border-b border-line px-4 py-2">
        <StatusTabs counts={view.facets.status} order={STATUS_ORDER} active={single ? filters.status : null} label={value => statusMeta(value).label} onChange={value => view.filter({ status: value })} />
        <div className="ml-auto flex flex-wrap items-center gap-2">
          <SearchBox label={searchLabel} value={filters.q} onChange={value => view.filter({ q: value })} className="w-40" />
          <FilterMenu view={view} /><ColumnMenu columns={columns} hidden={hidden} onChange={setHidden} />{tools}
        </div>
      </div>
      {(chips.length > 1 || (chips.length === 1 && chips[0][0] !== "status")) && (
        <div className="flex flex-wrap items-center gap-1.5 border-b border-line px-4 py-2">
          {chips.map(([key, value]) => (
            <button key={`${key}-${value}`} type="button" aria-label={`Remove filter ${NAMES[key]}: ${valueLabel(key, value)}`} onClick={() => view.filter({ [key]: split(filters[key]).filter(item => item !== value).join() })}
              className="inline-flex h-7 items-center gap-1.5 rounded-lg border border-line px-2 text-xs hover:bg-raised"><span className="text-muted">{NAMES[key]}</span>{valueLabel(key, value)}<X className="size-3 text-muted" aria-hidden="true" /></button>
          ))}
          <button type="button" onClick={view.clearFilters} className="h-7 px-1.5 text-xs text-muted hover:text-ink">Clear all</button>
        </div>
      )}
      {children}
      {list.error && <div className="p-3"><ErrorNote error={list.error} onRetry={view.reload} /></div>}
      {!list.data ? <div className="flex-1">{!list.error && <Skeleton />}</div> : rows.length ? (
        <Grid label={label} columns={shown} rows={rows} rowKey={rowKey} selected={view.everything ? new Set(rows.map(rowKey)) : selected} onSelect={view.select}
          onOpen={onOpen} openKey={openKey} sort={view.sort} onSort={sort => setQuery({ sort, page: "" })} />
      ) : (
        <div className="flex-1">{Object.keys(view.given).length ? <Empty title="No results match" action={<Button size="sm" onClick={view.clearFilters}>Clear filters</Button>} /> : empty}</div>
      )}
      <Pagination page={view.page} size={view.size} total={total} onPage={value => setQuery({ page: value === 1 ? "" : value, open: "" })} />
      {view.count > 0 && (
        <div role="region" aria-label="Selection" className="pointer-events-none absolute inset-x-0 bottom-14 z-20 flex justify-center px-3">
          <div className="pointer-events-auto flex max-w-full flex-wrap items-center gap-2 rounded-xl border border-line bg-canvas px-3 py-2 text-[13px] shadow-xl dark:bg-raised">
            <span className="font-medium tabular-nums" aria-live="polite">{number(view.count)} selected</span>
            {pageFull && !view.everything && total > rows.length && <button type="button" onClick={view.selectEverything} className="font-medium text-link hover:underline">Select all {number(total)}</button>}
            <button type="button" onClick={view.clear} className="text-muted hover:text-ink">Clear</button>
            {actions}
          </div>
        </div>
      )}
    </>
  );
}
