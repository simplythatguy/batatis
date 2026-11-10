"""What an applicant downloads: the Council form and its supporting documentation, as two files."""
import io
import re

from pypdf import PdfReader


def download(client, path: str, *, draft: bool = False, prefix: str = '') -> list[tuple[str, bytes]]:
    """POST both parts of `path` (a case's export route); each response must succeed. Names are the served ones,
    unless `prefix` names them `<prefix>.pdf` and `<prefix>-supporting.pdf`."""
    files = []
    for part in ('form', 'supporting'):
        response = client.post(path, json={'draft': draft, 'part': part})
        assert response.status_code == 200, response.text[:400]
        assert response.headers['content-type'] == 'application/pdf'
        name = re.search(r'filename="([^"]+)"', response.headers['content-disposition']).group(1)
        if prefix:
            name = f'{prefix}.pdf' if part == 'form' else f'{prefix}-supporting.pdf'
        files.append((name, response.content))
    return files


def pages(data: bytes) -> list[str]:
    return [page.extract_text() or '' for page in PdfReader(io.BytesIO(data)).pages]
