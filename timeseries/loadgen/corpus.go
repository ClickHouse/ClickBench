package main

// Deterministic Kubernetes time-series corpus, ported from lib/stream_gen.py.
// Every hash, float operation, and iteration order matches the Python
// reference implementation so both generators produce bit-identical samples.
// The cross-language gate (tools/loadgen_identity.sh) enforces this.

import (
	"crypto/sha256"
	"encoding/binary"
	"encoding/json"
	"fmt"
	"math"
	"os"
	"strconv"
	"strings"
)

const (
	clusterName = "bench"
	jobCadvisor = "cadvisor"
	jobKSM      = "kube-state-metrics"
	jobNode     = "node-exporter"
	jobKubelet  = "kubelet"

	gib = int64(1) << 30
	mib = int64(1) << 20
)

var nonIdleModes = []string{"user", "system", "iowait", "irq", "softirq", "steal", "nice"}
var podPhases = []string{"Pending", "Running", "Succeeded", "Failed", "Unknown"}

// restClientLEBounds are classic histogram upper bounds for
// rest_client_request_duration_seconds_bucket (kubernetes-mixin Kubelet
// "Request duration 99th quantile" panel).
var restClientLEBounds = []string{
	"0.005", "0.01", "0.025", "0.05", "0.1", "0.25", "0.5", "1", "2.5", "5", "10", "+Inf",
}
var restClientVerbs = []string{"GET", "PUT", "POST", "PATCH", "DELETE"}

// neumaierSum mirrors CPython 3.12+ builtin sum() over floats, which uses
// Neumaier compensated summation (CPython gh-100425). stream_gen.py calls
// sum() on the non-idle slopes and per-cpu slope totals; a naive left-to-right
// accumulation diverges from the Python reference by 1 ULP on some series.
func neumaierSum(values []float64) float64 {
	sum, c := 0.0, 0.0
	for _, x := range values {
		t := sum + x
		if math.Abs(sum) >= math.Abs(x) {
			c += (sum - t) + x
		} else {
			c += (x - t) + sum
		}
		sum = t
	}
	return sum + c
}

// stableHash mirrors stream_gen.stable_hash: sha256 over "\x1f"-joined string
// parts, first 8 bytes big-endian as an unsigned 64-bit integer.
func stableHash(parts ...string) uint64 {
	h := sha256.Sum256([]byte(strings.Join(parts, "\x1f")))
	return binary.BigEndian.Uint64(h[:8])
}

// tsWobbleMS mirrors stream_gen.TS_WOBBLE_MS: per-sample timestamp wobble
// range. Each series also gets a stable phase offset in
// [0, step_ms - wobble), so every sample stays inside its nominal step slot
// and per-series timestamps are strictly increasing.
const tsWobbleMS = int64(1000)

// splitmix64 mirrors stream_gen.splitmix64.
func splitmix64(x uint64) uint64 {
	x += 0x9E3779B97F4A7C15
	x = (x ^ (x >> 30)) * 0xBF58476D1CE4E5B9
	x = (x ^ (x >> 27)) * 0x94D049BB133111EB
	return x ^ (x >> 31)
}

// tsJitterBounds mirrors stream_gen.ts_jitter_bounds.
func tsJitterBounds(step int64) (wobble, span int64) {
	stepMS := step * 1000
	wobble = tsWobbleMS
	if stepMS < 2*tsWobbleMS {
		wobble = stepMS / 2
		if wobble < 1 {
			wobble = 1
		}
	}
	return wobble, stepMS - wobble
}

// tsJitterSeed mirrors stream_gen.ts_jitter_seed over the sorted label pairs.
func tsJitterSeed(seed string, sortedLbls []label) uint64 {
	parts := make([]string, 0, 2+2*len(sortedLbls))
	parts = append(parts, seed, "ts_jitter")
	for _, l := range sortedLbls {
		parts = append(parts, l.name, l.value)
	}
	return stableHash(parts...)
}

// hexN mirrors stream_gen._hex: lowercase hex without leading zeros, first n
// characters, left-padded with '0' to n.
func hexN(n int, parts ...string) string {
	s := strconv.FormatUint(stableHash(parts...), 16)
	if len(s) > n {
		s = s[:n]
	}
	if len(s) < n {
		s = strings.Repeat("0", n-len(s)) + s
	}
	return s
}

// knobs mirrors the argparse namespace consumed by stream_gen.ClusterModel.
type knobs struct {
	Seed             int
	Scale            int
	Nodes            int
	Namespaces       int
	PodsPerNS        int
	ContainersPerPod int
	CPUsPerNode      int
	WorkloadsPerNS   int
	Start            int64
	Step             int64
	NumSteps         int
	FrameSteps       int
	TSJitter         bool
}

type manifestKnobs struct {
	Seed             int `json:"seed"`
	Scale            int `json:"scale"`
	Nodes            int `json:"nodes"`
	Namespaces       int `json:"namespaces"`
	PodsPerNS        int `json:"pods_per_ns"`
	ContainersPerPod int `json:"containers_per_pod"`
	CPUsPerNode      int `json:"cpus_per_node"`
	WorkloadsPerNS   int `json:"workloads_per_ns"`
	TSJitter         int `json:"ts_jitter"`
}

type manifestTopology struct {
	Nodes            int `json:"nodes"`
	Namespaces       int `json:"namespaces"`
	Pods             int `json:"pods"`
	ContainersPerPod int `json:"containers_per_pod"`
	CPUsPerNode      int `json:"cpus_per_node"`
}

type manifest struct {
	Knobs        *manifestKnobs    `json:"knobs"`
	Topology     *manifestTopology `json:"topology"`
	Seed         *int              `json:"seed"`
	StartUnix    int64             `json:"start_unix"`
	StepSeconds  int64             `json:"step_seconds"`
	NumSteps     int               `json:"num_steps"`
	FrameSteps   *int              `json:"frame_steps"`
	TotalSamples int64             `json:"total_samples"`
	NumFrames    int               `json:"num_frames"`
}

func loadManifest(path string) (*manifest, error) {
	data, err := os.ReadFile(path)
	if err != nil {
		return nil, err
	}
	var m manifest
	if err := json.Unmarshal(data, &m); err != nil {
		return nil, fmt.Errorf("parse %s: %w", path, err)
	}
	return &m, nil
}

// resolveKnobs mirrors stream_gen.corpus_from_manifest: prefer stored knobs
// with the window forced from the top-level manifest fields; fall back to a
// topology-derived reconstruction for legacy manifests without knobs.
func (m *manifest) resolveKnobs() knobs {
	frameSteps := 30
	if m.FrameSteps != nil {
		frameSteps = *m.FrameSteps
	}
	if m.Knobs != nil {
		return knobs{
			Seed:             m.Knobs.Seed,
			Scale:            m.Knobs.Scale,
			Nodes:            m.Knobs.Nodes,
			Namespaces:       m.Knobs.Namespaces,
			PodsPerNS:        m.Knobs.PodsPerNS,
			ContainersPerPod: m.Knobs.ContainersPerPod,
			CPUsPerNode:      m.Knobs.CPUsPerNode,
			WorkloadsPerNS:   m.Knobs.WorkloadsPerNS,
			Start:            m.StartUnix,
			Step:             m.StepSeconds,
			NumSteps:         m.NumSteps,
			FrameSteps:       frameSteps,
			// Manifests generated before the jitter knob existed are
			// unjittered (matches stream_gen.corpus_from_manifest).
			TSJitter: m.Knobs.TSJitter != 0,
		}
	}
	seed := 1729
	if m.Seed != nil {
		seed = *m.Seed
	}
	topo := m.Topology
	if topo == nil {
		topo = &manifestTopology{Nodes: 10, Namespaces: 20, Pods: 200, ContainersPerPod: 2, CPUsPerNode: 4}
	}
	ns := topo.Namespaces
	if ns < 1 {
		ns = 1
	}
	podsPerNS := topo.Pods / ns
	if podsPerNS < 1 {
		podsPerNS = 1
	}
	containersPerPod := topo.ContainersPerPod
	if containersPerPod == 0 {
		containersPerPod = 2
	}
	cpusPerNode := topo.CPUsPerNode
	if cpusPerNode == 0 {
		cpusPerNode = 4
	}
	return knobs{
		Seed:             seed,
		Scale:            1,
		Nodes:            topo.Nodes,
		Namespaces:       ns,
		PodsPerNS:        podsPerNS,
		ContainersPerPod: containersPerPod,
		CPUsPerNode:      cpusPerNode,
		WorkloadsPerNS:   0,
		Start:            m.StartUnix,
		Step:             m.StepSeconds,
		NumSteps:         m.NumSteps,
		FrameSteps:       frameSteps,
		TSJitter:         false,
	}
}

type container struct {
	name, image string
}

type pod struct {
	namespace, name, node, deployment, replicaset, phase string
	containers                                           []container
}

type replicaset struct {
	namespace, name, deployment string
}

// model mirrors stream_gen.ClusterModel.
type model struct {
	seed        string // str(seed), the form every stable_hash call uses
	cpusPerNode int
	step        int64
	tsJitter    bool
	nodes       []string
	namespaces  []string
	pods        []pod
	replicasets []replicaset
}

func newModel(k knobs) *model {
	m := &model{
		seed:        strconv.Itoa(k.Seed),
		cpusPerNode: k.CPUsPerNode,
		step:        k.Step,
		tsJitter:    k.TSJitter,
	}
	scale := k.Scale
	if scale < 1 {
		scale = 1
	}
	podsPerNS := k.PodsPerNS * scale
	deploymentsPerNS := k.WorkloadsPerNS
	if deploymentsPerNS == 0 {
		deploymentsPerNS = podsPerNS / 5
		if deploymentsPerNS < 1 {
			deploymentsPerNS = 1
		}
	}

	for n := 0; n < k.Nodes; n++ {
		m.nodes = append(m.nodes, "node-"+strconv.Itoa(n))
	}
	gidx := 0
	usedPods := make(map[string]struct{})
	for nsIdx := 0; nsIdx < k.Namespaces; nsIdx++ {
		ns := "ns-" + strconv.Itoa(nsIdx)
		m.namespaces = append(m.namespaces, ns)
		type deployment struct{ deploy, rs string }
		deployments := make([]deployment, 0, deploymentsPerNS)
		for d := 0; d < deploymentsPerNS; d++ {
			deploy := ns + "-app-" + strconv.Itoa(d)
			rs := deploy + "-" + hexN(5, m.seed, ns, "rs", strconv.Itoa(d))
			deployments = append(deployments, deployment{deploy, rs})
			m.replicasets = append(m.replicasets, replicaset{namespace: ns, name: rs, deployment: deploy})
		}
		for p := 0; p < podsPerNS; p++ {
			d := deployments[p%len(deployments)]
			podName := d.rs + "-" + hexN(5, m.seed, ns, "pod", strconv.Itoa(p))
			// The 5-char pod hash can collide at high pod counts, producing
			// two pods with identical labels (a duplicate series that ES
			// rejects as a version conflict and other TSDBs double-count).
			// Widen only the colliding suffix so lower scales stay
			// byte-identical. Mirrors stream_gen.ClusterModel.
			if _, ok := usedPods[podName]; ok {
				for width := 6; ; width++ {
					cand := d.rs + "-" + hexN(width, m.seed, ns, "pod", strconv.Itoa(p))
					if _, taken := usedPods[cand]; !taken {
						podName = cand
						break
					}
				}
			}
			usedPods[podName] = struct{}{}
			node := m.nodes[gidx%len(m.nodes)]
			gidx++
			phase := "Running"
			if stableHash(m.seed, podName, "phase")%20 == 0 {
				phase = "Pending"
			}
			containers := make([]container, 0, k.ContainersPerPod)
			for c := 0; c < k.ContainersPerPod; c++ {
				containers = append(containers, container{
					name:  "container-" + strconv.Itoa(c),
					image: "registry.k8s.io/app-" + strconv.Itoa(c) + ":v1.0",
				})
			}
			m.pods = append(m.pods, pod{
				namespace:  ns,
				name:       podName,
				node:       node,
				deployment: d.deploy,
				replicaset: d.rs,
				phase:      phase,
				containers: containers,
			})
		}
	}
	return m
}

func (m *model) containerCPURate(ns, pod, ctr string) float64 {
	return float64(stableHash(m.seed, ns, pod, ctr, "cpu_rate")%50+1) / 100.0
}

// containerMemWorkingSet is a constant per-series gauge; see the comment in
// stream_gen.py for why gauges are constant.
func (m *model) containerMemWorkingSet(ns, pod, ctr string) float64 {
	return float64((int64(stableHash(m.seed, ns, pod, ctr, "ws_base")%449) + 64) * mib)
}

func (m *model) containerCPURequest(ns, pod, ctr string) float64 {
	return float64(stableHash(m.seed, ns, pod, ctr, "cpu_req")%5+1) / 10.0
}

func (m *model) containerMemRequest(ns, pod, ctr string) float64 {
	return float64((int64(stableHash(m.seed, ns, pod, ctr, "mem_req")%8) + 1) * 64 * mib)
}

// nodeNonIdleSlopes returns per-mode slopes indexed like nonIdleModes.
func (m *model) nodeNonIdleSlopes(node string, cpu int) []float64 {
	slopes := make([]float64, len(nonIdleModes))
	for i, mode := range nonIdleModes {
		slopes[i] = float64(stableHash(m.seed, node, strconv.Itoa(cpu), mode)%5+1) / 100.0
	}
	return slopes
}

func (m *model) nodeMemTotal() int64 { return 32 * gib }

func (m *model) nodeMemAvailable(node string) float64 {
	frac := 0.3 + float64(stableHash(m.seed, node, "mem_avail")%40)/100.0
	return float64(m.nodeMemTotal()) * frac
}
