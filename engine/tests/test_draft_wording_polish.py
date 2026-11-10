"""Drafted case statements read cleanly: units stay on numbers, labels appear once, and no field is left blank."""
from __future__ import annotations

from types import SimpleNamespace

from engine.drafting_generation import GAP_QUESTIONS, _gap_questions
from engine.drafting_sources import fact_text
from engine.models_drafting import DraftCitation, DraftClaim, DraftSource, WordingDraft, assembled_text


def claim(kind, text):
    return DraftClaim(text=text, kind=kind, sources=[DraftCitation(source_id='s', quote='q')])


def test_saved_numbers_keep_their_units_and_booleans_read_as_words():
    assert fact_text('limiting_distance_m', 0.3) == '0.3 m'
    assert fact_text('soffit_to_property_line_m', 0.2) == '0.2 m'
    assert fact_text('building_area_m2', 150.0) == '150 m²'
    assert fact_text('sprinklered', False) == 'no'
    assert fact_text('storeys', 2) == '2'
    assert fact_text('occupancy', 'single_family') == 'single_family'


def test_a_claim_the_model_already_labelled_is_labelled_once():
    text = assembled_text([claim('plan', 'Plan: state the upkeep'), claim('assumption', 'Assumption to confirm: response time'),
                           claim('assumption', 'Risk scenario to confirm: fire spread'), claim('fact', 'Plan B is the layout')])
    assert text == ('Plan: state the upkeep\n\nAssumption: response time\n\n'
                    'Assumption: Risk scenario to confirm: fire spread\n\nPlan B is the layout')
    assert 'Plan: Plan:' not in text


def test_drafts_saved_with_the_old_doubled_label_still_load():
    base = dict(id='d', generation_id='g', input_fingerprint='f', field='process.rationale', title='Rationale',
                claims=[claim('plan', 'Plan: state X')], questions=[], generated_at='2026-11-09T00:00:00+00:00')
    assert WordingDraft(text='Plan: Plan: state X', **base).text == 'Plan: Plan: state X'
    assert WordingDraft(text='Plan: state X', **base).text == 'Plan: state X'


def test_a_case_statement_the_model_could_not_ground_becomes_a_question_quoting_the_description():
    described = DraftSource(id='description:1', kind='description', ref='description', label='Saved project description',
                            text='We are building a two-storey house in Edmonton. It is not sprinklered.')
    bundle = SimpleNamespace(sources=[described])
    gaps = _gap_questions(['process.mitigating_measures', 'process.qualifications', 'alternative_description'], bundle)
    assert set(gaps) == {'process.mitigating_measures', 'process.qualifications'}
    question = gaps['process.mitigating_measures'].questions[0]
    assert question.text == GAP_QUESTIONS['process.mitigating_measures'][0]
    assert question.sources[0].quote == 'We are building a two-storey house in Edmonton.'
    assert question.sources[0].quote in described.text
    assert not gaps['process.qualifications'].claims
    assert _gap_questions(['process.rationale'], SimpleNamespace(sources=[])) == {}
