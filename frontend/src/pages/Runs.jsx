import { api } from "../lib/api.js";
import { Card, ErrorNote, Loading, PageHeader, useLoad } from "../ui/kit.jsx";
import { RunsTable } from "./ListDetail.jsx";

export default function Runs() {
  const { data, error, reload } = useLoad(() => api("/runs"), [], {
    poll: runs => runs?.some(run => ["QUEUED", "PROCESSING"].includes(run.state)),
  });
  return (
    <>
      <PageHeader title="Verification runs" description="Every run is kept until you delete it, so you can compare profiles and see what changed." />
      <ErrorNote error={error} onRetry={reload} />
      <Card padded={false}>{data ? <RunsTable runs={data} showList /> : <Loading />}</Card>
    </>
  );
}
