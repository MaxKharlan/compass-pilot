"""Evaluate a frozen synthetic review_now set through the running /triage endpoint."""
import argparse
import csv
import hashlib
import io
import json
import math
import os
import statistics
import sys
import time
from collections import Counter
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, urlopen


def interval(hits, total):
    if not total:
        return None
    z = 1.96
    p = hits / total
    denom = 1 + z**2 / total
    delta = z * math.sqrt(p * (1 - p) / total + z**2 / (4 * total**2))
    center = p + z**2 / (2 * total)
    return [round((center - delta) / denom, 4), round((center + delta) / denom, 4)]


def evaluate_case(row, url, timeout):
    # The label and ID are used only for scoring after the decision arrives.
    request = Request(url, data=json.dumps({'message': row['text']}).encode(),
                      headers={'Content-Type': 'application/json'})
    started = time.monotonic()
    try:
        with urlopen(request, timeout=timeout) as response:
            answer = json.load(response)
        status, level = answer['status'], answer['urgency_level']
        if (answer.get('requires_human_review') is not True or
                (level is not None and (type(level) is not int or not 1 <= level <= 4))):
            raise ValueError('Invalid decision')
    except (OSError, URLError, KeyError, TypeError, ValueError):
        status, level = 'request_error', None
    return {'id': row['id'], 'review_now': row['review_now'], 'level': level,
                 'status': status, 'ms': round(1000 * (time.monotonic() - started), 1)}


def summarize(rows, dataset_sha256):
    matrix = {label: Counter(str(r['level']) if r['level'] is not None else 'no_level'
                             for r in rows if r['review_now'] == label)
              for label in ('yes', 'no', 'unknown')}
    hits, false_alarms = matrix['yes']['4'], matrix['no']['4']
    positives = sum(matrix['yes'].values())
    durations = sorted(r['ms'] for r in rows)
    return {
        'dataset_sha256': dataset_sha256, 'n': len(rows),
        'matrix': matrix, 'status_counts': Counter(row['status'] for row in rows),
        'urgent_hits': hits, 'urgent_total': positives, 'false_alerts_known_negative': false_alarms,
        'urgent_recall_wilson95': interval(hits, positives),
        'precision_known_labels_wilson95': interval(hits, hits + false_alarms),
        'p50_ms': statistics.median(durations), 'p95_ms': durations[math.ceil(.95 * len(rows)) - 1],
        'max_ms': durations[-1],
    }


def stream():
    """One request and one flushed result per input line, inside the RAG container."""
    timeout = int(os.getenv('COMPASS_TRIAGE_TIMEOUT_SECONDS', '60')) + 15
    for line in sys.stdin:
        row = evaluate_case(json.loads(line), 'http://127.0.0.1:8000/triage', timeout)
        print(json.dumps(row), flush=True)


def evaluate(args):
    raw = args.csv.read_bytes()
    cases = list(csv.DictReader(io.StringIO(raw.decode('utf-8-sig'))))
    if not cases or len({row['id'] for row in cases}) != len(cases):
        raise ValueError('Expected a nonempty CSV with unique case IDs')
    if any(row['review_now'] not in ('yes', 'no', 'unknown') or not row['text'].strip() for row in cases):
        raise ValueError('Invalid label or empty text')

    rows = []
    for row in cases:
        rows.append(evaluate_case(row, args.url, args.timeout))
        if len(rows) % 15 == 0:
            print(f'{len(rows)}/{len(cases)}', flush=True)
    summary = summarize(rows, hashlib.sha256(raw).hexdigest())
    args.out.write_text(json.dumps({'summary': summary, 'rows': rows}, indent=2) + '\n')
    print(json.dumps(summary))


if __name__ == '__main__':
    if sys.argv[1:] == ['--stream']:
        stream()
        raise SystemExit(0)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('csv', type=Path, help='Synthetic CSV with id, text and review_now columns')
    parser.add_argument('--url', default='http://127.0.0.1:8000/triage')
    parser.add_argument('--timeout', type=int, default=135)
    parser.add_argument('--out', type=Path, required=True)
    evaluate(parser.parse_args())
