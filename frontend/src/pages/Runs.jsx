import { api } from "../lib/api.js";
import { Card, ErrorNote, Loading, PageHeader, useLoad } from "../ui/kit.jsx";
import { RunsTable } from "./ListDetail.jsx";

export default function Runs() {
  const { data, error, reload } = useLoad(() => api("/runs"), [], {
    poll: runs => runs?.some(run => ["QUEUED", "PROCESSING"].includes(run.state)),
  });
  return (
    <>
      <PageHeader title="Verification runs" />
      <ErrorNote error={error} onRetry={reload} />
      <Card padded={false}>{data ? <RunsTable runs={data} showList /> : <Loading />}</Card>
    </>
  );
}
