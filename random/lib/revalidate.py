"""Validates the results of a machine again, with the current validator.

The machines send all the outputs of the correct-looking runs and the
reference results, compressed (outputs_gz, reference_gz, see run-system.sh).
A fix of the validator then applies to the runs of the past: the statuses of
the runs whose output is stored are computed again; the other runs keep the
status from the machine. The counts follow.

The machine validates the whole output, but stores only its beginning (up to
64 KB, or less if the row would be too large for the sink). An output or a
reference result that was cut cannot be compared again: the rest of the rows
is not there, and the run would become wrong. Such runs keep the status from
the machine.
"""

import base64
import gzip
import json

import validate

FAILED_ON_MACHINE = ("error", "timeout", "unsupported")

# The sizes run-system.sh cuts the stored outputs to (the largest that fits
# into a row of the sink), and the reference results.
OUTPUT_LIMITS = (65536, 16384, 4096)
REFERENCE_LIMIT = 65536


def unpack(blob):
    return json.loads(gzip.decompress(base64.b64decode(blob))) if blob else {}


def size(text):
    return len(text.encode())


def output_limit(result, outputs):
    """The size the stored outputs were cut to, or None if none of them was.
    The newer results say it (outputs_limit). For the older ones: the outputs
    of all the repeats are stored only with the largest limit; otherwise it
    is the largest limit that some output reaches (an output is never longer
    than its limit, except by the few bytes of a character cut in the middle)."""
    if result.get("outputs_limit"):
        return result["outputs_limit"]
    if any(not key.endswith(".1") for key in outputs):
        return OUTPUT_LIMITS[0]
    longest = max(map(size, outputs.values()), default=0)
    return next((limit for limit in OUTPUT_LIMITS if longest >= limit), None)


def revalidate(result):
    """Updates the statuses of `result` in place; returns the number of changed runs."""
    if not result.get("outputs_gz") or not result.get("reference_gz"):
        return 0
    outputs = unpack(result["outputs_gz"])
    reference_texts = unpack(result["reference_gz"])
    references = {q: validate.parse_reference(t.encode()) for q, t in reference_texts.items()}
    limit = output_limit(result, outputs)
    changed = 0
    for e in result["executions"]:
        if e["status"] in FAILED_ON_MACHINE:
            continue
        key = f"{e['id']}.{e['repeat']}"
        if key not in outputs:
            continue
        # Only the beginning is stored: the status from the machine stands.
        if limit is not None and size(outputs[key]) >= limit:
            continue
        if size(reference_texts.get(e["id"], "")) >= REFERENCE_LIMIT:
            continue
        if e["id"] not in references:
            status, detail = "unverified", "reference: no result"
        else:
            status, detail = validate.compare(references[e["id"]], outputs[key].encode())
        if status != e["status"]:
            changed += 1
        e["status"], e["detail"] = status, detail
    counts = {}
    for e in result["executions"]:
        counts[e["status"]] = counts.get(e["status"], 0) + 1
    result["counts"] = counts
    result["revalidated"] = True
    return changed
