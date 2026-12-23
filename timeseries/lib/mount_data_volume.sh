#!/usr/bin/env bash
# Mount the adapter data volume at /mnt/timeseries.
# Shared policy for every adapter (see FAIRNESS.md Storage devices):
#   ext4, defaults,noatime; mkfs -T huge when the disk is >= 1 TiB.
# Source this file; do not execute it.
# shellcheck shell=bash

BENCH_DATA_MOUNT="${BENCH_DATA_MOUNT:-/mnt/timeseries}"

# Resolve the non-root block disk that carries adapter data.
# Prefer an unmounted whole disk that is not the root device.
bench_find_data_disk() {
  local root_src root_pk name typ
  root_src="$(findmnt -n -o SOURCE /)"
  root_pk="$(lsblk -no PKNAME "$root_src" 2>/dev/null | head -1)"
  if [[ -z "$root_pk" ]]; then
    root_pk="$(basename "$(readlink -f "$root_src")")"
  fi
  while read -r name typ; do
    [[ "$typ" == "disk" ]] || continue
    [[ "$(basename "$name")" == "$root_pk" ]] && continue
    if findmnt -n "$name" >/dev/null 2>&1; then
      continue
    fi
    # Skip disks that already have a mounted partition under them.
    if lsblk -lnpo NAME,MOUNTPOINT "$name" | awk 'NF > 1 {found=1} END {exit !found}'; then
      continue
    fi
    printf '%s\n' "$name"
    return 0
  done < <(lsblk -dpno NAME,TYPE)
  return 1
}

bench_data_disk_gib() {
  local dev="${1:?}"
  local bytes
  bytes="$(blockdev --getsize64 "$dev")"
  echo $(( bytes / 1024 / 1024 / 1024 ))
}

bench_mkfs_data_disk() {
  local dev="${1:?}"
  local size_gib
  size_gib="$(bench_data_disk_gib "$dev")"
  if [[ "$size_gib" -ge 1024 ]]; then
    mkfs.ext4 -F -O 64bit,huge_file,extent -T huge "$dev"
  else
    mkfs.ext4 -F "$dev"
  fi
}

bench_validate_data_mount() {
  local mount_point="${1:?}"
  local opts
  findmnt -n -o FSTYPE "$mount_point" | grep -qx ext4 || {
    echo "ERROR: $mount_point is not ext4" >&2
    return 1
  }
  opts="$(findmnt -n -o OPTIONS "$mount_point")"
  echo "$opts" | grep -q noatime || {
    echo "ERROR: $mount_point missing noatime ($opts)" >&2
    return 1
  }
  echo "$opts" | grep -Eq '(^|,)discard(,|$)' && {
    echo "ERROR: $mount_point must not use discard ($opts)" >&2
    return 1
  }
  local root_src src
  root_src="$(findmnt -n -o SOURCE /)"
  src="$(findmnt -n -o SOURCE "$mount_point")"
  [[ "$src" != "$root_src" ]] || {
    echo "ERROR: $mount_point is on the root filesystem" >&2
    return 1
  }
}

# Wait for the data disk, format when empty, persist by UUID, mount.
# Sets BENCH_DATA_PARENT to the mount point. Fails when no data disk appears.
bench_mount_data_volume() {
  local mount_point="${1:-$BENCH_DATA_MOUNT}"
  local i dev fstype uuid fstab_line
  if findmnt -n "$mount_point" >/dev/null 2>&1; then
    bench_validate_data_mount "$mount_point" || return 1
    export BENCH_DATA_PARENT="$mount_point"
    uuid="$(findmnt -n -o UUID "$mount_point" 2>/dev/null || true)"
    echo "data volume already mounted: UUID=${uuid:-?} MOUNT=$mount_point"
    return 0
  fi
  command -v mkfs.ext4 >/dev/null || {
    echo "ERROR: mkfs.ext4 missing; install e2fsprogs" >&2
    return 1
  }
  dev=""
  for i in $(seq 1 60); do
    if dev="$(bench_find_data_disk)"; then
      break
    fi
    sleep 2
  done
  [[ -n "$dev" ]] || {
    echo "ERROR: no non-root data disk found for $mount_point" >&2
    lsblk -o NAME,SIZE,TYPE,FSTYPE,MOUNTPOINT >&2 || true
    return 1
  }
  fstype="$(blkid -o value -s TYPE "$dev" 2>/dev/null || true)"
  if [[ -z "$fstype" ]]; then
    bench_mkfs_data_disk "$dev"
    fstype=ext4
  elif [[ "$fstype" != "ext4" ]]; then
    echo "ERROR: unexpected filesystem $fstype on $dev (want ext4)" >&2
    return 1
  fi
  uuid="$(blkid -o value -s UUID "$dev")"
  [[ -n "$uuid" ]] || {
    echo "ERROR: no UUID on $dev" >&2
    return 1
  }
  mkdir -p "$mount_point"
  fstab_line="UUID=$uuid $mount_point ext4 defaults,noatime 0 2"
  if grep -q " $mount_point " /etc/fstab 2>/dev/null; then
    sed -i "\# $mount_point #d" /etc/fstab
  fi
  echo "$fstab_line" >> /etc/fstab
  mount "$mount_point"
  bench_validate_data_mount "$mount_point" || return 1
  export BENCH_DATA_PARENT="$mount_point"
  echo "data volume ready: DEV=$dev UUID=$uuid FSTYPE=$fstype MOUNT=$mount_point SIZE_GIB=$(bench_data_disk_gib "$dev")"
}
