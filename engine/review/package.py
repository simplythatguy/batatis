"""Officer projections of the shared administrative policy; no officer-only rule ownership."""
from __future__ import annotations

from dataclasses import dataclass, field

from ..completeness_policy import evaluate
from ..completeness_snapshot import from_case, from_uploads
from ..models_completeness import AdministrativeReport
from ..models_review import CitationCheck, DocumentRow, FieldReading, Finding, InputFile, Pointer, SectionCCheck
from .passages import TEXT_FIELDS, TextValue, rationale_value, text_value


@dataclass
class Parts:
    files: list[InputFile] = field(default_factory=list)
    fields: list[FieldReading] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    documents: list[DocumentRow] = field(default_factory=list)
    citations: list[CitationCheck] = field(default_factory=list)
    section_c: list[SectionCCheck] = field(default_factory=list)
    lookup_skipped: bool = False
    case_version: int | None = None
    policy: AdministrativeReport | None = None


def _parts(snapshot, codes, result=None):
    result = result or evaluate(snapshot, codes)
    parts = Parts(files=snapshot.files, fields=list(snapshot.fields), documents=snapshot.documents,
                  citations=result.citations, section_c=result.section_c, lookup_skipped=codes is None,
                  case_version=snapshot.document.case.version if snapshot.document.case else None,
                  policy=result.report)
    for item in result.report.items:
        pointers = [Pointer(**pointer.model_dump()) for pointer in item.pointers]
        if snapshot.document.case is not None:
            parts.fields.append(FieldReading(field=item.field, label=item.label, section=item.section,
                status=item.certainty if item.certainty in ('present', 'blank') else 'not_found',
                value=item.value if item.certainty == 'present' else None,
                reason=item.reason, pointer=pointers[0]))
        if item.verdict == 'present' or (not item.export_blocking and item.reason_code == 'supplied'):
            continue
        if item.severity == 'info':
            continue  # informational notices remain available in policy.items, never applicant gaps
        status = item.finding_status or ('not_found' if item.certainty == 'not_found' and item.reason_code in
                  ('not_found', 'source_unresolved', 'signature_unread', 'lookup_skipped') else
                  'unclear' if item.verdict == 'unclear' else
                  'blank' if item.reason_code == 'blank' else 'missing')
        # The existing request projection represents unread content as an excluded
        # not_found row (officer_check=True). Preserve that transport convention;
        # policy.items carries the explicit officer route for both workspaces.
        route = ('applicant' if status == 'not_found' and item.field != 'attachment_source'
                 and not item.key.startswith('file:') and item.reason_code != 'requirement_unresolved'
                 else item.routed_to)
        parts.findings.append(Finding(key=item.key, section=item.section, field=item.field, label=item.label,
            status=status, problem=item.reason_code, message=item.reason, severity=item.severity,
            routed_to=route, pointers=pointers, citations=item.citations,
            defect_class=next((element.defect_class for element in result.elements if element.key == item.key), None)))
    return parts


@dataclass
class _Split:
    """A Batatis form and its supporting-documentation file, uploaded together (see export/download.py)."""
    form: int            # upload indexes
    supporting: int
    form_pages: int
    form_data: bytes
    name: str
    data: bytes


def _rejoin(uploads: list[tuple[str, bytes]]) -> tuple[list[tuple[str, bytes]], _Split | None]:
    """Read a form and the supporting file that names it as the one package they were cut from."""
    import hashlib
    import io

    from pypdf import PdfReader, PdfWriter

    from ..export.download import FORM_HASH_KEY

    forms = {hashlib.sha256(data).hexdigest(): index for index, (_name, data) in enumerate(uploads)}
    for index, (name, data) in enumerate(uploads):
        try:
            reader = PdfReader(io.BytesIO(data))
            form = forms.get(str((reader.metadata or {}).get(FORM_HASH_KEY) or ''))
            if form is None or form == index:
                continue
            writer = PdfWriter(clone_from=io.BytesIO(uploads[form][1]))
            form_pages = len(writer.pages)
            for page in reader.pages:
                writer.add_page(page)
            joined = io.BytesIO()
            writer.write(joined)
        except Exception:  # noqa: BLE001 - an unreadable file is reported by the ordinary reader
            continue
        rest = [*uploads]
        rest[form] = (uploads[form][0], joined.getvalue())
        del rest[index]
        return rest, _Split(form, index, form_pages, uploads[form][1], name, data)
    return uploads, None


def _unsplit(parts: Parts, split: _Split) -> Parts:
    """Point back into the two uploaded files: pages after the form are the supporting file's own pages."""
    import hashlib

    from pydantic import BaseModel

    form = split.form - (split.form > split.supporting)
    package = parts.files[form]
    joined_name = package.name

    def walk(value):
        if isinstance(value, BaseModel):
            if getattr(value, 'file', None) == joined_name:
                if 'page' not in type(value).model_fields:      # a document row: attachments follow the form
                    value.file = split.name
                elif value.page is not None and value.page > split.form_pages:
                    value.file, value.page = split.name, value.page - split.form_pages
            for name in type(value).model_fields:
                walk(getattr(value, name))
        elif isinstance(value, (list, tuple)):
            for item in value:
                walk(item)
        elif isinstance(value, dict):
            for item in value.values():
                walk(item)

    walk([parts.fields, parts.findings, parts.documents, parts.citations, parts.section_c, parts.policy])
    parts.files[form] = package.model_copy(update={'sha256': hashlib.sha256(split.form_data).hexdigest(),
                                                   'size': len(split.form_data), 'pages': split.form_pages})
    parts.files.insert(split.supporting, InputFile(
        name=split.name, sha256=hashlib.sha256(split.data).hexdigest(), size=len(split.data),
        pages=package.pages - split.form_pages, role='attachment',
        note=f'Supporting documentation for {joined_name}, read with it as one package.'))
    return parts


def review_uploads(uploads, codes) -> Parts:
    uploads, split = _rejoin(list(uploads))
    parts = _parts(from_uploads(uploads), codes)
    return _unsplit(parts, split) if split else parts


def review_case(case, codes, store=None) -> Parts:
    from ..export.package import prepare_package
    prepared = prepare_package(case, codes, store=store)
    parts = _parts(prepared.snapshot, codes, prepared.policy)
    parts.case_version = case.version
    parts.fields = from_case(case, store).fields + parts.fields
    from .documents import case_rows
    parts.documents = case_rows(case, store)
    return parts
