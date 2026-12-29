"""Verify the complete native v4 matrix from one GitHub Actions run.

Usage: python -m tools.ci.v4_platforms ARTIFACTS REPORT.json
Each artifact path is ARTIFACTS/v4-<platform>/qualification.jsonl.
"""
import argparse
from collections import Counter
import hashlib
from itertools import combinations
import json
from pathlib import Path
import subprocess

import numpy as np

from rocket import __version__
from tools import v4_qualification as q


def read(path):
    """Check the finalized stream before interpreting any worker verdict."""
    raw = path.read_bytes()
    header, _, body = raw.partition(b'\n')
    meta = json.loads(header)
    q.require(raw.endswith(b'\n') and body and meta['rows_sha256'] == hashlib.sha256(body).hexdigest(),
              f'{path.name} is incomplete or was modified')
    rows = [json.loads(line) for line in body.splitlines()]
    return meta, rows, hashlib.sha256(raw).hexdigest()


def validate_header(header, name, batch, manifest, inputs):
    q.require(header['protocol'] == q.PROTOCOL and header['version'] == __version__, 'protocol mismatch')
    q.require(batch.get('ci') is True and header['batch'] == batch, 'mixed or missing CI identity')
    q.require(header['platform'] == name, 'artifact label mismatch')
    q.check_environment(header['environment'], name)
    q.require(header['source'] == q.digest(manifest) and header['files'] == manifest, 'different sources')
    q.require(header['inputs_sha256'] == q.digest(inputs), 'different input matrix')
    q.require(header['count'] == len(inputs) and header['comparisons'] == sum(
        case['reference_sha256'] is not None for case in inputs), 'incomplete matrix')


def check_row(row, case, p):
    """Recompute the numerical gate from both retained solver traces, not their labels."""
    q.require(row['errors'] == [], f"failed worker: {row['errors']}")
    q.require(type(row['index']) is int and all(row[k] == v for k, v in case.items()),
              'changed input, missing, reordered or duplicate case')
    q.validate_snapshot(p, row)
    if case['reference_sha256'] is None:
        q.require(not ({'reference', *q.LIMITS} & row.keys()), 'unexpected repeat')
        return None
    ref = row['reference']
    q.validate_snapshot(q.reference(p), ref)
    delta = q.differences(row, ref)
    q.require(all(q.finite(row[k]) and abs(row[k]-v) < 1.e-10 for k, v in delta.items()),
              'reported errors differ from solver traces')
    return delta


def _summary(pairs):
    """Keep the index of every tolerance violation and the worst case per metric."""
    q.require(pairs, 'empty comparison')
    failures = [i for i, delta in pairs if not q.within_limits(delta)]
    metrics = {}
    for field in q.LIMITS:
        values = [(delta[field], index) for index, delta in pairs]
        maximum, worst = max(values)
        metrics[field] = dict(maximum=maximum, index=worst,
                              p95=float(np.percentile([v for v, _ in values], 95)))
    return dict(n=len(pairs), failures=failures, **metrics)


def compare(records, inputs, batch, manifest):
    """Three within-runner solver checks and both solver families for each native pair."""
    q.require(set(records) == set(q.PLATFORMS), 'expected all three native platforms')
    metadata, streams = {}, {}
    references = [item['index'] for item in inputs if item['reference_sha256'] is not None]
    for name in q.PLATFORMS:
        header, rows, sha = records[name]
        validate_header(header, name, batch, manifest, inputs)
        q.require(len(rows) == len(inputs), f'{name}: missing or extra rows')
        metadata[name] = dict(environment=header['environment'], sha256=sha,
                              rows_sha256=header['rows_sha256'], workers=header['workers'])
        streams[name] = rows
    repeated = {name: [] for name in q.PLATFORMS}
    for i, case in enumerate(inputs):
        p = q.project(i)
        for name, stream in streams.items():
            try:
                delta = check_row(stream[i], case, p)
            except (ValueError, TypeError, KeyError, IndexError) as error:
                raise ValueError(f'{name} case {i}: {error}') from error
            if delta is not None:
                repeated[name].append((i, delta))
    comparisons = {}
    for name, values in repeated.items():
        comparisons[name + '/LSODA-DOP853'] = _summary(values)
    for a, b in combinations(q.PLATFORMS, 2):
        for solver, indices in (('LSODA', range(len(inputs))), ('DOP853', references)):
            values = []
            for i in indices:
                x, y = streams[a][i], streams[b][i]
                if solver == 'DOP853':
                    x, y = x['reference'], y['reference']
                try:
                    values.append((i, q.differences(x, y)))
                except ValueError as exc:
                    raise ValueError(f'{a}/{b} {solver} case {i}: {exc}') from exc
            comparisons[f'{a}/{b}/{solver}'] = _summary(values)
    families = Counter(c['family'] for c in inputs)
    coverage = Counter(inputs[i]['family'] for i in references)
    passed = all(not entry['failures'] for entry in comparisons.values())
    return dict(protocol=q.PROTOCOL, version=__version__, batch=batch, source=q.digest(manifest),
                inputs_sha256=q.digest(inputs), cases=len(inputs), repeats=len(references),
                families=families, reference_families=coverage, platforms=metadata, comparisons=comparisons,
                limits=dict(landing_mm_exclusive=1., peak_mm_inclusive=1., event_ms_inclusive=1.),
                passed=passed)


def qualify(folder):
    batch = q.batch_identity(ci=True)
    manifest = q.source_manifest()
    ids = q.expected_inputs(q.COUNT)
    q.require(len(ids) == 1000 and len(q.FAMILIES) == 10, 'not the full v4 protocol')
    expected = Counter({family: 10 for family in q.FAMILIES})
    q.require(Counter(c['family'] for c in ids if c['reference_sha256']) == expected,
              'wrong stratified reference cohort')
    records = {name: read(folder / ('v4-' + name) / 'qualification.jsonl') for name in q.PLATFORMS}
    report = compare(records, ids, batch, manifest)
    for _, rows, _ in records.values():
        for row in rows:
            q.require_compiled(row)
    q.require(q.source_manifest() == manifest and q.batch_identity(ci=True) == batch, 'source changed')
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    try:
        report = qualify(args.folder)
    except (ValueError, KeyError, TypeError, IndexError, OSError, subprocess.CalledProcessError) as exc:
        report = dict(passed=False, error=str(exc))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open('x', encoding='utf-8') as stream:
        json.dump(report, stream, indent=2, ensure_ascii=False, allow_nan=False)
        stream.write('\n')
    print(json.dumps(report, allow_nan=False))
    raise SystemExit(0 if report['passed'] else 1)
