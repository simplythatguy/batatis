"""The 2026-11-09 live walk: an infill house whose soffit edge is closer to the line than its wall.

Each distance belongs to its subject (the wall's is the limiting distance, the soffit edge's is the
soffit's own), every stated fact is read from the applicant's words with its span instead of being
asked or shown as assumed, and a model statement of words the rules already read is not a second row.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from engine.intake import model as model_pass
from engine.intake import service
from engine.intake.rules import read, supports
from engine.models import Case

FIXTURE = json.loads((Path(__file__).parent / 'fixtures' / 'soffit_infill_edmonton.json').read_text(encoding='utf-8'))
TEXT = FIXTURE['description']


def test_the_rules_read_every_stated_fact_with_its_own_words_and_no_conflict():
    reading = read(TEXT)
    assert reading.conflicts == {}, 'the wall and soffit distances are two facts, not one conflicted field'
    got = [{'field': h.field, 'value': h.value, 'quote': TEXT[h.start:h.end]} for h in reading.hits]
    assert got == FIXTURE['read']


def test_the_planner_asks_none_of_the_stated_facts():
    case = Case()
    service.apply(case, TEXT, service.run(TEXT, []))
    plan = case.intake.plan
    asked = {q.field for q in plan.questions}
    assert not asked & {'limiting_distance_m', 'faces_public_way', 'building_area_m2', 'storeys', 'sprinklered', 'occupancy'}
    assert all(q.kind != 'conflict' for q in plan.questions)
    # The web deck walk (web/src/calm/soffitFixture.test.ts) starts from this plan.
    assert {'variance_needed': plan.fork.variance_needed,
            'questions': [{'field': q.field, 'text': q.text, 'priority': q.priority, 'kind': q.kind} for q in plan.questions]} == FIXTURE['plan']


def test_model_values_for_the_stated_facts_are_pointed_not_proposed():
    # The model's own reading of these words now re-derives through the rules, so none is "assumed".
    for field, value, quote in (('building_area_m2', 150, 'about 150 square metres in footprint'),
                                ('faces_public_way', False, 'that side does not face a street'),
                                ('soffit_projects', True, 'The roof soffit on that side projects 0.10 m past the wall'),
                                ('soffit_to_property_line_m', 0.2, 'its outer edge is 0.20 m from the property line')):
        start = TEXT.index(quote)
        assert supports(field, value, TEXT, start, start + len(quote)), field


def test_a_model_statement_of_words_the_rules_read_is_not_a_second_row():
    quotes = ['The roof soffit on that side projects 0.10 m past the wall', 'its outer edge is 0.20 m from the property line',
              'We have no engineering assessment or test report yet.']

    def transport(system, user, schema):
        return {'facts': [{'field': model_pass.STATEMENT, 'value': q, 'quote': q} for q in quotes]}, {'input_tokens': 1, 'output_tokens': 1}

    out = service.run(TEXT, [], transport=transport, status='fake')
    statements = [f.source.quote for f in out.facts if f.field.startswith('statement.')]
    assert statements == ['We have no engineering assessment or test report yet.'], 'only words no field holds stay a statement'
    by_field = {f.field: f for f in out.facts}
    assert by_field['soffit_projects'].kind == 'pointed' and by_field['soffit_to_property_line_m'].kind == 'pointed'


@pytest.mark.parametrize('text, field, value', [
    ('The eaves are 0.4 m from the property line.', 'soffit_to_property_line_m', 0.4),
    ('The face of the soffit is 300 mm from the lot line.', 'soffit_to_property_line_m', 0.3),
    ('The east wall is 1.2 m from the property line and the eave overhangs it.', 'limiting_distance_m', 1.2),
    ('The house is 1.5 m from the side property line.', 'limiting_distance_m', 1.5),
    ('The eaves overhang the wall by 0.6 m.', 'soffit_projects', True),
    ('There are no eaves on the north wall.', 'soffit_projects', False),
    ('The wall is 1.2 m from the property line and faces the street.', 'faces_public_way', True),
    ('The wall sits 0.3 m from the property line, against the neighbour, not a street or lane.', 'faces_public_way', False),
])
def test_each_distance_and_soffit_fact_belongs_to_its_subject(text, field, value):
    hits = {h.field: h.value for h in read(text).hits}
    assert hits.get(field) == value, hits


def test_an_unnamed_edge_and_the_front_of_the_house_are_not_read_for_the_wall():
    assert 'limiting_distance_m' not in {h.field for h in read('Its edge is 0.2 m from the property line.').hits}
    assert 'faces_public_way' not in {h.field for h in read('The front of the house faces the street.').hits}
    assert {h.field: h.value for h in read('If the soffit projects, we will cut it back.').hits}.get('soffit_projects') is None
