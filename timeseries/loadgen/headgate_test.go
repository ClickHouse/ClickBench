package main

import (
	"fmt"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"
	"time"
)

func TestHeadSpan(t *testing.T) {
	for _, c := range []struct {
		name, body string
		want       time.Duration
		fails      bool
	}{
		{"four hours", "# TYPE x gauge\nprometheus_tsdb_head_max_time 1.7040816e+12\nprometheus_tsdb_head_min_time 1.7040672e+12\n", 4 * time.Hour, false},
		{"empty head", "prometheus_tsdb_head_max_time -9.223372036854776e+18\nprometheus_tsdb_head_min_time 9.223372036854776e+18\n", 0, false},
		{"not Prometheus", "up 1\n", 0, true},
	} {
		got, err := headSpan(strings.NewReader(c.body))
		if got != c.want || (err != nil) != c.fails {
			t.Errorf("%s: headSpan = %v, %v", c.name, got, err)
		}
	}
}

func TestHeadGateHoldsUntilTheHeadIsWritten(t *testing.T) {
	g := newHeadGate("")
	for _, c := range []struct {
		hours  int
		closed bool
	}{{5, false}, {8, false}, {9, true}, {5, true}, {4, true}, {3, false}, {5, false}} {
		g.update(time.Duration(c.hours) * time.Hour)
		if g.closed != c.closed {
			t.Fatalf("head at %dh: closed = %v", c.hours, g.closed)
		}
	}
	g.stop()
}

func TestHeadGateFollowsTheMetrics(t *testing.T) {
	var hours atomic.Int64
	hours.Store(9)
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		fmt.Fprintf(w, "prometheus_tsdb_head_min_time 0\nprometheus_tsdb_head_max_time %d\n", hours.Load()*3600*1000)
	}))
	defer srv.Close()
	g := newHeadGate(srv.URL)
	time.Sleep(headGatePoll + 500*time.Millisecond)
	passed := make(chan struct{})
	go func() { g.wait(); close(passed) }()
	select {
	case <-passed:
		t.Fatal("a frame started while the head was behind")
	case <-time.After(50 * time.Millisecond):
	}
	hours.Store(2)
	<-passed
	g.stop()
}
