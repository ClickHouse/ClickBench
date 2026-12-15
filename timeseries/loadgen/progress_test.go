package main

import (
	"bytes"
	"fmt"
	"strings"
	"sync"
	"testing"
	"time"
)

func fixedProgress(total int) (*progressMilestones, *bytes.Buffer) {
	var out bytes.Buffer
	p := newProgressMilestones(&out, "test", "items", total)
	now := time.Date(2026, 8, 26, 12, 34, 56, 0, time.UTC)
	p.started = now.Add(-10 * time.Second)
	p.now = func() time.Time { return now }
	return p, &out
}

func TestProgressMilestonesEmitEveryFivePercent(t *testing.T) {
	p, out := fixedProgress(100)
	for i := 0; i < 100; i++ {
		p.add(1, "")
	}

	lines := strings.Split(strings.TrimSpace(out.String()), "\n")
	if len(lines) != 20 {
		t.Fatalf("got %d progress lines, want 20", len(lines))
	}
	for i, line := range lines {
		percent := (i + 1) * 5
		if !strings.Contains(line, fmt.Sprintf("progress=%d%%", percent)) {
			t.Errorf("line %d does not contain progress=%d%%: %s", i, percent, line)
		}
		if !strings.HasPrefix(line, "[2026-08-26T12:34:56Z] [ingest]") {
			t.Errorf("line %d has no UTC timestamp: %s", i, line)
		}
	}
}

func TestProgressMilestonesHandleSmallTotals(t *testing.T) {
	p, out := fixedProgress(3)
	p.add(1, "")
	p.add(1, "")
	p.add(1, "")

	lines := strings.Split(strings.TrimSpace(out.String()), "\n")
	if len(lines) != 20 {
		t.Fatalf("got %d progress lines, want 20", len(lines))
	}
	if !strings.Contains(lines[len(lines)-1], "progress=100% completed=3 total=3") {
		t.Fatalf("last line does not record completion: %s", lines[len(lines)-1])
	}
}

func TestProgressMilestonesAreConcurrentSafe(t *testing.T) {
	p, out := fixedProgress(100)
	var wg sync.WaitGroup
	for i := 0; i < 100; i++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			p.add(1, "")
		}()
	}
	wg.Wait()

	lines := strings.Split(strings.TrimSpace(out.String()), "\n")
	if len(lines) != 20 {
		t.Fatalf("got %d progress lines, want 20", len(lines))
	}
	if !strings.Contains(lines[len(lines)-1], "progress=100% completed=100 total=100") {
		t.Fatalf("last line does not record completion: %s", lines[len(lines)-1])
	}
}
