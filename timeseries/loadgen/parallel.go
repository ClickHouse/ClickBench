package main

// Parallel sharded remote-write. Series are split round-robin across N
// connections; each connection generates and POSTs its own frame sequence in
// window order, so every individual series still arrives with strictly
// increasing timestamps (the only ordering TSDBs require).
//
// A bounded-skew barrier keeps connections within maxFrameSkew frames of the
// slowest one, or fewer with --max-skew-minutes. Without it, a lagging shard can
// fall behind the head-compaction watermark that the fast shards advance in
// Prometheus/Mimir, and its samples get rejected as out-of-bounds.

import (
	"errors"
	"net/http"
	"os"
	"sync"
	"time"
)

const maxFrameSkew = 8

// frameSkew returns how many frames a connection may run ahead of the slowest
// one. While the slowest connection sends frame i, the fastest may send frame
// i+skew, so their samples are up to skew+1 frames apart; maxMinutes bounds that
// distance in data time. 0 keeps the plain bound of maxFrameSkew frames.
func frameSkew(maxMinutes int, frameSeconds int64) int {
	if maxMinutes <= 0 || frameSeconds <= 0 {
		return maxFrameSkew
	}
	return max(1, min(maxFrameSkew, int(int64(maxMinutes)*60/frameSeconds)-1))
}

// errShardAborted is the sentinel a shard records when it stops because
// another shard already failed. Aggregation prefers a real shard error over
// this bystander value, so the surfaced error names the true cause.
var errShardAborted = errors.New("aborted (another shard failed)")

// skewBarrier blocks a shard from starting frame j until every shard has
// completed at least frame j-skew.
type skewBarrier struct {
	mu   sync.Mutex
	cond *sync.Cond
	skew int
	done []int // frames completed per shard
	dead bool  // another shard failed; wake everyone up
}

func newSkewBarrier(n, skew int) *skewBarrier {
	b := &skewBarrier{skew: skew, done: make([]int, n)}
	b.cond = sync.NewCond(&b.mu)
	return b
}

func (b *skewBarrier) minDone() int {
	m := b.done[0]
	for _, d := range b.done[1:] {
		if d < m {
			m = d
		}
	}
	return m
}

// wait blocks until frame j may start on shard i. Returns false if the run
// was aborted by another shard's error.
func (b *skewBarrier) wait(i, j int) bool {
	b.mu.Lock()
	defer b.mu.Unlock()
	for !b.dead && j-b.minDone() > b.skew {
		b.cond.Wait()
	}
	return !b.dead
}

func (b *skewBarrier) complete(i int) {
	b.mu.Lock()
	b.done[i]++
	b.mu.Unlock()
	b.cond.Broadcast()
}

func (b *skewBarrier) abort() {
	b.mu.Lock()
	b.dead = true
	b.mu.Unlock()
	b.cond.Broadcast()
}

// shardSpecs deals specs round-robin into n balanced shards. Specs are in
// canonical sorted order, so round-robin spreads every metric family evenly.
func shardSpecs(specs []spec, n int) [][]spec {
	shards := make([][]spec, n)
	for i := range shards {
		shards[i] = make([]spec, 0, len(specs)/n+1)
	}
	for i := range specs {
		shards[i%n] = append(shards[i%n], specs[i])
	}
	return shards
}

// chunkSpecs splits one shard's specs into k contiguous, near-equal chunks
// (sizes differ by at most one; order preserved). Used by --requests-per-frame
// to subdivide a frame into several smaller remote-write requests: same
// samples, same per-series order, smaller HTTP bodies. k is clamped to
// len(specs) so every chunk carries at least one series.
func chunkSpecs(specs []spec, k int) [][]spec {
	if k < 1 {
		k = 1
	}
	if k > len(specs) {
		k = len(specs)
	}
	chunks := make([][]spec, 0, k)
	base, rem := len(specs)/k, len(specs)%k
	at := 0
	for i := 0; i < k; i++ {
		size := base
		if i < rem {
			size++
		}
		chunks = append(chunks, specs[at:at+size])
		at += size
	}
	return chunks
}

type shardResult struct {
	frames int
	postS  float64
	// Time spent waiting for the head of Prometheus (see headgate.go).
	headWait time.Duration
	samples  int64
	stats    remoteWriteStats
	err      error
}

// runParallelLoad loads all frames over n connections and returns the wall
// time of the POST region plus per-shard post seconds. reqsPerFrame > 1
// subdivides each connection's frame into that many series-chunked requests,
// posted sequentially; the skew barrier still advances per whole frame.
func runParallelLoad(m *model, specs []spec, k knobs, ranges []frameRange, shiftMS int64, n int, url, headMetricsURL string, reqsPerFrame, paceMS, maxSkewMinutes, httpTimeoutS int, proto remoteWriteProto) (wallS, headWaitS float64, results []shardResult, err error) {
	shards := shardSpecs(specs, n)
	barrier := newSkewBarrier(n, frameSkew(maxSkewMinutes, int64(ranges[0].b-ranges[0].a)*k.Step))
	results = make([]shardResult, n)

	pace := time.Duration(paceMS) * time.Millisecond
	clientTimeout := time.Duration(httpTimeoutS) * time.Second

	totalFrames := n * len(ranges)
	progress := newProgressMilestones(os.Stderr, "parallel", "shard-frames", totalFrames)

	wall0 := time.Now()
	gate := newHeadGate(headMetricsURL)
	var wg sync.WaitGroup
	for si := 0; si < n; si++ {
		wg.Add(1)
		go func(si int) {
			defer wg.Done()
			client := &http.Client{Timeout: clientTimeout}
			chunks := chunkSpecs(shards[si], reqsPerFrame)

			// Pipeline: one producer goroutine keeps up to 2 bodies ready so
			// generation overlaps the POSTs on this connection.
			type built struct {
				idx     int // frame index
				last    bool
				samples int64
				body    []byte
			}
			bodies := make(chan built, 2)
			prodDone := make(chan struct{})
			go func() {
				defer close(bodies)
				for j, r := range ranges {
					for ci, chunk := range chunks {
						select {
						case <-prodDone:
							return
						default:
						}
						bodies <- built{
							idx:     j,
							last:    ci == len(chunks)-1,
							samples: int64(len(chunk) * (r.b - r.a)),
							body:    buildFrame(m, chunk, k.Start, k.Step, r.a, r.b, shiftMS, proto),
						}
					}
				}
			}()
			defer close(prodDone)

			for b := range bodies {
				if !barrier.wait(si, b.idx) {
					results[si].err = errShardAborted
					return
				}
				results[si].headWait += gate.wait()
				t0 := time.Now()
				stats, postErr := postRemoteWriteMeasured(client, url, b.body, proto, b.samples)
				results[si].stats.Requests += stats.Requests
				results[si].stats.Retries += stats.Retries
				results[si].stats.Responses429 += stats.Responses429
				results[si].stats.Responses5xx += stats.Responses5xx
				results[si].stats.TransportErrors += stats.TransportErrors
				if postErr != nil {
					results[si].err = postErr
					barrier.abort()
					return
				}
				results[si].samples += b.samples
				results[si].postS += time.Since(t0).Seconds()
				if !b.last {
					continue
				}
				results[si].frames++
				barrier.complete(si)

				// Optional pacing: throttle each connection to at most one
				// frame per pace interval so a receiver that compacts inline
				// (Prometheus head/WAL) is not outrun into an OOM or a
				// multi-minute checkpoint stall. The skew barrier already keeps
				// shards aligned, so sleeping here paces the whole fleet of
				// connections uniformly. Applied after complete() so it never
				// holds back the other shards' skew window.
				if pace > 0 {
					time.Sleep(pace)
				}

				progress.add(1, "")
			}
		}(si)
	}
	wg.Wait()
	wallS = time.Since(wall0).Seconds()
	gate.stop()
	for _, r := range results {
		headWaitS += r.headWait.Seconds() / float64(n)
	}

	// Prefer a real shard error over the bystander abort sentinel, so the
	// surfaced error names the shard that actually failed and its response.
	var aborted error
	for _, r := range results {
		if r.err == nil {
			continue
		}
		if errors.Is(r.err, errShardAborted) {
			if aborted == nil {
				aborted = r.err
			}
			continue
		}
		return wallS, headWaitS, results, r.err
	}
	if aborted != nil {
		return wallS, headWaitS, results, aborted
	}
	return wallS, headWaitS, results, nil
}
