using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Logging;
using Oikko.Verification.Api;
using Oikko.Verification.Client;
using Oikko.Verification.Extensions;

var services = new ServiceCollection();
services.AddLogging(builder => builder.SetMinimumLevel(LogLevel.Warning));
services.AddApi(config => config
    .AddApiHttpClients(client =>
    {
        client.BaseAddress = new Uri(Environment.GetEnvironmentVariable("OIKKO_SDK_URL")!);
        client.Timeout = TimeSpan.FromSeconds(10);
    })
    .AddTokens(new BearerToken(Environment.GetEnvironmentVariable("OIKKO_SDK_TOKEN")!)));
using var provider = services.BuildServiceProvider();
var jobs = provider.GetRequiredService<IJobsApi>();
var throttled = await jobs.GetLimitsAsync();
var delay = throttled.Headers.RetryAfter?.Delta;
if ((int)throttled.StatusCode != 503 || delay != TimeSpan.FromSeconds(1))
    throw new InvalidOperationException("Expected the fixture to throttle the initial request");
await Task.Delay(delay.Value);
var response = await jobs.GetLimitsAsync();
if (!response.IsSuccessStatusCode || response.Ok()?.MaxBulkRows != 1_000_000)
    throw new InvalidOperationException("Unexpected quota response");
