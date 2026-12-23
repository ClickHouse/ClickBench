package main

// Golden tests against values sampled from the Python reference generator
// (lib/stream_gen.py) at the default knobs (seed=1729, scale=1, nodes=10,
// namespaces=20, pods_per_ns=10, containers_per_pod=2, cpus_per_node=4,
// start=1704067200, step=15, num_steps=240, frame_steps=30). Float values are
// compared by exact IEEE754 bit pattern. The full cross-language gate lives
// in tools/loadgen_identity.sh; these tests catch corpus regressions without
// needing Python.

import (
	"fmt"
	"math"
	"testing"
)

func defaultKnobs() knobs {
	return knobs{
		Seed: 1729, Scale: 1, Nodes: 10, Namespaces: 20, PodsPerNS: 10,
		ContainersPerPod: 2, CPUsPerNode: 4, WorkloadsPerNS: 0,
		Start: 1704067200, Step: 15, NumSteps: 240, FrameSteps: 30,
	}
}

func bits(v float64) string {
	return fmt.Sprintf("%016x", math.Float64bits(v))
}

func TestStableHash(t *testing.T) {
	cases := []struct {
		parts []string
		want  uint64
	}{
		{[]string{"1729", "node-0", "0", "user"}, 617378076518095565},
		{[]string{"1729", "ns-0", "rs", "0"}, 10871218099110804821},
		{[]string{"x"}, 3274422879871479876},
	}
	for _, c := range cases {
		if got := stableHash(c.parts...); got != c.want {
			t.Errorf("stableHash(%v) = %d, want %d", c.parts, got, c.want)
		}
	}
	if got := hexN(5, "1729", "ns-0", "rs", "0"); got != "96de5" {
		t.Errorf("hexN = %q, want %q", got, "96de5")
	}
}

func TestTimestampJitterGolden(t *testing.T) {
	if got := splitmix64(1); got != 10451216379200822465 {
		t.Errorf("splitmix64(1) = %d", got)
	}
	if got := splitmix64(0xDEADBEEF); got != 5395234354446855067 {
		t.Errorf("splitmix64(0xDEADBEEF) = %d", got)
	}
	if w, s := tsJitterBounds(15); w != 1000 || s != 14000 {
		t.Errorf("tsJitterBounds(15) = %d,%d", w, s)
	}
	if w, s := tsJitterBounds(1); w != 500 || s != 500 {
		t.Errorf("tsJitterBounds(1) = %d,%d", w, s)
	}

	k := defaultKnobs()
	k.TSJitter = true
	m := newModel(k)
	specs := buildSortedSpecs(m)
	// Python reference: per-series jitter seed, phase offset, and jittered
	// timestamps at step indices 0 and 239 (start=1704067200, step=15).
	cases := []struct {
		idx   int
		seed  uint64
		ts0   int64
		ts239 int64
	}{
		{0, 8908161344334154577, 1704067201404, 1704070785767},
		{3856, 10488589232838571520, 1704067202286, 1704070786878},
		{6911, 17940540206218347148, 1704067211427, 1704070796327},
	}
	wobble, span := tsJitterBounds(k.Step)
	for _, c := range cases {
		s := &specs[c.idx]
		if s.jitSeed != c.seed {
			t.Errorf("specs[%d].jitSeed = %d, want %d", c.idx, s.jitSeed, c.seed)
			continue
		}
		offset := int64(s.jitSeed % uint64(span))
		ts := func(i int) int64 {
			return (k.Start+int64(i)*k.Step)*1000 + offset +
				int64(splitmix64(s.jitSeed+uint64(i))%uint64(wobble))
		}
		if got := ts(0); got != c.ts0 {
			t.Errorf("specs[%d] ts(0) = %d, want %d", c.idx, got, c.ts0)
		}
		if got := ts(239); got != c.ts239 {
			t.Errorf("specs[%d] ts(239) = %d, want %d", c.idx, got, c.ts239)
		}
	}
}

func TestTopologyGolden(t *testing.T) {
	m := newModel(defaultKnobs())
	if len(m.pods) != 200 || len(m.replicasets) != 40 {
		t.Fatalf("pods=%d replicasets=%d, want 200/40", len(m.pods), len(m.replicasets))
	}
	p0 := m.pods[0]
	if p0.namespace != "ns-0" || p0.name != "ns-0-app-0-96de5-df5b9" || p0.node != "node-0" ||
		p0.phase != "Running" || p0.replicaset != "ns-0-app-0-96de5" || p0.deployment != "ns-0-app-0" {
		t.Errorf("pods[0] = %+v", p0)
	}
	p42 := m.pods[42]
	if p42.namespace != "ns-4" || p42.name != "ns-4-app-0-9fe84-a08e6" || p42.node != "node-2" || p42.phase != "Running" {
		t.Errorf("pods[42] = %+v", p42)
	}
	pending := 0
	for _, p := range m.pods {
		if p.phase == "Pending" {
			pending++
		}
	}
	if pending != 10 {
		t.Errorf("pending pods = %d, want 10", pending)
	}
}

func TestSortedSpecsGolden(t *testing.T) {
	m := newModel(defaultKnobs())
	specs := buildSortedSpecs(m)
	if len(specs) != 7512 {
		t.Fatalf("series_count = %d, want 7512", len(specs))
	}

	type golden struct {
		idx      int
		name     string
		i        int
		wantBits string
	}
	cases := []golden{
		{0, ":node_memory_MemAvailable_bytes:sum", 0, "42458f5c28f5c28f"},
		{0, ":node_memory_MemAvailable_bytes:sum", 239, "42458f5c28f5c28f"},
		{1, "cluster:node_cpu:ratio_rate5m", 0, "3fcc000000000000"},
		{3856, "kube_pod_container_resource_requests", 0, "3fb999999999999a"},
		{6911, "node_namespace_pod_container:container_cpu_usage_seconds_total:sum_rate5m", 0, "3fdeb851eb851eb8"},
	}
	for _, c := range cases {
		s := &specs[c.idx]
		name := labelValue(s.labels, "__name__")
		if name != c.name {
			t.Errorf("specs[%d].__name__ = %q, want %q", c.idx, name, c.name)
			continue
		}
		if got := bits(m.valueAt(s, c.i)); got != c.wantBits {
			t.Errorf("specs[%d] (%s) value at i=%d bits = %s, want %s", c.idx, c.name, c.i, got, c.wantBits)
		}
	}

	// specs[3856] full sorted label set (spot-checks the sort order too).
	wantKey := []label{
		{"__name__", "kube_pod_container_resource_requests"},
		{"cluster", "bench"},
		{"container", "container-0"},
		{"job", "kube-state-metrics"},
		{"namespace", "ns-18"},
		{"node", "node-7"},
		{"pod", "ns-18-app-1-adc6b-10f74"},
		{"resource", "cpu"},
		{"unit", "core"},
	}
	got := specs[3856].sortKey
	if len(got) != len(wantKey) {
		t.Fatalf("specs[3856] sortKey len = %d, want %d", len(got), len(wantKey))
	}
	for i := range wantKey {
		if got[i] != wantKey[i] {
			t.Errorf("specs[3856] sortKey[%d] = %v, want %v", i, got[i], wantKey[i])
		}
	}
}

func TestValueFunctionsGolden(t *testing.T) {
	m := newModel(defaultKnobs())
	specs := buildSortedSpecs(m)

	find := func(match func(s *spec) bool) *spec {
		for i := range specs {
			if match(&specs[i]) {
				return &specs[i]
			}
		}
		t.Fatal("series not found")
		return nil
	}
	byLabels := func(want map[string]string) *spec {
		return find(func(s *spec) bool {
			for k, v := range want {
				if labelValue(s.labels, k) != v {
					return false
				}
			}
			return true
		})
	}

	if got := bits(m.containerCPURate("ns-0", "ns-0-app-0-96de5-df5b9", "container-0")); got != "3fb1eb851eb851ec" {
		t.Errorf("containerCPURate bits = %s", got)
	}
	if got := bits(m.nodeMemAvailable("node-3")); got != "420d70a3d70a3d70" {
		t.Errorf("nodeMemAvailable(node-3) bits = %s", got)
	}

	nsCPUReq := byLabels(map[string]string{
		"__name__": "namespace_cpu:kube_pod_container_resource_requests:sum", "namespace": "ns-7",
	})
	if got := bits(m.valueAt(nsCPUReq, 0)); got != "4019999999999999" {
		t.Errorf("ns-7 cpu requests sum bits = %s", got)
	}

	userCPU := byLabels(map[string]string{
		"__name__": "node_cpu_seconds_total", "instance": "node-0:9100", "cpu": "0", "mode": "user",
	})
	if got := bits(userCPU.f); got != "3f847ae147ae147b" {
		t.Errorf("user slope bits = %s", got)
	}
	if got := bits(m.valueAt(userCPU, 239)); got != "4041eccccccccccd" {
		t.Errorf("user v239 bits = %s", got)
	}

	idleCPU := byLabels(map[string]string{
		"__name__": "node_cpu_seconds_total", "instance": "node-5:9100", "cpu": "2", "mode": "idle",
	})
	if got := bits(idleCPU.f); got != "3fe8a3d70a3d70a4" {
		t.Errorf("idle slope bits = %s", got)
	}
	if got := bits(m.valueAt(idleCPU, 101)); got != "40923a3333333333" {
		t.Errorf("idle v101 bits = %s", got)
	}

	rss := byLabels(map[string]string{
		"__name__": "container_memory_rss", "pod": "ns-0-app-0-96de5-df5b9", "container": "container-1",
	})
	if got := bits(m.valueAt(rss, 0)); got != "41b2a80000000000" {
		t.Errorf("rss v0 bits = %s", got)
	}
}

func labelValue(labels []label, name string) string {
	for _, l := range labels {
		if l.name == name {
			return l.value
		}
	}
	return ""
}
