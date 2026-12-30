"""Models from a PDF, and a PDF beside the LaTeX file (recorded agents)."""
import importlib.util
import json
import struct
import sys
import unittest
from unittest import mock

import pandas

import small
import test_workflow
from ecosim_studio import documents, pdf, spec, tools, workflow
from ecosim_studio.project import INVENTORY, SPEC, ProjectError, read_json, schema_findings, write_json

NEEDED = unittest.skipUnless(importlib.util.find_spec('pypdfium2'), 'pypdfium2 is not installed')
PDF = 'docs/source/model.pdf'


def pages_as_images(source, target):
    """What a scanner makes: the same pages without any text."""
    import pypdfium2
    old, new = pypdfium2.PdfDocument(str(source)), pypdfium2.PdfDocument.new()
    for page in old:
        width, height = page.get_size()
        picture = pypdfium2.PdfImage.new(new)
        picture.set_bitmap(page.render(scale=1.5))
        picture.set_matrix(pypdfium2.PdfMatrix().scale(width, height))
        sheet = new.new_page(width, height)
        sheet.insert_obj(picture)
        sheet.gen_content()
    new.save(str(target))
    new.close()
    old.close()


@NEEDED
class Pages(test_workflow.Case):
    def project(self, name='model.pdf', **more):
        return small.new(self.folder / 'model', **{'tex': False, 'pdf': name, **more})

    def test_facts_and_images(self):
        """DOC-04: every page has an image; the printed numbers are found."""
        root = self.project()
        data = documents.write_scan(root)
        self.assertEqual(data['main'], PDF)
        pages = data['pdf']['pages']
        self.assertEqual([p['page'] for p in pages], list(range(1, 8)))
        self.assertEqual([n for p in pages for n in p['equation_numbers']],
                         [str(n) for n in range(1, 12)])
        self.assertFalse(any(p['scanned'] for p in pages))
        for p in pages:
            image = (root / pdf.PAGES / f'{p["page"]}.png').read_bytes()
            self.assertEqual(image[:8], b'\x89PNG\r\n\x1a\n')
            self.assertGreater(min(struct.unpack('>II', image[16:24])), 1500)
        self.assertEqual(documents.scan(root), data)   # from the file, without opening the PDF

    def test_two_columns(self):
        """DOC-05."""
        pages = documents.write_scan(self.project('two_columns.pdf'))['pdf']['pages']
        self.assertEqual([p['columns'] for p in pages], [2, 2, 1])   # the last: references only
        self.assertEqual([n for p in pages for n in p['equation_numbers']],
                         [str(n) for n in range(1, 12)])

    def test_scanned(self):
        """DOC-05: pages without text are named; a gap in the numbers is the only other sign."""
        root = self.project()
        pages_as_images(small.SMALL / 'pdf/model.pdf', root / PDF)
        data = documents.write_scan(root)
        self.assertEqual([p['scanned'] for p in data['pdf']['pages']], [True] * 7)
        whole = small.project_inventory('model.pdf')
        whole['documents'][0].update(sha256=data['pdf']['sha256'], scanned_pages=list(range(1, 8)))
        write_json(root / INVENTORY, whole)
        self.assertEqual(documents.check_inventory(root), [])
        whole['items'] = [i for i in whole['items'] if i['locations'][0]['equation_number'] != '4']
        write_json(root / INVENTORY, whole)
        self.assertEqual([(f['code'], f['severity']) for f in documents.check_inventory(root)],
                         [('IN-06', 'warning')])

    def test_errors_of_the_reader(self):
        """Pages not read, equations left out, wrong pages and wrong counts are found."""
        root = self.project()
        documents.write_scan(root)
        good = small.inventory(root)
        self.assertEqual(schema_findings('document-inventory', good), [])

        def codes(change):
            data = json.loads(json.dumps(good))
            change(data)
            write_json(root / INVENTORY, data)
            return {f['code'] for f in documents.check_inventory(root) if f['severity'] == 'blocking'}
        place = lambda d: d['items'][3]['locations'][0]  # noqa: E731
        self.assertEqual(codes(lambda d: None), set())
        self.assertEqual(codes(lambda d: d['documents'][0]['pages_read'].pop()), {'IN-09'})
        self.assertEqual(codes(lambda d: d['documents'][0].update(pages=6)), {'IN-09'})
        self.assertEqual(codes(lambda d: d['documents'][0].update(scanned_pages=[2])), {'IN-09'})
        self.assertEqual(codes(lambda d: d['items'].pop(3)), {'IN-06'})
        self.assertEqual(codes(lambda d: place(d).update(page=1)), {'IN-07'})
        self.assertEqual(codes(lambda d: place(d).update(page=99)), {'IN-06', 'IN-07'})
        self.assertEqual(codes(lambda d: place(d).update(equation_number=None)), {'IN-06', 'IN-07'})

    def test_larger_image(self):
        root = self.project()
        documents.write_scan(root)
        workflow.consent(root, 'Test')
        box = tools.Toolbox(root)
        whole = tools.call(box, 'page_image', {'page': 4})
        part = tools.call(box, 'page_image', {'page': 4, 'dpi': 300, 'region': [0, 0.25, 1, 0.5]})
        self.assertAlmostEqual(part['height'], whole['height'] / 4, delta=2)
        self.assertEqual(part['width'], whole['width'])
        self.assertTrue((root / part['path']).is_file())
        for wrong in ({'page': 8}, {'page': 1, 'region': [0, 0.5, 1, 0.5]}, {'page': 1, 'dpi': 5000}):
            self.assertFalse(tools.call(box, 'page_image', wrong)['ok'], wrong)

    def test_damaged_pdf(self):
        root = self.project()
        (root / PDF).write_bytes(b'%PDF-1.5 this is not a document')
        workflow.consent(root, 'Test')
        self.assertEqual(self.stage(root, 'intake'), 'failed')
        self.assertIn('cannot be opened', self.details(root, 'intake')['message'])

    def test_several_pdfs(self):
        root = self.project()
        (root / 'docs/source/other.pdf').write_bytes((root / PDF).read_bytes())
        with self.assertRaisesRegex(ProjectError, 'Several PDF'):
            documents.scan(root)


class WithoutPackage(test_workflow.Case):
    def test_message(self):
        """The rest works; the user is told what to install."""
        root = small.new(self.folder / 'model', tex=False, pdf='model.pdf')
        with mock.patch.dict(sys.modules, {'pypdfium2': None}):
            with self.assertRaisesRegex(ProjectError, 'pip install'):
                documents.write_scan(root)
            both = small.new(self.folder / 'both', pdf='model.pdf')
            data = documents.scan(both)
            self.assertEqual(len(data['equations']), 11)
            self.assertEqual(data['not_compared'], [PDF])
            self.assertIn('IN-05', {f['code'] for f in documents.file_findings(data)})


class DocumentCase(test_workflow.Case):
    def specification(self, root, flags=''):
        workflow.consent(root, 'Test')
        self.assertEqual(self.stage(root, 'intake', flags), 'done', self.details(root, 'intake'))
        self.assertEqual(self.stage(root, 'formalize'), 'done', self.details(root, 'formalize'))
        return spec.load(root)


@NEEDED
class WholeWorkflow(DocumentCase):
    def test_same_model_as_from_latex(self):
        """Milestone 3: same equations, and the same results for the same seed."""
        root = small.new(self.folder / 'model', tex=False, pdf='model.pdf')
        data = self.specification(root)
        known = small.read_spec()
        self.assertEqual([(e['id'], e.get('latex'), e.get('expression')) for e in data['equations']],
                         [(e['id'], e.get('latex'), e.get('expression')) for e in known['equations']])
        places = [p for e in data['equations'] for p in e['provenance'].get('locations', [])]
        self.assertTrue(places and all(p['format'] == 'pdf' and p['page'] for p in places))
        self.assertEqual(self.stage(root, 'check'), 'done', self.details(root, 'check'))
        self.assertEqual(self.approve(root), 'done')
        for stage in ('generate_config', 'generate_code', 'calibrate'):
            self.assertEqual(self.stage(root, stage), 'done', self.details(root, stage))
        small.allow_run(root)
        self.assertEqual(self.stage(root, 'verify'), 'done', self.details(root, 'verify'))
        series = []
        for project in (root, small.with_code(self.folder / 'latex')):
            box = tools.Toolbox(project)
            run = tools.call(box, 'start_run', {'scenario': 'baseline', 'periods': 20, 'runs': 1,
                                                'seed': 7})['execution']
            self.assertEqual(box.wait(run), 'done')
            files = sorted((project / 'runs/executions' / run).rglob('*.parquet'))
            self.assertTrue(files)
            series.append({f.name.split('_obs')[0]: pandas.read_parquet(f) for f in files})
        self.assertEqual(series[0].keys(), series[1].keys())
        for name, table in series[0].items():
            # 'time' is the clock time of the run, not a result
            pandas.testing.assert_frame_equal(*(x.drop(columns='time', errors='ignore') for x in (table, series[1][name])),
                                              check_exact=True)


@NEEDED
class Versions(DocumentCase):
    def test_places_of_another_document(self):
        """The specification names lines of a LaTeX file that this project does not have."""
        root = small.new(self.folder / 'model', tex=False, pdf='model.pdf')
        workflow.consent(root, 'Test')
        self.assertEqual(self.stage(root, 'intake'), 'done')
        self.assertEqual(self.stage(root, 'formalize', 'lines'), 'needs_user')
        self.assertIn('IN-07', {f['code'] for f in self.details(root, 'formalize')['findings']})

    def test_same_document_twice(self):
        """DOC-09: LaTeX is used; no difference, no question."""
        root = small.new(self.folder / 'model', pdf='model.pdf')
        data = self.specification(root)
        self.assertEqual(data['metadata']['documents'][0]['format'], 'latex')
        self.assertFalse([i for i in data['issues'] if i['category'] == 'source_difference'])

    def test_one_changed_sign(self):
        """DOC-09: exactly one question; left out, the agent must add it."""
        root = small.new(self.folder / 'model', pdf='changed_sign.pdf')
        data = self.specification(root, 'difference unasked')
        asked = [i for i in data['issues'] if i['category'] == 'source_difference']
        self.assertEqual(len(asked), 1)
        self.assertEqual(len([j for j in self.jobs(root) if j['stage'] == 'formalize']), 2)
        inventory = read_json(root / INVENTORY)
        self.assertEqual(inventory['differences'][0]['issue'], asked[0]['id'])
        self.assertEqual(self.state(root, 'formalize'), 'done')
        self.assertEqual(self.stage(root, 'check'), 'needs_user')
        spec.decide(data, 'inventories_sign', 'latex', 'Test')
        write_json(root / SPEC, data)
        self.assertEqual(self.stage(root, 'check'), 'done', self.details(root, 'check'))

    def test_comparison_is_complete(self):
        """An equation of the PDF that was not compared is found."""
        root = small.new(self.folder / 'model', pdf='changed_sign.pdf')
        documents.write_scan(root)
        data = small.inventory(root)
        data['items'][2]['locations'].pop()
        write_json(root / INVENTORY, data)
        found = [f for f in documents.check_inventory(root) if f['severity'] == 'blocking']
        self.assertEqual([f['code'] for f in found], ['IN-06'])
        self.assertIn('not compared', found[0]['message'])


if __name__ == '__main__':
    unittest.main()
