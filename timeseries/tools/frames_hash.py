#!/usr/bin/env python3
"""Canonical hash of a framed remote-write file for the loadgen identity gate.

Reads a file of 4-byte big-endian length + snappy WriteRequest bodies, decodes
every frame, and hashes a canonical text stream: one line per series per frame
(labels sorted by name), one line per sample carrying the timestamp in ms and
the exact IEEE754 bit pattern of the float64 value. Two generators are
bit-identical if and only if their canonical hashes match.
"""

import argparse
import hashlib
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
from lib import prom_io

import snappy


def read_frames(pb_path):
    """Yield raw (already snappy-compressed) WriteRequest bodies from the framed file."""
    with open(pb_path, "rb") as f:
        while True:
            header = f.read(4)
            if not header:
                return
            if len(header) != 4:
                raise Exception("truncated frame header")
            (length,) = struct.unpack(">I", header)
            body = f.read(length)
            if len(body) != length:
                raise Exception("truncated frame body")
            yield body


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("frames_file")
    args = ap.parse_args()

    h = hashlib.sha256()
    num_frames = 0
    num_series = 0
    num_samples = 0
    for raw in read_frames(args.frames_file):
        wr = prom_io.remote_pb2.WriteRequest()
        wr.ParseFromString(snappy.decompress(raw))
        num_frames += 1
        h.update(b"frame\n")
        for ts in wr.timeseries:
            num_series += 1
            labels = sorted((l.name, l.value) for l in ts.labels)
            h.update(
                ("series " + "\x1f".join(f"{n}={v}" for n, v in labels) + "\n").encode()
            )
            for s in ts.samples:
                num_samples += 1
                vbits = struct.pack(">d", s.value).hex()
                h.update(f"{s.timestamp} {vbits}\n".encode())
    print(f"{h.hexdigest()}  frames={num_frames} series_rows={num_series} samples={num_samples}")


if __name__ == "__main__":
    main()
