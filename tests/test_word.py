"""Word and ODT documents (DOC-06)."""
import io
import re
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import small
import test_workflow
from ecosim_studio import corrections, documents, spec, word, workflow
from ecosim_studio.project import INVENTORY, ProjectError, blocking, digest, read_json, write_json

NEEDED = unittest.skipUnless(shutil.which('pandoc'), 'Pandoc is not installed')
W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" ' \
    'xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math" ' \
    'xmlns:o="urn:schemas-microsoft-com:office:office"'
FORMULA = '<m:oMath><m:r><m:t>{}</m:t></m:r></m:oMath>'


def text(words):
    return f'<w:r><w:t xml:space="preserve">{words}</w:t></w:r>'


def docx(*paragraphs):
    """A small Word file, written by hand."""
    data = io.BytesIO()
    kinds = 'http://schemas.openxmlformats.org/package/2006/content-types'
    links = 'http://schemas.openxmlformats.org/package/2006/relationships'
    with zipfile.ZipFile(data, 'w') as archive:
        archive.writestr('[Content_Types].xml', f'<Types xmlns="{kinds}"><Default Extension="xml" '
                         'ContentType="application/xml"/><Default Extension="rels" ContentType='
                         '"application/vnd.openxmlformats-package.relationships+xml"/><Override '
                         'PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-'
                         'officedocument.wordprocessingml.document.main+xml"/></Types>')
        archive.writestr('_rels/.rels', f'<Relationships xmlns="{links}"><Relationship Id="r1" Type="http://'
                         'schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
                         'Target="word/document.xml"/></Relationships>')
        archive.writestr('word/document.xml', f'<w:document {W}><w:body>' + ''.join(
            f'<w:p>{p}</w:p>' for p in paragraphs) + '</w:body></w:document>')
    return data.getvalue()


def plain(latex):
    """A formula without everything that only concerns its looks."""
    latex = re.sub(r'\\(tag|mspace)\{[^{}]*\}', '', latex)
    latex = re.sub(r'\\(mathit|limits|left|right|bigl|bigr|quad)(?![a-z])|\\[,;]|\^\{\}|\s', '', latex)
    latex = re.sub(r'\^(\{[^{}]*\}|\w)_(\{[^{}]*\}|\w)', r'_\2^\1', latex)
    return re.sub(r'[{}.]', '', latex)


@NEEDED
class Conversion(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def with_file(self, data, name='model.docx'):
        root = small.new(self.folder / 'hand', tex=False)
        (root / 'docs/source' / name).write_bytes(data)
        return root

    def test_same_equations(self):
        """Every equation of the Word and the ODT file is that of the LaTeX file."""
        latex = documents.scan(small.new(self.folder / 'latex'))['equations']
        self.assertEqual(len(latex), 11)
        for name in ('model.docx', 'model.odt'):
            root = small.new(self.folder / name, tex=False, word=name)
            data = documents.write_scan(root)
            with self.subTest(name):
                self.assertEqual([plain(e['content']) for e in data['equations']],
                                 [plain(e['content']) for e in latex])
                self.assertEqual([re.search(r'\\tag\{(\d+)\}', e['content']).group(1)
                                  for e in data['equations']], [str(n) for n in range(1, 12)])
                self.assertEqual(data['converted']['formulas_converted'],
                                 data['converted']['formulas_in_document'])
                self.assertEqual(documents.file_findings(data), [])
                before = digest((root / 'docs/source' / name).read_bytes())
                self.assertEqual(data['converted']['source_sha256'], before)
                with mock.patch.object(word, 'convert', side_effect=AssertionError):
                    self.assertEqual(documents.scan(root, fresh=None), data)  # nothing is converted again

    def test_lines_can_be_shown(self):
        root = small.new(self.folder / 'model', tex=False, word='model.docx')
        first = documents.write_scan(root)['equations'][0]
        found = corrections.source_lines(root, first['file'], first['line_start'], first['line_end'])
        self.assertIn('lambda', ' '.join(found['lines']))

    def test_changed_file_is_read_again(self):
        root = small.new(self.folder / 'model', tex=False, word='model.docx')
        documents.write_scan(root)
        (root / 'docs/source/model.docx').write_bytes(docx(FORMULA.format('a=b')))
        with self.assertRaisesRegex(ProjectError, 'read again'):
            documents.scan(root, fresh=None)
        self.assertEqual(len(documents.scan(root)['equations']), 1)

    def test_what_is_lost(self):
        """IN-10: formulas of an old editor and tracked changes."""
        root = self.with_file(docx(
            text('The price is ') + FORMULA.format('p=w'), FORMULA.format('q=n') + text(' (7)'),
            text('Demand is ') + '<w:r><w:object><o:OLEObject ProgID="Equation.3" Type="Embed"/></w:object></w:r>',
            '<w:ins w:id="1" w:author="A" w:date="2026-01-01T00:00:00Z">' + text('new') + '</w:ins>'))
        data = documents.write_scan(root)
        self.assertEqual([plain(e['content']) for e in data['equations']], ['q=n'])
        self.assertIn('\\tag{7}', data['equations'][0]['content'])
        found = documents.file_findings(data)
        self.assertEqual([(f['code'], f['severity']) for f in found], [('IN-10', 'blocking'), ('IN-10', 'warning')])
        self.assertIn('Demand is', found[0]['technical'])
        # with a PDF of the same document the pages show them
        found = documents.file_findings({**data, 'pdf': {'path': 'docs/source/model.pdf'}})
        self.assertEqual(blocking(found), [])

    def test_not_a_word_file(self):
        with self.assertRaises(ProjectError):
            documents.write_scan(self.with_file(b'no archive'))

    def test_location_names_the_original(self):
        root = small.new(self.folder / 'model', tex=False, word='model.odt')
        documents.write_scan(root)
        data = small.inventory(root)
        write_json(root / INVENTORY, data)
        self.assertEqual(blocking(documents.check_inventory(root)), [])
        data['items'][0]['locations'][0].update(document=word.CONVERTED, format='latex')
        write_json(root / INVENTORY, data)
        self.assertEqual([f['code'] for f in blocking(documents.check_inventory(root))], ['IN-07'])


class Files(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = small.new(Path(folder.name) / 'model', tex=False, word='model.docx')

    def test_without_pandoc(self):
        with mock.patch('shutil.which', return_value=None), self.assertRaises(ProjectError) as caught:
            documents.write_scan(self.root)
        self.assertEqual(caught.exception.code, 'NO_PANDOC')
        self.assertIn('pandoc.org', str(caught.exception))

    def test_which_file_is_the_document(self):
        self.assertEqual(documents.main_file(self.root).name, 'model.docx')
        shutil.copy2(small.SMALL / 'word/model.odt', self.root / 'docs/source/model.odt')
        with self.assertRaisesRegex(ProjectError, 'Several Word or ODT'):
            documents.main_file(self.root)
        shutil.copy2(small.SMALL / small.TEX, self.root / small.TEX)
        self.assertEqual(documents.main_file(self.root).name, 'model.tex')
        self.assertEqual(len(documents.scan(self.root)['not_compared']), 2)
        with self.assertRaisesRegex(ProjectError, 'save it as .docx'):
            documents.store(self.root, 'old.doc', b'x')


@NEEDED
class Workflow(test_workflow.Case):
    def test_same_specification(self):
        """DOC-06: the same specification from Word and ODT as from LaTeX."""
        def without_places(value):
            if isinstance(value, dict):
                return {k: without_places(v) for k, v in value.items() if k not in ('locations', 'documents')}
            return [without_places(v) for v in value] if isinstance(value, list) else value
        found = {}
        for name in ('model.tex', 'model.docx', 'model.odt'):
            root = small.new(self.folder / name, tex=name == 'model.tex', word=None if name == 'model.tex' else name)
            workflow.consent(root, 'Test')
            for stage in ('intake', 'formalize'):
                self.assertEqual(self.stage(root, stage), 'done', self.details(root, stage))
            found[name] = spec.load(root)
        for name in ('model.docx', 'model.odt'):
            self.assertEqual(without_places(found[name]), without_places(found['model.tex']))
            self.assertEqual(found[name]['metadata']['documents'][0]['path'], f'docs/source/{name}')
        self.assertIn('converted to LaTeX', str(next(j for j in self.jobs(root) if j['stage'] == 'intake')))

    def test_continue_without_lost_formulas(self):
        root = small.new(self.folder / 'model', tex=False)
        (root / 'docs/source/model.docx').write_bytes(docx(
            FORMULA.format('q=n'), text('Old: ') + '<w:r><w:object><o:OLEObject ProgID="Equation.3" '
            'Type="Embed"/></w:object></w:r>'))
        workflow.consent(root, 'Test')
        self.assertEqual(self.stage(root, 'intake'), 'needs_user')
        problem = self.details(root, 'intake')['findings'][0]
        self.assertEqual(problem['code'], 'IN-10')
        workflow.allow(root, 'missing_file', problem['message'], 'Test')
        self.assertEqual(self.stage(root, 'intake'), 'done', self.details(root, 'intake'))
        self.assertEqual(len(read_json(root / INVENTORY)['items']), 1)


if __name__ == '__main__':
    unittest.main()
