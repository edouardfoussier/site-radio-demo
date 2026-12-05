"""Republish saved grid run events with their original ClickHouse and trace IDs."""
import argparse
import json
from pathlib import Path

import requests

from .clickhouse import Store


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    put = commands.add_parser('put', help='upload one or more local snapshots; safe to repeat')
    put.add_argument('paths', nargs='+', type=Path, help='JSON snapshots or their directory')
    args = parser.parse_args()
    try:
        store = Store.from_env()
    except ValueError as exc:
        parser.exit(1, f'{exc}\n')
    files = []
    for path in args.paths:
        if path.is_dir():
            files.extend(sorted(path.rglob('*.json')))
        else:
            files.append(path)
    for path in files:
        try:
            event = json.loads(path.read_text(encoding='utf-8'))
            store.write(event['run_id'], event['kind'], event['payload'], event.get('trace_id'))
        except requests.RequestException as exc:
            parser.exit(1, f'{path.name}: ClickHouse connection failed ({type(exc).__name__}).\n')
        except (OSError, KeyError, TypeError, ValueError, RuntimeError) as exc:
            parser.exit(1, f'{path.name}: {exc}\n')
        print(event['run_id'])


if __name__ == '__main__':
    main()
