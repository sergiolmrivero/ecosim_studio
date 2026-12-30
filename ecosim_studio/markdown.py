"""Markdown model documents: where the LaTeX equations are, and what only looks like one.

``formulas`` blanks everything that is not text or formula (code, comments) and writes
the other ways to display an equation as ``$$``. Each line keeps its number, so that
``documents`` can search the result like LaTeX and name lines of the user's own file.
"""
import re
from urllib.parse import unquote

SUFFIXES = {'.md', '.markdown'}
FENCE = re.compile(r'([ \t>]*)(`{3,}|~{3,})[ \t]*\{?\.?([\w-]*)[^`]*$')
INLINE_CODE = re.compile(r'(?<!`)(`+)(?!`)(.+?)(?<!`)\1(?!`)')
COMMENT = re.compile(r'<!--.*?(?:-->|\Z)', re.S)
# "\[" displays an equation in many programs, but is also how Markdown writes a plain "["
BRACKET = re.compile(r'(?<!\\)(\\\\?)\[(?!\s*[\d.]+\s*(?:pt|em|ex|mm|cm|in)\b)')
MATH = re.compile(r'[=<>^_+]|\\[A-Za-z]{2,}')
DISPLAY = re.compile(r'\$\$|\\\[|\\begin\{(?:equation|align|gather|multline|eqnarray|displaymath|flalign)')
OTHER_LATEX = re.compile(r'\\(?:documentclass|usepackage|(?:re)?newcommand|def|DeclareMathOperator)\b|'
                         r'\\begin\{(?:document|table|tabular|figure|itemize|enumerate)')
LABEL = re.compile(r'[ \t]*\{#(eq[:-][^}\s]+)[^}]*\}')
FIGURES = (re.compile(r'!\[[^\]]*\]\(\s*(?:<([^>]+)>|([^)\s]+))'), re.compile(r'<img\b[^>]*?\bsrc=["\']([^"\']+)', re.I),
           re.compile(r'!\[\[([^\]|#]+\.\w+)'))
REFERENCE = re.compile(r'!\[([^\]]*)\]\[([^\]]*)\]')


def _blank(text):
    return re.sub(r'[^\n]', ' ', text)


def _padded(line, sign):
    """``sign`` in place of the marks of a fence, the line as long as before."""
    start = len(line) - len(line.lstrip(' \t>'))
    return (line[:start] + sign).ljust(len(line))


def _structure(text):
    """Comments and blocks of code, in the order in which they begin."""
    lines, n = text.split('\n'), 0
    while n < len(lines):
        opening = FENCE.match(lines[n])
        if not opening:
            at = INLINE_CODE.sub(lambda m: _blank(m.group()), lines[n]).find('<!--')
            if at >= 0:  # a comment; a fence inside it means nothing
                rest = '\n'.join([lines[n][at:], *lines[n + 1:]])
                rest = COMMENT.sub(lambda m: _blank(m.group()), rest, count=1)
                lines[n:] = (lines[n][:at] + rest).split('\n')
                continue  # the line may have a second one
            n += 1
            continue
        mark, language = opening.group(2), opening.group(3).lower()
        last = next((k for k in range(n + 1, len(lines))
                     if re.fullmatch(rf'[ \t>]*{re.escape(mark[0])}{{{len(mark)},}}\s*', lines[k])), None)
        inside = range(n + 1, len(lines) if last is None else last)
        content = '\n'.join(lines[k] for k in inside)
        sign = None
        if language == 'math' or (language in ('latex', 'tex') and MATH.search(content)
                                  and not DISPLAY.search(content) and not OTHER_LATEX.search(content)):
            sign = '$$'
        elif language not in ('latex', 'tex'):
            for k in inside:
                lines[k] = _blank(lines[k])
        for k in (n, last):
            if k is not None:
                lines[k] = _padded(lines[k], sign) if sign else _blank(lines[k])
        n = inside.stop + 1
    return '\n'.join(lines)


def prose(content):
    """Position in a formula from which it is ordinary text, because its end is missing; else None."""
    position, empty = content.find('\n') + 1, False
    while position:
        end = content.find('\n', position)
        line = content[position:end if end >= 0 else len(content)]
        empty = empty or not line.strip(' \t\r>')
        plain = line
        while (shorter := re.sub(r'\{[^{}]*\}|\$[^$]*\$', ' ; ', plain)) != plain:
            plain = shorter
        plain = re.sub(r'\\[A-Za-z]+', ' ; ', plain)
        words = 2 if empty else 4
        if re.search(r'[^\W\d_]{2,}(?:[ ,]+[^\W\d_]{2,}){%d}' % (words - 1), plain):
            return position
        position = end + 1
    return None


def _brackets(text):
    """"\\[ ... \\]" (or with two backslashes) stays only around a formula."""
    position = 0
    while match := BRACKET.search(text, position):
        closing = text.find(f'{match.group(1)}]', match.end())
        blank = re.compile(r'\n\s*\n|\Z').search(text, match.end()).start()
        content = text[match.end():closing if closing >= 0 else blank]
        size, position = len(match.group(1)), match.end()
        if not MATH.search(content) or prose(content) is not None and closing >= 0:
            text = f'{text[:match.start()]}{" " * size} {text[match.end():]}'
        else:
            text = f'{text[:match.start()]}{" " * (size - 1)}\\[{text[match.end():]}'
            if closing >= 0:
                text = f'{text[:closing]}\\]{" " * (size - 1)}{text[closing + size + 1:]}'
                position = closing + size + 1
    return text


def formulas(raw):
    """The text with code and comments blanked, and all displayed equations as LaTeX writes them."""
    return _brackets(INLINE_CODE.sub(lambda m: _blank(m.group()), _structure(raw)))


def unquoted(content):
    """An equation in a quotation, without the ">" of each line."""
    return re.sub(r'(?m)^[ \t]*(?:>[ \t]?)+', '', content)


def figures(text):
    """Files of the pictures."""
    found = [(m.start(), next(g for g in m.groups() if g)) for p in FIGURES for m in p.finditer(text)]
    for match in REFERENCE.finditer(text):
        name = re.escape(match.group(2) or match.group(1))
        target = re.search(rf'(?mi)^ {{0,3}}\[{name}\]:\s*<?([^>\s]+)', text)
        if target:
            found.append((match.start(), target.group(1)))
    return list(dict.fromkeys(unquote(name) for _, name in sorted(found) if not name.startswith('data:')))


def bibliography(raw):
    """Files named in the header of the document."""
    header = re.match(r'\ufeff?---[ \t]*\r?\n(.*?)\n(?:---|\.\.\.)[ \t]*\r?(?:\n|\Z)', raw, re.S)
    entry = header and re.search(r'(?m)^bibliography:[ \t]*(.*(?:\n[ \t]*-[ \t].*)*)', header.group(1))
    return re.findall(r'[^\s\[\],"\']+\.\w+', entry.group(1)) if entry else []
