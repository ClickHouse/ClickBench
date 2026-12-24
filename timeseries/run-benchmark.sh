#!/bin/bash -x

# Launch a fresh EC2 machine that runs the benchmark unattended and sends its
# results to the sink (see cloud-init.sh.in), then shuts down. With keep=0 the
# instance terminates and both volumes delete. With keep=1 the instance stops
# and the data volume stays attached (DeleteOnTermination=false). Unlike
# ClickBench (one machine per system), one machine runs the whole requested
# system list sequentially: every system gets the entire machine for its timed
# window (see FAIRNESS.md), so the machine type is the only launch axis.
#
#   ./run-benchmark.sh
#   machine=m7g.metal systems="prometheus victoriametrics-single" size=S ./run-benchmark.sh
#
# Requires AWS credentials with ec2:RunInstances, ec2:CreateTags,
# ec2:DescribeImages, ec2:DescribeInstanceTypes (in CI: the federated IAM
# role, see WORKFLOWS.md).

set -e
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "${HERE}"

repo="${repo:=ClickHouse/ClickBench}"
branch="${branch:=main}"
systems="${systems:=}"              # empty: run.sh's default league (all systems)
size="${size:=L}"                   # dataset size profile: S/M/L/XL/XXL (BENCH_SIZE)
if [ -z "${machine:-}" ]; then
    machine="$(python3 -m lib.scale_size instance-type --size "$size")"
else
    python3 -m lib.scale_size instance-type --size "$size" >/dev/null
fi
days="${days:=}"                    # empty: run.sh default (30)
# The pull request that the run was launched for, if any. It is recorded in the
# result, which tools/collect-pr-results.sh then commits to the pull request.
clickbench_pr="${clickbench_pr:=}"
keep="${keep:=0}"                   # 1: keep adapter data + stop instance (not terminate)
# Comma-separated BENCH_*_VERSION=value assignments for automatic version
# reruns. Empty: each adapter uses the pin in benchmark.sh.
adapter_versions="${adapter_versions:=}"
if [ -n "$adapter_versions" ]; then
    IFS=',' read -ra _ver_parts <<< "$adapter_versions"
    for _tok in "${_ver_parts[@]}"; do
        case "$_tok" in
            [A-Z]*_VERSION=[A-Za-z0-9._-]*) ;;
            *)
                echo "invalid adapter_versions token: $_tok" >&2
                exit 1
                ;;
        esac
    done
    unset _ver_parts _tok
fi
# GNU timeout for the whole run.sh invocation. Empty timeout: use
# sizes/<size>/config.json timeout_s when systems is empty or includes
# elasticsearch; otherwise 172800 (48h). Elasticsearch ingest at M and
# larger exceeds 48h, so those profiles carry a longer cap.
if [ -z "${timeout}" ]; then
    includes_es=0
    if [ -z "${systems}" ]; then
        includes_es=1
    else
        for s in ${systems//,/ }; do
            [ "$s" = elasticsearch ] && includes_es=1
        done
    fi
    if [ "$includes_es" = 1 ]; then
        timeout="$(python3 -m lib.scale_size timeout --size "$size")"
    else
        timeout=172800
    fi
fi
# Two gp3 volumes: a fixed 100 GiB root for the OS, and a data volume sized
# and provisioned per size profile in sizes/<size>/config.json. The data volume
# capacity covers the largest adapter of the league at that scale.
# IOPS/throughput follow the instance type's advertised EBS maximum, because
# the ingest and cold-cache query reads are disk-bound and the gp3 default of
# 125 MB/s starves them. Result JSON host.volume_gib is the data disk.
ROOT_VOLUME_GIB=100
IFS=$'\t' read -r cfg_volume cfg_iops cfg_throughput \
    < <(python3 -m lib.scale_size disk --size "$size")
volume="${volume:-$cfg_volume}"     # data disk GiB
iops="${iops:-$cfg_iops}"
throughput="${throughput:-$cfg_throughput}"   # MiB/s
if [ "$keep" = "1" ]; then
    data_delete=false
    shutdown_behavior=stop
else
    data_delete=true
    shutdown_behavior=terminate
fi
subnet="${subnet:-}"
sg="${sg:-}"

arch=$(aws ec2 describe-instance-types --instance-types "$machine" --query 'InstanceTypes[0].ProcessorInfo.SupportedArchitectures' --output text)
ami=$(aws ec2 describe-images --owners amazon --filters "Name=name,Values=ubuntu/images/hvm-ssd-gp3/ubuntu-noble-24.04*" "Name=architecture,Values=${arch}" "Name=state,Values=available" --query 'sort_by(Images, &CreationDate) | [-1].[ImageId]' --output text)

# The repository is public, so the machine clones without credentials.
# clone_token (optional) is for cloning a private fork: it goes into the clone
# URL, and from there into the machine's user-data — visible to account
# principals for the instance's lifetime, so use a short-lived read-only token.
# Keep it out of this script's own xtrace while it is in a command line.
{ set +x; } 2>/dev/null
clone_url="https://github.com/${repo}.git"
[ -n "${clone_token:-}" ] && clone_url="https://x-access-token:${clone_token}@github.com/${repo}.git"
ssh_pubkey_b64=""
[ -n "${ssh_pubkey:-}" ] && ssh_pubkey_b64="$(printf '%s' "$ssh_pubkey" | base64 -w0)"

# Identifies the live log of this run in sink.logs, see ../lib/live-log.py.
run_id=$(cat /proc/sys/kernel/random/uuid)
live_log_system="timeseries/${systems:-default}"

bootstrap_deps_tmp="$(mktemp)"
# Drop the shebang; the body is inlined into cloud-init as shell functions.
sed '1{/^#!/d;}' lib/bootstrap_deps.sh > "$bootstrap_deps_tmp"
awk -v clone_url="$clone_url" -v repo="$repo" -v branch="$branch" -v systems="$systems" \
    -v size="$size" -v days="$days" -v t="$timeout" -v keep="$keep" \
    -v adapter_versions="$adapter_versions" -v ssh_pubkey_b64="$ssh_pubkey_b64" \
    -v clickbench_pr="$clickbench_pr" -v run_id="$run_id" -v live_log_system="$live_log_system" -v machine="$machine" \
    -v bootstrap_deps_file="$bootstrap_deps_tmp" '
BEGIN {
    while ((getline line < bootstrap_deps_file) > 0) {
        bootstrap_deps = bootstrap_deps line "\n"
    }
    close(bootstrap_deps_file)
}
{
    if ($0 == "@bootstrap_deps@") {
        printf "%s", bootstrap_deps
        next
    }
    gsub(/@clone_url@/, clone_url)
    gsub(/@repo@/, repo)
    gsub(/@branch@/, branch)
    gsub(/@systems@/, systems)
    gsub(/@size@/, size)
    gsub(/@days@/, days)
    gsub(/@timeout@/, t)
    gsub(/@keep@/, keep)
    gsub(/@adapter_versions@/, adapter_versions)
    gsub(/@ssh_pubkey_b64@/, ssh_pubkey_b64)
    gsub(/@clickbench_pr@/, clickbench_pr)
    gsub(/@run_id@/, run_id)
    gsub(/@live_log_system@/, live_log_system)
    gsub(/@machine@/, machine)
    print
}' cloud-init.sh.in > cloud-init.sh
rm -f "$bootstrap_deps_tmp"

# EC2 user-data is limited to 16384 bytes after base64 encoding. cloud-init
# auto-decompresses a gzip payload, and this script compresses well (text,
# repeated shell keywords), so gzip keeps the rendered script far under the
# limit with room for later growth. fileb:// tells the CLI to base64-encode
# the binary gzip bytes as-is instead of reading them as text.
gzip -9 -c cloud-init.sh > cloud-init.sh.gz
user_data_b64_bytes=$(base64 -w0 cloud-init.sh.gz | wc -c)
if [ "$user_data_b64_bytes" -gt 16384 ]; then
    echo "cloud-init.sh.gz is ${user_data_b64_bytes} base64 bytes; EC2 user-data is limited to 16384" >&2
    exit 1
fi
set -x

tag_system="${systems:-default}"
tag_system="${tag_system//,/-}"
tag_system="${tag_system// /-}"
launch_args=(
    --image-id "$ami"
    --instance-type "$machine"
    --block-device-mappings "[{\"DeviceName\":\"/dev/sda1\",\"Ebs\":{\"VolumeSize\":${ROOT_VOLUME_GIB},\"VolumeType\":\"gp3\",\"DeleteOnTermination\":true}},{\"DeviceName\":\"/dev/sdf\",\"Ebs\":{\"VolumeSize\":${volume},\"VolumeType\":\"gp3\",\"Iops\":${iops},\"Throughput\":${throughput},\"DeleteOnTermination\":${data_delete}}}]"
    --instance-initiated-shutdown-behavior "$shutdown_behavior"
    --tag-specifications \
        "ResourceType=instance,Tags=[{Key=Name,Value=timeseries-${size}-${tag_system}}]" \
        "ResourceType=volume,Tags=[{Key=Name,Value=timeseries-${size}-${tag_system}}]"
    --user-data fileb://cloud-init.sh.gz
)
[ -n "$subnet" ] && launch_args+=(--subnet-id "$subnet")
[ -n "$sg" ] && launch_args+=(--security-group-ids "$sg")

# Retry on transient capacity / quota errors (same set as ClickBench):
#   InsufficientInstanceCapacity — AZ has no spare of the requested type
#   VcpuLimitExceeded / InstanceLimitExceeded — on-demand vCPU quota hit
#   MaxSpotInstanceCountExceeded — spot quota hit
#   VolumeLimitExceeded          — aggregate EBS storage quota hit
# All clear on their own as other benchmark machines drain, so poll every
# 60 s. Real config errors (bad AMI, missing IAM perms, malformed user-data)
# don't match and fail immediately, so a broken invocation never loops.
RETRY_RE='InsufficientInstanceCapacity|VcpuLimitExceeded|InstanceLimitExceeded|MaxSpotInstanceCountExceeded|VolumeLimitExceeded'
while :; do
    out=$(AWS_PAGER='' aws ec2 run-instances "${launch_args[@]}" 2>&1) && rc=0 || rc=$?

    if [ "$rc" -eq 0 ]; then
        printf '%s\n' "$out"
        live_log="Live log of ${live_log_system} ${size} on ${machine}: https://benchmark.clickhouse.com/live.html#${run_id}"
        echo "$live_log"
        if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then echo "$live_log" >> "$GITHUB_STEP_SUMMARY"; fi
        break
    fi

    reason=$(printf '%s' "$out" | grep -oE "$RETRY_RE" | head -n1)
    if [ -n "$reason" ]; then
        printf 'run-instances: %s for %s, retrying in 60s...\n' "$reason" "$machine" >&2
        sleep 60
        continue
    fi

    # Different error — don't loop on it.
    printf '%s\n' "$out" >&2
    exit "$rc"
done
