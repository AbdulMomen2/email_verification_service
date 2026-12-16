import ai.oikko.api.JobsApi;
import ai.oikko.client.ApiClient;
import ai.oikko.client.ApiException;

public class Smoke {
    public static void main(String[] args) throws Exception {
        ApiClient client = new ApiClient().setBasePath(System.getenv("OIKKO_SDK_URL"));
        client.setBearerToken(System.getenv("OIKKO_SDK_TOKEN"));
        client.setConnectTimeout(10_000);
        client.setReadTimeout(10_000);
        JobsApi jobs = new JobsApi(client);
        try {
            jobs.getLimits();
            throw new IllegalStateException("Expected the fixture to throttle the initial request");
        } catch (ApiException e) {
            if (e.getCode() != 503) throw e;
            String header = e.getResponseHeaders().entrySet().stream()
                .filter(entry -> "Retry-After".equalsIgnoreCase(entry.getKey()))
                .findFirst().orElseThrow().getValue().get(0);
            if (!"1".equals(header)) throw e;
            Thread.sleep(Long.parseLong(header) * 1000);
        }
        if (jobs.getLimits().getMaxBulkRows() != 1_000_000) {
            throw new IllegalStateException("Unexpected quota response");
        }
    }
}
