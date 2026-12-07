"""Benchmark the active Compass /triage endpoint. Invoke on its Docker host."""
import argparse
import csv
import hashlib
import json
import math
import os
import sqlite3
import statistics
import subprocess
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request, urlopen


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read_cases(base):
    paths = [base / name for name in ("agent_c_test.csv", "bilingual-cases.json", "demo-case.json")]
    files = {path.name: digest(path.read_bytes()) for path in paths}
    with paths[0].open(encoding="utf-8-sig", newline="") as stream:
        cases = [{"suite": "binary90", "id": r["id"], "message": r["text"], "label": r["review_now"]}
                 for r in csv.DictReader(stream)]
    cases.extend({"suite": "bilingual12", **r} for r in json.loads(paths[1].read_text())["cases"])
    cases.append({"suite": "quotation", **json.loads(paths[2].read_text())})
    if len(cases) != 103 or len({c["id"] for c in cases}) != len(cases):
        raise ValueError("Expected 103 cases with unique IDs")
    return cases, files


def inspect_service(cases):
    import app
    import httpx

    model = os.environ["MODEL"]
    sock = os.environ["OLLAMA_SOCKET"]
    if not sock or model != "qwen2.5:3b":
        raise RuntimeError("Expected the remote GPU profile with qwen2.5:3b")
    with httpx.Client(base_url=app.OLLAMA, transport=httpx.HTTPTransport(uds=sock),
                      timeout=12, trust_env=False) as client:
        def get(endpoint):
            response = client.get(endpoint)
            response.raise_for_status()
            return response.json()
        tag = next(m for m in get("/api/tags")["models"] if m["name"] == model)
        live = next((m for m in get("/api/ps")["models"] if m["name"] == model), {})
        meta = {"model": model, "digest": tag["digest"], "quantization": tag["details"]["quantization_level"],
                "ollama_version": get("/api/version")["version"],
                "loaded_model_bytes": live.get("size"), "loaded_vram_bytes": live.get("size_vram")}
    data = app.DATA
    for key, path in {"app_sha256": Path(app.__file__), "manual_sha256": data / "manual.md",
                      "index_sha256": data / "examples.csv"}.items():
        meta[key] = digest(path.read_bytes())
    with (data / "examples.csv").open(newline="", encoding="utf-8-sig") as f:
        index = list(csv.DictReader(f))
    def normalized(text):
        return " ".join(text.casefold().split())
    texts = {normalized(r["first_message"]) for r in index}
    ids = {r["conversation_id"] for r in index}
    meta["index_examples"] = len(index)
    meta["index_overlaps"] = [c["id"] for c in cases
                              if c["id"] in ids or normalized(c["message"]) in texts]
    routes = {}
    for c in cases:
        msg = c["message"].replace("’", "'")
        routes[c["id"]] = ("urgent_rule" if app.URGENT.search(msg) else
                           "greeting_rule" if app.GREETING.fullmatch(msg) else "model")
    return {"metadata": meta, "routes": routes}


def replay(cases, gap):
    from db import database_path
    db = sqlite3.connect(database_path().as_uri() + "?mode=ro", uri=True)
    timeout = int(os.getenv("COMPASS_TRIAGE_TIMEOUT_SECONDS", "60")) + 15
    results = []
    try:
        for i, case in enumerate(cases):
            deadline = time.monotonic() + 180
            while db.execute("SELECT COUNT(*) FROM rag_reviews WHERE state='pending'").fetchone()[0]:
                if time.monotonic() >= deadline:
                    raise RuntimeError("Live queue still active after three minutes")
                time.sleep(2)
            payload = json.dumps({"message": case["message"]}, ensure_ascii=False).encode()
            req = Request(os.environ["COMPASS_RAG_URL"], data=payload,
                          headers={"Content-Type": "application/json"})
            started = time.monotonic()
            try:
                with urlopen(req, timeout=timeout) as response:
                    answer = json.load(response)
                level, status = answer["urgency_level"], answer["status"]
                if (level is not None and (type(level) is not int or not 1 <= level <= 4)
                        or answer.get("requires_human_review") is not True
                        or status not in {"urgent_rule", "insufficient_context", "model_suggestion",
                                          "model_busy", "model_unavailable"}):
                    raise ValueError("Unexpected response from /triage")
            except (OSError, KeyError, TypeError, ValueError) as error:
                answer = {"urgency_level": None, "status": "request_error", "error": type(error).__name__}
            elapsed = round(1000 * (time.monotonic() - started), 1)
            results.append({**case, "response": answer, "ms": elapsed})
            if (i + 1) % 15 == 0:
                print(f"{i + 1}/{len(cases)}", file=sys.stderr, flush=True)
            if i + 1 < len(cases):
                time.sleep(gap)
    finally:
        db.close()
    return results


def describe(rows):
    def group(group_rows):
        times = sorted(r["ms"] for r in group_rows)
        if not times:
            return {"n": 0}
        return {"n": len(times), "status": dict(Counter(r["response"]["status"] for r in group_rows)),
                "p50_ms": statistics.median(times), "p95_ms": times[math.ceil(0.95 * len(times)) - 1],
                "max_ms": times[-1]}
    out = {}
    for suite in ("binary90", "bilingual12", "quotation"):
        subset = [r for r in rows if r["suite"] == suite]
        result = group(subset)
        result["paths"] = {p: group([r for r in subset if r["path"] == p])
                           for p in ("model", "urgent_rule", "greeting_rule")}
        if suite == "binary90":
            result["labels"] = {}
            for label in ("yes", "no", "unknown"):
                bucket = [r for r in subset if r["label"] == label]
                alerts = [r["id"] for r in bucket if r["response"]["urgency_level"] == 4]
                result["labels"][label] = {"n": len(bucket), "alerts": len(alerts), "alert_ids": alerts}
        else:
            result["matched"] = sum(r["response"]["urgency_level"] == r["expected"] and
                                    r["response"]["status"] not in ("model_busy", "model_unavailable", "request_error")
                                    for r in subset)
        out[suite] = result
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default="results-repeat.json", type=Path)
    parser.add_argument("--gap", type=float, default=0.65)
    parser.add_argument("--site", default="compass-pilot-site-1")
    parser.add_argument("--rag", default="compass-pilot-rag-1")
    args = parser.parse_args()
    if args.gap < 0 or args.out.exists():
        parser.error("Provide a non-negative gap and a new output file")
    base = Path(__file__).resolve().parent
    cases, files = read_cases(base)
    code = Path(__file__).read_text()
    def in_container(name, mode, items):
        proc = subprocess.run(["docker", "exec", "-i", name, "python", "-c", code, mode],
                              input=json.dumps(items), stdout=subprocess.PIPE, text=True, check=True)
        return json.loads(proc.stdout)
    def image(name):
        return subprocess.check_output(["docker", "inspect", "-f", "{{.Image}}", name], text=True).strip()
    started = now()
    before = in_container(args.rag, "inspect", cases)
    rows = in_container(args.site, "replay", {"cases": cases, "gap": args.gap})
    after = in_container(args.rag, "inspect", cases)["metadata"]
    for row in rows:
        row["path"] = before["routes"][row["id"]]
    result = {"started_utc": started, "finished_utc": now(), "dataset_sha256": files,
              "runner_sha256": digest(code.encode()), "gap_seconds": args.gap,
              "rag_image": image(args.rag), "site_image": image(args.site),
              "before": before["metadata"], "after": after, "summary": describe(rows), "rows": rows}
    args.out.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
    print(args.out)


if __name__ == "__main__":
    if sys.argv[1:] == ["inspect"]:
        print(json.dumps(inspect_service(json.load(sys.stdin))))
    elif sys.argv[1:] == ["replay"]:
        print(json.dumps(replay(**json.load(sys.stdin))))
    else:
        main()
