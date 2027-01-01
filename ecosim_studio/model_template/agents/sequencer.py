"""Order of the events of a period (template)."""
import csv
from pathlib import Path

from ABMEcoSim import EventAgent

from utils import model_data

FIRST = -1000          # priority of the first phase; the framework acts at 0 and 100
CHANGE = 'change__'    # scenario parameter: change__<owner>__<name>__<period>


class PeriodSequencer(EventAgent):
    """Runs the phases of the specification, in their order, in every period."""

    def on_start(self, now):
        # The framework seeds a run with the name of the scenario too. Without the name,
        # run n of every scenario draws the same random numbers.
        self.simulation.seed_run('', self.simulation.schedule.run_nr)
        self._log = []
        self._changes = self._read_changes()
        self._restore()
        self.simulation.spaces['National_Accounts'].open_books(self._agents())
        for part in [*self.simulation.spaces.values(), *self._agents()]:
            part.start_run()
        for period in range(int(self.active_scenario.no_of_steps)):
            if period in self._changes:
                self.schedule_at(period, self.change, period, priority=FIRST - 1)
            for number, phase in enumerate(model_data.PHASES):
                self.schedule_at(period, self.run_phase, period, phase, priority=FIRST + number)
            self.schedule_at(period, self.end_period, period, priority=-1)

    def step(self):
        """Empty: the phases are events."""

    def _agents(self):
        return [a for a in self.simulation.agents.values() if a is not self]

    def run_phase(self, period, phase):
        """One phase: all members of the types in random order, or one market."""
        self._log.append((period, phase['id']))
        if phase['kind'] == 'agents':
            actors = [a for actor in phase['actors'] for a in
                      self.simulation.agents_of_type(model_data.CLASSES[actor]).values()]
            self.simulation.random.shuffle(actors)
            for agent in actors:
                getattr(agent, phase['id'])()
        elif phase['kind'] == 'market':
            market = self.simulation.spaces[model_data.MARKETS[phase['actors'][0]]['space']]
            market.run_phase(phase['id'])
        else:
            self.simulation.spaces['National_Accounts'].run_phase(phase['id'])

    def end_period(self, period):
        for part in [*self.simulation.spaces.values(), *self._agents()]:
            part.end_period()
        if period == int(self.active_scenario.no_of_steps) - 1:
            self._write_log()

    # changes of values during a run -----------------------------------

    def _read_changes(self):
        changes = {}
        for key, value in self.active_scenario.parameters.items():
            if key.startswith(CHANGE):
                owner, name, period = key[len(CHANGE):].split('__')
                changes.setdefault(int(period), []).append((owner, name, value))
        return changes

    def _targets(self, owner):
        if owner == 'model':
            return [self.active_scenario]
        if owner in model_data.MARKETS:
            return [self.simulation.spaces[model_data.MARKETS[owner]['space']]]
        return list(self.simulation.agents_of_type(model_data.CLASSES[owner]).values())

    def change(self, period):
        for owner, name, value in self._changes[period]:
            for target in self._targets(owner):
                setattr(target, name, value)

    def _restore(self):
        """The framework does not reset values of the economy between runs."""
        changed = [name for changes in self._changes.values() for owner, name, _ in changes
                   if owner == 'model']
        for name in dict.fromkeys([*changed, *model_data.RESULTS]):
            variable = self.active_scenario.scenario_vars[name]
            setattr(self.active_scenario, name, variable.generate_value())

    def _write_log(self):
        schedule = self.simulation.schedule
        folder = Path(self.simulation.simulation_config['paths']['results']) / 'phases'
        folder.mkdir(parents=True, exist_ok=True)
        with open(folder / f'{schedule.scenario_name}_run_{schedule.run_nr}.csv', 'w',
                  newline='', encoding='utf-8') as file:
            csv.writer(file).writerows([('period', 'phase'), *self._log])
