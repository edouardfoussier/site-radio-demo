"""The live comparison uses matched episode cutoffs and only pre-decision measurements."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from benchmarks.power_grid import case14_compare as compare


pytest.importorskip('grid2op')
pytestmark = pytest.mark.filterwarnings('ignore:You are using a development environment:UserWarning')


def test_persistence_never_calls_timestral_and_keeps_each_last_observation(monkeypatch):
    def forbidden():
        pytest.fail('A baseline run attempted to call Timestral.')

    monkeypatch.setattr(compare.forecast, 'Timestral', forbidden)
    evidence, archive = compare.assess_request(19, 'persistence')
    record, = archive['forecasts']
    assert evidence['series_count'] == len(record['series']) == 17
    assert evidence['model'] == record['model'] == 'persistence'
    assert record['cutoff'] == evidence['timestamp'] == archive['initial']['timestamp']
    assert record['cutoff_step'] == 504
    for series in record['series']:
        assert len(series['history']) == 505
        assert series['point'] == [series['history'][-1]] * 24
    assert evidence['peak_pct'] == pytest.approx(95.5, abs=.2)
    assert evidence['verdict'] == 'go'
    assert evidence['stressed_peak_pct'] is None
    assert evidence['stressed_critical_line'] is None
    # The same simulation answers questions about the first 30, 60, 90 and 120 minutes of the window.
    horizons = evidence['horizons']
    assert [h['minutes'] for h in horizons] == [30, 60, 90, 120]
    assert [h['peak_pct'] for h in horizons] == sorted(h['peak_pct'] for h in horizons)
    assert horizons[-1]['peak_pct'] == evidence['peak_pct'] and horizons[-1]['critical_line'] == evidence['critical_line']
    assert 'stressed_peak_pct' not in horizons[0] and len(archive['outage_views']['unchanged']['steps']) == 24


def test_timestral_uses_the_same_cutoff_and_archives_the_model_response(monkeypatch):
    stages = []

    class FixedForecaster:
        def forecast(self, series, intervals):
            assert stages == ["forecast"]
            assert len(series) == 17 and {len(values) for values in series} == {505}
            paths = [[values[-1]] * intervals for values in series]
            return {'model': 'test-forecaster', 'created': 123, **{q: paths for q in compare.forecast.LEVELS}}

    monkeypatch.setattr(compare.forecast, 'Timestral', FixedForecaster)
    evidence, archive = compare.assess_request(19, 'timestral', on_stage=stages.append)
    assert stages == ["forecast", "outage"]
    record, = archive['forecasts']
    assert evidence['model'] == record['model'] == 'test-forecaster'
    assert record['created'] == 123 and record['cutoff_step'] == 504
    assert record['cutoff'] == evidence['timestamp'] == '2019-01-07T18:00:00'
    assert evidence['peak_pct'] == evidence['stressed_peak_pct'] == pytest.approx(95.5, abs=.2)
    assert evidence['stressed_critical_line'] == archive['outage_views']['stressed']['most_loaded_line']
    assert {'q10', 'q50', 'q90'} <= record['series'][0].keys()


@pytest.mark.parametrize('line_id,choice,failed,switches,steps', [
    (19, 'postpone', False, 0, 24),
    (19, 'proceed', True, 1, 9),
    (12, 'proceed', False, 1, 24),
])
def test_operator_decision_changes_the_native_episode(line_id, choice, failed, switches, steps):
    outcome, archive = compare.simulate_choice(line_id, choice)
    assert outcome['line_id'] == line_id and outcome['choice'] == choice
    assert outcome['grid_failure'] is failed
    assert outcome['switch_actions'] == switches
    assert outcome['steps_played'] == len(archive['transitions']) == steps
    assert (outcome['peak_pct'] > 100) is failed
    first = archive['transitions'][0]
    assert first['action'] == ('disconnect' if choice == 'proceed' else 'hold')
    assert all(t['action'] == 'hold' for t in archive['transitions'][1:])


def test_topology_is_derived_from_the_network():
    topology = compare.get_topology()
    nodes = topology['substations']
    ids = {node['id'] for node in nodes}
    assert ids == set(range(14))
    assert len({(n['x'], n['y']) for n in nodes}) == 14
    assert {line['id'] for line in topology['lines']} == set(range(20))
    assert all({line['from_substation'], line['to_substation']} <= ids for line in topology['lines'])


def test_a_selected_hour_sets_the_same_cutoff_for_forecast_and_replay():
    evidence, assessment = compare.assess_request(4, 'persistence', 23)
    outcome, replay = compare.simulate_choice(4, 'postpone', 23)
    assert evidence['timestamp'] == '2019-01-06T23:00:00'
    assert assessment['start'] == replay['start']
    assert replay['transitions'][0]['observation']['timestamp'] == '2019-01-06T23:05:00'
    assert outcome['line_id'] == 4 and 0 < outcome['steps_played'] <= 24
    assert outcome['end_reason'] != 'scenario_complete'
    assert set(outcome['connected_lines']) <= set(range(20))


@pytest.mark.parametrize("delay", [1, 2, 3])
def test_delayed_outage_forecasts_from_the_original_cutoff_across_midnight(monkeypatch, delay):
    class FixedForecaster:
        def forecast(self, series, intervals):
            assert len(series[0]) == 23 * compare.STEPS_PER_HOUR + 1
            assert intervals == compare.INTERVALS + delay * compare.STEPS_PER_HOUR
            paths = [[values[-1]] * intervals for values in series]
            return {"model": "test-forecaster", "created": 123, **{q: paths for q in compare.forecast.LEVELS}}

    monkeypatch.setattr(compare.forecast, "Timestral", FixedForecaster)
    delayed = compare.assess_delayed_outage(12, 23, delay)
    assert delayed["hour"] == delay - 1
    assert delayed["peak_pct"] == delayed["stressed_peak_pct"]


def test_simultaneous_starts_create_independent_grids():
    ready = Barrier(2)

    def assess(line_id):
        ready.wait(timeout=10)
        evidence, _ = compare.assess_request(line_id, 'persistence')
        return evidence['peak_pct']

    with ThreadPoolExecutor(max_workers=2) as pool:
        peaks = list(pool.map(assess, [19, 12]))
    assert peaks == pytest.approx([95.5, 76.9], abs=.2)
