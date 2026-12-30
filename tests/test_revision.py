"""Changes after the code exists: what is done again, and what the user has edited."""
import json
import os
import unittest

import small
from ecosim_studio import generate, guard, revision, spec, workflow
from ecosim_studio.project import SPEC, ProjectError, digest, read_json, schema_findings, write_json
from ecosim_studio.tools import Toolbox
from test_workflow import Case as WorkflowCase

FIRM = 'agents/equations/firm.py'


def fingerprints(root):
    """{'path: function': text} of the code of the model."""
    return {f'{p}: {n}': digest(small.function((root / p).read_text(), n))
            for p, names in generate.written_units(root).items() for n in names}


def changed(before, after):
    return sorted(k for k in {*before, *after} if before.get(k) != after.get(k))


class Case(WorkflowCase):
    def model(self):
        """A complete model whose stages up to calibration are done."""
        root = small.with_code(self.folder / 'model')
        workflow.consent(root, 'Test')
        write_json(root / workflow.CHECKED, spec.load(root))
        self.done(root, 'intake', 'formalize', 'check', 'approve', 'generate_config', 'generate_code',
                  'calibrate', 'verify', 'run_analyse')
        return root

    def done(self, root, *stages):
        state = workflow.load(root)
        for entry in state['stages']:
            if entry['stage'] in stages:
                entry.update(state='done', inputs_hash=workflow.inputs(root, entry['stage']))
        write_json(root / workflow.WORKFLOW, state)

    def states(self, root):
        return {s['stage']: s['state'] for s in workflow.status(root)['stages']}

    def equation(self, root, name, expression=None, latex=None, inputs=None, examples=None):
        """The user changes an equation, and it passes check and approval again."""
        data = spec.load(root)
        e = next(e for e in data['equations'] if e['id'] == name)
        e['latex'] = latex or e['latex'] + '\\,'
        if expression:
            e['cases'] = [{'expression': expression}]
        if inputs:
            e['inputs'] = inputs
        e['examples'] = examples or []
        write_json(root / SPEC, data)
        states = self.states(root)
        self.done(root, 'check')
        self.assertEqual(workflow.approve(root, 'Test', spec.content_hash(data)), 'done')
        return states

    def edit(self, root, old, new, path=FIRM):
        text = (root / path).read_text()
        self.assertIn(old, text)
        (root / path).write_text(text.replace(old, new, 1))


class Regeneration(Case):
    def test_only_what_depends(self):
        """WF-06, GEN-06: one equation changes; everything else stays as it is, byte by byte."""
        root = self.model()
        before = fingerprints(root)
        files = {p: (root / p).read_bytes() for p in generate.CONFIG_FILES}
        states = self.equation(root, 'firm.price', '(1 + markup) * wage / productivity + 0.01')
        self.assertEqual([s for s, v in states.items() if v == 'stale'],
                         ['check', 'approve', 'generate_code', 'verify', 'run_analyse'])
        states = self.states(root)
        self.assertEqual((states['generate_config'], states['calibrate']), ('done', 'done'))
        self.assertEqual(self.stage(root, 'generate_code'), 'done', self.details(root, 'generate_code'))
        self.assertEqual(changed(before, fingerprints(root)), [f'{FIRM}: FirmEquations.price'])
        self.assertIn('+ 0.01', (root / FIRM).read_text())
        self.assertEqual({p: (root / p).read_bytes() for p in generate.CONFIG_FILES}, files)
        self.assertEqual([j['items'] for j in self.jobs(root)], [[f'{FIRM}: FirmEquations.price']])
        self.assertEqual(self.states(root)['verify'], 'stale')
        self.assertEqual(schema_findings('generation-manifest', read_json(root / generate.MANIFEST)), [])

    def test_the_caller_is_adapted(self):
        """An equation gets another input: its function and the method that calls it change."""
        root = self.model()
        before = fingerprints(root)
        e = next(e for e in spec.load(root)['equations'] if e['id'] == 'firm.price')
        extra = {'name': 'ratio', 'variable': 'model.inventory_ratio', 'lag': 0}
        old = 'equations.price(economy.markup, economy.wage, economy.productivity)'
        os.environ['ADAPT'] = json.dumps([old, old[:-1] + ', economy.inventory_ratio)'])
        self.addCleanup(os.environ.pop, 'ADAPT', None)
        self.equation(root, 'firm.price', '(1 + markup) * wage / productivity + ratio',
                      inputs=[*e['inputs'], extra])
        self.assertEqual(self.stage(root, 'generate_code'), 'done', self.details(root, 'generate_code'))
        self.assertEqual(changed(before, fingerprints(root)),
                         ['agents/equations/firm.py: FirmEquations.price',
                          'agents/firm.py: Firm.firm_plans'])
        self.assertIn('Firm.firm_plans: firm.price', self.jobs(root)[-1]['prompt'])

    def test_an_agent_cannot_touch_finished_functions(self):
        root = self.model()
        before = fingerprints(root)
        self.equation(root, 'firm.price', '(1 + markup) * wage / productivity + 0.01')
        self.assertEqual(self.stage(root, 'generate_code', 'meddle'), 'done')
        self.assertEqual(changed(before, fingerprints(root)), [f'{FIRM}: FirmEquations.price'])
        log = ''.join(p.read_text() for p in (root / workflow.LOG).glob('*_generate_code.jsonl'))
        self.assertIn('is finished and does not depend', log)

    def test_a_removed_equation(self):
        root = self.model()
        data = spec.load(root)
        data['equations'] = [e for e in data['equations'] if e['id'] != 'firm.unit_cost']
        write_json(root / SPEC, data)
        spec_data = spec.Spec(data)
        self.assertIn(('FirmEquations.unit_cost', True),
                      [(u['name'], gone) for _, u, gone in generate.changed_units(root, spec_data)])
        self.assertIn('agents/firm.py: Firm.firm_plans', generate.to_adapt(root, spec_data))

    def test_review_of_changes_only(self):
        root = self.model()
        data = spec.load(root)
        next(e for e in data['equations'] if e['id'] == 'firm.price')['latex'] = 'p=1'
        write_json(root / SPEC, data)
        self.assertEqual(self.stage(root, 'check'), 'done')
        self.assertEqual(self.jobs(root)[-1]['items'], ['equation firm.price'])

    def test_a_manifest_of_the_previous_version(self):
        """Nothing is written again because the program was updated."""
        root = self.model()
        data, path = spec.load(root), root / generate.MANIFEST
        manifest = read_json(path)
        equations = {e['id']: e for e in data['equations']}
        for file in manifest['files']:
            file.pop('base_copy', None)
            for u in file['units']:
                u['depends_on'] = {i: digest(equations[i]) for i in u['depends_on'] if i in equations} \
                    if file['path'].startswith('agents/equations') else {}
        write_json(path, manifest)
        for entry in (state := workflow.load(root))['stages']:
            if entry['stage'] in ('generate_config', 'calibrate'):
                entry['inputs_hash'] = workflow.inputs(root, 'approve')
        write_json(root / workflow.WORKFLOW, state)
        self.assertEqual(set(self.states(root).values()), {'done'})
        self.assertEqual(generate.changed_units(root, spec.Spec(data)), [])
        before = fingerprints(root)
        generate.write_skeleton(root)
        self.assertEqual(fingerprints(root), before)
        units = {u['name']: u for f in read_json(path)['files'] for u in f['units']}
        self.assertIn('firm.price', units['Firm.firm_plans']['depends_on'])


class TestsOfChangedEquations(Case):
    """UN-07: found with real Claude agents. The code could never be finished."""
    TEST = ('import sys\nimport unittest\nfrom pathlib import Path\n\n'
            'sys.path.insert(0, str(Path(__file__).resolve().parent.parent))\n\n'
            'from agents.equations.firm import FirmEquations  # noqa: E402\n\n\n'
            'class Hand(unittest.TestCase):\n'
            '    def test_price(self):\n        """Equation: firm.price"""\n'
            '        self.assertAlmostEqual(FirmEquations.price(0.25, 1, 2), 0.625)\n\n'
            '    def test_output(self):\n        """Equation: firm.output"""\n'
            '        self.assertEqual(FirmEquations.output(2, 9), 18)\n')
    PRICE = 'tests/test_hand.py: Hand.test_price'

    def changed_model(self, edit=None):
        root = self.model()
        (root / 'tests/test_hand.py').write_text(self.TEST)
        generate.save_manifest(root, spec.Spec(spec.load(root)), only='tests/test_hand.py')
        if edit:
            self.edit(root, *edit, path='tests/test_hand.py')
        self.equation(root, 'firm.price', '(1 + markup) * wage / productivity + 0.01')
        return root

    def aside(self, root):
        return generate.outdated_tests(root, spec.Spec(spec.load(root)))

    def test_set_aside_and_calculated_again(self):
        root = self.changed_model()
        self.assertEqual(self.aside(root), [self.PRICE])
        self.assertEqual(self.stage(root, 'generate_code'), 'done', self.details(root, 'generate_code'))
        self.assertEqual([(f['severity'], f['technical']) for f in Toolbox(root).run_tests()['findings']
                          if f['code'] == 'UN-07'], [('warning', self.PRICE)])
        small.allow_run(root)
        before = len(self.jobs(root))
        self.assertEqual(self.stage(root, 'verify'), 'done', self.details(root, 'verify'))
        first = self.jobs(root)[before]
        self.assertEqual((first['role'], first['items']), ('verifier', [self.PRICE]))
        self.assertIn('0.635)', (root / 'tests/test_hand.py').read_text())
        self.assertEqual(self.aside(root), [])

    def test_a_model_verified_with_an_earlier_version(self):
        root = self.model()
        (root / 'tests/test_hand.py').write_text(self.TEST)
        generate.save_manifest(root, spec.Spec(spec.load(root)), only='tests/test_hand.py')
        manifest = read_json(root / generate.MANIFEST)
        for u in next(f for f in manifest['files'] if f['path'] == 'tests/test_hand.py')['units']:
            u.update(depends_on={}, spec_items=[])
        write_json(root / generate.MANIFEST, manifest)
        self.equation(root, 'firm.price', '(1 + markup) * wage / productivity + 0.01')
        self.assertEqual(self.aside(root), [self.PRICE])

    def test_a_phase_uses_its_equations(self):
        root = self.model()
        node = generate.units('def test_it():\n    """Phase: firm_plans. Prices."""\n')['test_it']
        old = generate.used_items(spec.Spec(spec.load(root)), 'tests/test_a.py', 'test_it', node)
        self.equation(root, 'firm.price', '(1 + markup) * wage / productivity + 0.01')
        new = generate.used_items(spec.Spec(spec.load(root)), 'tests/test_a.py', 'test_it', node)
        self.assertEqual((list(old), list(new)), (['firm_plans'], ['firm_plans']))
        self.assertNotEqual(old, new)

    def test_a_test_of_the_user_still_counts(self):
        root = self.changed_model(edit=('0.625)', '0.625, 7)'))
        self.assertEqual(self.aside(root), [])
        self.assertNotEqual(self.stage(root, 'generate_code'), 'done')


class EditCase(Case):
    MINE = ('return (1 + markup) * wage / productivity', 'return wage / productivity * (1 + markup)')

    def conflict(self, change='(1 + markup) * wage / productivity + 0.01'):
        root = self.model()
        self.edit(root, *self.MINE)
        self.equation(root, 'firm.price', change)
        return root


class ChoiceCase(EditCase):
    """GEN-05: three versions, one decision, a backup."""

    def choose(self, choice):
        root = self.conflict()
        self.assertEqual(self.stage(root, 'generate_code'), 'needs_user')
        self.assertIn('You have changed', self.details(root, 'generate_code')['message'])
        self.assertIn(self.MINE[1], (root / FIRM).read_text())
        self.assertEqual([c['unit'] for c in workflow.status(root)['conflicts']],
                         ['FirmEquations.price'])
        model = spec.Spec(spec.load(root))
        c, = revision.to_decide(root, model)
        self.assertIn(self.MINE[0], c['base'])
        self.assertIn(self.MINE[1], c['mine'])
        self.assertIn('+ 0.01', c['new'])
        own = c['new'].replace('+ 0.01', '+ 0.02 / 2')
        with self.assertRaises(ProjectError):
            revision.resolve(root, model, FIRM, c['unit'], choice, 'Test', 'old version', own)
        revision.resolve(root, model, FIRM, c['unit'], choice, 'Test', revision.version_of(c),
                         own)
        self.assertEqual(revision.conflicts(root, model), [])
        text = (root / FIRM).read_text()
        self.assertIn({'keep': self.MINE[1], 'new': '+ 0.01', 'edit': '+ 0.02 / 2'}[choice], text)
        backups = [p for p in (root / '.studio_backups').glob('*_code_*')
                   if self.MINE[1] in p.read_text()]
        self.assertEqual(bool(backups), choice != 'keep')
        self.assertEqual(guard.edited_functions(root, FIRM),
                         [] if choice == 'new' else ['FirmEquations.price'])
        self.assertEqual(self.stage(root, 'generate_code'), 'done')
        findings = self.details(root, 'generate_code')['findings']
        self.assertEqual(bool(findings), choice == 'keep', findings)
        self.assertEqual(self.stage(root, 'verify'), 'needs_user' if choice == 'keep' else 'done',
                         self.details(root, 'verify'))
        if choice == 'keep':
            self.assertIn('does not agree', self.details(root, 'verify')['message'])


class Keep(ChoiceCase):
    def test_keep(self):
        self.choose('keep')


class Replace(ChoiceCase):
    def test_new(self):
        self.choose('new')

    def test_edit(self):
        self.choose('edit')


class Edits(EditCase):
    def test_an_edit_survives(self):
        """GEN-05: the edit stays while other functions are written again."""
        root = self.model()
        self.edit(root, *self.MINE)
        self.equation(root, 'firm.output', 'productivity * workers + 0')
        self.assertEqual(self.stage(root, 'generate_code'), 'done', self.details(root, 'generate_code'))
        self.assertIn(self.MINE[1], (root / FIRM).read_text())
        self.assertIn('productivity * workers + 0', (root / FIRM).read_text())
        self.assertEqual(guard.edited_functions(root, FIRM), ['FirmEquations.price'])

    def test_a_comment_is_an_edit(self):
        """GEN-05: a remark of the user is kept, and replaced only by a decision."""
        root = self.model()
        self.edit(root, self.MINE[0], f'# checked by hand\n        {self.MINE[0]}')
        self.assertEqual(guard.edited_functions(root, FIRM), ['FirmEquations.price'])
        self.equation(root, 'firm.output', 'productivity * workers + 0')
        self.assertEqual(self.stage(root, 'generate_code'), 'done', self.details(root, 'generate_code'))
        self.assertIn('# checked by hand', (root / FIRM).read_text())
        old = (root / FIRM).read_text()
        self.assertIn('has changed FirmEquations.price', guard._code_refusal(
            root, 'code-generator', FIRM, old, old.replace('        # checked by hand\n', '')) or '')
        self.equation(root, 'firm.price', '(1 + markup) * wage / productivity + 0.01')
        self.assertEqual(self.stage(root, 'generate_code'), 'needs_user')
        self.assertIn('# checked by hand', (root / FIRM).read_text())

    def test_no_question_without_a_difference(self):
        """The new version is the same as before: the edit stays, and nobody is asked."""
        root = self.model()
        self.edit(root, *self.MINE)
        self.equation(root, 'firm.price', latex='p=(1+\\theta)w/\\mu')
        self.assertEqual(self.stage(root, 'generate_code'), 'done', self.details(root, 'generate_code'))
        self.assertIn(self.MINE[1], (root / FIRM).read_text())

    def test_the_user_was_first(self):
        """The user already wrote what the new equation says."""
        root = self.model()
        self.edit(root, self.MINE[0], self.MINE[0] + ' + 0.01')
        self.equation(root, 'firm.price', '(1 + markup) * wage / productivity + 0.01')
        self.assertEqual(self.stage(root, 'generate_code'), 'done', self.details(root, 'generate_code'))
        self.assertEqual(guard.edited_functions(root, FIRM), [])

    def test_a_text_that_is_not_the_function(self):
        root = self.conflict()
        self.stage(root, 'generate_code')
        model = spec.Spec(spec.load(root))
        c, = revision.to_decide(root, model)
        for text in ('return 1', 'def price(:', 'def other():\n    pass', ''):
            with self.assertRaises(ProjectError):
                revision.resolve(root, model, FIRM, c['unit'], 'edit', 'Test', revision.version_of(c), text)
        self.assertIn(self.MINE[1], (root / FIRM).read_text())

    def test_without_claude(self):
        """The user keeps the own version before any new one is written."""
        root = self.conflict()
        self.assertEqual(workflow.run_stage(root, 'generate_code'), 'needs_user')
        model = spec.Spec(spec.load(root))
        c, = revision.conflicts(root, model)
        self.assertIsNone(c['new'])
        with self.assertRaisesRegex(ProjectError, 'not written yet'):
            revision.resolve(root, model, FIRM, c['unit'], 'new', 'Test', revision.version_of(c))
        revision.resolve(root, model, FIRM, c['unit'], 'keep', 'Test', revision.version_of(c))
        self.assertEqual(workflow.run_stage(root, 'generate_code'), 'done')


if __name__ == '__main__':
    unittest.main()
