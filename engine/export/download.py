"""The download: the Council's own form as one file, and its supporting documentation as another.

The Council form says it must be forwarded "in its entirety including all supporting documentation", and its
Section D names each supporting document. So the applicant gets the filled form by itself, and everything
else the evaluated package holds (the appendix, the visible records and the attached files) beside it. Both
files are cut by page range from the exact package bytes the policy evaluated; together they are that package.
"""
from __future__ import annotations

import hashlib
import io
import re
import unicodedata
from typing import Literal

from pypdf import PdfReader, PdfWriter

from ..models import Case
from .scc import ExportResult, confirmed_values

Part = Literal['form', 'supporting']
# The supporting file names its form by SHA-256, so the officer reader can read the pair as the one package
# they were cut from. A hint like the form's own layout metadata: it pairs files, it never supplies a value.
FORM_HASH_KEY = '/BatatisSupportingFor'
SUPPORTING_TITLE = 'Supporting documentation for the Variance Form for Proposed Alternative Solution'


def form_pdf(result: ExportResult) -> bytes:
    """The filled Council form alone: the package's form pages, with its live signature fields and metadata."""
    writer = PdfWriter(clone_from=io.BytesIO(result.pdf))
    for index in reversed(range(result.form_pages, len(writer.pages))):
        writer.remove_page(index)
    writer.root_object.pop('/Outlines', None)
    writer.root_object.pop('/PageMode', None)
    writer.compress_identical_objects(remove_duplicates=False, remove_unreferenced=True)   # no appended page survives
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


def supporting_pdf(result: ExportResult, form: bytes) -> bytes | None:
    """Every package page after the form, with its bookmarks; None when the form is the whole package."""
    reader = PdfReader(io.BytesIO(result.pdf))
    if len(reader.pages) <= result.form_pages:
        return None
    writer = PdfWriter()
    for page in reader.pages[result.form_pages:]:
        writer.add_page(page)

    def marks(items):
        for item in items:
            if isinstance(item, list):
                yield from marks(item)
                continue
            page = reader.get_destination_page_number(item)
            if page is not None and page >= result.form_pages:
                yield item.title, page - result.form_pages

    for title, page in marks(reader.outline):
        writer.add_outline_item(title, page)
    writer.add_metadata({'/Title': SUPPORTING_TITLE + (' (DRAFT)' if result.draft else ''),
                         '/Producer': f'Batatis export, field map {result.field_map}',
                         FORM_HASH_KEY: hashlib.sha256(form).hexdigest()})
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


def split(result: ExportResult) -> tuple[bytes, bytes | None]:
    """The form file and its supporting-documentation file (None when nothing follows the form)."""
    form = form_pdf(result)
    return form, supporting_pdf(result, form)


def _slug(text: str, limit: int = 60) -> str:
    """ASCII words joined by hyphens, cut at a word boundary: safe in any file system and header."""
    plain = unicodedata.normalize('NFKD', text).encode('ascii', 'ignore').decode('ascii')
    words = re.findall(r'[A-Za-z0-9]+', plain)
    out = ''
    for word in words:
        if len(out) + len(word) + (1 if out else 0) > limit:
            break
        out = f'{out}-{word}' if out else word
    return out or (words[0][:limit] if words else '')


def file_name(case: Case, *, draft: bool, part: Part = 'form') -> str:
    """`Variance-Application-<address or project>.pdf`, then `-Supporting-Documents` and `-DRAFT` as they apply."""
    values = confirmed_values(case)
    project = next((_slug(str(value)) for value in (values.get('municipal_address'), case.title, case.id)
                    if value and _slug(str(value))), 'Case')
    return (f'Variance-Application-{project}' + ('-Supporting-Documents' if part == 'supporting' else '')
            + ('-DRAFT' if draft else '') + '.pdf')
