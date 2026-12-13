#!/usr/bin/env python3
"""Minimal queue poller (rebuilt Dec 6 2026 after sandbox reset)."""
import json, os, urllib.request, urllib.error

BASE = 'https://xpxfxxjfdjsvtavzkyvf.supabase.co/functions/v1/api'
KP = '/home/sandbox/.vault/obituary-production-intake-render-key-85c3e6/password'

def post(path, body, key):
    req = urllib.request.Request(BASE + path, data=json.dumps(body).encode(), method='POST')
    req.add_header('content-type', 'application/json')
    req.add_header('Authorization', 'Bearer ' + key)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read().decode('utf-8', 'replace'))
    except urllib.error.HTTPError as e:
        return e.code, e.read()[:300].decode('utf-8', 'replace')
    except Exception as e:
        return 'ERR', type(e).__name__ + ': ' + str(e)[:200]

def main():
    key = open(KP).read().strip()
    st, L = post('/internal/intake-render/list', {'limit': 10}, key)
    if st != 200 or not isinstance(L, dict):
        print('LIST_FAIL', st, L)
        return
    jobs = L.get('jobs') or []
    blocked = L.get('blocked') or []
    stalled = L.get('stalledAlerts') or []
    print('JOBS', len(jobs), 'BLOCKED', json.dumps(blocked, ensure_ascii=False),
          'STALLED', json.dumps(stalled, ensure_ascii=False),
          'ERRORS', json.dumps(L.get('errors'), ensure_ascii=False))
    if jobs:
        print('JOBS_FULL', json.dumps(jobs, ensure_ascii=False)[:4000])
    for path in ('/internal/intake-render/correction-list', '/internal/intake-render/corrections'):
        cst, c = post(path, {'limit': 10}, key)
        if cst == 200:
            print('CORR', path, json.dumps(c, ensure_ascii=False)[:800])
            break

if __name__ == '__main__':
    main()
