// Command loadgen is the Go remote-write loader for the timeseries benchmark.
// It rebuilds the deterministic dataset from dataset/manifest.json, generates
// snappy WriteRequest frames in parallel, POSTs them in order, and prints a
// JSON stats object to stdout. Generation cost is excluded from load_time_s
// (POST wall time only).
package main

import (
	"encoding/binary"
	"encoding/json"
	"flag"
	"fmt"
	"net/http"
	"os"
	"path/filepath"
	"runtime"
	"sort"
	"strconv"
	"strings"
	"syscall"
	"time"
)

func itoa(i int) string { return strconv.Itoa(i) }

type loadStats struct {
	LoadTimeS     float64 `json:"load_time_s"`
	TotalSamples  int64   `json:"total_samples"`
	SamplesPerSec float64 `json:"samples_per_sec"`
	NumFrames     int     `json:"num_frames"`
	TimeShiftMS   int64   `json:"time_shift_ms"`
	Mode          string  `json:"mode"`
	GenWorkers    int     `json:"gen_workers"`
	Connections   int     `json:"connections"`
	PaceMS        int     `json:"pace_ms"`
	// Seconds a connection waited, on average, for Prometheus to write its
	// blocks (--head-metrics-url). They count in load_time_s.
	HeadWaitS float64 `json:"head_wait_s,omitempty"`
	// Requests each connection's frame was split into (parallel mode only;
	// 1 = one frame per request, the historical behavior).
	RequestsPerFrame int `json:"requests_per_frame,omitempty"`
	FramesPerRequest int `json:"frames_per_request,omitempty"`
	// Per-connection POST-busy seconds (parallel mode only); load_time_s is
	// the wall clock of the whole parallel POST region.
	ShardPostS []float64 `json:"shard_post_s,omitempty"`
	// Loader-process resource use over the whole load window (generation +
	// serialization + snappy + HTTP). Generation overlaps POSTs, so this is
	// not attributable per phase; load_wall_s is the matching denominator.
	LoadWallS          float64           `json:"load_wall_s"`
	LoaderCPUUserS     float64           `json:"loader_cpu_user_s"`
	LoaderCPUSysS      float64           `json:"loader_cpu_sys_s"`
	LoaderAvgCores     float64           `json:"loader_avg_cores"`
	Write              *remoteWriteStats `json:"write,omitempty"`
	RemoteWriteVersion int               `json:"remote_write_version,omitempty"`
}

// cpuTimes returns the process's cumulative user and system CPU seconds.
func cpuTimes() (user, sys float64) {
	var ru syscall.Rusage
	if err := syscall.Getrusage(syscall.RUSAGE_SELF, &ru); err != nil {
		return 0, 0
	}
	tv := func(t syscall.Timeval) float64 { return float64(t.Sec) + float64(t.Usec)/1e6 }
	return tv(ru.Utime), tv(ru.Stime)
}

func envInt(name string, def int) int {
	if s := strings.TrimSpace(os.Getenv(name)); s != "" {
		if n, err := strconv.Atoi(s); err == nil && n >= 0 {
			return n
		}
	}
	return def
}

func resolveWorkers(explicit int) int {
	if explicit > 0 {
		return explicit
	}
	if env := strings.TrimSpace(os.Getenv("BENCH_GEN_WORKERS")); env != "" {
		if n, err := strconv.Atoi(env); err == nil && n >= 1 {
			return n
		}
	}
	n := runtime.NumCPU()
	if n < 1 {
		n = 1
	}
	half := (n + 1) / 2
	if half < 1 {
		half = 1
	}
	return half
}

func parseFrameIndices(s string, numFrames int) ([]int, error) {
	if strings.TrimSpace(s) == "" {
		return nil, nil
	}
	var out []int
	for _, part := range strings.Split(s, ",") {
		part = strings.TrimSpace(part)
		if part == "" {
			continue
		}
		idx, err := strconv.Atoi(part)
		if err != nil {
			return nil, fmt.Errorf("bad frame index %q: %w", part, err)
		}
		if idx < 0 || idx >= numFrames {
			return nil, fmt.Errorf("frame index %d out of range [0, %d)", idx, numFrames)
		}
		out = append(out, idx)
	}
	sort.Ints(out)
	return out, nil
}

func main() {
	datasetDir := flag.String("dataset-dir", "", "dataset directory containing manifest.json (required)")
	writeURL := flag.String("write-url", "", "full remote-write URL")
	timeShiftMS := flag.Int64("time-shift-ms", 0, "milliseconds added to every sample timestamp")
	workers := flag.Int("workers", 0, "parallel frame-generation workers (default: BENCH_GEN_WORKERS or half cpu count)")
	connections := flag.Int("connections", 1, "parallel remote-write connections (series are sharded round-robin)")
	framesPerRequest := flag.Int("frames-per-request", 1, "frames batched into one remote-write request")
	reqsPerFrame := flag.Int("requests-per-frame", 1, "split each connection's frame into this many series-chunked remote-write requests, posted sequentially (same samples, smaller HTTP bodies; for receivers that prefer smaller bulks)")
	paceMS := flag.Int("pace-ms", envInt("BENCH_LOAD_PACE_MS", 0), "sleep this many milliseconds after each completed frame per connection (parallel mode); throttles backfill so receivers that compact inline (Prometheus head/WAL) keep pace and do not OOM")
	maxSkewMinutes := flag.Int("max-skew-minutes", 0, "parallel mode: keep the samples of all connections within this many minutes of data; for Prometheus, which takes samples older than one hour behind the newest as out of order. 0: only the bound of 8 frames")
	headMetricsURL := flag.String("head-metrics-url", "", "parallel mode: /metrics URL of the Prometheus that takes the samples; the load waits when its head falls behind (see headgate.go)")
	httpTimeoutS := flag.Int("http-timeout-s", envInt("BENCH_HTTP_TIMEOUT_S", 0), "per-request HTTP client timeout in seconds for remote-write (parallel mode); 0 = no client-imposed timeout")
	dryRun := flag.Bool("dry-run", false, "build the dataset, print a summary, and exit without loading")
	framesOut := flag.String("frames-out", "", "write frames to this file (4-byte BE length + snappy body per frame) instead of POSTing")
	frames := flag.String("frames", "", "comma-separated frame indices to emit with --frames-out (default: all)")
	httpUser := flag.String("http-user", "", "HTTP Basic user for --write-url (default: BENCH_HTTP_USER)")
	httpPassword := flag.String("http-password", "", "HTTP Basic password for --write-url (default: BENCH_HTTP_PASSWORD)")
	rwVersion := flag.Int("remote-write-version", envInt("BENCH_REMOTE_WRITE_VERSION", 1), "Prometheus remote-write protocol: 1 (prometheus.WriteRequest) or 2 (io.prometheus.write.v2.Request)")
	flag.Parse()
	proto, err := parseRemoteWriteVersion(*rwVersion)
	if err != nil {
		fmt.Fprintf(os.Stderr, "ERROR: %v\n", err)
		os.Exit(2)
	}

	rwBasicUser = strings.TrimSpace(*httpUser)
	if rwBasicUser == "" {
		rwBasicUser = strings.TrimSpace(os.Getenv("BENCH_HTTP_USER"))
	}
	rwBasicPass = *httpPassword
	if rwBasicPass == "" {
		rwBasicPass = os.Getenv("BENCH_HTTP_PASSWORD")
	}

	if *datasetDir == "" {
		fmt.Fprintln(os.Stderr, "ERROR: --dataset-dir is required")
		os.Exit(2)
	}
	m, err := loadManifest(filepath.Join(*datasetDir, "manifest.json"))
	if err != nil {
		fmt.Fprintf(os.Stderr, "ERROR: %v\n", err)
		os.Exit(2)
	}
	k := m.resolveKnobs()
	model := newModel(k)
	specs := buildSortedSpecs(model)
	ranges := frameRanges(k.NumSteps, k.FrameSteps)
	totalSamples := int64(len(specs)) * int64(k.NumSteps)

	// Sanity: the manifest's counts must match what this generator produces;
	// a mismatch means the Go port has diverged from lib/stream_gen.py.
	if m.TotalSamples != 0 && m.TotalSamples != totalSamples {
		fmt.Fprintf(os.Stderr, "ERROR: manifest total_samples=%d but generator produces %d (series=%d steps=%d); Go/Python generators diverged\n",
			m.TotalSamples, totalSamples, len(specs), k.NumSteps)
		os.Exit(2)
	}
	if m.NumFrames != 0 && m.NumFrames != len(ranges) {
		fmt.Fprintf(os.Stderr, "ERROR: manifest num_frames=%d but generator produces %d\n", m.NumFrames, len(ranges))
		os.Exit(2)
	}

	genWorkers := resolveWorkers(*workers)

	if *dryRun {
		fmt.Fprintf(os.Stderr, "dry-run: series=%d steps=%d samples=%d frames=%d window=[%d, %d] step=%ds shift=%dms gen_workers=%d\n",
			len(specs), k.NumSteps, totalSamples, len(ranges),
			k.Start, k.Start+int64(k.NumSteps-1)*k.Step, k.Step, *timeShiftMS, genWorkers)
		return
	}

	if *framesOut != "" {
		indices, err := parseFrameIndices(*frames, len(ranges))
		if err != nil {
			fmt.Fprintf(os.Stderr, "ERROR: %v\n", err)
			os.Exit(2)
		}
		selected := ranges
		if indices != nil {
			selected = make([]frameRange, 0, len(indices))
			for _, idx := range indices {
				selected = append(selected, ranges[idx])
			}
		}
		out, err := os.Create(*framesOut)
		if err != nil {
			fmt.Fprintf(os.Stderr, "ERROR: %v\n", err)
			os.Exit(2)
		}
		var header [4]byte
		err = streamFrames(model, specs, k.Start, k.Step, selected, *timeShiftMS, genWorkers, proto, func(_ int, body []byte) error {
			binary.BigEndian.PutUint32(header[:], uint32(len(body)))
			if _, err := out.Write(header[:]); err != nil {
				return err
			}
			_, err := out.Write(body)
			return err
		})
		if err == nil {
			err = out.Close()
		}
		if err != nil {
			fmt.Fprintf(os.Stderr, "ERROR: %v\n", err)
			os.Exit(1)
		}
		fmt.Fprintf(os.Stderr, "wrote %d frame(s) to %s (series=%d, shift=%dms)\n",
			len(selected), *framesOut, len(specs), *timeShiftMS)
		return
	}

	if *writeURL == "" {
		fmt.Fprintln(os.Stderr, "ERROR: --write-url is required (or use --dry-run / --frames-out)")
		os.Exit(2)
	}
	if *framesPerRequest < 1 {
		fmt.Fprintln(os.Stderr, "ERROR: --frames-per-request must be at least 1")
		os.Exit(2)
	}

	if *connections > 1 || *reqsPerFrame > 1 || *framesPerRequest > 1 {
		n := *connections
		if n < 1 {
			n = 1
		}
		frameBatch := *framesPerRequest
		requestRanges := frameRanges(k.NumSteps, k.FrameSteps*frameBatch)
		fmt.Fprintf(os.Stderr, "Load mode: parallel (connections=%d, frames_per_request=%d, requests_per_frame=%d, shift=%dms, samples=%d, requests=%d/conn)\n",
			n, frameBatch, *reqsPerFrame, *timeShiftMS, totalSamples, len(requestRanges))
		cpuUser0, cpuSys0 := cpuTimes()
		wallS, headWaitS, shardResults, err := runParallelLoad(model, specs, k, requestRanges, *timeShiftMS, n, *writeURL, *headMetricsURL, *reqsPerFrame, *paceMS, *maxSkewMinutes, *httpTimeoutS, proto)
		loadErr := err
		cpuUser1, cpuSys1 := cpuTimes()
		cpuUser, cpuSys := cpuUser1-cpuUser0, cpuSys1-cpuSys0
		avgCores := 0.0
		if wallS > 0 {
			avgCores = (cpuUser + cpuSys) / wallS
		}
		sps := 0.0
		if wallS > 0 {
			sps = float64(totalSamples) / wallS
		}
		shardPost := make([]float64, len(shardResults))
		writeStats := remoteWriteStats{}
		for i, r := range shardResults {
			shardPost[i] = r.postS
			writeStats.Requests += r.stats.Requests
			writeStats.Retries += r.stats.Retries
			writeStats.Responses429 += r.stats.Responses429
			writeStats.Responses5xx += r.stats.Responses5xx
			writeStats.TransportErrors += r.stats.TransportErrors
		}
		fmt.Fprintf(os.Stderr, "Load time: %.3f  (%d samples, %.0f samples/sec, %d request windows x %d connections x %d requests/window, %d frames/request, shift=%dms, mode=parallel)\n",
			wallS, totalSamples, sps, len(requestRanges), n, *reqsPerFrame, frameBatch, *timeShiftMS)
		if *headMetricsURL != "" {
			logHeadGate(headWaitS, wallS)
		}
		fmt.Fprintf(os.Stderr, "Loader CPU: user=%.1fs sys=%.1fs total=%.1fs over %.1fs wall (%.2f cores avg)\n",
			cpuUser, cpuSys, cpuUser+cpuSys, wallS, avgCores)
		enc := json.NewEncoder(os.Stdout)
		if err := enc.Encode(loadStats{
			LoadTimeS:          wallS,
			TotalSamples:       totalSamples,
			SamplesPerSec:      sps,
			NumFrames:          len(requestRanges) * n,
			TimeShiftMS:        *timeShiftMS,
			Mode:               "parallel",
			GenWorkers:         genWorkers,
			Connections:        n,
			PaceMS:             *paceMS,
			HeadWaitS:          headWaitS,
			RequestsPerFrame:   *reqsPerFrame,
			FramesPerRequest:   frameBatch,
			ShardPostS:         shardPost,
			LoadWallS:          wallS,
			LoaderCPUUserS:     cpuUser,
			LoaderCPUSysS:      cpuSys,
			LoaderAvgCores:     avgCores,
			Write:              &writeStats,
			RemoteWriteVersion: int(proto),
		}); err != nil {
			fmt.Fprintf(os.Stderr, "ERROR: %v\n", err)
			os.Exit(1)
		}
		if loadErr != nil {
			fmt.Fprintf(os.Stderr, "ERROR: %v\n", loadErr)
			os.Exit(1)
		}
		return
	}

	fmt.Fprintf(os.Stderr, "Load mode: stream (shift=%dms, samples=%d, frames=%d)\n",
		*timeShiftMS, totalSamples, len(ranges))
	fmt.Fprintf(os.Stderr, "  gen_workers=%d (frame generation; excluded from load_time_s)\n", genWorkers)

	client := &http.Client{}
	postTime := time.Duration(0)
	numFrames := 0
	var writeStats remoteWriteStats
	cpuUser0, cpuSys0 := cpuTimes()
	wall0 := time.Now()
	progress := newProgressMilestones(os.Stderr, "stream", "frames", len(ranges))
	err = streamFrames(model, specs, k.Start, k.Step, ranges, *timeShiftMS, genWorkers, proto, func(idx int, body []byte) error {
		t0 := time.Now()
		stats, err := postRemoteWriteMeasured(client, *writeURL, body, proto, frameSampleCount(specs, ranges[idx]))
		writeStats.Requests += stats.Requests
		writeStats.Retries += stats.Retries
		writeStats.Responses429 += stats.Responses429
		writeStats.Responses5xx += stats.Responses5xx
		writeStats.TransportErrors += stats.TransportErrors
		if err != nil {
			return err
		}
		postTime += time.Since(t0)
		numFrames++
		progress.add(1, fmt.Sprintf("post_s=%.1f", postTime.Seconds()))
		return nil
	})
	if err != nil {
		fmt.Fprintf(os.Stderr, "ERROR: %v\n", err)
		os.Exit(1)
	}

	loadWall := time.Since(wall0).Seconds()
	cpuUser1, cpuSys1 := cpuTimes()
	cpuUser := cpuUser1 - cpuUser0
	cpuSys := cpuSys1 - cpuSys0
	avgCores := 0.0
	if loadWall > 0 {
		avgCores = (cpuUser + cpuSys) / loadWall
	}

	loadTime := postTime.Seconds()
	sps := 0.0
	if loadTime > 0 {
		sps = float64(totalSamples) / loadTime
	}
	fmt.Fprintf(os.Stderr, "Load time: %.3f  (%d samples, %.0f samples/sec, %d frames, shift=%dms, mode=stream, gen_workers=%d)\n",
		loadTime, totalSamples, sps, numFrames, *timeShiftMS, genWorkers)
	fmt.Fprintf(os.Stderr, "Loader CPU: user=%.1fs sys=%.1fs total=%.1fs over %.1fs wall (%.2f cores avg)\n",
		cpuUser, cpuSys, cpuUser+cpuSys, loadWall, avgCores)

	enc := json.NewEncoder(os.Stdout)
	if err := enc.Encode(loadStats{
		LoadTimeS:          loadTime,
		TotalSamples:       totalSamples,
		SamplesPerSec:      sps,
		NumFrames:          numFrames,
		TimeShiftMS:        *timeShiftMS,
		Mode:               "stream",
		GenWorkers:         genWorkers,
		Connections:        1,
		PaceMS:             *paceMS,
		LoadWallS:          loadWall,
		LoaderCPUUserS:     cpuUser,
		LoaderCPUSysS:      cpuSys,
		LoaderAvgCores:     avgCores,
		Write:              &writeStats,
		RemoteWriteVersion: int(proto),
	}); err != nil {
		fmt.Fprintf(os.Stderr, "ERROR: %v\n", err)
		os.Exit(1)
	}
}
