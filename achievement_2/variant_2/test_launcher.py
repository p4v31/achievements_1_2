"""Verify the complete local launcher: stdout, persistence and process cleanup."""
import argparse
import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parent


def free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--pg-bin', required=True)
    parser.add_argument('--report', default='launch_results.json')
    args = parser.parse_args()
    pg = Path(args.pg_bin).resolve()
    with tempfile.TemporaryDirectory(prefix='numbers-launch-') as td:
        folder = Path(td)
        ports = set()
        while len(ports) < 3:
            ports.add(free_port())
        web, app, db = sorted(ports)
        checks = []

        def request(n):
            req = urllib.request.Request(
                f'http://127.0.0.1:{web}/increment',
                data=json.dumps({'number': n}).encode(),
                headers={'Content-Type': 'application/json'},
            )
            try:
                response = urllib.request.urlopen(req, timeout=10)
            except urllib.error.HTTPError as exc:
                response = exc
            with response:
                return response.status, json.load(response)

        for round_number in (1, 2):
            stdout_path = folder / f'round{round_number}.out'
            stderr_path = folder / f'round{round_number}.err'
            with stdout_path.open('wb') as out, stderr_path.open('wb') as err:
                proc = subprocess.Popen(
                    [sys.executable, '-u', str(ROOT / 'run_local.py'),
                     '--pg-bin', str(pg), '--runtime', str(folder / 'runtime'),
                     '--web-port', str(web), '--app-port', str(app), '--db-port', str(db)],
                    stdout=out, stderr=err,
                )
                try:
                    for _ in range(300):
                        if proc.poll() is not None:
                            raise RuntimeError(stderr_path.read_text() + stdout_path.read_text())
                        if 'READY http://' in stdout_path.read_text():
                            break
                        time.sleep(.05)
                    else:
                        raise RuntimeError('Launcher readiness timeout')
                    values = [5, 5, 4, 6] if round_number == 1 else [5, 4, 6, 7]
                    expected = [200, 409, 409, 200] if round_number == 1 else [409, 409, 409, 200]
                    responses = [request(n) for n in values]
                    assert [status for status, _ in responses] == expected, responses
                    # Responses carry no request id; the log is matched by number and error.
                    logged = [json.loads(line) for line in stdout_path.read_text().splitlines()
                              if line.startswith('{')]
                    for (status, body), number in zip(responses, values):
                        if status == 409:
                            ids = [entry['request_id'] for entry in logged
                                   if entry.get('number') == number and entry.get('error') == body['error']]
                            assert ids, (number, body)
                            assert all(request_id not in stderr_path.read_text() for request_id in ids), number
                    checks.append({'round': round_number, 'inputs': values, 'statuses': expected})
                finally:
                    proc.terminate()
                    try:
                        proc.wait(timeout=12)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait()
                        raise
                assert proc.returncode == 0, stderr_path.read_text()
            for port in (web, app, db):
                with socket.socket() as sock:
                    assert sock.connect_ex(('127.0.0.1', port)) != 0, port
        result = {
            'passed': True, 'database': 'PostgreSQL',
            'business_errors_in_launcher_stdout': True,
            'history_survives_full_stack_restart': True,
            'all_three_ports_closed_after_sigterm': True, 'rounds': checks,
        }
        Path(args.report).write_text(json.dumps(result, indent=2))
        print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
