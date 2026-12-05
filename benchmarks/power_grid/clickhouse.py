"""Store and replay a complete power-grid run through ClickHouse's HTTP interface."""
import hashlib
from ipaddress import ip_address
import json
import os
from urllib.parse import urlsplit
from uuid import UUID

import requests


CREATE = """
CREATE TABLE IF NOT EXISTS grid_runs (
    run_id UUID,
    recorded_at DateTime64(6, 'UTC') DEFAULT now64(6, 'UTC'),
    kind LowCardinality(String),
    trace_id Nullable(String),
    payload String
) ENGINE = ReplacingMergeTree ORDER BY run_id
SETTINGS non_replicated_deduplication_window = 1000
"""
INSERT = "INSERT INTO grid_runs (run_id, kind, trace_id, payload) FORMAT JSONEachRow"
LOOKUP = " FROM grid_runs FINAL WHERE run_id = {run_id:UUID} SETTINGS select_sequential_consistency = 1 FORMAT JSONEachRow"


class ClickHouseError(RuntimeError):
    """Keep HTTP diagnostics without exposing SQL, credentials or response bodies."""
    def __init__(self, status, code):
        self.status = status
        self.code = code if code.isdigit() else ''
        detail = f', ClickHouse code {self.code}' if self.code else ''
        super().__init__(f'ClickHouse returned HTTP {status}{detail}.')


class Store:
    def __init__(self, url, database, user, password):
        self.url = url
        self.database = database
        self._auth = (user, password)

    @classmethod
    def from_env(cls):
        host = os.environ.get('CLICKHOUSE_HOST', '').strip()
        if not host:
            raise ValueError('Set CLICKHOUSE_HOST from the ClickHouse service Connect panel.')
        endpoint = urlsplit(host if '://' in host else 'https://' + host)
        if (endpoint.scheme not in ('https', 'http') or not endpoint.hostname or endpoint.username is not None
                or endpoint.password is not None or endpoint.path not in ('', '/') or endpoint.query or endpoint.fragment):
            raise ValueError('CLICKHOUSE_HOST must contain only the server hostname and optional port.')
        try:
            loopback = ip_address(endpoint.hostname).is_loopback
        except ValueError:
            loopback = endpoint.hostname.lower() == 'localhost'
        if endpoint.scheme == 'http' and not loopback:
            raise ValueError('Use HTTPS for remote ClickHouse connections.')
        default_port = 8123 if endpoint.scheme == 'http' else 8443
        explicit = os.environ.get('CLICKHOUSE_PORT')
        port = int(explicit) if explicit else endpoint.port or default_port
        if not 1 <= port <= 65535 or (explicit and endpoint.port and endpoint.port != port):
            raise ValueError('Set one matching ClickHouse port between 1 and 65535.')
        address = f'[{endpoint.hostname}]' if ':' in endpoint.hostname else endpoint.hostname
        password = os.environ.get('CLICKHOUSE_PASSWORD', '')
        if not password and not loopback:
            raise ValueError('Set CLICKHOUSE_PASSWORD for your database user.')
        return cls(f'{endpoint.scheme}://{address}:{port}/', os.environ.get('CLICKHOUSE_DATABASE') or 'default',
                   os.environ.get('CLICKHOUSE_USER') or 'default', password)

    def _query(self, sql, *, data=None, **settings):
        params = {'database': self.database, 'wait_end_of_query': 1, **settings}
        if data is None:
            data = sql.encode('utf-8')
        else:
            params['query'] = sql
        # Both the payload and the database password stay out of query URLs.
        response = requests.post(self.url, params=params, data=data, auth=self._auth,
                                 timeout=(10, 120), allow_redirects=False)
        if response.status_code != 200 or 'X-ClickHouse-Exception-Code' in response.headers:
            code = response.headers.get('X-ClickHouse-Exception-Code', '')
            raise ClickHouseError(response.status_code, code)
        return response.content

    def init(self):
        """Create the run table in the configured database. Safe to repeat."""
        self._query(CREATE)

    def _signature(self, run_id):
        row = self._query('SELECT kind, trace_id, hex(SHA256(payload)) AS digest' + LOOKUP, param_run_id=run_id)
        return json.loads(row) if row.strip() else None

    def write(self, run_id, kind, payload, trace_id=None):
        """Commit one snapshot. A retry of the same snapshot keeps the original row."""
        run_id = str(UUID(str(run_id)))
        if not isinstance(payload, dict) or not isinstance(kind, str) or not kind.strip():
            raise ValueError('A grid run requires a kind and a JSON object payload.')
        if trace_id is not None and not isinstance(trace_id, str):
            raise ValueError('trace_id must be a string or None.')
        document = json.dumps(payload, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(',', ':'))
        expected = {'kind': kind, 'trace_id': trace_id, 'digest': hashlib.sha256(document.encode()).hexdigest().upper()}
        found = self._signature(run_id)
        if found is None:
            row = {'run_id': run_id, 'kind': kind, 'trace_id': trace_id, 'payload': document}
            self._query(INSERT, data=json.dumps(row, ensure_ascii=False).encode() + b'\n',
                        async_insert=0, insert_deduplicate=1, insert_deduplication_token=run_id)
            # Concurrent first inserts share a deduplication token. Check which snapshot won.
            found = self._signature(run_id)
        if found != expected:
            if found is None:
                raise RuntimeError(f'ClickHouse did not confirm run {run_id}. Retry with the same run ID.')
            raise ValueError(f'Run {run_id} already contains a different snapshot.')

    def read(self, run_id):
        run_id = str(UUID(str(run_id)))
        row = self._query('SELECT run_id, recorded_at, kind, trace_id, payload' + LOOKUP, param_run_id=run_id)
        if not row.strip():
            raise KeyError(f'Unknown ClickHouse run {run_id}.')
        result = json.loads(row)
        result['payload'] = json.loads(result['payload'])
        return result
