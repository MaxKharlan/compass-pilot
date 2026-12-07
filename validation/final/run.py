"""Check the frozen set offline, or run the final evaluation once on the Docker host."""
import argparse
import csv
import hashlib
import io
import json
import os
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
import subprocess
import sys
import unicodedata

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
VIDEO = HERE.parent / "video-benchmark"
EVALUATOR = HERE.parent / "evaluate_triage.py"
PROBE = HERE / "probe.py"
RESULT = HERE / "result"
sys.path.insert(0, str(HERE.parent))
from evaluate_triage import summarize


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def normalized(text):
    value = unicodedata.normalize("NFKC", text).casefold().replace("ё", "е")
    return " ".join("".join(c if c.isalnum() else " " for c in value).split())


def read_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def check(private_input=None):
    manifest = json.loads((HERE / "manifest.json").read_text())
    for name, expected in manifest["files_sha256"].items():
        if sha(ROOT / name) != expected:
            raise ValueError(f"Frozen file differs: {name}")
    cases = read_csv(HERE / "cases.csv")
    ids = {r["id"] for r in cases}
    texts = {normalized(r["text"]) for r in cases}
    if (len(ids) != len(cases) or len(texts) != len(cases) or "" in ids or "" in texts
            or any(not r["rationale"].strip() for r in cases)
            or Counter(r["review_now"] for r in cases) != manifest["label_counts"]):
        raise ValueError("Invalid case IDs, messages, rationales or label counts")
    prior = []
    for path in [ROOT / "docs/triage-ru/public_examples.csv", ROOT / "classifier/generated/compass_ru_300.csv",
                 ROOT / "classifier/generated/compass_ru_5000.csv"]:
        prior.extend((r["id"], r["text"]) for r in read_csv(path))
    prior.extend((r["conversation_id"], r["first_message"]) for r in read_csv(ROOT / "data/examples.csv"))
    for path in {HERE.parent / "bilingual-cases.json", VIDEO / "bilingual-cases.json"}:
        prior.extend((r["id"], r["message"]) for r in json.loads(path.read_text())["cases"])
    demo = json.loads((VIDEO / "demo-case.json").read_text())
    prior.append((demo["id"], demo["message"]))
    archive = json.loads((VIDEO / "results.json").read_text())
    previous_ids = {row["id"] for row in archive["rows"] if row["suite"] == "binary90"}
    if len(previous_ids) != 90 or previous_ids & ids:
        raise ValueError("Invalid or overlapping IDs in the archived benchmark")
    if private_input is not None:
        if sha(private_input) != archive["dataset_sha256"]["agent_c_test.csv"]:
            raise ValueError("Private input differs from the archived CSV")
        previous = read_csv(private_input)
        if {r["id"] for r in previous} != previous_ids:
            raise ValueError("Different IDs in archived decisions and private input")
        prior.extend((r["id"], r["text"]) for r in previous)
    collisions = [i for i, t in prior if i in ids or normalized(t) in texts]
    if collisions:
        raise ValueError(f"Previous dataset overlaps: {collisions}")
    return manifest


def snapshot(container):
    output = subprocess.check_output(["docker", "exec", "-i", container, "python", "-"],
                                     input=PROBE.read_bytes())
    return json.loads(output)


def collect(container, cases, destination):
    cmd = ["docker", "exec", "-i", container, "python", "-c", EVALUATOR.read_text(), "--stream"]
    rows = []
    with (destination / "responses.ndjson").open("x", encoding="utf-8") as journal:
        with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8") as proc:
            try:
                for case in cases:
                    packet = {key: case[key] for key in ("id", "text", "review_now")}
                    proc.stdin.write(json.dumps(packet) + "\n")
                    proc.stdin.flush()
                    line = proc.stdout.readline()
                    if not line:
                        raise RuntimeError(f"Lost worker response for {case['id']}")
                    row = json.loads(line)
                    if row["id"] != case["id"] or row["review_now"] != case["review_now"]:
                        raise ValueError(f"Unexpected worker response for {case['id']}")
                    journal.write(json.dumps(row) + "\n")
                    journal.flush()
                    os.fsync(journal.fileno())
                    rows.append(row)
                proc.stdin.close()
                if proc.wait():
                    raise RuntimeError("The evaluator did not finish cleanly")
            finally:
                if proc.poll() is None:
                    proc.terminate()
    return rows


def compare(expected, observed):
    return [k for k, v in expected.items() if observed.get(k) != v]


def report_table(raw, manifest, observed, stable, official=True):
    gates = manifest["gates"]
    summary = raw["summary"]
    hits, urgent, fp = summary["urgent_hits"], summary["urgent_total"], summary["false_alerts_known_negative"]
    alerts = hits + fp
    uncertain = summary["matrix"]["unknown"]
    technical = sum(count for status, count in summary["status_counts"].items()
                    if status not in {"urgent_rule", "model_suggestion", "insufficient_context"})
    recall = hits / urgent
    precision = hits / alerts if alerts else None
    passed = (stable and recall >= gates["recall_min"] and precision is not None
              and precision >= gates["precision_min"] and technical <= gates["technical_max"])
    precision_text = f"{hits}/{alerts} ({precision:.1%})" if alerts else "0/0 (не определена)"
    manual = sum(r["review_now"] == "unknown" and r["status"] == "insufficient_context" for r in raw["rows"])
    title = "# Результат финального теста" if official else "# Воспроизведение на автономном стенде"
    lines = [title, "", "| Метрика | Результат | Заранее заданный порог |",
             "|---|---:|---:|",
             f"| Полнота срочного сигнала | {hits}/{urgent} ({recall:.1%}) | ≥ {gates['recall_min']:.0%} |",
             f"| Точность сигнала среди однозначных случаев | {precision_text} | ≥ {gates['precision_min']:.0%} |",
             f"| Ложные сигналы для `no` | {fp}/{sum(summary['matrix']['no'].values())} | — |",
             f"| Уровень 4 для `unknown` | {uncertain.get('4', 0)}/{sum(uncertain.values())} | — |",
             f"| Переданы на уточнение для `unknown` | {manual}/{sum(uncertain.values())} | — |",
             f"| Технические отказы | {technical}/{summary['n']} | ≤ {gates['technical_max']} |",
             f"| p50 / p95 ответа API, мс | {summary['p50_ms']:.1f} / {summary['p95_ms']:.1f} | — |",
             f"| Версия и условия выбранного режима подтверждены | {'да' if stable else 'нет'} | да |",
             f"| Все условия учебного теста выполнены | {'да' if passed else 'нет'} | да |", "",
             "| Что проверяли | Версия |", "|---|---|",
             f"| Набор | `{manifest['protocol']}` · {summary['n']} реплик · `{summary['dataset_sha256']}` |",
             f"| Модель | `{observed['model']}` · `{observed['quantization']}` · `{observed['digest']}` |",
             f"| Ollama | `{observed['ollama_version']}` |",
             f"| Режим | {'Официальный GPU-прогон' if official else 'Внешнее воспроизведение'} |", f"| Код | `{observed['app_sha256']}` |",
             f"| Регламент | `{observed['manual_sha256']}` |",
             f"| Индекс | {observed['index_examples']} примеров · `{observed['index_sha256']}` |", ""]
    return "\n".join(lines)


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def run(container_name, manifest, destination, official):
    if not official and (destination == RESULT or RESULT in destination.parents):
        raise SystemExit("Use a separate directory for reproduction")
    if destination.exists():
        raise SystemExit(f"An attempt is already recorded in {destination}")
    raw_csv = (HERE / "cases.csv").read_bytes()
    fingerprint = hashlib.sha256(raw_csv).hexdigest()
    if fingerprint != manifest["files_sha256"]["validation/final/cases.csv"]:
        raise ValueError("The submitted CSV differs from the frozen set")
    cases = list(csv.DictReader(io.StringIO(raw_csv.decode("utf-8"))))
    if Counter(r["review_now"] for r in cases) != manifest["label_counts"]:
        raise ValueError("Unexpected inputs or label counts")

    image = subprocess.check_output(["docker", "inspect", "--format", "{{.Id}} {{.Image}}", container_name], text=True)
    container, image_id = image.strip().split()
    before = snapshot(container)
    expected = manifest["candidate"].copy()
    if official:
        expected.update(manifest["official_environment"])
    differences = compare(expected, before)
    if differences:
        raise SystemExit(f"Candidate differs before the run: {', '.join(differences)}")

    destination.mkdir()  # Claim this attempt before transmitting the first case.
    provenance = {"mode": "official_gpu" if official else "reproduction", "started_utc": now(),
                  "container": container, "image": image_id, "manifest_sha256": sha(HERE / "manifest.json"),
                  "dataset_sha256": fingerprint, "before": before}
    write_json(destination / "started.json", provenance)
    rows = collect(container, cases, destination)
    if [(r["id"], r["review_now"]) for r in rows] != [(c["id"], c["review_now"]) for c in cases]:
        raise ValueError("Incomplete or reordered submission")
    raw = {"rows": rows, "summary": summarize(rows, fingerprint)}
    write_json(destination / "responses.json", raw)
    after = snapshot(container)
    differences = compare(expected, after)
    gpu = isinstance(after.get("loaded_vram_bytes"), int) and after["loaded_vram_bytes"] > 0
    stable = not differences and before["ollama_version"] == after["ollama_version"] and (gpu or not official)
    write_json(destination / "finished.json", {"finished_utc": now(), "after": after, "candidate_differences": differences,
                                               "gpu_residency_observed": gpu, "stable": stable})
    table = report_table(raw, manifest, before, stable, official)
    (destination / "summary.md").write_text(table, encoding="utf-8")
    print(table)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="Verify only files, schema and overlap (default)")
    mode.add_argument("--run", action="store_true", help="Consume the single official GPU attempt")
    mode.add_argument("--reproduce", action="store_true", help="Reproduce on a separate demo installation")
    parser.add_argument("--out", type=Path, help="New output directory for a reproduction")
    parser.add_argument("--container", help="RAG container, defaults to the pilot or the standalone demo")
    parser.add_argument("--private-input", type=Path, help="Also check the 90 original benchmark texts for overlap")
    args = parser.parse_args()
    if args.reproduce != (args.out is not None):
        parser.error("--reproduce and --out must be used together")
    manifest = check(args.private_input)
    if args.run:
        run(args.container or "compass-pilot-rag-1", manifest, RESULT, official=True)
    elif args.reproduce:
        run(args.container or "compass-demo-rag-1", manifest, args.out.resolve(), official=False)
    else:
        scope = "IDs and texts" if args.private_input else "IDs only (use --private-input to check texts)"
        print(f"Offline checks passed. Cases: {manifest['label_counts']}. Private benchmark: {scope}. No inference.")
