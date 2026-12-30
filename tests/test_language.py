"""Interface languages (UI-07): every text of the interface has a translation."""
import json
import re
import unittest
from html.parser import HTMLParser

import messages

STATIC = messages.PACKAGE / 'static'
LANGUAGES = [p.stem for p in (STATIC / 'i18n').glob('*.js')]


def catalog(language):
    """{'ui': {...}, 'server': {...}}; the file is JSON apart from its frame and last commas."""
    text = (STATIC / 'i18n' / f'{language}.js').read_text(encoding='utf-8')
    text = text[text.index('= {') + 2:].rstrip().rstrip(';')
    text = re.sub(r'^  (ui|server):', r'"\1":', text, flags=re.M)
    return json.loads(re.sub(r',(\s*\})', r'\1', text))


def _literal(source, at):
    """(text, position after it) of the string or template that starts at ``at``."""
    quote, out, n = source[at], [], 0
    at += 1
    while source[at] != quote:
        if source[at] == '\\':
            out.append({'n': '\n'}.get(source[at + 1], source[at + 1]))
            at += 2
        elif quote == '`' and source.startswith('${', at):
            at, depth = at + 2, 1
            while depth:
                if source[at] in '\'"`':
                    at = _literal(source, at)[1]
                    continue
                depth += {'{': 1, '}': -1}.get(source[at], 0)
                at += 1
            out.append(f'{{{n}}}')
            n += 1
        else:
            out.append(source[at])
            at += 1
    return ''.join(out), at + 1


def script_texts():
    """{text: file} of all say('...') and say`...`."""
    found = {}
    for path in STATIC.glob('*.js'):
        if path.name == 'i18n.js':
            continue
        source = path.read_text(encoding='utf-8')
        for match in re.finditer(r'\bsay(?=`|\([\'"])', source):
            at = match.end()
            if source[at] == '`':
                text = _literal(source, at)[0]
            else:
                text, at = _literal(source, at + 1)
                while (more := re.match(r"\s*\+\s*(?=')", source[at:])):
                    part, at = _literal(source, at + more.end())
                    text += part
            found[text] = path.name
    return found


class _Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.texts, self.tag = [], ''

    def handle_starttag(self, tag, attributes):
        self.tag = tag
        self.texts += [v for k, v in attributes if k in ('title', 'placeholder', 'aria-label', 'data-title')]

    def handle_data(self, data):
        if self.tag not in ('script', 'style'):
            self.texts.append(' '.join(data.split()))


class Translations(unittest.TestCase):
    def test_nothing_is_missing(self):
        page = _Page()
        page.feed((STATIC / 'index.html').read_text(encoding='utf-8'))
        interface = {**script_texts(), **{t: 'index.html' for t in page.texts if re.search('[A-Za-z]{2}', t)}}
        self.assertGreater(len(interface), 600)
        self.assertIn('pt-BR', LANGUAGES)
        for language in LANGUAGES:
            known = catalog(language)
            with self.subTest(language):
                self.assertEqual({t: f for t, f in interface.items() if t not in known['ui']}, {})
                self.assertEqual({t: f for t, f in messages.texts().items() if t not in known['server']}, {})
                # and nothing is left over from texts that were changed
                self.assertEqual([t for t in known['ui'] if t not in interface], [])

    def test_values_are_kept(self):
        for language in LANGUAGES:
            known = catalog(language)
            for english, text in known['ui'].items():
                self.assertEqual(sorted(re.findall(r'\{\d+\}', english)), sorted(re.findall(r'\{\d+\}', text)), english)
                self.assertEqual((english[:1] == ' ', english[-1:] == ' '), (text[:1] == ' ', text[-1:] == ' '), english)
            for english, text in known['server'].items():
                self.assertEqual(sorted(re.findall(r'\{\d+\}', text)),
                                 sorted(f'{{{n}}}' for n in range(english.count('{}'))), english)

    def test_source_is_english(self):
        """The mixture of languages of earlier versions does not come back."""
        portuguese = re.compile(r'[ãõç]|\b(não|deve|arquivo|nenhum|agentes)\b', re.I)
        for text, place in {**script_texts(), **messages.texts()}.items():
            self.assertIsNone(portuguese.search(text), f'{place}: {text}')


if __name__ == '__main__':
    unittest.main()
