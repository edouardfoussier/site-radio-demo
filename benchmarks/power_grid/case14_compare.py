"""Run alternative maintenance policies on matched episodes of the synthetic case14 grid."""
from contextlib import closing
from datetime import datetime, timezone

from . import forecast
from .world import GridWorld

DEFAULT_HOURS = {12: 6}
LINE_COUNT = 20
STEPS_PER_HOUR = 12
STEPS_PER_DAY = 24 * STEPS_PER_HOUR
INTERVALS = 24
DELAY_HOURS = (1, 2, 3)
SEED = 7
SCENARIO = 0


def maintenance_hour(line_id, hour=None):
    if type(line_id) is not int or not 0 <= line_id < LINE_COUNT:
        raise ValueError('Choose a Case 14 line from 0 to 19.')
    if hour is None:
        return DEFAULT_HOURS.get(line_id, 18)
    if type(hour) is not int or not 0 <= hour < 24:
        raise ValueError('Choose a whole hour from 0 to 23.')
    return hour


def _world(line_id, hour=None):
    start = STEPS_PER_HOUR * maintenance_hour(line_id, hour)
    # Prefer the second day for more history. Late windows use the first day so the
    # two-hour outcome does not run past the end of the recorded scenario.
    if start + INTERVALS < STEPS_PER_DAY:
        start += STEPS_PER_DAY
    return GridWorld(grid='case14', seed=SEED, scenario=SCENARIO, start=start,
                     steps=INTERVALS, profile='normal')


def get_topology():
    """The actual substations, map coordinates and branch endpoints used by Grid2Op."""
    with closing(_world(19)) as world:
        grid = world.describe()
    return {
        'substations': [
            {'id': i, 'name': name, 'x': xy[0], 'y': xy[1]}
            for i, (name, xy) in enumerate(zip(grid['substations'], grid['substation_positions']))
        ],
        'lines': [{key: line[key] for key in ('id', 'name', 'from_substation', 'to_substation')}
                  for line in grid['lines']],
    }


def _percent(value):
    return round(100 * value, 1) if value is not None else None


def _persistence(world, line_id, cutoff):
    history = world.history()
    series = []
    for kind in ('load_mw', 'generation_mw'):
        for unit_id, readings in enumerate(history[kind]):
            series.append({'kind': kind, 'unit_id': unit_id, 'history': readings,
                           'point': [readings[-1]] * INTERVALS})
    loads = len(history['load_mw'])
    load_path = forecast.rows([s['point'] for s in series[:loads]])
    generation_path = forecast.rows([s['point'] for s in series[loads:]])
    record = {
        'model': 'persistence', 'created': int(datetime.now(timezone.utc).timestamp()),
        'cutoff': cutoff, 'cutoff_step': history['readings'] - 1, 'horizon': INTERVALS,
        'step_minutes': history['step_minutes'], 'series': series,
    }
    view = world.assess_outage(line_id, load_path, generation_path)
    return view, record, {'point': round(sum(load_path[-1]), 2)}


HORIZON_MINUTES = (30, 60, 90, 120)


def _horizons(primary, stressed, step_minutes):
    """Peak loading over the first 30, 60, 90 and 120 minutes of the window, from the same simulation."""
    def peak(view, count):
        steps = (view or {}).get('steps') or []
        seen = [s for s in steps[:count] if s['max_loading_ratio'] is not None]
        if not seen:
            return None, None, None
        worst = max(seen, key=lambda s: s['max_loading_ratio'])
        return _percent(worst['max_loading_ratio']), worst['most_loaded_line'], len(steps) < count

    rows = []
    for minutes in HORIZON_MINUTES:
        count = minutes // step_minutes
        if minutes % step_minutes or count > primary['intervals']:
            continue
        pct, line, failed = peak(primary, count)
        if pct is None:
            continue
        row = {'minutes': minutes, 'peak_pct': pct, 'critical_line': line, 'grid_failure': failed}
        if stressed:
            row['stressed_peak_pct'], row['stressed_critical_line'], row['stressed_grid_failure'] = peak(stressed, count)
        rows.append(row)
    return rows


def assess_request(line_id, mode, hour=None, *, on_stage=None):
    """Provide pre-decision evidence and the complete forecast for archival.

    Only measurements available at the cutoff enter either policy. Each mode uses the
    same power-flow evaluation of the proposed outage and the same thermal limit.
    """
    if mode not in ('timestral', 'persistence'):
        raise ValueError('Choose timestral or persistence.')
    with closing(_world(line_id, hour)) as world:
        initial = world.observe()
        cutoff = initial['timestamp']
        if mode == 'timestral':
            records = []
            if on_stage is not None:
                on_stage("forecast")
            assessed = forecast.assess(world, forecast.Timestral(), line_id, INTERVALS,
                                       record=records.append,
                                       on_forecast=(lambda: on_stage("outage")) if on_stage is not None else None)
            views = assessed['views']
            primary, stressed = views['median'], views['stressed']
            verdict = assessed['verdict']
            record = records[0]
            total = assessed['forecast']['total_load_mw']
            load_at_end = {level: total[level][-1] for level in forecast.LEVELS}
        else:
            primary, record, load_at_end = _persistence(world, line_id, cutoff)
            views, stressed = {'unchanged': primary}, None
            safe = not primary['grid_failure'] and primary['max_loading_ratio'] is not None and primary['max_loading_ratio'] <= 1
            verdict = 'go' if safe else 'no_go'
    evidence = {
        'grid': 'case14', 'line_id': line_id, 'mode': mode, 'start': world.start,
        'timestamp': cutoff, 'intervals': INTERVALS, 'step_minutes': record['step_minutes'],
        'model': record['model'], 'verdict': verdict, 'peak_pct': _percent(primary['max_loading_ratio']),
        'stressed_peak_pct': _percent(stressed['max_loading_ratio']) if stressed else None,
        'critical_line': primary['most_loaded_line'],
        'stressed_critical_line': stressed['most_loaded_line'] if stressed else None, 'loading_limit_pct': 100,
        'connected_lines': [line['id'] for line in initial['lines'] if line['connected']],
        'overloaded_lines': primary['overloaded_lines'],
        'stressed_overloaded_lines': stressed['overloaded_lines'] if stressed else [],
        'grid_failure': primary['grid_failure'], 'stressed_grid_failure': stressed['grid_failure'] if stressed else None,
        'series_count': len(record['series']), 'total_load_mw_at_end': load_at_end,
        'horizons': _horizons(primary, stressed, record['step_minutes']),
    }
    return evidence, {'seed': SEED, 'scenario': SCENARIO, 'start': world.start, 'initial': initial,
                      'forecasts': [record], 'outage_views': views}


def assess_delayed_outage(line_id, hour, delay_hours, *, on_forecast=None):
    """Keep the line in service until the later start, using history through the original cutoff."""
    hour = maintenance_hour(line_id, hour)
    if type(delay_hours) is not int or delay_hours not in DELAY_HOURS:
        raise ValueError('Choose a delay of one, two or three hours.')
    delay_steps = delay_hours * STEPS_PER_HOUR
    with closing(_world(line_id, hour)) as world:
        history = world.history()
        look = forecast.outlook(history, forecast.Timestral(), INTERVALS + delay_steps)
        if on_forecast is not None:
            on_forecast(look["model"])
        results = {
            name: world.assess_outage(line_id, loads, generation, delay_steps=delay_steps)
            for name, (loads, generation) in forecast.views(history, look).items()
            if name in ('median', 'stressed')
        }
    median, stressed = results['median'], results['stressed']
    return {
        'hour': (hour + delay_hours) % 24, 'verdict': forecast.verdict(results),
        'peak_pct': _percent(median['max_loading_ratio']),
        'stressed_peak_pct': _percent(stressed['max_loading_ratio']),
        'critical_line': median['most_loaded_line'], 'stressed_critical_line': stressed['most_loaded_line'],
        'grid_failure': median['grid_failure'], 'stressed_grid_failure': stressed['grid_failure'],
        'overloaded_lines': median['overloaded_lines'], 'stressed_overloaded_lines': stressed['overloaded_lines'],
    }


def assess_one_hour_later(line_id, hour):
    result = assess_delayed_outage(line_id, hour, 1)
    return {key: result[key] for key in ('hour', 'verdict', 'peak_pct', 'stressed_peak_pct',
                                        'critical_line', 'stressed_critical_line')}


def simulate_choice(line_id, choice, hour=None):
    """Reset the native simulator to the same cutoff, then apply the operator's choice."""
    if choice not in ('postpone', 'proceed'):
        raise ValueError('Choose postpone or proceed.')
    with closing(_world(line_id, hour)) as world:
        transitions = []
        peak, critical_line = None, None
        overloaded = set()
        for tick in range(INTERVALS):
            if tick == 0 and choice == 'proceed':
                step = world.step('disconnect', expected_tick=tick, line_id=line_id)
            else:
                step = world.step('hold', expected_tick=tick)
            if step['illegal'] or step['ambiguous']:
                raise RuntimeError('Grid2Op rejected the operator action.')
            transitions.append(step)
            observation = step['observation']
            for line in observation['lines']:
                ratio = line['loading_ratio']
                if line['connected'] and ratio is not None and ratio > 1:
                    overloaded.add(line['id'])
                if ratio is not None and (peak is None or ratio > peak):
                    peak, critical_line = ratio, line['id']
            if observation['done']:
                break
        score = world.score()
    return {
        'line_id': line_id, 'choice': choice, 'peak_pct': _percent(peak), 'critical_line': critical_line,
        'steps_played': score['steps_played'], 'switch_actions': score['switch_actions'],
        'overloaded_line_steps': score['overloaded_line_steps'], 'end_reason': score['end_reason'],
        'connected_lines': [line['id'] for line in observation['lines'] if line['connected']],
        'overloaded_lines': sorted(overloaded),
        'grid_failure': score['end_reason'] == 'grid_failure', 'intervals': INTERVALS,
    }, {'seed': SEED, 'scenario': SCENARIO, 'start': world.start, 'transitions': transitions, 'score': score}
