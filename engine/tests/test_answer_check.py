"""Typed answers must answer their question; facts already given are not asked again.

The tester's "What are your qualifications?" -> "I build 1000 homes a year" was accepted. It is
experience, not a qualification, so it is refused with one reason, kept as the draft, and the
form stays locked while it is open.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from engine import answer_check
from engine.answer_check import check, rules
from engine.api import create_app
from engine.codes import Codes
from engine.models import Case
from engine.intake.plan import build_plan
from engine.store import CaseStore
from engine.tests.case_builder_fixtures import fact

QUALIFICATIONS = 'process.qualifications'


@pytest.fixture(autouse=True)
def _fresh_cache():
    answer_check.clear_cache()
    yield
    answer_check.clear_cache()


# ---- qualifications ------------------------------------------------------------------------------

def test_volume_is_experience_not_a_qualification():
    verdict = check(QUALIFICATIONS, 'I build 1000 homes a year')
    assert verdict.state == 'rejected' and 'experience, not a qualification' in verdict.reason


@pytest.mark.parametrize('answer', [
    'P.Eng., APEGA member #12345',
    'Jane Doe, P.Eng. (APEGA), structural engineer of record',
    'Registered architect with the Alberta Association of Architects',
    'Our designer holds a Safety Codes Officer designation',
    'A registered fire protection engineer will seal the analysis',
])
def test_a_named_credential_is_accepted(answer):
    assert check(QUALIFICATIONS, answer).ok


@pytest.mark.parametrize('answer', ['none yet, we will retain an engineer', 'None', 'Not yet retained',
                                    'No engineer yet. We still need to hire one.'])
def test_an_honest_none_is_accepted(answer):
    assert check(QUALIFICATIONS, answer).ok


@pytest.mark.parametrize('answer', [
    '', 'idk', 'n/a', 'asdf', 'yes', 'test', 'lol',
    '20 years in business', 'We are the best builder in Calgary', 'trust me', 'Jane Smith, EIT',
])
def test_non_answers_to_qualifications_are_refused(answer):
    verdict = check(QUALIFICATIONS, answer)
    assert verdict.state == 'rejected' and verdict.reason


def test_a_drafting_question_about_qualifications_gets_the_same_rule():
    question = 'What are your qualifications?'
    assert check('drafting.questions.d1.0', 'I build 1000 homes a year', question=question).state == 'rejected'
    assert check('drafting.questions.d1.0', 'P.Eng., APEGA member #12345', question=question).ok


def test_none_contradicts_a_confirmed_professional():
    case = Case(facts=[fact('professional.role', 'engineer'), fact('professional.registration_number', 'M12345')])
    verdict = check(QUALIFICATIONS, 'none yet', case=case)
    assert verdict.state == 'rejected' and 'earlier' in verdict.reason


# ---- one non-answer per question type ------------------------------------------------------------

@pytest.mark.parametrize('field,answer', [
    ('process.risk_assessment', 'asdf'),
    ('process.risk_assessment', 'I like turtles'),
    ('process.mitigating_measures', 'yes'),
    ('process.rationale', "trust me, it's fine"),
    ('process.maintenance_operation', 'qwertyuiop'),
    ('process.assumptions_and_limits', 'idk'),
    ('alternative_description', 'lol'),
    ('journey.departure', 'test'),
    ('professional.registration_number', 'none'),
    ('professional.registration_number', 'abc'),
    ('owner_name', 'me'),
    ('owner_rep_name', '12345'),
    ('mailing_address', 'Main street'),
    ('municipal_address', 'n/a'),
    ('legal_description', 'lot block plan'),
    ('question.q-from-x', 'whatever'),
])
def test_each_question_type_refuses_a_non_answer(field, answer):
    verdict = check(field, answer)
    assert verdict.state == 'rejected' and verdict.reason


@pytest.mark.parametrize('field,answer', [
    ('process.risk_assessment', 'Smoke could spread to the suite above if the board fails.'),
    ('process.mitigating_measures', 'Annual inspection.'),
    ('professional.registration_number', 'M12345'),
    ('owner_name', 'Example Homes Ltd.'),
    ('mailing_address', '100 Example Street NW, Calgary'),
    ('legal_description', 'Lot 4, Block 2, Plan 1234AB'),
    ('legal_description', 'SW-12-24-1-W5'),
])
def test_real_answers_pass(field, answer):
    assert check(field, answer).ok


def test_a_statement_that_contradicts_the_case_is_refused():
    case = Case(facts=[fact('storeys', 2)])
    verdict = check('process.rationale', 'The three storey wall performs as well as the code wall.', case=case)
    assert verdict.state == 'rejected' and 'says 2' in verdict.reason
    assert check('process.rationale', 'The two storey wall performs as well as the code wall.', case=case).ok


def test_choice_and_number_fields_are_not_text_checked():
    assert rules('storeys', 3).ok and rules('sprinklered', 'yes').ok and rules('permit_number', 'x').ok


# ---- the AI judge, and the fallback when AI is off ------------------------------------------------

def test_an_unclear_answer_goes_to_the_judge_and_is_cached():
    calls = []

    def judge(question, answer, context):
        calls.append(answer)
        return True, ''
    text = 'I enjoy long walks on the beach'
    assert rules('process.risk_assessment', text).state == 'unclear'
    assert check('process.risk_assessment', text, judge=judge).ok
    assert check('process.risk_assessment', text, judge=judge).ok and calls == [text]
    assert answer_check.settled('process.risk_assessment', text).ok   # completeness reuses the verdict


def test_the_judge_refuses_off_topic_words_rules_let_through():
    def judge(question, answer, context):
        return False, 'Say what could go wrong with the wall.'
    verdict = check('process.risk_assessment', 'The building is blue and I like the colour.', judge=judge)
    assert verdict.state == 'rejected' and verdict.source == 'ai' and verdict.reason == 'Say what could go wrong with the wall.'


def test_without_ai_an_unclear_answer_is_asked_again():
    verdict = check(QUALIFICATIONS, 'Jane Smith')
    assert verdict.state == 'rejected' and verdict.source == 'fallback'

    def broken(*_):
        raise RuntimeError('provider down')
    assert check(QUALIFICATIONS, 'Jane Smith', judge=broken).state == 'rejected'


# ---- the server enforces it ----------------------------------------------------------------------

@pytest.fixture
def client(tmp_path):
    store = CaseStore(tmp_path / 'cases.sqlite')
    return TestClient(create_app(store, Codes(), answer_judge_factory=lambda _ip: None)), store


def test_check_route_refuses_experience_and_accepts_a_credential(client):
    api, store = client
    case = store.put(Case())
    refused = api.post(f'/cases/{case.id}/answers/check',
                       json={'field': 'qualifications', 'answer': 'I build 1000 homes a year',
                             'question': 'What are your qualifications?'})
    assert refused.status_code == 200 and refused.json()['ok'] is False
    assert 'experience' in refused.json()['reason']
    accepted = api.post(f'/cases/{case.id}/answers/check',
                        json={'field': 'qualifications', 'answer': 'P.Eng., APEGA member #12345'})
    assert {k: accepted.json()[k] for k in ('ok', 'reason', 'source')} == {'ok': True, 'reason': '', 'source': 'rule'}
    assert store.get(case.id).facts == []                    # a check never saves


def test_a_saved_non_answer_is_kept_and_locks_the_form_until_rewritten(client):
    api, store = client
    case = store.put(Case())
    saved = api.post(f'/cases/{case.id}/facts', json=fact(QUALIFICATIONS, 'I build 1000 homes a year').model_dump())
    assert saved.status_code == 200
    assert saved.json()['facts'][-1]['value'] == 'I build 1000 homes a year'   # kept as the draft

    def answer_gaps():
        items = api.get(f'/cases/{case.id}/gaps').json()['items']
        return [g for g in items if g['id'] == 'answer:qualifications']
    gap = answer_gaps()
    assert gap and gap[0]['severity'] == 'blocking' and gap[0]['submission_blocking']
    assert 'experience, not a qualification' in gap[0]['message']
    api.post(f'/cases/{case.id}/facts', json=fact(QUALIFICATIONS, 'P.Eng., APEGA member #12345').model_dump())
    assert answer_gaps() == []


def test_intake_answers_route_refuses_a_non_answer(client):
    api, store = client
    case = store.put(Case())
    run = api.post(f'/cases/{case.id}/intake', json={'text': 'A two storey house where I want a thinner wall.',
                                                    'model': False})
    assert run.status_code == 200
    asked = {q['field']: q['id'] for q in run.json()['record']['plan']['questions']}
    assert 'owner_name' in asked
    refused = api.post(f'/cases/{case.id}/intake/answers',
                       json={'answers': [{'question_id': asked['owner_name'], 'answer': 'me'}]})
    assert refused.status_code == 422 and 'full name' in refused.json()['detail']
    ok = api.post(f'/cases/{case.id}/intake/answers',
                  json={'answers': [{'question_id': asked['owner_name'], 'answer': 'Example Homes Ltd.'}]})
    assert ok.status_code == 200


# ---- facts already given are not asked again -----------------------------------------------------

def _asked(case):
    return {q.field for q in build_plan(case).questions}


def test_section_a_answers_under_the_forms_names_are_not_asked_again():
    text = 'A different handrail on my house.'
    base = [fact('project.description', text), fact('alternative_description', text), fact('storeys', 2),
            fact('occupancy', 'single_family'), fact('building_area_m2', 120), fact('sprinklered', 'no')]
    assert {'owner_name', 'municipal_address', 'legal_description', 'mailing_address'} <= _asked(Case(facts=base))
    # The paperwork sheet saves these under the form's names; the planner must read them too.
    given = Case(facts=[*base, fact('owner', 'Example Homes Ltd.'), fact('municipalAddress', '100 Example St NW'),
                        fact('legalDescription', 'Lot 1 Block 2 Plan 3'), fact('mailingAddress', 'PO Box 12, Calgary')])
    assert not {'owner_name', 'municipal_address', 'legal_description', 'mailing_address'} & _asked(given)


def test_a_named_site_answers_one_building_or_across_alberta():
    text = 'We sell a new insulation product and want to use it on this house.'
    base = [fact('project.description', text), fact('applicant_role', 'contractor')]
    assert 'product_scope' in _asked(Case(facts=base))
    assert 'product_scope' not in _asked(Case(facts=[*base, fact('municipal_address', '100 Example St NW')]))
    # A manufacturer is still asked: their address is not a site.
    maker = [fact('project.description', text), fact('applicant_role', 'manufacturer'),
             fact('municipal_address', '100 Example St NW')]
    assert 'product_scope' in _asked(Case(facts=maker))


def test_the_forms_own_answers_are_not_refused():
    assert check('owner_rep_name', 'N/A').ok                     # owner only, as the export reads it
    assert check(QUALIFICATIONS, 'Example Homes in-house designer, responsible for the window design and this analysis.').ok
    assert check(QUALIFICATIONS, 'A fictional author is used here. No licence or competence is claimed.').ok


def test_every_demo_and_sample_answer_passes():
    """The pitch demo and the export sample must not lock on their own words."""
    import json
    from pathlib import Path
    from engine.export.sample import FACTS
    answers = [(k, v) for k, v in FACTS.items() if isinstance(v, str)]
    for path in sorted((Path(__file__).resolve().parents[2] / 'evals/demo-cases/export').glob('*.json')):
        data = json.loads(path.read_text())
        facts = data.get('facts') or data
        answers += [(k, v) for k, v in (facts.items() if isinstance(facts, dict) else
                                        ((f['field'], f['value']) for f in facts)) if isinstance(v, str)]
    refused = [(k, v[:60], rules(k, v).reason) for k, v in answers if not rules(k, v).ok]
    assert refused == []


def test_the_form_lock_trusts_rules_and_reached_verdicts_only():
    unclear = Case(facts=[fact('process.risk_assessment', 'I enjoy long walks on the beach')])
    assert answer_check.answer_gaps(unclear) == []           # the judge may have accepted it elsewhere
    answer_check._remember(answer_check._key('process.risk_assessment', '', 'I enjoy long walks on the beach',
                                             answer_check._context(unclear)), answer_check.Verdict('rejected', 'Off topic.', 'ai'))
    assert [reason for *_, reason in answer_check.answer_gaps(unclear)] == ['Off topic.']
    vague = Case(facts=[fact(QUALIFICATIONS, 'Jane Smith')])
    assert [field for field, *_ in answer_check.answer_gaps(vague)] == [QUALIFICATIONS]


def test_the_decks_verdict_is_the_one_the_form_lock_reads():
    """The card sends its title; completeness has none. A process field shares one verdict."""
    text = 'I enjoy long walks on the beach'
    judge = lambda *_: (False, 'Say what could go wrong with the building.')  # noqa: E731
    assert check('process.risk_assessment', text, question='What could go wrong?', judge=judge).source == 'ai'
    gaps = answer_check.answer_gaps(Case(facts=[fact('process.risk_assessment', text)]))
    assert [reason for *_, reason in gaps] == ['Say what could go wrong with the building.']


def test_the_judge_never_sees_a_known_name(monkeypatch):
    sent = {}

    def fake_call(system, user, schema, **_):
        sent['user'] = user
        return {'responsive': True, 'reason': ''}, {'input_tokens': 1, 'output_tokens': 1}
    monkeypatch.setattr('engine.llm_gate.live_enabled', lambda *_: True)
    monkeypatch.delenv('BATATIS_PROVIDER', raising=False)
    monkeypatch.setattr('engine.anthropic_json.call', fake_call)
    judge = answer_check.configured_judge('127.0.0.1', known=['Priya Natarajan'])
    assert judge('Why?', 'Priya Natarajan says the wall works as well.', '')[0] is True
    assert 'Priya Natarajan' not in sent['user']
