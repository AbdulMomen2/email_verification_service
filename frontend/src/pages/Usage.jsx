import { api } from "../lib/api.js";
import { number, percent } from "../lib/format.js";
import { setQuery } from "../lib/router.js";
import { Card, Empty, ErrorNote, PageHeader, Select, Skeleton, Stat, Table, useLoad } from "../ui/kit.jsx";

const KINDS = [["verifications", "Emails verified"], ["finds_attempted", "People searched"], ["finds_valid", "Valid emails found"], ["billable", "Billable results"]];

export default function Usage({ route }) {
  const days = ["7", "30", "90", "365"].includes(route.query.days) ? route.query.days : "30";
  const { data, error, reload } = useLoad(() => api("/svc/usage", { query: { days } }), [days]);
  const byDay = new Map();
  for (const entry of data?.daily || []) byDay.set(entry.day, { ...byDay.get(entry.day), day: entry.day, [entry.kind]: entry.count });
  const rows = [...byDay.values()].reverse();
  const totals = data?.totals || {};
  return (
    <>
      <PageHeader title="Usage" actions={(
        <Select aria-label="Period" value={days} onChange={event => setQuery({ days: event.target.value })} className="w-40">
          <option value="7">Last 7 days</option><option value="30">Last 30 days</option><option value="90">Last 90 days</option><option value="365">Last 12 months</option>
        </Select>
      )} />
      <ErrorNote error={error} onRetry={reload} />
      {data && (
        <div className="mb-5 grid grid-cols-2 gap-3 lg:grid-cols-4">
          {KINDS.map(([key, label]) => <Stat key={key} label={label} value={totals[key] || 0} hint={key === "finds_valid" && totals.finds_attempted ? `${percent(totals.finds_valid || 0, totals.finds_attempted, 0)} of searches` : undefined} />)}
        </div>
      )}
      {!data ? !error && <Skeleton rows={5} /> : (
        <Card padded={false}>
          <Table rowKey={row => row.day} rows={rows} empty={<Empty title="Nothing was checked in this period" />}
            columns={[
              { key: "day", label: "Day", render: row => new Date(`${row.day}T00:00`).toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric", year: "numeric" }) },
              ...KINDS.map(([key, label]) => ({ key, label, cellClassName: "tabular-nums", render: row => number(row[key] || 0) })),
            ]} />
        </Card>
      )}
    </>
  );
}
