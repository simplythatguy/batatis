"""The web notice and the engine notice are one sentence, and no other notice remains."""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from engine.copyright import PII_NOTICE as BODY_NOTICE
from engine.http_guard import HttpGuard
from engine.http_guard import PII_NOTICE as HEADER_NOTICE
from engine.privacy import PII_NOTICE, PRIVACY_NOTICE
from engine.store import RETENTION_DAYS

ROOT = Path(__file__).resolve().parents[2]
ENGINE = ROOT / 'engine'
SKIP = {'.git', 'node_modules', 'dist', '__pycache__', '.venv', 'reference'}
OLD = 'Demo data ' + 'may be deleted.'
PROVIDER_NAMES = re.compile(r'jev|typesafe|openai|anthropic|claude|gpt', re.I)


def _web_notice() -> str:
    text = (ROOT / 'web/src/privacy.ts').read_text()
    match = re.search(r'export const PRIVACY_NOTICE =\s*"([^"]*)"', text)
    assert match, 'web/src/privacy.ts does not export PRIVACY_NOTICE as one string'
    return match.group(1)


def _text_files():
    """Tracked and new files only: ignored local data and agent worktrees hold stale copies of the notice."""
    listed = subprocess.run(['git', 'ls-files', '-co', '--exclude-standard', '-z'], cwd=ROOT, check=True,
                            capture_output=True).stdout.decode().split('\0')
    for path in (ROOT / name for name in listed if name):
        if not path.is_file():
            continue
        if SKIP.intersection(path.parts):
            continue
        if path.suffix.lower() not in {'.py', '.ts', '.tsx', '.md', '.json', '.yml', '.css', '.mjs'}:
            continue
        yield path


def _header_values(response, name: bytes) -> list[str]:
    return [value.decode() for key, value in response.headers.raw if key.lower() == name]


def test_web_and_engine_notices_match_and_no_other_notice_remains():
    web = _web_notice()
    assert HEADER_NOTICE is BODY_NOTICE is PII_NOTICE is PRIVACY_NOTICE == web
    assert 'account drafts after 180 inactive days' in web
    assert 'awaiting review or changes are kept until completed or deleted' in web
    needle = PRIVACY_NOTICE.split('.', 1)[0]
    for path in ENGINE.rglob('*.py'):
        if '__pycache__' in path.parts:
            continue
        text = path.read_text(encoding='utf-8')
        assert OLD not in text, path.relative_to(ROOT)
        if path.resolve() == (ENGINE / 'privacy.py').resolve():
            assert text.count(PRIVACY_NOTICE) == 1
            assert needle not in text.replace(PRIVACY_NOTICE, '', 1)
            continue
        assert needle not in text, path.relative_to(ROOT)
        assert PRIVACY_NOTICE not in text, path.relative_to(ROOT)
    for path in _text_files():
        if ENGINE in path.parents or path == ENGINE:
            continue
        text = path.read_text(encoding='utf-8')
        assert OLD not in text, path.relative_to(ROOT)
        start = 0
        while True:
            found = text.find(needle, start)
            if found < 0:
                break
            assert text.startswith(PRIVACY_NOTICE, found), path.relative_to(ROOT)
            start = found + len(PRIVACY_NOTICE)


def test_the_notice_names_no_provider_and_still_makes_its_disclosures():
    """The owner does not want the backend's providers named. The disclosures stay: redaction, US processing, deletion."""
    assert not PROVIDER_NAMES.search(PRIVACY_NOTICE), PROVIDER_NAMES.search(PRIVACY_NOTICE).group()
    assert '://' not in PRIVACY_NOTICE and '(' not in PRIVACY_NOTICE, 'no link, so Settings has nothing to point at'
    assert PRIVACY_NOTICE.isascii(), 'the notice is also an HTTP header value'
    first, second = PRIVACY_NOTICE.split('. ', 1)
    assert first == ('Batatis automatically removes the names, contact details and addresses it recognizes '
                     'before any text is sent to an AI provider')
    assert 'When AI is on' in second and 'United States' in second
    assert 'third-party AI service providers' in second and 'API data-use terms' in second
    assert f'unsigned drafts expire after {RETENTION_DAYS} inactive days' in second
    assert 'completed applications after 730 inactive days' in second
    assert second.endswith('Deleting an application removes its stored data, files and background work.')


def test_each_response_has_one_notice_header_and_noindex():
    """Preserve the route's first notice while removing duplicate header fields."""

    async def inner(scope, receive, send):
        if scope['type'] != 'http':
            return
        body = b'' if scope.get('path') == '/empty' else b'{"ok": true}'
        headers = [
            [b'x-batatis-notice', b'replace-me'],
            [b'X-Batatis-Notice', b'also-replace-me'],
            [b'x-robots-tag', b'index, follow'],
        ]
        if body:
            headers.insert(0, [b'content-type', b'application/json'])
        await send({'type': 'http.response.start', 'status': 204 if not body else 200, 'headers': headers})
        await send({'type': 'http.response.body', 'body': body})

    client = TestClient(HttpGuard(inner))
    for path in ('/json', '/empty'):
        response = client.get(path)
        assert _header_values(response, b'x-batatis-notice') == ['replace-me']
        assert _header_values(response, b'x-robots-tag') == ['noindex, nofollow']
        if path == '/json':
            assert response.json()['meta']['notice'] == PRIVACY_NOTICE
