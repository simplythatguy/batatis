"""Check one typed answer before it counts. Read-only: nothing is saved here.

`POST /cases/{id}/answers/check` returns whether the answer answers its question, and one short reason
when it does not. Rules decide first; the AI judge reads only what a rule cannot tell. The same rules
run in the completeness check, so a non-answer saved anyway stays an open item and locks the form.
"""
from __future__ import annotations

from typing import Callable, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from . import answer_check
from .llm_gate import client_ip_from
from .redact import known_values, people_names


class AnswerCheckRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    field: str = Field(min_length=1, max_length=200)
    answer: str = Field(default='', max_length=20000)
    question: str = Field(default='', max_length=600)


class AnswerCheckResult(BaseModel):
    ok: bool
    reason: str = ''
    source: Literal['rule', 'ai', 'fallback']


def create_router(cases: Callable, *, judge_factory: Callable | None = None) -> APIRouter:
    router = APIRouter(tags=['answers'])

    @router.post('/cases/{case_id}/answers/check', response_model=AnswerCheckResult)
    def check_answer(case_id: str, body: AnswerCheckRequest, request: Request):
        case = cases().get(case_id)
        if case is None:
            raise HTTPException(404, 'case not found')
        if judge_factory is not None:
            judge = judge_factory(client_ip_from(request))
        else:
            known = known_values(case, people_names(cases(), case, getattr(request.state, 'user', None)))
            judge = answer_check.configured_judge(client_ip_from(request), known=known)
        verdict = answer_check.check(body.field, body.answer, question=body.question, case=case, judge=judge)
        return AnswerCheckResult(ok=verdict.ok, reason=verdict.reason, source=verdict.source)

    return router
