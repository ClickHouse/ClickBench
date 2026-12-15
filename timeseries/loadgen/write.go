package main

// Remote-write POST path. Bodies are pre-serialized, snappy-compressed
// WriteRequests; headers match lib/prom_io.post_remote_write so receivers see
// identical requests from both loaders. Compression happens at generation
// time (excluded from load timing), which is why this uses net/http directly
// instead of client_golang's remote API (that client compresses inside
// Write(), which would move compression into the timed section).

import (
	"bytes"
	"fmt"
	"io"
	"net/http"
	"os"
	"strconv"
	"time"
)

// Retry policy for transient failures, matching the remote-write spec:
// senders MUST retry 5xx and 429 with backoff (Prometheus's own sending
// client does the same). Re-sending an identical WriteRequest is idempotent
// for these receivers (same timestamp + same value is accepted as a no-op),
// so a retry after a partially applied batch cannot corrupt the dataset.
// Transport errors (reset, timeout) are retried on the same schedule.
const (
	rwMaxAttempts  = 10
	rwInitialDelay = 500 * time.Millisecond
	rwMaxDelay     = 5 * time.Second

	rwV1ContentType = "application/x-protobuf"
	rwV2ContentType = "application/x-protobuf;proto=io.prometheus.write.v2.Request"
	rwV1Version     = "0.1.0"
	rwV2Version     = "2.0.0"

	rwSamplesWrittenHeader    = "X-Prometheus-Remote-Write-Samples-Written"
	rwHistogramsWrittenHeader = "X-Prometheus-Remote-Write-Histograms-Written"
	rwExemplarsWrittenHeader  = "X-Prometheus-Remote-Write-Exemplars-Written"
)

var rwBasicUser, rwBasicPass string

type remoteWriteStats struct {
	Requests        int64
	Retries         int64
	Responses429    int64
	Responses5xx    int64
	TransportErrors int64
}

func remoteWriteContentType(proto remoteWriteProto) string {
	if proto == remoteWriteV2 {
		return rwV2ContentType
	}
	return rwV1ContentType
}

func remoteWriteVersionHeader(proto remoteWriteProto) string {
	if proto == remoteWriteV2 {
		return rwV2Version
	}
	return rwV1Version
}

func parseWrittenHeader(resp *http.Response, name string) (int64, error) {
	raw := resp.Header.Get(name)
	if raw == "" {
		return 0, fmt.Errorf("remote-write v2 response missing %s", name)
	}
	n, err := strconv.ParseInt(raw, 10, 64)
	if err != nil {
		return 0, fmt.Errorf("remote-write v2 response %s=%q is not an integer: %w", name, raw, err)
	}
	if n < 0 {
		return 0, fmt.Errorf("remote-write v2 response %s=%d is negative", name, n)
	}
	return n, nil
}

func checkV2WrittenHeaders(resp *http.Response, expectedSamples int64) error {
	samples, err := parseWrittenHeader(resp, rwSamplesWrittenHeader)
	if err != nil {
		return err
	}
	histograms, err := parseWrittenHeader(resp, rwHistogramsWrittenHeader)
	if err != nil {
		return err
	}
	exemplars, err := parseWrittenHeader(resp, rwExemplarsWrittenHeader)
	if err != nil {
		return err
	}
	if samples != expectedSamples {
		return fmt.Errorf("remote-write v2 %s=%d, want %d", rwSamplesWrittenHeader, samples, expectedSamples)
	}
	if histograms != 0 {
		return fmt.Errorf("remote-write v2 %s=%d, want 0", rwHistogramsWrittenHeader, histograms)
	}
	if exemplars != 0 {
		return fmt.Errorf("remote-write v2 %s=%d, want 0", rwExemplarsWrittenHeader, exemplars)
	}
	return nil
}

func postRemoteWriteOnce(client *http.Client, url string, body []byte, proto remoteWriteProto, expectedSamples int64) (statusCode int, retryable bool, err error) {
	req, err := http.NewRequest(http.MethodPost, url, bytes.NewReader(body))
	if err != nil {
		return 0, false, err
	}
	req.Header.Set("Content-Encoding", "snappy")
	req.Header.Set("Content-Type", remoteWriteContentType(proto))
	req.Header.Set("User-Agent", "timeseries")
	req.Header.Set("X-Prometheus-Remote-Write-Version", remoteWriteVersionHeader(proto))
	if rwBasicUser != "" {
		req.SetBasicAuth(rwBasicUser, rwBasicPass)
	}
	resp, err := client.Do(req)
	if err != nil {
		return 0, true, err
	}
	defer resp.Body.Close()
	// The spec says success SHOULD be 204 No Content; some receivers answer
	// 200. Accept either, same as prom_io.check_remote_write_response.
	if resp.StatusCode != http.StatusNoContent && resp.StatusCode != http.StatusOK {
		text, _ := io.ReadAll(io.LimitReader(resp.Body, 4096))
		retryable = resp.StatusCode >= 500 || resp.StatusCode == http.StatusTooManyRequests
		return resp.StatusCode, retryable, fmt.Errorf("remote-write got unexpected status %d: %s", resp.StatusCode, string(text))
	}
	_, _ = io.Copy(io.Discard, resp.Body)
	if proto == remoteWriteV2 {
		if err := checkV2WrittenHeaders(resp, expectedSamples); err != nil {
			return resp.StatusCode, false, err
		}
	}
	return resp.StatusCode, false, nil
}

func postRemoteWriteMeasured(client *http.Client, url string, body []byte, proto remoteWriteProto, expectedSamples int64) (remoteWriteStats, error) {
	var stats remoteWriteStats
	delay := rwInitialDelay
	var err error
	for attempt := 1; attempt <= rwMaxAttempts; attempt++ {
		var retryable bool
		var statusCode int
		stats.Requests++
		statusCode, retryable, err = postRemoteWriteOnce(client, url, body, proto, expectedSamples)
		if err == nil {
			return stats, nil
		}
		if statusCode == http.StatusTooManyRequests {
			stats.Responses429++
		} else if statusCode >= 500 {
			stats.Responses5xx++
		} else if statusCode == 0 {
			stats.TransportErrors++
		}
		if !retryable || attempt == rwMaxAttempts {
			return stats, err
		}
		stats.Retries++
		fmt.Fprintf(os.Stderr, "  retrying remote-write (attempt %d/%d) after error: %v\n",
			attempt, rwMaxAttempts, err)
		time.Sleep(delay)
		delay *= 2
		if delay > rwMaxDelay {
			delay = rwMaxDelay
		}
	}
	return stats, err
}

func postRemoteWrite(client *http.Client, url string, body []byte, proto remoteWriteProto, expectedSamples int64) error {
	_, err := postRemoteWriteMeasured(client, url, body, proto, expectedSamples)
	return err
}
