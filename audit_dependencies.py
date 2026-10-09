"""Fail closed on unavailable scans or known installed-package OSV advisories."""

import importlib.metadata
import json
from urllib.request import Request, urlopen


def audit():
    queries = [{'package': {'name': item.metadata['Name'], 'ecosystem': 'PyPI'}, 'version': item.version}
               for item in importlib.metadata.distributions()]
    request = Request('https://api.osv.dev/v1/querybatch',
        data=json.dumps({'queries': queries}).encode(), headers={'Content-Type': 'application/json'})
    with urlopen(request, timeout=30) as response:
        raw = response.read(1_000_001)
    if len(raw) > 1_000_000:
        raise RuntimeError('Dependency scan response exceeded the size limit.')
    payload = json.loads(raw)
    if not isinstance(payload, dict) or not isinstance(payload.get('results'), list) or len(payload['results']) != len(queries):
        raise RuntimeError('Dependency scan response was incomplete.')
    findings = []
    for query, result in zip(queries, payload['results']):
        if not isinstance(result, dict):
            raise RuntimeError('Dependency scan result was invalid.')
        for vulnerability in result.get('vulns', []):
            findings.append({'package': query['package']['name'], 'version': query['version'], 'id': vulnerability['id']})
    return {'packages_checked': len(queries), 'findings': findings}


if __name__ == '__main__':
    report = audit()
    print(json.dumps(report, indent=2))
    raise SystemExit(1 if report['findings'] else 0)
