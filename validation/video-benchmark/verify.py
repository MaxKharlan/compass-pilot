"""Recalculate the archived GPU results without a model or network."""
import argparse
import csv
import json
from pathlib import Path

from run import describe, digest


def verify_private_source(path, result):
    if digest(path.read_bytes()) != result["dataset_sha256"]["agent_c_test.csv"]:
        raise ValueError("Private CSV checksum mismatch")
    with path.open(encoding="utf-8-sig", newline="") as stream:
        private = list(csv.DictReader(stream))
    archived = [row for row in result["rows"] if row["suite"] == "binary90"]
    for case, row in zip(private, archived, strict=True):
        if (case["id"], case["review_now"]) != (row["id"], row["label"]):
            raise ValueError(f"Different ID or label at {row['id']}")

    # Restore the original key order in memory to verify the exact private artifact.
    private_rows = [
        {"suite": row["suite"], "id": row["id"], "message": case["text"], **row}
        for case, row in zip(private, archived, strict=True)
    ]
    original = {key: value for key, value in result.items() if key != "publication"}
    original["rows"] = private_rows + [r for r in result["rows"] if r["suite"] != "binary90"]
    encoded = (json.dumps(original, ensure_ascii=False, indent=2) + "\n").encode()
    if digest(encoded) != result["publication"]["source_result_sha256"]:
        raise ValueError("Reconstructed run does not match the private original")
    print("Private CSV and original recording checksums verified")


def verify(private_input=None):
    base = Path(__file__).resolve().parent
    result_bytes = (base / "results.json").read_bytes()
    if digest(result_bytes) != "4205544d3027f8d8a9adef2793d3ff2217cc3e801505b7ca39879ea3e8b5d6ee":
        raise ValueError("The published results.json has changed")
    result = json.loads(result_bytes)
    for name in ("bilingual-cases.json", "demo-case.json"):
        if digest((base / name).read_bytes()) != result["dataset_sha256"][name]:
            raise ValueError(f"Input checksum mismatch for {name}")
    if digest((base / "run.py").read_bytes()) != result["runner_sha256"]:
        raise ValueError("Runner checksum mismatch")

    rows = result["rows"]
    cases = json.loads((base / "bilingual-cases.json").read_bytes())["cases"]
    cases.append(json.loads((base / "demo-case.json").read_bytes()))
    public_rows = [row for row in rows if row["suite"] != "binary90"]
    for case, row in zip(cases, public_rows, strict=True):
        if any(row[key] != value for key, value in case.items()):
            raise ValueError(f"Recorded request differs from the public input at {case['id']}")
    if any("message" in row for row in rows if row["suite"] == "binary90"):
        raise ValueError("Closed messages must be omitted from the published results")

    summary = describe(rows)
    if summary != result["summary"]:
        raise ValueError("Recomputed summary differs from the archived summary")
    print(f"{len(rows)} recorded responses verified")
    for label, group in summary["binary90"]["labels"].items():
        print(f"  {label}: {group['alerts']}/{group['n']} at level 4")
    bilingual = summary["bilingual12"]
    print(f"  bilingual: {bilingual['matched']}/{bilingual['n']} exact matches")
    if private_input is not None:
        verify_private_source(private_input, result)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--private-input", type=Path, help="Local copy of the closed Agent C CSV")
    verify(parser.parse_args().private_input)
