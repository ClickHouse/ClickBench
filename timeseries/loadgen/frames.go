package main

// Remote-write frame construction, ported from stream_gen.build_one_frame /
// iter_frames_parallel. Frames are generated in parallel across goroutines
// but always emitted (and POSTed) in window order; only generation is
// parallel, so the timed POST region stays serial and ordered.

import (
	"fmt"
	"sync"

	"github.com/golang/snappy"
	"github.com/prometheus/prometheus/prompb"
	writev2 "github.com/prometheus/prometheus/prompb/io/prometheus/write/v2"
)

type remoteWriteProto int

const (
	remoteWriteV1 remoteWriteProto = 1
	remoteWriteV2 remoteWriteProto = 2
)

func parseRemoteWriteVersion(n int) (remoteWriteProto, error) {
	switch n {
	case int(remoteWriteV1):
		return remoteWriteV1, nil
	case int(remoteWriteV2):
		return remoteWriteV2, nil
	default:
		return 0, fmt.Errorf("--remote-write-version must be 1 or 2, got %d", n)
	}
}

type frameRange struct{ a, b int }

func frameRanges(numSteps, frameSteps int) []frameRange {
	var ranges []frameRange
	for a := 0; a < numSteps; a += frameSteps {
		b := a + frameSteps
		if b > numSteps {
			b = numSteps
		}
		ranges = append(ranges, frameRange{a, b})
	}
	return ranges
}

func seriesTimestamp(m *model, s *spec, start, step int64, i int, shiftMS int64, wobble, span int64) int64 {
	tsMS := (start+int64(i)*step)*1000 + shiftMS
	if !m.tsJitter {
		return tsMS
	}
	offset := int64(s.jitSeed % uint64(span))
	return tsMS + offset + int64(splitmix64(s.jitSeed+uint64(i))%uint64(wobble))
}

// buildFrame builds one snappy-compressed remote-write body for step indices
// [a, b). With ts_jitter on, each series gets a stable phase offset within the
// step and each sample a seeded ms-scale wobble; both stay inside the sample's
// nominal step slot, so per-series timestamps remain strictly increasing.
func buildFrame(m *model, specs []spec, start, step int64, a, b int, shiftMS int64, proto remoteWriteProto) []byte {
	if proto == remoteWriteV2 {
		return buildFrameV2(m, specs, start, step, a, b, shiftMS)
	}
	return buildFrameV1(m, specs, start, step, a, b, shiftMS)
}

func buildFrameV1(m *model, specs []spec, start, step int64, a, b int, shiftMS int64) []byte {
	wobble, span := tsJitterBounds(step)
	wr := prompb.WriteRequest{Timeseries: make([]prompb.TimeSeries, 0, len(specs))}
	for si := range specs {
		s := &specs[si]
		// The remote-write spec requires label names in sorted order. Most
		// receivers tolerate insertion order, but Thanos Receive rejects the
		// whole request with 409 "out of order labels". sortKey is the
		// name-sorted view of the same label set, so series identity (and
		// result fingerprints) are unchanged for every backend.
		lbls := make([]prompb.Label, 0, len(s.sortKey))
		for _, l := range s.sortKey {
			lbls = append(lbls, prompb.Label{Name: l.name, Value: l.value})
		}
		samples := make([]prompb.Sample, 0, b-a)
		for i := a; i < b; i++ {
			samples = append(samples, prompb.Sample{
				Timestamp: seriesTimestamp(m, s, start, step, i, shiftMS, wobble, span),
				Value:     m.valueAt(s, i),
			})
		}
		wr.Timeseries = append(wr.Timeseries, prompb.TimeSeries{Labels: lbls, Samples: samples})
	}
	data, err := wr.Marshal()
	if err != nil {
		panic(err) // fixed schema, marshal cannot fail
	}
	return snappy.Encode(nil, data)
}

func buildFrameV2(m *model, specs []spec, start, step int64, a, b int, shiftMS int64) []byte {
	wobble, span := tsJitterBounds(step)
	st := writev2.NewSymbolTable()
	req := writev2.Request{Timeseries: make([]writev2.TimeSeries, 0, len(specs))}
	for si := range specs {
		s := &specs[si]
		refs := make([]uint32, 0, len(s.sortKey)*2)
		for _, l := range s.sortKey {
			refs = append(refs, st.Symbolize(l.name), st.Symbolize(l.value))
		}
		samples := make([]writev2.Sample, 0, b-a)
		for i := a; i < b; i++ {
			samples = append(samples, writev2.Sample{
				Timestamp: seriesTimestamp(m, s, start, step, i, shiftMS, wobble, span),
				Value:     m.valueAt(s, i),
			})
		}
		req.Timeseries = append(req.Timeseries, writev2.TimeSeries{
			LabelsRefs: refs,
			Samples:    samples,
		})
	}
	req.Symbols = st.Symbols()
	data, err := req.Marshal()
	if err != nil {
		panic(err) // fixed schema, marshal cannot fail
	}
	return snappy.Encode(nil, data)
}

func frameSampleCount(specs []spec, r frameRange) int64 {
	return int64(len(specs)) * int64(r.b-r.a)
}

// streamFrames generates the given frame ranges with `workers` goroutines and
// calls emit for each body in order. In-flight bodies are bounded so a slow
// receiver does not buffer the whole dataset in RAM.
func streamFrames(m *model, specs []spec, start, step int64, ranges []frameRange, shiftMS int64, workers int, proto remoteWriteProto, emit func(idx int, body []byte) error) error {
	if workers <= 1 {
		for i, r := range ranges {
			if err := emit(i, buildFrame(m, specs, start, step, r.a, r.b, shiftMS, proto)); err != nil {
				return err
			}
		}
		return nil
	}

	inflight := workers * 2
	if inflight < workers+1 {
		inflight = workers + 1
	}
	results := make([]chan []byte, len(ranges))
	jobs := make(chan int)
	var wg sync.WaitGroup
	for w := 0; w < workers; w++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			for idx := range jobs {
				r := ranges[idx]
				// Result channels are buffered (cap 1) so workers never block.
				results[idx] <- buildFrame(m, specs, start, step, r.a, r.b, shiftMS, proto)
			}
		}()
	}

	var emitErr error
	nextSubmit := 0
	for nextYield := 0; nextYield < len(ranges); nextYield++ {
		for nextSubmit < len(ranges) && nextSubmit < nextYield+inflight {
			results[nextSubmit] = make(chan []byte, 1)
			jobs <- nextSubmit
			nextSubmit++
		}
		body := <-results[nextYield]
		results[nextYield] = nil
		if err := emit(nextYield, body); err != nil {
			emitErr = err
			break
		}
	}
	close(jobs)
	wg.Wait()
	return emitErr
}
