"""The download is the Council form by itself, with its supporting documentation as a second file."""
import io

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader

from engine.api import create_app
from engine.codes import Codes
from engine.export import form_path
from engine.export.demo_cases import demo_case
from engine.export.download import file_name, split
from engine.export.scc import export_case
from engine.export.sample import sample_case
from engine.package_format import ATTACHMENT, CONTEXT
from engine.review.package import review_uploads
from engine.store import CaseStore
from engine.tests.case_builder_fixtures import store_with_synthetic_files

pytestmark = pytest.mark.skipif(not form_path().exists(), reason='SCC form not present (git-excluded)')
SIGNING = {'Signature1', 'Signature2', 'Signature3', 'Signature4', 'Date1', 'Date2', 'SCO Date', 'SCO Date1',
           'Check Box14'}


@pytest.fixture(scope='module')
def codes():
    return Codes()


@pytest.fixture(scope='module', params=[False, True], ids=['final', 'draft'])
def exported(request, codes):
    case = demo_case('a-manufacturer-nailbase-sheathing', codes)
    result = export_case(case, draft=request.param, codes=codes)
    return case, result, *split(result)


def _text(data: bytes) -> list[str]:
    return [page.extract_text() or '' for page in PdfReader(io.BytesIO(data)).pages]


def test_the_form_file_is_the_council_form_alone(exported):
    _case, result, form, _supporting = exported
    reader = PdfReader(io.BytesIO(form))
    assert len(reader.pages) == result.form_pages
    assert set(reader.get_fields()) == SIGNING        # the officer and applicant can still sign it
    assert reader.metadata['/BatatisFormPages'] == str(result.form_pages)
    pages = _text(form)
    assert 'Variance Form for Proposed Alternative Solution' in pages[0]
    joined = '\n'.join(pages)
    assert 'Appendix to the Variance Form' not in joined
    assert CONTEXT not in joined and ATTACHMENT not in joined
    # Only the form pages survive in the file, not unreferenced attachment bytes.
    assert len(form) < len(result.pdf)
    assert ('Draft · not for submission' in joined) == result.draft


def test_the_supporting_file_holds_every_later_page(exported):
    _case, result, form, supporting = exported
    reader = PdfReader(io.BytesIO(supporting))
    assert len(reader.pages) == result.page_count - result.form_pages
    pages = _text(supporting)
    assert 'Appendix to the Variance Form for Proposed Alternative Solution' in pages[0]
    assert any(CONTEXT in page for page in pages) and sum(ATTACHMENT in page for page in pages) == 4
    assert [item.title for item in reader.outline][0] == 'Appendix'
    assert len(reader.outline) == 5                   # the appendix and each attached document
    package = _text(result.pdf)
    assert package[:result.form_pages] == _text(form) and package[result.form_pages:] == pages


def test_an_officer_reads_the_two_files_as_the_package_they_were_cut_from(exported, codes):
    case, result, form, supporting = exported
    names = file_name(case, draft=result.draft), file_name(case, draft=result.draft, part='supporting')
    whole = review_uploads([('application.pdf', result.pdf)], codes)
    parts = review_uploads(list(zip(names, (form, supporting))), codes)

    def reading(p):
        return (sorted((f.field, f.status, f.value) for f in p.fields),
                sorted((f.key, f.status, f.message) for f in p.findings),
                sorted((i.key, i.verdict, i.certainty) for i in p.policy.items))
    assert reading(parts) == reading(whole)
    assert [(f.name, f.pages, f.role) for f in parts.files] == [
        (names[0], result.form_pages, 'scc_form_flattened'),
        (names[1], result.page_count - result.form_pages, 'attachment')]
    pointers = [p for finding in parts.findings for p in finding.pointers if p.page]
    pointers += [field.pointer for field in parts.fields if field.pointer.page]
    assert {p.file for p in pointers} <= set(names)
    for p in pointers:
        assert p.page <= (result.form_pages if p.file == names[0] else result.page_count - result.form_pages)
    assert any(p.file == names[1] for p in pointers)
    assert {row.file for row in parts.documents if row.file} == {names[1]}


def test_the_supporting_file_alone_does_not_pass_for_a_form(exported, codes):
    case, result, _form, supporting = exported
    parts = review_uploads([('supporting.pdf', supporting)], codes)
    assert not any(f.role == 'scc_form_flattened' and f.form_version for f in parts.files)


def test_file_names_read_like_the_council_form_and_the_project(codes):
    case = demo_case('c-homebuilder-infill-house', codes)
    assert file_name(case, draft=False) == 'Variance-Application-0000-Example-Crescent-NW-Edmonton-AB-EXAMPLE-DATA.pdf'
    assert file_name(case, draft=True, part='supporting') == \
        'Variance-Application-0000-Example-Crescent-NW-Edmonton-AB-EXAMPLE-DATA-Supporting-Documents-DRAFT.pdf'
    nameless = case.model_copy(update={'facts': [], 'title': 'Maison Côté — infill', 'id': 'case_x'})
    assert file_name(nameless, draft=False) == 'Variance-Application-Maison-Cote-infill.pdf'
    assert file_name(nameless.model_copy(update={'title': '—'}), draft=False) == 'Variance-Application-case-x.pdf'


def test_the_route_sends_each_file_with_its_own_name(tmp_path, codes):
    store = CaseStore(tmp_path / 'cases.sqlite')
    client = TestClient(create_app(store=store, codes=codes))
    case = store_with_synthetic_files(store, sample_case(codes))
    # Drafts: the route's split and names do not depend on whether this sample passes every final check.
    form = client.post(f'/cases/{case.id}/export', json={'draft': True})
    supporting = client.post(f'/cases/{case.id}/export', json={'draft': True, 'part': 'supporting'})
    for response in (form, supporting):
        assert response.status_code == 200, response.text[:600]
        assert response.headers['content-type'] == 'application/pdf'
    assert form.headers['content-disposition'] == f'attachment; filename="{file_name(case, draft=True)}"'
    assert supporting.headers['content-disposition'] == \
        f'attachment; filename="{file_name(case, draft=True, part="supporting")}"'
    assert 'Appendix to the Variance Form' not in '\n'.join(_text(form.content))
    assert 'Appendix to the Variance Form' in _text(supporting.content)[0]
    assert client.post(f'/cases/{case.id}/export', json={'part': 'everything'}).status_code == 422
