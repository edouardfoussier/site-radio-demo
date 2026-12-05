"""Import the Chronos ERCOT history and the saved COAST forecast evaluation."""
import argparse
from datetime import datetime, timedelta
import hashlib
import json
from pathlib import Path
import sys

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from benchmarks.power_grid.clickhouse import Store
from ercot_backtest import local_points


ZONES = {'COAST', 'EAST', 'FAR_WEST', 'NORTH', 'NORTH_C', 'SOUTHERN', 'SOUTH_C', 'WEST'}
BACKTEST_ID = 'coast-2021-07-25-30'
HISTORY_DDL = """
CREATE TABLE IF NOT EXISTS ercot_chronos_hourly (
    zone LowCardinality(String),
    source_time String COMMENT 'ISO wall-clock time in the source; timezone unspecified',
    load_mw Nullable(Float32),
    source String DEFAULT 'huggingface.co/datasets/autogluon/chronos_datasets/ercot'
) ENGINE = ReplacingMergeTree ORDER BY (zone, source_time)
SETTINGS non_replicated_deduplication_window = 1000
"""
BACKTEST_DDL = """
CREATE TABLE IF NOT EXISTS ercot_coast_backtest (
    backtest_id LowCardinality(String), zone LowCardinality(String),
    target_time String, cutoff_time String, observed_mw Float64,
    timestral_mw Float64, persistence_mw Float64, threshold_mw Float64,
    context_hours UInt16, horizon_hours UInt8, forecast_model String,
    source String DEFAULT 'site-radio-3d/operations/meter.json#ercot',
    generated_at Nullable(DateTime64(3, 'UTC')) DEFAULT NULL,
    imported_at DateTime64(3, 'UTC') DEFAULT now64(3, 'UTC')
) ENGINE = ReplacingMergeTree ORDER BY (backtest_id, target_time)
SETTINGS non_replicated_deduplication_window = 1000
"""


def read_history(path):
    data = pq.read_table(path)
    if {'id', 'timestamp', 'target'} <= set(data.column_names):
        zone_ids = pc.list_parent_indices(data['timestamp'].combine_chunks())
        zones = pc.take(data['id'], zone_ids)
        times = pc.list_flatten(data['timestamp'])
        loads = pc.list_flatten(data['target'])
    else:
        zones = data['zone']
        times = data['source_time' if 'source_time' in data.column_names else 'timestamp']
        loads = data['load_mw']
    if set(pc.unique(zones).to_pylist()) != ZONES:
        raise ValueError('Expected the eight Chronos ERCOT zones.')
    times = pc.strftime(times.cast(pa.timestamp('s')), format='%Y-%m-%dT%H:%M:%S')
    return pa.table({'zone': zones, 'source_time': times,
                     'load_mw': pc.if_else(pc.is_nan(loads), None, loads).cast(pa.float32())})


def coast_evaluation(meter_file):
    meter = json.loads(meter_file.read_text())['ercot']
    points = local_points(meter)
    if meter['id'] != 'COAST' or meter['minutes'] != 60 or len(points) != 144:
        raise ValueError('Expected the 144 hourly COAST evaluation points.')
    rows = []
    for point in points:
        cutoff = datetime.fromisoformat(point['time']) - timedelta(hours=1)
        rows.append(dict(backtest_id=BACKTEST_ID, zone='COAST', target_time=point['time'],
                         cutoff_time=cutoff.isoformat(), observed_mw=point['observed'],
                         timestral_mw=point['timestral'], persistence_mw=point['persistence'],
                         threshold_mw=meter['q90'], context_hours=192, horizon_hours=1,
                         forecast_model='Timestral'))
    return pa.Table.from_pylist(rows)


def sync_batch(store, table_name, key, group, group_value, data):
    """Verify existing values, append missing keys, and read the complete batch back."""
    data = data.sort_by(key)
    if len(pc.unique(data[key])) != len(data) or data[key].null_count:
        raise ValueError(f'The source has duplicate or null {key} in {group_value}.')
    columns = ', '.join(data.column_names)
    query = (f'SELECT {columns} FROM {table_name} FINAL WHERE {group} = {{group:String}} '
             f'ORDER BY {key} FORMAT ArrowStream')

    def read():
        raw = store._query(query, param_group=group_value, select_sequential_consistency=1)
        return pa.ipc.open_stream(raw).read_all().cast(data.schema)

    stored = read()
    if len(stored):
        positions = pc.index_in(stored[key], value_set=data[key])
        if positions.null_count or not data.take(positions).equals(stored):
            raise ValueError(f'Existing {table_name} rows disagree with the source in {group_value}.')
    missing = data.filter(pc.invert(pc.is_in(data[key], value_set=stored[key])))
    if len(missing):
        output = pa.BufferOutputStream()
        pq.write_table(missing, output, compression='zstd')
        body = output.getvalue().to_pybytes()
        token = hashlib.sha256(body).hexdigest()
        store._query(f'INSERT INTO {table_name} ({columns}) FORMAT Parquet', data=body,
                     insert_deduplicate=1, insert_deduplication_token=token, async_insert=0)
        if not read().equals(data):
            raise RuntimeError(f'Incomplete {table_name} readback for {group_value}. Rerun the import.')
    print(f'{table_name} {group_value}: {len(data)} verified, {len(missing)} inserted.', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--history', required=True, type=Path, help='Original or flattened Chronos ERCOT Parquet')
    args = parser.parse_args()
    history = read_history(args.history)
    evaluation = coast_evaluation(Path(__file__).with_name('meter.json'))
    store = Store.from_env()
    store._query(HISTORY_DDL)
    store._query(BACKTEST_DDL)
    for zone in sorted(ZONES):
        rows = history.filter(pc.equal(history['zone'], zone))
        sync_batch(store, 'ercot_chronos_hourly', 'source_time', 'zone', zone, rows)
    sync_batch(store, 'ercot_coast_backtest', 'target_time', 'backtest_id', BACKTEST_ID, evaluation)


if __name__ == '__main__':
    main()
