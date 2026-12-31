"""The defects of the example document: what the program finds by itself (SKL-02)."""
import copy
import unittest
from pathlib import Path

import benchmark
import defects
from ecosim_studio import calibration, documents, spec

IDEAS = Path(__file__).resolve().parents[3] / 'EcoSimStudio_AI/project/ideas/base_documents'


def findings(data):
    """What the check stage and the calibration report."""
    found = spec.check(data)
    if any(f['code'] == 'ST-01' for f in found):
        return found  # not a complete specification: nothing to calculate
    parsed, request = spec.Spec(data), benchmark.request(data)
    values, more, _ = calibration.solve_routines(parsed, request)
    if not any(f['severity'] == 'blocking' for f in more):
        numbers = {name: v['value'].get('value') for name, v in values.items()}
        more = more + calibration.initial_balance(parsed, numbers)
    return found + more


class Defects(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = benchmark.parts()[0]
        cls.clean = {(f['code'], *f['items']) for f in findings(cls.data)}

    def test_correct_model(self):
        """No false alarm: only the growth rate, which is needed for the past values alone."""
        self.assertEqual(self.clean, {('CS-02', 'model.growth_rate')})

    def test_planted(self):
        for number, what, plant, item, codes in defects.DEFECTS:
            if plant is None:
                continue
            with self.subTest(number=number, defect=what):
                data = copy.deepcopy(self.data)
                plant(data)
                self.assertNotEqual(data, self.data)
                new = [f for f in findings(data) if (f['code'], *f['items']) not in self.clean]
                if codes:
                    self.assertTrue([f for f in new if f['code'] in codes and item in f['items']], new)
                else:  # if a check of the program finds it one day, the list must say so
                    self.assertFalse([f for f in new if f['severity'] == 'blocking'], new)

    def test_list_is_complete(self):
        self.assertEqual([d[0] for d in defects.DEFECTS], list(range(1, 27)))
        self.assertEqual([d[0] for d in defects.DEFECTS if not d[4]], [1, 3, 8, 10, 11, 13, 14, 21])

    @unittest.skipUnless(IDEAS.is_dir(), 'the example document is not part of the repository')
    def test_bibliography(self):
        """Number 25, in the document itself."""
        import shutil
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / documents.SOURCE
            source.mkdir(parents=True)
            shutil.copy(IDEAS / 'nd-06_MacroeconomicModel.tex', source)
            found = documents.file_findings(documents.scan(Path(folder)))
        self.assertIn('IN-03', [f['code'] for f in found])
