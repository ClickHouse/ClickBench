package main

// Series spec enumeration ported from stream_gen.iter_series_specs /
// build_sorted_specs. Label insertion order matches the Python dict
// construction order so serialized frames are byte-comparable, and the final
// sort matches Python's sort key tuple(sorted(labels.items())).

import "sort"

type valueKind uint8

const (
	kindConst valueKind = iota
	kindLinear
	kindWS
	kindWSFrac
	kindMemAvail
	kindMemAvailSum
)

type label struct {
	name, value string
}

type spec struct {
	labels []label // Python dict insertion order
	kind   valueKind
	f      float64 // const value, linear slope, or ws_frac fraction
	ns     string  // ws / ws_frac params
	pod    string
	ctr    string
	node   string // mem_avail param
	// sortKey is the sorted label list used for ordering (computed once).
	sortKey []label
	// jitSeed drives the timestamp phase offset and per-sample wobble.
	jitSeed uint64
}

// valueAt mirrors stream_gen._value_at for step index i.
func (m *model) valueAt(s *spec, i int) float64 {
	switch s.kind {
	case kindConst:
		return s.f
	case kindLinear:
		return s.f * float64(int64(i)*m.step)
	case kindWS:
		return m.containerMemWorkingSet(s.ns, s.pod, s.ctr)
	case kindWSFrac:
		return s.f * m.containerMemWorkingSet(s.ns, s.pod, s.ctr)
	case kindMemAvail:
		return m.nodeMemAvailable(s.node)
	case kindMemAvailSum:
		total := 0.0
		for _, node := range m.nodes {
			total += m.nodeMemAvailable(node)
		}
		return total
	}
	panic("unknown series kind")
}

func buildSortedSpecs(m *model) []spec {
	specs := iterSeriesSpecs(m)
	for i := range specs {
		specs[i].sortKey = sortedLabels(specs[i].labels)
		specs[i].jitSeed = tsJitterSeed(m.seed, specs[i].sortKey)
	}
	sort.SliceStable(specs, func(a, b int) bool {
		return labelsLess(specs[a].sortKey, specs[b].sortKey)
	})
	return specs
}

func sortedLabels(in []label) []label {
	out := make([]label, len(in))
	copy(out, in)
	sort.Slice(out, func(i, j int) bool {
		if out[i].name != out[j].name {
			return out[i].name < out[j].name
		}
		return out[i].value < out[j].value
	})
	return out
}

// labelsLess compares two sorted label lists the way Python compares
// tuples of (name, value) string pairs.
func labelsLess(a, b []label) bool {
	n := len(a)
	if len(b) < n {
		n = len(b)
	}
	for i := 0; i < n; i++ {
		if a[i].name != b[i].name {
			return a[i].name < b[i].name
		}
		if a[i].value != b[i].value {
			return a[i].value < b[i].value
		}
	}
	return len(a) < len(b)
}

func iterSeriesSpecs(m *model) []spec {
	var specs []spec
	emit := func(labels []label, kind valueKind, s spec) {
		s.labels = labels
		s.kind = kind
		specs = append(specs, s)
	}

	// --- cAdvisor -----------------------------------------------------------
	for pi := range m.pods {
		p := &m.pods[pi]
		cadvisorInstance := p.node + ":10250"
		for _, ctr := range p.containers {
			base := []label{
				{"cluster", clusterName},
				{"namespace", p.namespace},
				{"pod", p.name},
				{"container", ctr.name},
				{"image", ctr.image},
				{"instance", cadvisorInstance},
				{"job", jobCadvisor},
			}
			withName := func(name string) []label {
				l := make([]label, len(base), len(base)+1)
				copy(l, base)
				return append(l, label{"__name__", name})
			}
			emit(withName("container_cpu_usage_seconds_total"), kindLinear,
				spec{f: m.containerCPURate(p.namespace, p.name, ctr.name)})
			wsSpec := spec{ns: p.namespace, pod: p.name, ctr: ctr.name}
			emit(withName("container_memory_working_set_bytes"), kindWS, wsSpec)
			rss := wsSpec
			rss.f = 0.75
			emit(withName("container_memory_rss"), kindWSFrac, rss)
			cache := wsSpec
			cache.f = 0.15
			emit(withName("container_memory_cache"), kindWSFrac, cache)
			emit(withName("container_memory_swap"), kindConst, spec{f: 0.0})
			// FS IOPS counters for kubernetes-mixin Compute Resources ceil(IOPS) panels.
			withFS := func(name string) []label {
				l := make([]label, len(base), len(base)+2)
				copy(l, base)
				return append(l, label{"device", "sda"}, label{"__name__", name})
			}
			readsSlope := 0.1 + float64(stableHash(m.seed, p.namespace, p.name, ctr.name, "fs_reads")%1000)/100.0
			writesSlope := 0.05 + float64(stableHash(m.seed, p.namespace, p.name, ctr.name, "fs_writes")%500)/100.0
			emit(withFS("container_fs_reads_total"), kindLinear, spec{f: readsSlope})
			emit(withFS("container_fs_writes_total"), kindLinear, spec{f: writesSlope})
		}
	}

	// --- kube-state-metrics -------------------------------------------------
	for pi := range m.pods {
		p := &m.pods[pi]
		emit([]label{
			{"cluster", clusterName},
			{"job", jobKSM},
			{"__name__", "kube_pod_info"},
			{"namespace", p.namespace},
			{"pod", p.name},
			{"node", p.node},
			{"created_by_kind", "ReplicaSet"},
			{"created_by_name", p.replicaset},
			{"host_network", "false"},
		}, kindConst, spec{f: 1.0})
		for _, phase := range podPhases {
			v := 0.0
			if phase == p.phase {
				v = 1.0
			}
			emit([]label{
				{"cluster", clusterName},
				{"job", jobKSM},
				{"__name__", "kube_pod_status_phase"},
				{"namespace", p.namespace},
				{"pod", p.name},
				{"phase", phase},
			}, kindConst, spec{f: v})
		}
		emit([]label{
			{"cluster", clusterName},
			{"job", jobKSM},
			{"__name__", "kube_pod_owner"},
			{"namespace", p.namespace},
			{"pod", p.name},
			{"owner_kind", "ReplicaSet"},
			{"owner_name", p.replicaset},
			{"owner_is_controller", "true"},
		}, kindConst, spec{f: 1.0})
		for _, ctr := range p.containers {
			cpuReq := m.containerCPURequest(p.namespace, p.name, ctr.name)
			memReq := m.containerMemRequest(p.namespace, p.name, ctr.name)
			rl := func(name, resource, unit string) []label {
				return []label{
					{"cluster", clusterName},
					{"job", jobKSM},
					{"namespace", p.namespace},
					{"pod", p.name},
					{"container", ctr.name},
					{"node", p.node},
					{"__name__", name},
					{"resource", resource},
					{"unit", unit},
				}
			}
			emit(rl("kube_pod_container_resource_requests", "cpu", "core"), kindConst, spec{f: cpuReq})
			emit(rl("kube_pod_container_resource_limits", "cpu", "core"), kindConst, spec{f: cpuReq * 2})
			emit(rl("kube_pod_container_resource_requests", "memory", "byte"), kindConst, spec{f: memReq})
			emit(rl("kube_pod_container_resource_limits", "memory", "byte"), kindConst, spec{f: memReq * 2})
		}
	}

	for _, rs := range m.replicasets {
		emit([]label{
			{"cluster", clusterName},
			{"job", jobKSM},
			{"__name__", "kube_replicaset_owner"},
			{"namespace", rs.namespace},
			{"replicaset", rs.name},
			{"owner_kind", "Deployment"},
			{"owner_name", rs.deployment},
			{"owner_is_controller", "true"},
		}, kindConst, spec{f: 1.0})
	}

	for _, node := range m.nodes {
		nodeRes := func(name, resource, unit string) []label {
			return []label{
				{"cluster", clusterName},
				{"job", jobKSM},
				{"__name__", name},
				{"node", node},
				{"resource", resource},
				{"unit", unit},
			}
		}
		emit(nodeRes("kube_node_status_allocatable", "cpu", "core"), kindConst,
			spec{f: float64(m.cpusPerNode)})
		emit(nodeRes("kube_node_status_allocatable", "memory", "byte"), kindConst,
			spec{f: float64(m.nodeMemTotal()) * 0.95})
		emit(nodeRes("kube_node_status_capacity", "cpu", "core"), kindConst,
			spec{f: float64(m.cpusPerNode)})
		emit(nodeRes("kube_node_status_capacity", "memory", "byte"), kindConst,
			spec{f: float64(m.nodeMemTotal())})
	}

	// --- node-exporter ------------------------------------------------------
	for _, node := range m.nodes {
		neInstance := node + ":9100"
		for cpu := 0; cpu < m.cpusPerNode; cpu++ {
			slopes := m.nodeNonIdleSlopes(node, cpu)
			// Python: idle = 1.0 - sum(slopes.values()), where sum() is
			// CPython's compensated float summation.
			idle := 1.0 - neumaierSum(slopes)
			emitCPU := func(mode string, slope float64) {
				emit([]label{
					{"cluster", clusterName},
					{"__name__", "node_cpu_seconds_total"},
					{"instance", neInstance},
					{"job", jobNode},
					{"cpu", itoa(cpu)},
					{"mode", mode},
				}, kindLinear, spec{f: slope})
			}
			for i, mode := range nonIdleModes {
				emitCPU(mode, slopes[i])
			}
			emitCPU("idle", idle)
		}
		nodeLabels := func(name string) []label {
			return []label{
				{"cluster", clusterName},
				{"__name__", name},
				{"instance", neInstance},
				{"job", jobNode},
			}
		}
		emit(nodeLabels("node_memory_MemTotal_bytes"), kindConst, spec{f: float64(m.nodeMemTotal())})
		emit(nodeLabels("node_memory_MemAvailable_bytes"), kindMemAvail, spec{node: node})
		load := 0.5 + float64(stableHash(m.seed, node, "load")%200)/100.0
		emit(nodeLabels("node_load1"), kindConst, spec{f: load})
	}

	// --- kubelet classic histogram (rest client request duration) -----------
	for _, node := range m.nodes {
		kubeletInstance := node + ":10250"
		for _, verb := range restClientVerbs {
			baseSlope := 0.01 + float64(stableHash(m.seed, node, "rest_client", verb)%100)/10000.0
			for idx, le := range restClientLEBounds {
				emit([]label{
					{"cluster", clusterName},
					{"job", jobKubelet},
					{"__name__", "rest_client_request_duration_seconds_bucket"},
					{"instance", kubeletInstance},
					{"verb", verb},
					{"le", le},
				}, kindLinear, spec{f: baseSlope * float64(idx+1)})
			}
		}
	}

	// --- Pre-recorded mixin series ------------------------------------------
	for pi := range m.pods {
		p := &m.pods[pi]
		for _, ctr := range p.containers {
			emit([]label{
				{"cluster", clusterName},
				{"__name__", "node_namespace_pod_container:container_cpu_usage_seconds_total:sum_rate5m"},
				{"namespace", p.namespace},
				{"pod", p.name},
				{"container", ctr.name},
				{"node", p.node},
			}, kindConst, spec{f: m.containerCPURate(p.namespace, p.name, ctr.name)})
		}
	}

	totalCPUs := len(m.nodes) * m.cpusPerNode
	totalNonIdle := 0.0
	for _, node := range m.nodes {
		for cpu := 0; cpu < m.cpusPerNode; cpu++ {
			// Python: total_nonidle += sum(slopes.values()) -- compensated
			// inner sum, naive outer accumulation.
			totalNonIdle += neumaierSum(m.nodeNonIdleSlopes(node, cpu))
		}
	}
	ratio := 0.0
	if totalCPUs != 0 {
		ratio = totalNonIdle / float64(totalCPUs)
	}
	emit([]label{
		{"cluster", clusterName},
		{"__name__", "cluster:node_cpu:ratio_rate5m"},
	}, kindConst, spec{f: ratio})

	cpuReq := make(map[string]float64, len(m.namespaces))
	cpuLim := make(map[string]float64, len(m.namespaces))
	memReq := make(map[string]float64, len(m.namespaces))
	memLim := make(map[string]float64, len(m.namespaces))
	for _, ns := range m.namespaces {
		cpuReq[ns], cpuLim[ns], memReq[ns], memLim[ns] = 0.0, 0.0, 0.0, 0.0
	}
	for pi := range m.pods {
		p := &m.pods[pi]
		if p.phase != "Pending" && p.phase != "Running" {
			continue
		}
		for _, ctr := range p.containers {
			cr := m.containerCPURequest(p.namespace, p.name, ctr.name)
			mr := m.containerMemRequest(p.namespace, p.name, ctr.name)
			cpuReq[p.namespace] += cr
			cpuLim[p.namespace] += cr * 2
			memReq[p.namespace] += mr
			memLim[p.namespace] += mr * 2
		}
	}
	nsSeries := func(name, ns string) []label {
		return []label{
			{"cluster", clusterName},
			{"__name__", name},
			{"namespace", ns},
		}
	}
	for _, ns := range m.namespaces {
		emit(nsSeries("namespace_cpu:kube_pod_container_resource_requests:sum", ns), kindConst, spec{f: cpuReq[ns]})
		emit(nsSeries("namespace_cpu:kube_pod_container_resource_limits:sum", ns), kindConst, spec{f: cpuLim[ns]})
		emit(nsSeries("namespace_memory:kube_pod_container_resource_requests:sum", ns), kindConst, spec{f: memReq[ns]})
		emit(nsSeries("namespace_memory:kube_pod_container_resource_limits:sum", ns), kindConst, spec{f: memLim[ns]})
	}

	emit([]label{
		{"cluster", clusterName},
		{"__name__", ":node_memory_MemAvailable_bytes:sum"},
	}, kindMemAvailSum, spec{})

	for pi := range m.pods {
		p := &m.pods[pi]
		emit([]label{
			{"cluster", clusterName},
			{"__name__", "namespace_workload_pod:kube_pod_owner:relabel"},
			{"namespace", p.namespace},
			{"workload", p.deployment},
			{"workload_type", "deployment"},
			{"pod", p.name},
		}, kindConst, spec{f: 1.0})
	}

	return specs
}
