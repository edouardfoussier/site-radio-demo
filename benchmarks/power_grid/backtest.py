"""Score go/no-go calls on a planned line outage against what the time series really did next."""
from concurrent.futures import ProcessPoolExecutor
from contextlib import closing
from statistics import fmean

from .forecast import Timestral, outlook, totals, views
from .world import GRIDS, GridWorld


DAY = 288
COLUMNS = ('go_then_failure', 'go_then_overload', 'go_and_safe', 'no_go_and_unsafe', 'no_go_but_safe')


def slot(job):
    """Judge an outage of every line starting at one moment, in every view and in what really followed."""
    grid, scenario, start, intervals, timestral = job
    with closing(GridWorld(grid=grid, scenario=scenario, start=start, steps=intervals)) as world:
        history = world.history()
        look = outlook(history, Timestral(**timestral), intervals)
        pictures = views(history, look)
        data = world.env.chronics_handler.real_data.data
        first, end = start + 1, start + 1 + intervals
        actual = data.load_p[first:end].tolist()
        pictures['actual'] = (actual, data.prod_p[first:end].tolist())
        if start >= DAY:
            pictures['yesterday'] = (data.load_p[first - DAY:end - DAY].tolist(), data.prod_p[first - DAY:end - DAY].tolist())
        real_total = [sum(row) for row in actual]
        errors = {name: fmean(abs(sum(row) - real) for row, real in zip(load, real_total))
                  for name, (load, _) in pictures.items() if name != 'actual'}
        low, high = (list(zip(*look['load_mw'][name])) for name in ('q10', 'q90'))
        inside = [low[t][i] <= actual[t][i] <= high[t][i] for t in range(intervals) for i in range(len(actual[t]))]
        lines = []
        for line_id in range(world.env.n_line):
            try:
                lines.append({'line_id': line_id,
                              **{name: world.assess_outage(line_id, load, generation)
                                 for name, (load, generation) in pictures.items()}})
            except ValueError:
                continue    # the line is already out or cannot be switched at this moment
        return {'grid': grid, 'scenario': scenario, 'start': start, 'timestamp': world.observe()['timestamp'],
                'model': look['model'], 'forecast_created': look['created'], 'intervals': intervals,
                'total_load_error_mw': errors, 'load_coverage_80': fmean(inside), 'lines': lines}


def holds(result, limit):
    return not result['grid_failure'] and result['max_loading_ratio'] <= limit


def score(slots, limit=1.0):
    """Count how each view's calls turned out. A call is go when the outage holds in that view."""
    names = [name for name in ('yesterday', 'unchanged', 'median', 'stressed') if all(name in line for s in slots for line in s['lines'])]
    table = {name: dict.fromkeys(COLUMNS, 0) for name in ['always_go', *names]}
    calls = unsafe = 0
    for entry in slots:
        for line in entry['lines']:
            truth = line['actual']
            safe = holds(truth, limit)
            calls += 1
            unsafe += not safe
            for name in table:
                go = name == 'always_go' or holds(line[name], limit)
                if not go:
                    outcome = 'no_go_but_safe' if safe else 'no_go_and_unsafe'
                elif safe:
                    outcome = 'go_and_safe'
                else:
                    outcome = 'go_then_failure' if truth['grid_failure'] else 'go_then_overload'
                table[name][outcome] += 1
    return {
        'calls': calls, 'unsafe': unsafe, 'loading_limit': limit, 'views': table,
        'total_load_error_mw': {name: fmean(s['total_load_error_mw'][name] for s in slots) for name in names},
        'load_coverage_80': fmean(s['load_coverage_80'] for s in slots),
    }


def run(scenarios, starts, intervals, timestral, workers, grid='case14'):
    valid = GRIDS[grid]['scenarios']
    if any(scenario not in valid for scenario in scenarios):
        raise ValueError(f'scenario must be one of {valid} on grid {grid}')
    jobs = [(grid, scenario, start, intervals, timestral) for scenario in scenarios for start in starts]
    with ProcessPoolExecutor(max_workers=workers) as pool:
        slots = list(pool.map(slot, jobs))
    return {'slots': slots, 'score': score(slots)}


def report(result):
    summary = result['score']
    lines = [f"{summary['calls']} go/no-go calls, {summary['unsafe']} of them unsafe in what really followed. "
             f"Timestral's q10-q90 range held {summary['load_coverage_80']:.0%} of load readings.",
             f"{'view':<12}{'load error MW':>14}" + ''.join(f'{column:>18}' for column in COLUMNS)]
    for name, counts in summary['views'].items():
        error = summary['total_load_error_mw'].get(name)
        lines.append(f"{name:<12}{'' if error is None else format(error, '.2f'):>14}"
                     + ''.join(f'{counts[column]:>18}' for column in COLUMNS))
    return '\n'.join(lines)
