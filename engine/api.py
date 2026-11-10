"""HTTP interface for the engine. Run: uvicorn engine.api:app --reload"""
from __future__ import annotations

import base64
import logging
import os
import re
import secrets
from email import policy
from email.errors import UndecodableBytesDefect
from email.message import Message
from email.parser import BytesParser
from typing import Annotated, Callable, Literal
from urllib.parse import quote

import psycopg
from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from codedb import AmbiguousProvisionError

from .code_library import CodeTOC, ProvisionContext, provision_context, table_of_contents
from .codes import CodeDbMissing, Codes
from .export import (EXPORT_FAILED_DETAIL, ExportBlocked, ExportError, FORM_NOT_FOUND_DETAIL, FormNotFound,
                     export_case)
from .export.download import file_name as download_name, split as split_package
from .export.preview import ENTRY_BYTES, PAYLOAD_BUDGET, RESPONSE_CAP, encoded, fits as preview_fits, page_images
from .http_guard import HttpGuard
from .jurisdictions import export_notice
from .identify import Judge
from .llm_gate import client_ip_from, search_retry_after
from .models import Case, Fact, Jurisdiction, SectionCRow
from .retention import maybe_purge, purge_now
from .section_c import section_c_rows
from .store import CaseStore, FileTooLarge, InvalidAttachment, VersionConflict, assert_durable_when_hosted, open_store
from .uploads import (MULTIPART_MAX_OVERHEAD_BYTES, MULTIPART_MAX_PARTS,
                      PDF_MAX_BYTES, PDF_TOO_LARGE_DETAIL)
from . import ai_access
from .access import access_dependency
from .account_models import Authority, reviewing_authority
from .case_view import current_case
from .jobs import JobRuntime, default_registry, in_process_enabled, worker_lifespan

logger = logging.getLogger(__name__)


class NewCase(BaseModel):
    title: str | None = Field(default=None, max_length=500)
    jurisdiction: Jurisdiction | None = None
    authority: Authority | None = None


class SectionCRequest(BaseModel):
    provisions: list[str]


class ExportRequest(BaseModel):
    draft: bool = False
    # The Council form is its own file; its supporting documentation (appendix, records, attachments) is another.
    part: Literal['form', 'supporting'] = 'form'


class PreviewPage(BaseModel):
    width: float      # PDF points
    height: float
    image: str        # data:image/png;base64,...


class ExportPreview(BaseModel):
    """The draft export for the application screen: its exact bytes and images of its first pages."""
    kind: Literal['pages'] = 'pages'
    filename: str
    pdf: str          # data:application/pdf;base64,...
    page_count: int   # pages in the PDF; `pages` stops earlier only when the response budget is reached
    pages: list[PreviewPage]


class ExportPreviewTooLarge(BaseModel):
    """The draft PDF alone is too large to send as a preview, so none of it is sent; download the draft."""
    kind: Literal['too_large'] = 'too_large'
    page_count: int
    pdf_bytes: int


def _optional_preview_pdf(schema):
    # Windowed previews omit the PDF when only page images fit the budget.
    schema['required'] = [key for key in schema.get('required', []) if key != 'pdf']


class PackagePreview(BaseModel):
    model_config = ConfigDict(json_schema_extra=_optional_preview_pdf)
    filename: str
    page_count: int
    start: int
    pages: list[PreviewPage]
    pdf: str | None = None


ExportPreviewResult = ExportPreview | ExportPreviewTooLarge | PackagePreview


async def read_capped(request: Request, limit: int = PDF_MAX_BYTES) -> bytes:
    """Reject a declared Content-Length over the cap, then stop reading once the cap is passed."""
    declared = request.headers.get('content-length')
    if declared is not None and declared.strip() != '':
        try:
            announced = int(declared)
        except ValueError as exc:
            raise HTTPException(400, 'invalid Content-Length') from exc
        if announced > limit:
            raise HTTPException(413, PDF_TOO_LARGE_DETAIL)
    buf = bytearray()
    async for chunk in request.stream():
        if len(buf) + len(chunk) > limit:
            raise HTTPException(413, PDF_TOO_LARGE_DETAIL)
        buf += chunk
    return bytes(buf)


def _pdf_from_body(body: bytes, content_type: str, filename: str | None) -> tuple[str, bytes, str]:
    if content_type.split(';', 1)[0].strip().lower() != 'multipart/form-data':
        declared = content_type.split(';', 1)[0].strip().lower()
        return filename or ('note.txt' if declared == 'text/plain' else 'upload.pdf'), body, declared
    if len(body) > PDF_MAX_BYTES + MULTIPART_MAX_OVERHEAD_BYTES:
        raise HTTPException(413, PDF_TOO_LARGE_DETAIL)
    try:
        header = Message(policy=policy.default)
        header['Content-Type'] = content_type
        boundary = header.get_boundary()
        if not boundary:
            raise HTTPException(400, 'multipart body is missing a boundary')
        boundary_bytes = boundary.encode('ascii')
        if not re.fullmatch(rb"[0-9A-Za-z'()+_,./:=? -]{0,69}[0-9A-Za-z'()+_,./:=?-]", boundary_bytes):
            raise ValueError('invalid boundary')
        # Bound the number of parts before the MIME parser allocates their objects.
        delimiter = re.compile(rb'(?:\A|(?<=[\r\n]))--' + re.escape(boundary_bytes) +
                               rb'(?:--)?[ \t]*(?:\r\n|\r|\n|\Z)')
        if sum(1 for _ in delimiter.finditer(body)) > MULTIPART_MAX_PARTS + 1:
            raise HTTPException(400, 'multipart body has too many parts')
        message = BytesParser(policy=policy.default.clone(raise_on_defect=True)).parsebytes(
            b'Content-Type: ' + content_type.encode('latin1') + b'\r\nMIME-Version: 1.0\r\n\r\n' + body)
        if not message.is_multipart():
            raise ValueError('missing multipart framing')
        files = []
        for part in message.iter_parts():
            if part.is_multipart():
                raise ValueError('invalid multipart part')
            for name, value in part.items():
                defects = getattr(value, 'defects', ())
                if not defects:
                    continue
                if name.lower() != 'content-disposition' or not all(isinstance(d, UndecodableBytesDefect) for d in defects):
                    raise ValueError('invalid multipart header')
                # Browsers send UTF-8 filenames directly. The email parser flags those bytes even
                # when they are valid UTF-8, so validate that one header's original bytes ourselves.
                for raw_name, raw_value in part.raw_items():
                    if raw_name.lower() == 'content-disposition':
                        raw_value.encode('ascii', 'surrogateescape').decode('utf-8')
            if len(part.get_all('Content-Disposition', [])) != 1:
                raise ValueError('missing or ambiguous disposition')
            if part.get_content_disposition() == 'form-data' and part.get_filename() is not None:
                files.append(part)
        if len(files) != 1:
            raise HTTPException(400, 'multipart body must contain exactly one file')
        part = files[0]
        data = part.get_payload(decode=True)
        if data is None:
            raise ValueError('missing file payload')
        if len(data) > PDF_MAX_BYTES or len(body) - len(data) > MULTIPART_MAX_OVERHEAD_BYTES:
            raise HTTPException(413, PDF_TOO_LARGE_DETAIL)
        return part.get_filename() or filename or 'upload.pdf', data, part.get_content_type()
    except (ValueError, RecursionError) as error:
        raise HTTPException(400, 'invalid multipart body') from error


def create_app(store: CaseStore | None = None, codes: Codes | None = None, *,
               relevance_judge_factory: Callable[[], Judge] | None = None,
               drafting_provider_factory=None, drafting_registry=None, answer_judge_factory=None) -> FastAPI:
    if store is None:
        assert_durable_when_hosted()
    state = {'store': store, 'codes': codes}
    job_state = {}

    def cases() -> CaseStore:
        if state['store'] is None:
            state['store'] = open_store()
        return state['store']

    def jobs() -> JobRuntime:
        if not job_state:
            execution = ('external_required' if os.environ.get('VERCEL') else
                         'in_process' if in_process_enabled() else 'external')
            job_state['runtime'] = JobRuntime(cases(), default_registry(code), execution=execution)
        return job_state['runtime']

    app = FastAPI(title='Batatis engine', dependencies=[Depends(access_dependency(cases))],
                  lifespan=worker_lifespan(jobs))
    app.state.jobs = jobs
    ai_access.bind(cases)

    def sweep():
        current = state['store']
        if current is not None and getattr(current, 'purge_expired', None):
            maybe_purge(current)

    app.add_middleware(CORSMiddleware, allow_origin_regex=r'http://(localhost|127\.0\.0\.1)(:\d+)?',
                       allow_origins=[os.environ.get('BATATIS_WEB_ORIGIN', 'http://localhost:5480').rstrip('/')],
                       allow_credentials=True, allow_methods=['*'], allow_headers=['*'],
                       expose_headers=['Retry-After', 'X-Batatis-Notice', 'X-Batatis-Jurisdiction-Notice',
                                       'Content-Disposition'])
    app.add_middleware(HttpGuard, sweep=sweep)

    def code() -> Codes:
        if state['codes'] is None:
            try:
                state['codes'] = Codes()
            except (CodeDbMissing, FileNotFoundError):
                # Fixed detail. The body has no filesystem path.
                raise HTTPException(503, 'code database not found') from None
        return state['codes']

    def purge_cases(*, force: bool = False) -> int:
        current = cases()
        try:
            return purge_now(current) if force else maybe_purge(current)
        except Exception as exc:
            logger.warning('case purge failed: %s', type(exc).__name__)
            raise HTTPException(503, 'case purge failed', headers={'Cache-Control': 'no-store'}) from None

    @app.post('/cases', response_model=Case, status_code=201)
    def create_case(request: Request, body: NewCase | None = None):
        purge_cases()
        case = Case(**(body.model_dump() if body else {}))
        user = request.state.user
        if user:
            case.owner_id = user.id
            case.authority = case.authority or reviewing_authority(case.jurisdiction.id if case.jurisdiction else None)
        return cases().put(case)

    @app.get('/retention/purge')
    def retention_purge(request: Request, response: Response):
        """The daily Vercel cron authenticates before an unthrottled purge."""
        secret = os.environ.get('CRON_SECRET') or ''
        private_headers = {'Cache-Control': 'no-store'}
        if not secret and os.environ.get('VERCEL'):
            raise HTTPException(503, 'retention purge not configured', headers=private_headers)
        if secret:
            authorization = request.headers.get('authorization', '').encode('utf-8')
            expected = ('Bearer ' + secret).encode('utf-8')
            if not secrets.compare_digest(authorization, expected):
                raise HTTPException(401, 'unauthorized',
                                    headers={**private_headers, 'WWW-Authenticate': 'Bearer'})
        response.headers['Cache-Control'] = 'no-store'
        return {'deleted': purge_cases(force=True)}

    def read_case(case_id: str):
        case = cases().get(case_id)
        if case is None:
            raise HTTPException(404, 'case not found')
        if case.drafting:
            from .drafting_sources import refresh_staleness
            refresh_staleness(case, cases(), code())
        return case

    @app.get('/cases/{case_id}', response_model=Case)
    def get_case(case_id: str):
        return current_case(read_case(case_id))

    @app.post('/cases/{case_id}/facts', response_model=Case)
    def add_fact(case_id: str, fact: Fact):
        if fact.source.type not in {'user_text', 'user_click', 'file', 'drawing'}:
            raise HTTPException(422, 'public fact input cannot assert officer, professional, or code authority')
        try:
            case = cases().add_fact(case_id, fact)
        except InvalidAttachment as exc:
            raise HTTPException(422, str(exc)) from exc
        except VersionConflict as exc:
            raise HTTPException(409, 'case was updated concurrently') from exc
        if case is None:
            raise HTTPException(404, 'case not found')
        return case

    @app.post('/cases/{case_id}/files', status_code=201)
    async def upload_file(case_id: str, request: Request):
        if cases().get(case_id) is None:
            raise HTTPException(404, 'case not found')
        content_type = request.headers.get('content-type', '')
        multipart = content_type.split(';', 1)[0].strip().lower() == 'multipart/form-data'
        limit = PDF_MAX_BYTES + (MULTIPART_MAX_OVERHEAD_BYTES if multipart else 0)
        body = await read_capped(request, limit)
        name, data, declared_type = _pdf_from_body(body, content_type,
                                    request.headers.get('x-filename'))
        if len(data) > PDF_MAX_BYTES:
            raise HTTPException(413, PDF_TOO_LARGE_DETAIL)
        from .intake.images import InvalidImage, image_format, image_type
        if data.startswith(b'%PDF'):
            media_type = 'application/pdf'
        elif image_format(data):
            try:
                media_type = image_type(data)
            except InvalidImage as error:
                raise HTTPException(415, str(error)) from error
        elif declared_type == 'text/plain' or name.lower().endswith('.txt'):
            try:
                text = data.decode('utf-8-sig')
                if not text.strip() or any(ord(c) < 32 and c not in '\r\n\t' for c in text):
                    raise ValueError()
            except (ValueError, UnicodeError) as error:
                raise HTTPException(415, 'Use a UTF-8 text note.') from error
            media_type = 'text/plain'
        else:
            raise HTTPException(415, 'Use a PDF, JPG, PNG, WebP or text note.')
        try:
            saved = cases().put_file(case_id, name, data, content_type=media_type)
        except FileTooLarge as exc:
            raise HTTPException(413, exc.detail) from exc
        if saved is None:
            raise HTTPException(404, 'case not found')
        return {key: saved[key] for key in ('id', 'name', 'size', 'content_type')}

    @app.get('/cases/{case_id}/files')
    def list_files(case_id: str):
        case = cases().get(case_id)
        if case is None:
            raise HTTPException(404, 'case not found')
        files = cases().list_files(case_id)
        if files is None:
            raise HTTPException(404, 'case not found')
        removed = set(case.intake.removed_file_ids if case.intake else [])
        reports = {r.file_id: r for r in case.intake.files} if case.intake else {}
        return {'items': [{**file, 'read_report': reports[file['id']].model_dump() if file['id'] in reports else None}
                          for file in files if file['id'] not in removed]}

    @app.get('/cases/{case_id}/files/{file_id}', response_class=Response)
    def download_file(case_id: str, file_id: str):
        saved = cases().get_file(case_id, file_id)
        if saved is None:
            raise HTTPException(404, 'file not found', headers={'Cache-Control': 'no-store'})
        # A supplied name is display metadata, never a path, MIME type or raw header.
        name = re.split(r'[/\\]', saved['name'])[-1]
        name = ''.join(char for char in name if ord(char) >= 32 and ord(char) != 127) or 'document.pdf'
        fallback = re.sub(r'[^A-Za-z0-9 ._()-]', '_', name)
        headers = {'Content-Disposition': f'attachment; filename="{fallback}"; filename*=UTF-8\'\'{quote(name, safe="")}',
                   'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff',
                   'Content-Security-Policy': "sandbox; default-src 'none'"}
        return Response(saved['data'], media_type=saved['content_type'], headers=headers)

    @app.delete('/cases/{case_id}', status_code=204)
    def delete_case(case_id: str):
        if not cases().delete(case_id):
            raise HTTPException(404, 'case not found')
        return Response(status_code=204)

    def run_export(case: Case, draft: bool):
        try:
            return export_case(case, draft=draft, codes=code(), store=cases())
        except ExportBlocked as e:
            raise HTTPException(409, {'message': 'export blocked; resolve these or export a draft', 'reasons': e.reasons})
        except FormNotFound as exc:
            logger.error('PDF export is unavailable on this deployment: %s', exc)
            raise HTTPException(503, FORM_NOT_FOUND_DETAIL) from None
        except ExportError as exc:
            logger.error('%s %s', EXPORT_FAILED_DETAIL, exc)
            raise HTTPException(500, EXPORT_FAILED_DETAIL) from None

    @app.post('/cases/{case_id}/export', response_class=Response,
              responses={200: {'content': {'application/pdf': {}}}, 409: {'description': 'export blocked'}})
    def export(case_id: str, body: ExportRequest | None = None):
        case = read_case(case_id)
        draft = bool(body and body.draft)
        part = body.part if body else 'form'
        res = run_export(case, draft)
        form, supporting = split_package(res)
        data = form if part == 'form' else supporting
        if data is None:
            raise HTTPException(404, 'This application has no supporting documents.')
        if os.environ.get('VERCEL') and len(data) > RESPONSE_CAP:
            # The hosted app cannot return a body this large; say so instead of failing without a reason.
            raise HTTPException(413, f'This file is {len(data) / 1_000_000:.1f} MB, more than the website can '
                                     'send. Attach smaller supporting documents.')
        name = download_name(case, draft=draft, part=part)
        headers = {'Content-Disposition': f'attachment; filename="{name}"'}
        notice = export_notice(case)   # from the case's jurisdiction pack; never a block
        if notice:
            # Its own header, so the standard privacy notice in X-Batatis-Notice is kept.
            headers['X-Batatis-Jurisdiction-Notice'] = notice
        return Response(data, media_type='application/pdf', headers=headers)

    @app.get('/cases/{case_id}/export/preview', response_model=ExportPreviewResult,
             response_model_exclude_none=True)
    def export_preview(case_id: str, request: Request, start: int | None = Query(None, ge=0),
                       count: int | None = Query(None, ge=1, le=60), official: bool = False):
        """Legacy whole-draft preview, or a bounded window of the exact package pages."""
        res = run_export(read_case(case_id), not official)
        windowed = start is not None or count is not None or 'official' in request.query_params
        filename = f'{case_id}-scc-variance{"" if official else "-DRAFT"}.pdf'

        def data_url(kind: str, data: bytes) -> str:
            return f'data:{kind};base64,' + base64.b64encode(data).decode('ascii')

        if windowed:
            images, total = page_images(res.pdf, start=start or 0, max_pages=count or 8, reserve_pdf=False)
            used = ENTRY_BYTES + sum(encoded(len(item.png)) + ENTRY_BYTES for item in images)
            pdf = data_url('application/pdf', res.pdf) if encoded(len(res.pdf)) + used <= PAYLOAD_BUDGET else None
            return PackagePreview(filename=filename, page_count=total, start=start or 0,
                pages=[PreviewPage(width=item.width, height=item.height, image=data_url('image/png', item.png))
                       for item in images], pdf=pdf)
        if not preview_fits(len(res.pdf)):
            return ExportPreviewTooLarge(page_count=res.page_count, pdf_bytes=len(res.pdf))
        images, total = page_images(res.pdf)
        return ExportPreview(filename=filename, pdf=data_url('application/pdf', res.pdf), page_count=total,
            pages=[PreviewPage(width=item.width, height=item.height, image=data_url('image/png', item.png))
                   for item in images])

    @app.get('/code/search')
    def code_search(request: Request, q: str, division: str | None = Query('B', pattern='^[ABC]$'),
                    limit: int = Query(20, ge=1)):
        if limit > 20:
            raise HTTPException(422, 'The maximum is 20.')
        wait = search_retry_after(client_ip_from(request))
        if wait is not None:
            raise HTTPException(429, f'Search limit reached; try again in {wait} seconds',
                                headers={'Retry-After': str(wait)})
        return code().search(q, division=division, limit=limit)

    @app.get('/code/toc', response_model=CodeTOC)
    def code_toc(division: str = Query('B')):
        if division not in ('A', 'B', 'C'):
            raise HTTPException(400, 'invalid division')
        return table_of_contents(code().db_path, division)

    def lookup_code(provision_id: str, request: Request, division: str | None):
        extra = set(request.query_params) - {'division'}
        if extra:
            raise HTTPException(400, 'this route accepts only division')
        try:
            rec = code().provision(provision_id, division)
        except AmbiguousProvisionError as e:
            raise HTTPException(400, str(e))
        except ValueError as e:
            raise HTTPException(400, f'invalid provision id: {e}')
        if rec is None:
            raise HTTPException(404, 'provision not found')
        return rec

    @app.get('/code/{provision_id}/context', response_model=ProvisionContext)
    def code_context(provision_id: str, request: Request, division: str = Query('B', pattern='^[ABC]$')):
        return provision_context(lookup_code(provision_id, request, division), code())

    @app.get('/code/{provision_id}')
    def code_lookup(provision_id: str, request: Request, division: str | None = Query(None, pattern='^[ABC]$')):
        return lookup_code(provision_id, request, division)

    @app.post('/section-c', response_model=list[SectionCRow])
    def section_c(body: SectionCRequest):
        try:
            return section_c_rows(body.provisions, code())
        except KeyError as e:
            raise HTTPException(404, e.args[0])
        except ValueError as e:
            raise HTTPException(400, f'invalid provision id: {e}')

    @app.exception_handler(CodeDbMissing)
    def missing_codedb(_request, _exc: CodeDbMissing):
        # Not FileNotFoundError. The body is fixed and carries no filesystem path.
        return JSONResponse(status_code=503, content={'detail': 'code database not found'})

    @app.exception_handler(psycopg.OperationalError)
    def store_unreachable(_request, _exc: psycopg.OperationalError):
        # The exception text can name the host. The response does not.
        return JSONResponse(status_code=503, content={'detail': 'case store unavailable'})

    app.include_router(__import__('engine.routes_workspace', fromlist=['create_router']).create_router(cases))
    app.include_router(__import__('engine.routes_case', fromlist=['create_router']).create_router(cases, code))
    app.include_router(__import__('engine.routes_drafting', fromlist=['create_router']).create_router(
        cases, code, provider_factory=drafting_provider_factory, registry=drafting_registry))
    app.include_router(__import__('engine.routes_evidence', fromlist=['create_router']).create_router(cases, code))
    app.include_router(__import__('engine.routes_auth', fromlist=['create_router']).create_router(cases))
    app.include_router(__import__('engine.routes_admin', fromlist=['create_router']).create_router(cases))
    app.include_router(__import__('engine.routes_review', fromlist=['create_router']).create_router(cases, code))
    app.include_router(__import__('engine.routes_rewrite', fromlist=['create_router']).create_router(cases, code))
    app.include_router(__import__('engine.routes_answers', fromlist=['create_router']).create_router(
        cases, judge_factory=answer_judge_factory))
    app.include_router(__import__('engine.routes_assist', fromlist=['create_router']).create_router(cases, code))
    app.include_router(__import__('engine.routes_jobs', fromlist=['create_router']).create_router(jobs))
    app.include_router(__import__('engine.routes_intake', fromlist=['create_router']).create_router(cases, code, jobs=jobs))
    app.include_router(__import__('engine.routes_relevance', fromlist=['create_router']).create_router(
        cases, code, relevance_judge_factory))
    app.include_router(__import__('engine.routes_identify', fromlist=['create_router']).create_router(cases, code, jobs=jobs))
    app.include_router(__import__('engine.routes_package_review', fromlist=['create_router']).create_router(cases, code))
    app.include_router(__import__('engine.routes_jurisdictions', fromlist=['create_router']).create_router(cases))
    app.include_router(__import__('engine.routes_rules', fromlist=['create_router']).create_router(cases))
    app.include_router(__import__('engine.routes_checklists', fromlist=['create_router']).create_router(cases))
    app.include_router(__import__('engine.routes_studio', fromlist=['create_router']).create_router(cases))
    return app


app = create_app()
