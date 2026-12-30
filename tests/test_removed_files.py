"""Files of the document that the user removes from the page, but not from the disk (UI-08)."""
import tempfile
import unittest
from pathlib import Path

import small
import test_routes
import test_workflow
from ecosim_studio import documents, guard, workflow
from ecosim_studio.project import ProjectError

TEX, MD = small.TEX, 'docs/source/model.md'
NOTES = 'docs/source/notes.md'


class Files(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = small.new(Path(folder.name) / 'model', markdown=True)

    def test_the_other_file_is_the_document(self):
        self.assertEqual(documents.main_file(self.root).name, 'model.tex')
        self.assertEqual(documents.scan(self.root)['not_compared'], [MD])
        documents.remove(self.root, [TEX])
        self.assertTrue((self.root / TEX).is_file())
        self.assertEqual(list(documents.sources(self.root)), [MD])
        self.assertEqual(documents.main_file(self.root).name, 'model.md')
        self.assertNotIn('not_compared', documents.scan(self.root))
        documents.remove(self.root, [MD])
        with self.assertRaisesRegex(ProjectError, 'No model document'):
            documents.main_file(self.root)
        documents.restore(self.root, [TEX, MD])
        self.assertEqual(list(documents.sources(self.root)), [MD, TEX])
        with self.assertRaisesRegex(ProjectError, 'no such file'):
            documents.remove(self.root, ['docs/source/../../config.json'])

    def test_included_file(self):
        (self.root / TEX).write_text('\\documentclass{article}\\input{part}', encoding='utf-8')
        (self.root / 'docs/source/part.tex').write_text('\\[a=1\\]', encoding='utf-8')
        self.assertEqual(len(documents.scan(self.root)['equations']), 1)
        documents.remove(self.root, ['docs/source/part.tex'])
        found = documents.scan(self.root)
        self.assertEqual((found['equations'], found['included_files'][0]['found']), ([], False))

    def test_added_again(self):
        documents.remove(self.root, [MD])
        documents.store(self.root, 'model.md', b'$$a = 1$$')
        self.assertIn(MD, documents.sources(self.root))

    def test_agents_do_not_read_it(self):
        def refused(tool, **arguments):
            return guard.refusal(self.root, 'document-reader', tool, arguments)
        self.assertIsNone(refused('Read', file_path=MD))
        documents.remove(self.root, [MD])
        self.assertIn('has removed', refused('Read', file_path=MD))
        self.assertIn('has removed', refused('Grep', path='docs/source', pattern='x'))
        self.assertIsNone(refused('Read', file_path=TEX))
        self.assertIsNone(refused('Grep', path=TEX, pattern='x'))


class Stages(test_workflow.Case):
    def states(self, root):
        return {s['stage']: s['state'] for s in workflow.status(root)['stages']}

    def test_what_must_be_done_again(self):
        root = small.new(self.folder / 'model', markdown=True)
        workflow.consent(root, 'Test')
        self.assertEqual(self.stage(root, 'intake'), 'done')
        # the reading did not use this file: nothing to repeat, and no new consent
        for change in (workflow.remove_files, workflow.restore_files):
            change(root, [MD])
            self.assertEqual(self.states(root)['intake'], 'done')
            self.assertTrue(workflow.consent_given(root))
            told = str(workflow.status(root)['details']['intake'])  # that it was not compared
            self.assertEqual(MD in told, change is workflow.restore_files)
        # a file that was never read makes the reading out of date, also after it was removed and put back
        documents.store(root, 'notes.md', b'$$a = 1$$')
        self.assertNotEqual(self.states(root)['intake'], 'done')
        self.assertFalse(workflow.consent_given(root))
        workflow.remove_files(root, [NOTES])
        self.assertEqual(self.states(root)['intake'], 'done')
        workflow.restore_files(root, [NOTES])
        self.assertNotEqual(self.states(root)['intake'], 'done')
        # the document itself
        workflow.remove_files(root, [NOTES, TEX])
        self.assertEqual(workflow.status(root)['details']['intake']['findings'], [])
        self.assertNotEqual(self.states(root)['intake'], 'done')
        self.assertTrue(workflow.consent_given(root))
        self.assertEqual(self.stage(root, 'intake'), 'done', self.details(root, 'intake'))
        self.assertEqual(documents.main_file(root).name, 'model.md')


class Routes(test_routes.Case):
    def test_remove_two_of_three(self):
        self.call('POST', '/api/projects/document', {'name': 'paper'})
        base, folder = '/api/projects/paper', self.projects / 'paper/docs/source'
        for name in ('a.md', 'b.md', 'c.md'):
            self.call('POST', f'{base}/documents?name={name}', raw=b'$$a = 1$$')
        a, b, c = (f'docs/source/{n}.md' for n in 'abc')
        found = self.call('POST', f'{base}/documents/remove', {'files': [a, c]})
        self.assertEqual((found['files'], found['removed_files']), ([b], [a, c]))
        self.assertEqual(len(list(folder.iterdir())), 3)
        self.call('POST', f'{base}/documents/remove', {'files': []}, 422)
        self.call('POST', f'{base}/documents/remove', {'files': 'x'}, 422)
        self.call('POST', f'{base}/documents/remove', {'files': [a]}, 404)
        self.call('POST', f'{base}/documents/remove', {'files': [b]}, 403, token=False)
        found = self.call('POST', f'{base}/documents/restore', {'files': [c]})
        self.assertEqual((found['files'], found['removed_files']), ([b, c], [a]))
        # a project without a specification has no sweeps, which is no error
        self.assertIsNone(self.call('GET', f'{base}/sweeps')['choices'])


if __name__ == '__main__':
    unittest.main()
