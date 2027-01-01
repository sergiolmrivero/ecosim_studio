"""Record of the values of the whole economy (template).

The framework writes the values of agents and spaces to the result files, but not
those of the economy. This space copies them at the end of every period. It is a
space of its own so that no value can hide a method of another one.
"""
from ABMEcoSim import PhasedSpace

from utils import model_data
from utils.model_object import ModelObject


class EconomyRecord(ModelObject, PhasedSpace):

    def update(self):
        for name in model_data.RECORDED:
            setattr(self, name, getattr(self.economy, name))
