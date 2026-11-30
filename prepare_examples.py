"""Build a reproducible reference set from the synthetic Compass archive."""
import csv
from collections import Counter
import hashlib
import sys
from pathlib import Path


def build(source, destination):
    with open(source, encoding="utf-8-sig", newline="") as file:
        rows = sorted(csv.DictReader(file), key=lambda r: hashlib.sha256(
            r["conversation_id"].encode()).digest())
    ids = Counter(row["conversation_id"] for row in rows)
    counts = dict.fromkeys("1234", 0)
    seen = set()
    with open(destination, "w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, ["conversation_id", "first_message", "urgency_posthoc"])
        writer.writeheader()
        for row in rows:
            level = row["urgency_posthoc"].strip()
            if level not in counts or ids[row["conversation_id"]] != 1:
                continue
            message = row["first_message"].strip().casefold()
            if not message or message in seen or counts[level] >= 64:
                continue
            writer.writerow({key: row[key] for key in writer.fieldnames} | {"urgency_posthoc": level})
            seen.add(message)
            counts[level] += 1
    return counts


if __name__ == "__main__":
    print(build(sys.argv[1], Path(__file__).parent / "data/examples.csv"))
