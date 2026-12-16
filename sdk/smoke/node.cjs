const assert = require("node:assert/strict");
const { Configuration, JobsApi, ResponseError } = require("@oikko/verification-sdk");

async function main() {
  const jobs = new JobsApi(new Configuration({
    basePath: process.env.OIKKO_SDK_URL, accessToken: process.env.OIKKO_SDK_TOKEN,
  }));
  try {
    await jobs.getLimits();
    throw new Error("Expected the fixture to throttle the initial request");
  } catch (error) {
    assert(error instanceof ResponseError);
    assert.equal(error.response.status, 503);
    assert.equal(error.response.headers.get("Retry-After"), "1");
    await new Promise(resolve => setTimeout(resolve, Number(error.response.headers.get("Retry-After")) * 1000));
  }
  assert.equal((await jobs.getLimits()).maxBulkRows, 1_000_000);
}

main().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
