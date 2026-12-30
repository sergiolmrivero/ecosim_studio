"""Pages of a PDF: images for reading, and facts to check the reading against.

The document reader reads equations from the images. The text layer of a PDF
loses signs and subscripts, so it is used only for searching and to find the
printed equation numbers. Uses pypdfium2 (extra ``[claude]``); no other module
imports it, and the web server never opens a PDF.
"""
import re
import struct
import zlib
from pathlib import Path

from .project import ProjectError, digest, write_text

PAGES = 'docs/extraction/pages'
DPI = 200
MAX_PAGES = 300
MAX_SIDE = 4000        # pixels of a page image
MAX_PIXELS = 40_000_000
# some publishers' fonts give the brackets and the point of (3.4) as other characters: ð3:4Þ
NUMBER_RE = re.compile(r'[(ð]((?:[A-Z][.:]?)?\d{1,3}(?:[.:]\d{1,3})*[a-z]?)[)Þ]')


def _open(path):
    try:
        import pypdfium2
    except ImportError:
        raise ProjectError('NO_PDF', 'Reading a PDF needs one more package. Install it with: '
                           'pip install "ecosim-studio[claude]"') from None
    try:
        document = pypdfium2.PdfDocument(str(path))
    except pypdfium2.PdfiumError:
        raise ProjectError('BAD_INPUT', f'{Path(path).name} cannot be opened. It may be damaged or '
                           'protected by a password') from None
    if not 0 < len(document) <= MAX_PAGES:
        pages = len(document)
        document.close()
        raise ProjectError('BAD_INPUT', f'{Path(path).name} has {pages} pages; up to {MAX_PAGES} can '
                           'be read')
    return document


def _png(bitmap):
    """PNG file of a rendered page (no other package is needed for this)."""
    import numpy as np
    pixels = np.ascontiguousarray(bitmap.to_numpy())
    if pixels.ndim == 3 and (pixels == pixels[:, :, :1]).all():
        pixels = np.ascontiguousarray(pixels[:, :, 0])
    height, width = pixels.shape[:2]
    rows = pixels.reshape(height, -1)
    lines = np.zeros((height, rows.shape[1] + 1), np.uint8)  # each line begins with its filter: none
    lines[:, 1:] = rows

    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack(
            '>I', zlib.crc32(kind + data))
    header = struct.pack('>IIBBBBB', width, height, 8, 0 if pixels.ndim == 2 else 2, 0, 0, 0)
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', header)
            + chunk(b'IDAT', zlib.compress(lines.tobytes(), 6)) + chunk(b'IEND', b''))


def _write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_suffix('.part')
    partial.write_bytes(data)
    partial.replace(path)


def _is_scanned(page, characters):
    """One picture covers the page; a text layer made by a scanner does not change this."""
    from pypdfium2.raw import FPDF_PAGEOBJ_IMAGE
    width, height = page.get_size()
    covered = 0
    for item in page.get_objects(filter=[FPDF_PAGEOBJ_IMAGE], max_depth=3):
        left, bottom, right, top = item.get_bounds()
        covered = max(covered, (min(right, width) - max(left, 0)) * (min(top, height) - max(bottom, 0)))
    return covered > 0.8 * width * height or characters < 20 and covered > 0.2 * width * height


def _columns(rectangles, width):
    """1 or 2: in one column most of the text runs across the middle of the page."""
    middle = width / 2
    across = sum(r - l for l, _, r, _ in rectangles if l < middle - 5 and r > middle + 5)
    left = sum(r - l for l, _, r, _ in rectangles if r <= middle + 5)
    right = sum(r - l for l, _, r, _ in rectangles if l >= middle - 5)
    total = across + left + right
    return 2 if total and across < 0.2 * total and min(left, right) > 0.2 * total else 1


def _characters(layer):
    """The text layer; character n of the text is character n of the page."""
    from pypdfium2.raw import FPDFText_GetUnicode
    codes = (FPDFText_GetUnicode(layer, i) for i in range(layer.count_chars()))
    return ''.join(chr(c) if 0 < c < 0x10000 and not 0xD800 <= c < 0xE000 else '\0' for c in codes)


def _numbers(text, box):
    """[(number, right edge, top)] of the numbers in brackets that end a line."""
    found = []
    for match in NUMBER_RE.finditer(text):
        if re.match(r'[ \t]*[.,;]?[ \t]*(\r|\n|$)', text[match.end():]):
            _, _, right, top = box(match.end() - 1)
            found.append((match.group(1).replace(':', '.'), right, top))
    return found


def _prefix(number):
    return re.fullmatch(r'(.*?)(\d+)([a-z]?)', number).group(1)


def _in_sequence(pages):
    """Keep the numbers that are equation numbers: right-aligned, and one more than the last.

    ``pages``: for each page a list of (number, right edge). Years, references and list
    numbers end a line by chance, and at another place.
    """
    edges = [edge for page in pages for _, edge in page]
    aligned = [[(n, e) for n, e in page if sum(abs(e - other) < 2 for other in edges) >= 2
                or len(edges) == 1] for page in pages]
    last, result = {}, []
    for page in aligned:
        kept = []
        for number, _ in page:
            prefix, digits, letter = re.fullmatch(r'(.*?)(\d+)([a-z]?)', number).groups()
            before = last.get(prefix, 0)
            if int(digits) == before + 1 or letter and int(digits) == before:
                last[prefix] = int(digits)
                kept.append(number)
        result.append(kept)
    # a sequence of one number beside longer ones is an accident, e.g. in the references
    total = sum(map(len, result))
    alone = {p for p, _ in last.items() if sum(_prefix(n) == p for page in result for n in page) == 1}
    return [[n for n in page if total == 1 or _prefix(n) not in alone] for page in result]


def read(root, path):
    """Render all pages to docs/extraction/pages/ and describe them.

    Returns {'path', 'sha256', 'dpi', 'pages': [{'page', 'scanned', 'columns', 'characters',
    'equation_numbers'}]} and the text of each page.
    """
    root = Path(root)
    folder = root / PAGES
    document = _open(path)
    try:
        if folder.is_dir():
            for old in folder.iterdir():  # of another version of the document
                if re.fullmatch(r'\d+(_[\w-]+)?\.(png|txt|part)', old.name):
                    old.unlink()
        pages, texts, numbers, tops = [], [], [], []
        for index in range(len(document)):
            page = document[index]
            width, height = page.get_size()
            scale = min(DPI / 72, MAX_SIDE / max(width, height))
            _write(folder / f'{index + 1}.png', _png(page.render(scale=scale, rev_byteorder=True)))
            layer = page.get_textpage()
            text = _characters(layer)
            texts.append(text.replace('\r\n', '\n').replace('\0', ''))
            write_text(folder / f'{index + 1}.txt', texts[-1])
            boxes = [layer.get_rect(i) for i in range(layer.count_rects())]
            found = _numbers(text, layer.get_charbox)
            numbers.append([(n, right) for n, right, _ in found])
            tops.append({n: round(1 - top / height, 4) for n, _, top in found})
            pages.append({'page': index + 1, 'scanned': _is_scanned(page, len(text.strip())),
                          'columns': _columns(boxes, width), 'characters': len(text.strip())})
        for page, kept, top in zip(pages, _in_sequence(numbers), tops):
            page['equation_numbers'] = kept
            page['places'] = {n: top[n] for n in kept}  # part of the height, from above
    finally:
        document.close()
    return {'path': Path(path).relative_to(root).as_posix(), 'sha256': digest(Path(path).read_bytes()),
            'dpi': DPI, 'pages': pages}, texts


def image(root, path, number, dpi=300, region=None):
    """A page, or a part of it, at another resolution. Returns (relative path, width, height)."""
    left, top, right, bottom = region or (0, 0, 1, 1)
    if not (0 <= left < right <= 1 and 0 <= top < bottom <= 1):
        raise ProjectError('BAD_INPUT', 'region is [left, top, right, bottom], each a part of the page '
                           'between 0 and 1, counted from the upper left corner')
    document = _open(path)
    try:
        if not 1 <= number <= len(document):
            raise ProjectError('BAD_INPUT', f'The document has the pages 1 to {len(document)}')
        page = document[number - 1]
        width, height = page.get_size()
        scale = dpi / 72
        if width * (right - left) * height * (bottom - top) * scale ** 2 > MAX_PIXELS:
            raise ProjectError('BAD_INPUT', 'This image would be too large. Choose a smaller region')
        bitmap = page.render(scale=scale, rev_byteorder=True, crop=(
            left * width, (1 - bottom) * height, (1 - right) * width, top * height))
        part = '_' + '-'.join(str(round(100 * x)) for x in region) if region else ''
        relative = f'{PAGES}/{number}_{dpi}dpi{part}.png'
        _write(Path(root) / relative, _png(bitmap))
        return relative, bitmap.width, bitmap.height
    finally:
        document.close()
