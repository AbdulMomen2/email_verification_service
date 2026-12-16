package main

import (
	"context"
	"fmt"
	"net/http"
	"os"
	"strconv"
	"time"

	oikko "github.com/oikko/verification-sdk-go"
)

func main() {
	config := oikko.NewConfiguration()
	config.Servers = oikko.ServerConfigurations{{URL: os.Getenv("OIKKO_SDK_URL")}}
	config.AddDefaultHeader("Authorization", "Bearer "+os.Getenv("OIKKO_SDK_TOKEN"))
	config.HTTPClient = &http.Client{Timeout: 10 * time.Second}
	ctx := context.Background()
	jobs := oikko.NewAPIClient(config).JobsAPI
	_, response, err := jobs.GetLimits(ctx).Execute()
	if err == nil || response == nil || response.StatusCode != http.StatusServiceUnavailable {
		panic(fmt.Sprintf("Expected fixture throttling: %v", err))
	}
	seconds, err := strconv.Atoi(response.Header.Get("Retry-After"))
	if err != nil || seconds != 1 {
		panic("Missing retry delay")
	}
	time.Sleep(time.Duration(seconds) * time.Second)
	limits, _, err := jobs.GetLimits(ctx).Execute()
	if err != nil || limits == nil || limits.GetMaxBulkRows() != 1_000_000 {
		panic(fmt.Sprintf("Unexpected quota response: %v", err))
	}
}
