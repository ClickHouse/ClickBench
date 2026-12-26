package main

// The head gate keeps a load from running away from Prometheus.
//
// One Prometheus thread writes the blocks, collects the head and checkpoints the
// WAL. A backfill can bring data faster than that thread can write it. The head
// then grows until the memory is full, and the WAL is not truncated before the
// thread catches up, which makes each checkpoint longer. The gate watches the
// time span of the head. It stops the load when the span passes headGateClose,
// and starts it again when the span is back at headGateOpen, where Prometheus has
// no block left to write and truncates the WAL. A load that Prometheus keeps up
// with never waits.

import (
	"bufio"
	"fmt"
	"io"
	"net/http"
	"os"
	"strconv"
	"strings"
	"sync"
	"time"
)

const (
	headGatePoll        = time.Second
	headGateMaxFailures = 60
	// Prometheus writes a two-hour block once the head spans more than three.
	headGateOpen  = 3 * time.Hour
	headGateClose = 8 * time.Hour
)

type headGate struct {
	mu     sync.Mutex
	cond   *sync.Cond
	closed bool
	stopc  chan struct{}
	donec  chan struct{}
}

// newHeadGate polls metricsURL until stop. An empty URL gives a gate that is
// always open.
func newHeadGate(metricsURL string) *headGate {
	g := &headGate{stopc: make(chan struct{}), donec: make(chan struct{})}
	g.cond = sync.NewCond(&g.mu)
	if metricsURL == "" {
		close(g.donec)
		return g
	}
	go func() {
		defer close(g.donec)
		client := &http.Client{Timeout: 30 * time.Second}
		tick := time.NewTicker(headGatePoll)
		defer tick.Stop()
		failed := 0
		for {
			select {
			case <-g.stopc:
				return
			case <-tick.C:
			}
			// A failed scrape leaves the gate as it is. After a minute of them the
			// gate opens, so that the next request reports a server that is gone.
			span, err := scrapeHeadSpan(client, metricsURL)
			if err != nil {
				if failed++; failed < headGateMaxFailures {
					continue
				}
				span = 0
			} else {
				failed = 0
			}
			g.update(span)
		}
	}()
	return g
}

func (g *headGate) update(span time.Duration) {
	g.mu.Lock()
	defer g.mu.Unlock()
	switch {
	case !g.closed && span > headGateClose:
		g.closed = true
	case g.closed && span <= headGateOpen:
		g.closed = false
		g.cond.Broadcast()
	}
}

// wait blocks while the gate is closed, and returns how long.
func (g *headGate) wait() time.Duration {
	g.mu.Lock()
	defer g.mu.Unlock()
	if !g.closed {
		return 0
	}
	t0 := time.Now()
	for g.closed {
		g.cond.Wait()
	}
	return time.Since(t0)
}

// stop ends the polling. No connection may wait any more.
func (g *headGate) stop() {
	close(g.stopc)
	<-g.donec
}

func scrapeHeadSpan(client *http.Client, url string) (time.Duration, error) {
	resp, err := client.Get(url)
	if err != nil {
		return 0, err
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return 0, fmt.Errorf("%s: %s", url, resp.Status)
	}
	return headSpan(resp.Body)
}

// headSpan reads the time span of the head from Prometheus metrics. An empty
// head has its minimum above its maximum, and spans nothing.
func headSpan(r io.Reader) (time.Duration, error) {
	var minMS, maxMS float64
	found := 0
	sc := bufio.NewScanner(r)
	sc.Buffer(nil, 1<<20)
	for sc.Scan() {
		name, value, _ := strings.Cut(sc.Text(), " ")
		var dst *float64
		switch name {
		case "prometheus_tsdb_head_min_time":
			dst = &minMS
		case "prometheus_tsdb_head_max_time":
			dst = &maxMS
		default:
			continue
		}
		v, err := strconv.ParseFloat(value, 64)
		if err != nil {
			return 0, err
		}
		*dst = v
		found++
	}
	if err := sc.Err(); err != nil {
		return 0, err
	}
	if found != 2 {
		return 0, fmt.Errorf("no head times in the metrics")
	}
	if maxMS <= minMS {
		return 0, nil
	}
	return time.Duration(maxMS-minMS) * time.Millisecond, nil
}

func logHeadGate(waitS, wallS float64) {
	fmt.Fprintf(os.Stderr, "Head gate: a connection waited %.1fs of %.1fs for Prometheus to write its blocks\n", waitS, wallS)
}
