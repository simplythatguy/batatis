"""Facts-only document listings survive the real SCC form/appendix export path."""
import sqlite3
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from engine.api import create_app
from engine.codes import Codes
from engine.export import form_path
from engine.store import CaseStore
from engine.tests.download_fixtures import download, pages


pytestmark = pytest.mark.skipif(not form_path().exists(), reason='private SCC form is not available')


@pytest.mark.parametrize('count', [1, 24], ids=['one-listing', 'combined-box-overflow'])
def test_typed_document_titles_are_in_appendix_without_claiming_files_or_review(tmp_path, count):
    store = CaseStore(tmp_path / 'cases.sqlite')
    with TestClient(create_app(store=store, codes=Codes())) as client:
        created = client.post('/api/cases', json={'title': 'TEST typed document export'})
        assert created.status_code == 201
        case_id = created.json()['id']
        titles = [f'TEST typed document {index}' for index in range(1, count + 1)]
        for index, title in enumerate(titles, start=1):
            for name, value in (
                ('title', title), ('description', title),
                ('responsible_party', f'TEST applicant-listed organisation {index}'),
                ('evidence_type', 'evaluation'),
            ):
                saved = client.post(f'/api/cases/{case_id}/facts', json={
                    'field': f'evidence.test_document_{index}.{name}', 'value': value,
                    'kind': 'pointed', 'status': 'confirmed',
                    'source': {'type': 'user_text', 'ref': 'TEST document metadata', 'quote': value},
                })
                assert saved.status_code == 200, saved.text
        before = client.get(f'/api/cases/{case_id}').json()

        (form_name, form_pdf), (_name, supporting) = download(client, f'/api/cases/{case_id}/export', draft=True)
        assert form_name.endswith('-DRAFT.pdf')
        # Section D can span pages; a continuation need not repeat its heading.
        appendix = ' '.join(' '.join(text.split()) for text in pages(supporting))
        for index, title in enumerate(titles, start=1):
            assert title in appendix, f'Appendix D omitted {title}'
            assert f'D-{index}' in appendix
        assert 'listed by applicant, no file attached, not reviewed.' in appendix
        assert 'No supporting documents listed.' not in appendix
        if count == 24:
            assert 'appendix only; no file' not in appendix
            # The form grows its own boxes to keep every complete entry at normal size.
            form = ' '.join(' '.join(text.split()) for text in pages(form_pdf))
            for index, title in enumerate(titles, start=1):
                assert f'D-{index}: {title} - TEST applicant-listed organisation {index}' in form
            assert 'continued in Appendix D' not in form
        assert client.get(f'/api/cases/{case_id}').json() == before
        with closing(sqlite3.connect(store.path)) as con:
            assert con.execute('SELECT COUNT(*) FROM case_files WHERE case_id=?', (case_id,)).fetchone()[0] == 0
