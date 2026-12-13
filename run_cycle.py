#!/usr/bin/env python3
"""One production render cycle, run by the always-on worker (GitHub Actions).

The pipeline in ./pipeline is the approved one, unmodified. This wrapper only supplies the key and the
work root the pipeline expects, runs exactly one cycle, and turns its exit code into the process exit
code so the Actions run is red when a cycle stops:

  0  no work, or one case finished (uploaded + /result posted, never reviewed, never published)
  3  a gate stopped the case (the reason is printed; nothing is invented)
  4  the lease was lost
  5  a response was not 200
  6  a setup problem

The key is read from INTAKE_RENDER_KEY and written to a 0600 file outside the repo, because the
pipeline reads it from a file. It is never printed and never written to the log.
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
PIPELINE = os.path.join(HERE, 'pipeline')
WORK_ROOT = '/downloads/intake-render-work'

sys.path.insert(0, PIPELINE)


def main():
    key = (os.environ.get('INTAKE_RENDER_KEY') or '').strip()
    if not key:
        print('SETUP_FAILURE: INTAKE_RENDER_KEY is not set')
        return 6
    if not os.path.isdir(os.path.join(PIPELINE, 'assets')):
        print('SETUP_FAILURE: pipeline assets are missing next to run_cycle.py')
        return 6
    os.makedirs(WORK_ROOT, exist_ok=True)

    fd, key_path = tempfile.mkstemp(prefix='obit-key-', dir=WORK_ROOT)
    try:
        os.fchmod(fd, 0o600)
        os.write(fd, key.encode())
        os.close(fd)

        os.environ['OBIT_KEY_FILE'] = key_path
        os.environ['OBIT_MODE'] = 'production'
        os.environ.setdefault('OBIT_WORK', WORK_ROOT)
        os.environ.setdefault('OBIT_LOG', os.path.join(WORK_ROOT, 'cycle.log.jsonl'))
        if os.environ.get('OBIT_API_BASE'):
            print('TARGET override: %s' % os.environ['OBIT_API_BASE'])

        import render_executor

        return render_executor.cmd_cycle('production')
    finally:
        try:
            os.remove(key_path)
        except OSError:
            pass


if __name__ == '__main__':
    sys.exit(main())
