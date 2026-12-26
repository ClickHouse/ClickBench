package main

// Tests for the request-splitting path (--requests-per-frame): chunking must
// partition a shard's specs in order, and the union of the chunked frame
// bodies must decode to exactly the same sample stream as the whole frame.

import (
	"net/http"
	"net/http/httptest"
	"testing"
	"time"

	"github.com/golang/snappy"
	"github.com/prometheus/prometheus/prompb"
	writev2 "github.com/prometheus/prometheus/prompb/io/prometheus/write/v2"
)

func TestChunkSpecsPartition(t *testing.T) {
	m := newModel(defaultKnobs())
	specs := buildSortedSpecs(m)
	shard := shardSpecs(specs, 8)[3]

	cases := []int{1, 2, 3, 7, 16, len(shard), len(shard) + 100, 0, -1}
	for _, k := range cases {
		chunks := chunkSpecs(shard, k)
		want := k
		if want < 1 {
			want = 1
		}
		if want > len(shard) {
			want = len(shard)
		}
		if len(chunks) != want {
			t.Errorf("chunkSpecs(k=%d): got %d chunks, want %d", k, len(chunks), want)
			continue
		}
		// Sizes near-equal and the concatenation reproduces the shard in order.
		total := 0
		for i, c := range chunks {
			if len(c) == 0 {
				t.Errorf("chunkSpecs(k=%d): chunk %d empty", k, i)
			}
			if len(c) > len(chunks[0]) {
				t.Errorf("chunkSpecs(k=%d): chunk %d larger than chunk 0 (%d > %d)", k, i, len(c), len(chunks[0]))
			}
			if len(chunks[0])-len(c) > 1 {
				t.Errorf("chunkSpecs(k=%d): chunk sizes differ by more than 1 (%d vs %d)", k, len(chunks[0]), len(c))
			}
			total += len(c)
		}
		if total != len(shard) {
			t.Errorf("chunkSpecs(k=%d): chunks cover %d specs, want %d", k, total, len(shard))
		}
		at := 0
		for _, c := range chunks {
			for i := range c {
				if &c[i] != &shard[at] {
					t.Fatalf("chunkSpecs(k=%d): chunk element %d is not shard[%d] (order broken)", k, i, at)
				}
				at++
			}
		}
	}
}

type decodedSample struct {
	Timestamp int64
	Value     float64
}

func snappyRaw(t *testing.T, body []byte) []byte {
	t.Helper()
	raw, err := snappy.Decode(nil, body)
	if err != nil {
		t.Fatalf("snappy decode: %v", err)
	}
	return raw
}

func decodeFrame(t *testing.T, body []byte) map[string][]decodedSample {
	t.Helper()
	var wr prompb.WriteRequest
	if err := wr.Unmarshal(snappyRaw(t, body)); err != nil {
		t.Fatalf("proto unmarshal: %v", err)
	}
	out := make(map[string][]decodedSample)
	for _, ts := range wr.Timeseries {
		key := ""
		for _, l := range ts.Labels {
			key += l.Name + "=" + l.Value + ","
		}
		for _, s := range ts.Samples {
			out[key] = append(out[key], decodedSample{Timestamp: s.Timestamp, Value: s.Value})
		}
	}
	return out
}

func decodeFrameV2(t *testing.T, body []byte) map[string][]decodedSample {
	t.Helper()
	var wr writev2.Request
	if err := wr.Unmarshal(snappyRaw(t, body)); err != nil {
		t.Fatalf("v2 proto unmarshal: %v", err)
	}
	if len(wr.Symbols) == 0 || wr.Symbols[0] != "" {
		t.Fatalf("v2 symbols must start with empty string: %#v", wr.Symbols)
	}
	out := make(map[string][]decodedSample)
	for _, ts := range wr.Timeseries {
		if len(ts.LabelsRefs)%2 != 0 {
			t.Fatalf("odd labels_refs length %d", len(ts.LabelsRefs))
		}
		key := ""
		for i := 0; i < len(ts.LabelsRefs); i += 2 {
			nameRef, valueRef := ts.LabelsRefs[i], ts.LabelsRefs[i+1]
			if int(nameRef) >= len(wr.Symbols) || int(valueRef) >= len(wr.Symbols) {
				t.Fatalf("label ref out of range name=%d value=%d symbols=%d", nameRef, valueRef, len(wr.Symbols))
			}
			key += wr.Symbols[nameRef] + "=" + wr.Symbols[valueRef] + ","
		}
		for _, s := range ts.Samples {
			out[key] = append(out[key], decodedSample{Timestamp: s.Timestamp, Value: s.Value})
		}
	}
	return out
}

func requireDecodedEqual(t *testing.T, got, want map[string][]decodedSample) {
	t.Helper()
	if len(got) != len(want) {
		t.Fatalf("series count = %d, want %d", len(got), len(want))
	}
	for key, wantSamples := range want {
		gotSamples := got[key]
		if len(gotSamples) != len(wantSamples) {
			t.Fatalf("series %q sample count = %d, want %d", key, len(gotSamples), len(wantSamples))
		}
		for i := range wantSamples {
			if gotSamples[i] != wantSamples[i] {
				t.Fatalf("series %q sample %d = %+v, want %+v", key, i, gotSamples[i], wantSamples[i])
			}
		}
	}
}

func TestBatchedFrameMatchesEightFrames(t *testing.T) {
	k := defaultKnobs()
	m := newModel(k)
	specs := buildSortedSpecs(m)[:4]
	baseRanges := frameRanges(k.FrameSteps*8, k.FrameSteps)
	batchedRange := frameRanges(k.FrameSteps*8, k.FrameSteps*8)

	want := make(map[string][]decodedSample)
	for _, r := range baseRanges {
		for key, samples := range decodeFrame(t, buildFrame(m, specs, k.Start, k.Step, r.a, r.b, 0, remoteWriteV1)) {
			want[key] = append(want[key], samples...)
		}
	}

	if len(batchedRange) != 1 {
		t.Fatalf("batched range count = %d, want 1", len(batchedRange))
	}
	r := batchedRange[0]
	got := decodeFrame(t, buildFrame(m, specs, k.Start, k.Step, r.a, r.b, 0, remoteWriteV1))
	requireDecodedEqual(t, got, want)
}

func TestChunkedFramesMatchWholeFrame(t *testing.T) {
	k := defaultKnobs()
	k.TSJitter = true
	m := newModel(k)
	specs := buildSortedSpecs(m)
	shard := shardSpecs(specs, 4)[1]
	r := frameRange{a: 30, b: 60}
	const shiftMS = int64(123000)

	whole := decodeFrame(t, buildFrame(m, shard, k.Start, k.Step, r.a, r.b, shiftMS, remoteWriteV1))

	for _, nChunks := range []int{2, 5, 16} {
		merged := make(map[string][]decodedSample)
		for _, chunk := range chunkSpecs(shard, nChunks) {
			for key, samples := range decodeFrame(t, buildFrame(m, chunk, k.Start, k.Step, r.a, r.b, shiftMS, remoteWriteV1)) {
				if _, dup := merged[key]; dup {
					t.Fatalf("nChunks=%d: series %q appears in more than one chunk", nChunks, key)
				}
				merged[key] = samples
			}
		}
		requireDecodedEqual(t, merged, whole)
	}
}

func TestV1AndV2FramesMatchSamples(t *testing.T) {
	k := defaultKnobs()
	k.TSJitter = true
	m := newModel(k)
	specs := buildSortedSpecs(m)[:8]
	r := frameRange{a: 10, b: 40}
	const shiftMS = int64(456000)
	v1 := decodeFrame(t, buildFrame(m, specs, k.Start, k.Step, r.a, r.b, shiftMS, remoteWriteV1))
	v2 := decodeFrameV2(t, buildFrame(m, specs, k.Start, k.Step, r.a, r.b, shiftMS, remoteWriteV2))
	requireDecodedEqual(t, v2, v1)
}

func TestParseRemoteWriteVersion(t *testing.T) {
	if _, err := parseRemoteWriteVersion(3); err == nil {
		t.Fatal("expected error for version 3")
	}
	got, err := parseRemoteWriteVersion(2)
	if err != nil {
		t.Fatalf("version 2: %v", err)
	}
	if got != remoteWriteV2 {
		t.Fatalf("got %d, want %d", got, remoteWriteV2)
	}
}

func TestRemoteWriteRetryStats(t *testing.T) {
	attempts := 0
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		attempts++
		if attempts == 1 {
			http.Error(w, "retry", http.StatusServiceUnavailable)
			return
		}
		w.WriteHeader(http.StatusNoContent)
	}))
	defer server.Close()

	stats, err := postRemoteWriteMeasured(server.Client(), server.URL, []byte("body"), remoteWriteV1, 0)
	if err != nil {
		t.Fatalf("postRemoteWriteMeasured: %v", err)
	}
	if stats.Requests != 2 || stats.Retries != 1 || stats.Responses5xx != 1 {
		t.Fatalf("unexpected retry stats: %+v", stats)
	}
}

func TestFrameSkewStaysBelowPrometheusInOrderLimit(t *testing.T) {
	for _, c := range []struct {
		name         string
		maxMinutes   int
		frameSeconds int64
		want         int
	}{
		{"no time bound", 0, 30 * 15, maxFrameSkew},
		{"S, M, L: 15 s step", 45, 30 * 15, 5},
		{"XL, XXL: 10 s step", 45, 30 * 10, maxFrameSkew},
		{"a frame longer than the bound", 45, 3600, 1},
	} {
		if got := frameSkew(c.maxMinutes, c.frameSeconds); got != c.want {
			t.Errorf("%s: frameSkew = %d, want %d", c.name, got, c.want)
		}
	}
}

func TestSkewBarrierHoldsAtItsBound(t *testing.T) {
	b := newSkewBarrier(2, 5)
	for j := 0; j <= 5; j++ {
		if !b.wait(0, j) {
			t.Fatal("aborted")
		}
		b.complete(0)
	}
	passed := make(chan struct{})
	go func() { b.wait(0, 6); close(passed) }()
	select {
	case <-passed:
		t.Fatal("frame 6 started while the other shard had completed none")
	case <-time.After(50 * time.Millisecond):
	}
	b.complete(1)
	<-passed
}
