"""Forecast loads and generation with Timestral and judge a planned line outage against the forecast."""
import os

import requests


LEVELS = {'q10': 0.1, 'q50': 0.5, 'q90': 0.9}
MIN_READINGS = 24
VIEWS = ('median', 'stressed', 'unchanged')


class Timestral:
    """Client for the Timestral API in timestral_api/."""

    def __init__(self, url=None, key=None, model=None, timeout=120):
        self.url = (url or os.environ.get('TIMESTRAL_URL', '')).rstrip('/')
        self.key = key or os.environ.get('TIMESTRAL_API_KEY', '')
        self.model = model or os.environ.get('TIMESTRAL_MODEL') or 'timestral-209m'
        self.timeout = timeout
        if not self.url:
            raise ValueError('set TIMESTRAL_URL (and TIMESTRAL_API_KEY) to forecast')

    def forecast(self, series, intervals):
        """Return q10, q50 and q90 paths, one per input series, each `intervals` long."""
        response = requests.post(
            f'{self.url}/v1/forecast', timeout=self.timeout,
            headers={'Authorization': f'Bearer {self.key}'},
            json={'model': self.model, 'series': series, 'horizon': intervals, 'quantiles': list(LEVELS.values())},
        )
        response.raise_for_status()
        body = response.json()
        return {'model': body['model'], 'created': body['created'],
                **{name: [entry['quantiles'][str(level)] for entry in body['data']] for name, level in LEVELS.items()}}


def outlook(history, forecaster, intervals, *, record=None, cutoff=None):
    """Forecast every load and generator over the coming intervals from the readings so far."""
    if history['readings'] < MIN_READINGS:
        raise ValueError(f'a forecast needs at least {MIN_READINGS} readings; start the episode later in the time series')
    loads = len(history['load_mw'])
    result = forecaster.forecast(history['load_mw'] + history['generation_mw'], intervals)
    if record is not None:
        # Capture the API response before the simulator floors negative generation at zero.
        series = []
        for kind in ('load_mw', 'generation_mw'):
            for unit_id, readings in enumerate(history[kind]):
                index = len(series)
                unit = {'kind': kind, 'unit_id': unit_id, 'history': readings,
                        **{level: result[level][index] for level in LEVELS}}
                if kind == 'generation_mw':
                    unit['renewable'] = history['renewable'][unit_id]
                series.append(unit)
        record({'model': result['model'], 'created': result['created'], 'cutoff': cutoff,
                'cutoff_step': history['readings'] - 1, 'horizon': intervals,
                'step_minutes': history['step_minutes'], 'series': series})
    return {'model': result['model'], 'created': result['created'], 'intervals': intervals,
            'load_mw': {name: result[name][:loads] for name in LEVELS},
            'generation_mw': {name: [[max(power, 0.0) for power in path] for path in result[name][loads:]]
                              for name in LEVELS}}


def rows(paths):
    """Turn one path per unit into one row per interval."""
    return [list(row) for row in zip(*paths)]


def views(history, look):
    """Three pictures of the coming intervals, each a (load, generation) pair with one row per interval.

    median: the forecast's central path. stressed: every load at its 90th percentile and every wind or
    solar unit at its 10th. unchanged: the latest reading held flat, the baseline a forecast has to beat.
    """
    generation = look['generation_mw']
    low_renewables = [generation['q10' if renewable else 'q50'][i] for i, renewable in enumerate(history['renewable'])]
    latest = [[series[-1]] * look['intervals'] for series in history['load_mw'] + history['generation_mw']]
    loads = len(history['load_mw'])
    return {
        'median': (rows(look['load_mw']['q50']), rows(generation['q50'])),
        'stressed': (rows(look['load_mw']['q90']), rows(low_renewables)),
        'unchanged': (rows(latest[:loads]), rows(latest[loads:])),
    }


def totals(paths):
    return [round(sum(row), 2) for row in zip(*paths)]


def summary(history, look):
    """Grid-wide load and renewable output: the latest reading and the forecast range for each interval."""
    renewable = [i for i, flag in enumerate(history['renewable']) if flag]
    return {
        'model': look['model'], 'created': look['created'],
        'step_minutes': history['step_minutes'], 'intervals': look['intervals'],
        'total_load_mw': {'latest': round(sum(series[-1] for series in history['load_mw']), 2),
                          **{name: totals(look['load_mw'][name]) for name in LEVELS}},
        'renewable_generation_mw': {
            'latest': round(sum(history['generation_mw'][i][-1] for i in renewable), 2),
            **{name: totals([look['generation_mw'][name][i] for i in renewable]) for name in LEVELS}},
    }


def verdict(results, limit=1.0):
    """go when the outage holds even in the stressed view, caution when only the median holds, else no_go."""
    def holds(result):
        return not result['grid_failure'] and result['max_loading_ratio'] <= limit

    if holds(results['stressed']) and holds(results['median']):
        return 'go'
    return 'caution' if holds(results['median']) else 'no_go'


def assess(world, forecaster, line_id, intervals=24, limit=1.0, *, record=None, on_forecast=None):
    """Forecast the coming intervals, simulate the outage in each view and say whether to go ahead."""
    # Compare every view at the same tick, even if a concurrent MCP request tries to advance it.
    with world.lock:
        history = world.history()
        cutoff = world.observe()['timestamp'] if record is not None else None
        look = outlook(history, forecaster, intervals, record=record, cutoff=cutoff)
        if on_forecast is not None:
            on_forecast()
        results = {name: world.assess_outage(line_id, load, generation)
                   for name, (load, generation) in views(history, look).items()}
    return {'line_id': line_id, 'intervals': intervals, 'loading_limit': limit,
            'verdict': verdict(results, limit), 'views': results, 'forecast': summary(history, look)}
