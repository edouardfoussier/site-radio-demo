"""A seeded Grid2Op episode with a small, observable line-switching interface."""
from math import isfinite
from threading import Lock, RLock


# Each grid is a Grid2Op environment whose test data ships with the package, so no download is needed.
# outage_line is opened by the outage profile: holding fails within a few steps, reconnecting survives.
GRIDS = {
    'case14': {'environment': 'l2rpn_case14_sandbox', 'scenarios': (0, 1, 2), 'outage_line': 8},
    'idf118': {'environment': 'l2rpn_idf_2023', 'scenarios': (0, 1), 'outage_line': 89},
}
SCENARIOS = tuple(sorted({scenario for grid in GRIDS.values() for scenario in grid['scenarios']}))
PROFILES = ('normal', 'outage')
# Both Grid2Op factories below initialise shared classes, even for independent episodes.
_GRID_FACTORY_LOCK = Lock()


def finite(value):
    value = float(value)
    return value if isfinite(value) else None


class GridWorld:
    def __init__(self, *, grid='case14', seed=7, scenario=0, steps=48, profile='normal', start=0):
        if grid not in GRIDS:
            raise ValueError(f'grid must be one of {tuple(GRIDS)}')
        spec = GRIDS[grid]
        if not 0 <= seed < 2**31:
            raise ValueError('seed must be between 0 and 2147483647')
        if scenario not in spec['scenarios']:
            raise ValueError(f'scenario must be one of {spec["scenarios"]} on grid {grid}')
        if steps < 1:
            raise ValueError('steps must be positive')
        if profile not in PROFILES:
            raise ValueError(f'profile must be one of {PROFILES}')
        if start < 0:
            raise ValueError('start must not be negative')

        import grid2op
        from grid2op.Backend import PandaPowerBackend

        self.grid = grid
        self.environment = spec['environment']
        self.seed = seed
        self.scenario = scenario
        self.steps = steps
        self.profile = profile
        self.start = start
        with _GRID_FACTORY_LOCK:
            self.env = grid2op.make(self.environment, test=True, backend=PandaPowerBackend(with_numba=False))
        options = {'time serie id': scenario}
        if start:
            options['init ts'] = start
        if profile == 'outage':
            options['init state'] = {'set_line_status': [(spec['outage_line'], -1)]}
        try:
            self.observation = self.env.reset(seed=seed, options=options)
            self.thermal_limits = self.env.get_thermal_limit().copy()
            settings = self.env.get_kwargs()
            # An opponent may trip lines on its own; those lines then sit out a cooldown.
            self.opponent = bool(settings['opponent_budget_per_ts'] > 0 or settings['opponent_init_budget'] > 0)
        except BaseException:
            self.env.close()
            raise
        self.lock = RLock()
        self.tick = 0
        self.reason = None
        self.total_reward = 0.0
        self.overloaded_line_steps = 0
        self.switches = 0
        self.attacks = 0

    def close(self):
        self.env.close()

    def describe(self):
        """Return fixed topology and the meaning of the episode metrics."""
        env = self.env
        return {
            'grid': self.grid,
            'environment': self.environment,
            'profile': self.profile,
            'step_minutes': int(env.delta_time_seconds // 60),
            'substations': env.name_sub.tolist(),
            'substation_positions': [[float(value) for value in env.grid_layout[name]] for name in env.name_sub],
            'lines': [
                {'id': i, 'name': str(name), 'from_substation': int(env.line_or_to_subid[i]),
                 'to_substation': int(env.line_ex_to_subid[i]), 'thermal_limit_a': finite(self.thermal_limits[i])}
                for i, name in enumerate(env.name_line)
            ],
            'loads': env.name_load.tolist(),
            'generators': env.name_gen.tolist(),
            'actions': ['hold', 'connect', 'disconnect'],
            'opponent': self.opponent,
            'objective': 'Keep the grid operating to the episode limit and minimize overloads. '
                         'The episode also reports Grid2Op reward.',
        }

    def _view(self):
        obs = self.observation
        return {
            'tick': self.tick, 'timestamp': obs.get_time_stamp().isoformat(),
            'done': self.reason is not None, 'end_reason': self.reason,
            'load_mw': [finite(power) for power in obs.load_p],
            'generation_mw': [finite(power) for power in obs.gen_p],
            'lines': [
                {'id': i, 'connected': bool(connected), 'loading_ratio': finite(obs.rho[i]),
                 'cooldown_steps': int(obs.time_before_cooldown_line[i]),
                 'maintenance_in_steps': int(obs.time_next_maintenance[i]),
                 'maintenance_duration_steps': int(obs.duration_next_maintenance[i])}
                for i, connected in enumerate(obs.line_status)
            ],
        }

    def observe(self):
        with self.lock:
            return self._view()

    def history(self):
        """Return every load and generation reading from the start of the time series up to now.

        An episode that begins at `start` has that many earlier readings, which is what a forecast needs.
        """
        with self.lock:
            data = self.env.chronics_handler.real_data.data
            seen = self.start + self.tick + 1
            return {
                'step_minutes': int(self.env.delta_time_seconds // 60),
                'readings': seen,
                'load_mw': [[finite(power) for power in data.load_p[:seen, i]] for i in range(self.env.n_load)],
                'generation_mw': [[finite(power) for power in data.prod_p[:seen, i]] for i in range(self.env.n_gen)],
                'renewable': [bool(flag) for flag in self.env.gen_renewable],
            }

    def assess_outage(self, line_id, load_mw, generation_mw, *, delay_steps=0):
        """Simulate taking a line out now, under a supplied view of the coming intervals.

        `load_mw` and `generation_mw` hold one row per future interval. The episode itself does not advance.
        Reactive load follows each load's present power factor and generator voltages stay as they are.
        """
        import numpy as np

        with self.lock:
            if self.reason is not None:
                raise ValueError('episode has ended')
            command = self._action('disconnect', line_id)
            obs = self.observation
            load = np.asarray(load_mw, dtype=np.float32)
            generation = np.asarray(generation_mw, dtype=np.float32)
            if load.ndim != 2 or load.shape[1] != self.env.n_load or not len(load):
                raise ValueError(f'load_mw needs one row per interval with {self.env.n_load} loads')
            if generation.shape != (len(load), self.env.n_gen):
                raise ValueError(f'generation_mw needs {len(load)} rows with {self.env.n_gen} generators')
            if not (np.isfinite(load).all() and np.isfinite(generation).all()):
                raise ValueError('load_mw and generation_mw must be finite')
            ratio = np.divide(obs.load_q, obs.load_p, out=np.zeros_like(obs.load_q), where=obs.load_p != 0)
            voltage = np.repeat(obs.gen_v[None], len(load), axis=0)
            with _GRID_FACTORY_LOCK:
                future = obs.get_env_from_external_forecasts(load, load * ratio, generation, voltage)
            try:
                future.reset()
                worst_ratio, worst_line, survived, failed = None, None, 0, False
                overloaded = set()
                steps = []  # the most loaded line at each interval, for questions about part of the window
                for step in range(len(load)):
                    seen, _, done, info = future.step(command if step == delay_steps else future.action_space())
                    if done and (info['exception'] or step < len(load) - 1):
                        failed = True
                        break
                    if step < delay_steps:
                        continue
                    survived += 1
                    overloaded.update(int(i) for i in np.flatnonzero(seen.line_status & (seen.rho > 1)))
                    peak = int(seen.rho.argmax())
                    steps.append({'max_loading_ratio': finite(float(seen.rho[peak])), 'most_loaded_line': peak})
                    if worst_ratio is None or seen.rho[peak] > worst_ratio:
                        worst_ratio, worst_line = float(seen.rho[peak]), peak
                    if done:
                        break
            finally:
                future.close()
            return {'line_id': line_id, 'intervals': len(load) - delay_steps, 'grid_failure': failed,
                    'intervals_survived': survived, 'max_loading_ratio': finite(worst_ratio) if worst_ratio is not None else None,
                    'most_loaded_line': worst_line, 'overloaded_lines': sorted(overloaded), 'steps': steps}

    def _action(self, action, line_id):
        if action == 'hold' and line_id is None:
            return self.env.action_space()
        if action not in ('connect', 'disconnect') or type(line_id) is not int:
            raise ValueError('use hold without a line id, or connect/disconnect with a line id')

        obs = self.observation
        if not 0 <= line_id < self.env.n_line:
            raise ValueError(f'line id must be between 0 and {self.env.n_line - 1}')
        connecting = action == 'connect'
        if bool(obs.line_status[line_id]) == connecting:
            raise ValueError(f'line {line_id} is already {"connected" if connecting else "disconnected"}')
        if obs.time_before_cooldown_line[line_id] > 0:
            raise ValueError(f'line {line_id} is in cooldown')
        if connecting and obs.time_next_maintenance[line_id] == 0:
            raise ValueError(f'line {line_id} is under maintenance')
        return self.env.action_space({'set_line_status': [(line_id, 1 if connecting else -1)]})

    def step(self, action, *, expected_tick, line_id=None):
        """Validate an action against the current tick, then advance one Grid2Op interval."""
        with self.lock:
            if expected_tick != self.tick:
                raise ValueError(f'expected tick {expected_tick}, current tick is {self.tick}')
            if self.reason is not None:
                raise ValueError('episode has ended')
            command = self._action(action, line_id)
            self.observation, reward, done, info = self.env.step(command)
            self.tick += 1
            reward = float(reward)
            self.total_reward += reward
            self.overloaded_line_steps += int((self.observation.rho > 1).sum())
            illegal = bool(info['is_illegal'])
            ambiguous = bool(info['is_ambiguous'])
            attacked = info.get('opponent_attack_line')
            attacked = [] if attacked is None else [int(i) for i in attacked.nonzero()[0]]
            self.attacks += bool(attacked)
            if line_id is not None and not illegal and not ambiguous:
                self.switches += 1
            if done:
                self.reason = 'grid_failure' if info['exception'] else 'scenario_complete'
            elif self.tick >= self.steps:
                self.reason = 'step_limit'
            return {'action': action, 'line_id': line_id, 'reward': reward, 'illegal': illegal,
                    'ambiguous': ambiguous, 'attacked_lines': attacked, 'observation': self._view()}

    def score(self):
        with self.lock:
            return {
                'grid': self.grid, 'seed': self.seed, 'scenario': self.scenario, 'profile': self.profile,
                'step_limit': self.steps,
                'steps_played': self.tick, 'end_reason': self.reason, 'total_reward': self.total_reward,
                'overloaded_line_steps': self.overloaded_line_steps, 'switch_actions': self.switches,
                'opponent_attack_steps': self.attacks,
            }
