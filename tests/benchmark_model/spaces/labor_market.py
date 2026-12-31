"""Labor_Market: market for labor."""
from spaces.market import Market


class LaborMarket(Market):
    """Rules are in utils/model_data.py; add only what this market does differently."""

    market_id = 'labor_market'

    def start_run(self):
        """Divide the workers at random among the employers."""
        super().start_run()
        workers = self.members('household')
        self.simulation.random.shuffle(workers)
        self._first_staff, self._first_employer = {}, {}
        for side in self.rules['demand']:
            for employer in self.members(side):
                staff = [workers.pop() for _ in range(int(employer.workers))]
                self._first_staff[employer.name] = staff
                self._first_employer.update({w.name: employer for w in staff})

    def first_staff(self, employer):
        return list(self._first_staff[employer.name])

    def first_employer(self, worker):
        """None for a worker who starts without a job."""
        return self._first_employer.get(worker.name)

    def run_phase(self, phase):
        """Also calculates the unemployment rate and the average wage of those who work."""
        super().run_phase(phase)
        workers = self.members('household')
        wages = [w.reservation_wage for w in workers if not w.unemployed]
        self.unemployment_rate = 1 - len(wages) / len(workers)
        if wages:
            self.average_wage = sum(wages) / len(wages)
