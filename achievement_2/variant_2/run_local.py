"""Dedicated PostgreSQL cluster + application + proxy; application logs use stdout."""
import argparse
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import time
import urllib.request

ROOT = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--pg-bin', default=os.getenv('PG_BIN'))
    parser.add_argument('--runtime', type=Path, default=ROOT / '.runtime')
    parser.add_argument('--web-port', type=int, default=8080)
    parser.add_argument('--app-port', type=int, default=8081)
    parser.add_argument('--db-port', type=int, default=54329)
    parser.add_argument('--max-number', type=int, default=1000000)
    args = parser.parse_args()
    ports = (args.web_port, args.app_port, args.db_port)
    if any(not 1 <= port <= 65535 for port in ports) or len(set(ports)) != 3:
        parser.error('Choose three distinct ports in 1..65535')
    if not 0 <= args.max_number <= 9223372036854775806:
        parser.error('MAX_NUMBER outside supported bigint range')
    if not args.pg_bin:
        found = shutil.which('postgres')
        if not found:
            parser.error('Install PostgreSQL and pass --pg-bin /path/to/postgresql/bin')
        args.pg_bin = str(Path(found).parent)
    pg = Path(args.pg_bin).resolve()
    for name in ('postgres', 'initdb', 'pg_ctl'):
        if not (pg / name).is_file():
            parser.error(f'PostgreSQL executable missing: {pg / name}')
    runtime = args.runtime.resolve()
    runtime.mkdir(parents=True, exist_ok=True)
    data, marker = runtime / 'data', runtime / 'numbers-project.txt'
    if data.exists() and not marker.exists():
        parser.error('Refusing a database not created by this launcher')
    if (data / 'postmaster.pid').exists():
        parser.error('This project database is already running')
    children, started = [], False

    def stop_signal(*_):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop_signal)

    def spawn(arguments, env):
        # Inherit stdout/stderr. In particular, never redirect application stdout.
        proc = subprocess.Popen([sys.executable, '-u', *map(str, arguments)], cwd=ROOT, env=env)
        children.append(proc)
        return proc

    def ready(port, proc):
        for _ in range(100):
            if proc.poll() is not None:
                raise RuntimeError(f'Service on port {port} exited')
            try:
                with urllib.request.urlopen(f'http://127.0.0.1:{port}/health', timeout=.5) as r:
                    if r.status == 200:
                        return
            except Exception:
                time.sleep(.1)
        raise RuntimeError(f'Service on port {port} did not become ready')

    try:
        if not data.exists():
            subprocess.run(
                [pg / 'initdb', '-D', data, '-U', 'student', '--auth=trust',
                 '--no-locale', '-E', 'UTF8'], check=True,
            )
            marker.write_text('Dedicated local coursework database. Loopback only.\n')
        subprocess.run(
            [pg / 'pg_ctl', '-D', data, '-l', runtime / 'postgres.log',
             '-o', f'-h 127.0.0.1 -p {args.db_port} -k /tmp', '-w', 'start'],
            check=True,
        )
        started = True
        env = {
            **os.environ, 'DB_HOST': '127.0.0.1', 'DB_PORT': str(args.db_port),
            'DB_USER': 'student', 'DB_PASSWORD': '', 'DB_NAME': 'postgres',
        }
        app = spawn(
            [ROOT / 'application.py', '--host', '127.0.0.1', '--port', args.app_port,
             '--max-number', args.max_number, '--init-db'], env,
        )
        ready(args.app_port, app)
        web = spawn(
            [ROOT / 'webserver.py', '--host', '127.0.0.1', '--port', args.web_port,
             '--upstream', f'http://127.0.0.1:{args.app_port}'], env,
        )
        ready(args.web_port, web)
        print(f'READY http://127.0.0.1:{args.web_port} | N={args.max_number}', flush=True)
        print('Application errors appear here in stdout. Ctrl-C stops all services.', flush=True)
        while all(child.poll() is None for child in children):
            time.sleep(.2)
        raise RuntimeError('A child service exited unexpectedly')
    except KeyboardInterrupt:
        pass
    finally:
        for child in reversed(children):
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()
        if started:
            subprocess.run([pg / 'pg_ctl', '-D', data, '-m', 'fast', '-w', 'stop'], check=True)


if __name__ == '__main__':
    main()
