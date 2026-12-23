package main

import (
	"fmt"
	"io"
	"strings"
	"sync"
	"time"
)

type progressMilestones struct {
	mu          sync.Mutex
	out         io.Writer
	now         func() time.Time
	started     time.Time
	mode        string
	unit        string
	total       int
	completed   int
	nextPercent int
}

func newProgressMilestones(out io.Writer, mode, unit string, total int) *progressMilestones {
	now := time.Now
	return &progressMilestones{
		out:         out,
		now:         now,
		started:     now(),
		mode:        mode,
		unit:        unit,
		total:       total,
		nextPercent: 5,
	}
}

func (p *progressMilestones) add(delta int, detail string) {
	p.mu.Lock()
	defer p.mu.Unlock()

	p.completed += delta
	if p.total <= 0 {
		return
	}
	if p.completed > p.total {
		p.completed = p.total
	}
	now := p.now()
	for p.nextPercent <= 100 && p.completed*100 >= p.nextPercent*p.total {
		fmt.Fprintf(
			p.out,
			"[%s] [ingest] progress=%d%% completed=%d total=%d unit=%s mode=%s elapsed_s=%.1f%s\n",
			now.UTC().Format(time.RFC3339),
			p.nextPercent,
			p.completed,
			p.total,
			p.unit,
			p.mode,
			now.Sub(p.started).Seconds(),
			progressDetail(detail),
		)
		p.nextPercent += 5
	}
}

func progressDetail(detail string) string {
	detail = strings.TrimSpace(detail)
	if detail == "" {
		return ""
	}
	return " " + detail
}
