"""Is a typed answer an answer? Rules first; an AI judge only where a rule cannot tell.

Every free-text answer the applicant types is checked before it counts. A rejected answer is kept
as written (it is the applicant's draft), its item stays open with one short reason, and the
completeness check keeps the final form locked while it is open (`answer_gaps`).

`check` is the whole decision. It returns `ok`, `rejected`, or (rules only) `unclear`. An unclear
answer goes to the judge when one is available; with AI off it is rejected, so the fallback never
accepts what no rule could recognise. Judge verdicts are cached by answer, so the save that follows
a check, and the completeness check after it, reuse the verdict without another call.

This never decides that an answer is correct, sufficient or technically sound; the officer does.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
from collections import OrderedDict
from dataclasses import dataclass
from typing import Callable, Literal

from .fact_aliases import FIELD_KEYS
from .models import Case

Kind = Literal['qualifications', 'registration', 'person', 'address', 'legal', 'statement']
State = Literal['ok', 'rejected', 'unclear']


@dataclass(frozen=True)
class Verdict:
    state: State
    reason: str = ''
    source: Literal['rule', 'ai', 'fallback'] = 'rule'

    @property
    def ok(self) -> bool:
        return self.state == 'ok'


OK = Verdict('ok')

# Logical field -> what kind of answer it needs. Choice, number and date fields are parsed elsewhere.
_PROCESS = ('rationale', 'risk_assessment', 'mitigating_measures', 'assumptions_and_limits', 'maintenance_operation')
KINDS: dict[str, Kind] = {
    'process.qualifications': 'qualifications',
    'professional.qualifications': 'qualifications',
    'professional_qualifications': 'qualifications',
    **{f'process.{name}': 'statement' for name in _PROCESS},
    'alternative_description': 'statement',
    'journey.departure': 'statement',
    'professional.registration_number': 'registration',
    'professional.registration': 'registration',
    'registered_professional.registration_number': 'registration',
    'apega_number': 'registration',
    'aaa_number': 'registration',
    'professional_name': 'person',
    'owner_name': 'person',
    'owner_rep_name': 'person',
    'mailing_address': 'address',
    'municipal_address': 'address',
    'legal_description': 'legal',
}
_QUALIFICATION_QUESTION = re.compile(
    r'qualif|credential|registration|licen[cs]|designation|who (?:is|takes?) responsib|responsible (?:person|professional)'
    r'|engineer of record', re.I)


def canonical(field: str) -> str:
    """The logical field an alias fills: `qualifications` -> `process.qualifications`."""
    field = field.strip()
    key = FIELD_KEYS.get(field, field)
    if key in KINDS:
        return key
    if f'process.{key}' in KINDS:
        return f'process.{key}'
    return key


def kind_of(field: str, question: str = '') -> Kind | None:
    key = canonical(field)
    if key in KINDS:
        return KINDS[key]
    if key.startswith('drafting.questions.') or key.startswith('question.'):
        return 'qualifications' if _QUALIFICATION_QUESTION.search(question or '') else 'statement'
    return None


# ---- deterministic rules ------------------------------------------------------------------------

def _norm(text: str) -> str:
    return re.sub(r'\s+', ' ', re.sub(r"[^\w\s'/#.-]", ' ', text.casefold().replace('’', "'"))).strip(' .-')


_FILLER = {
    'idk', 'i dont know', "i don't know", 'dont know', "don't know", 'dunno', 'no idea', 'not sure', 'unsure',
    'unknown', 'n/a', 'na', 'n.a', 'none of your business', 'nothing', 'whatever', 'anything', 'something',
    'stuff', 'things', 'ok', 'okay', 'k', 'yes', 'no', 'y', 'n', 'yep', 'nope', 'yeah', 'sure', 'maybe', 'test',
    'testing', 'test test', 'asdf', 'asdfgh', 'qwerty', 'abc', 'abc123', '123', '1234', 'hello', 'hi', 'hey',
    'lol', 'lmao', 'haha', 'hahaha', 'blah', 'blah blah', 'foo', 'bar', 'foobar', 'tbd', 'tba', 'pending',
    'placeholder', 'same', 'see above', 'as above', 'etc', 'good', 'fine', 'it is fine', "it's fine",
    'trust me', 'just trust me', 'because', 'because i said so', 'no comment', 'pass', 'skip', 'x', 'xx', 'xxx',
}
_BRAVADO = re.compile(
    r"\btrust me\b|\btrust us\b|\bbecause i said\b|\bit(?:'s| is| will be) (?:fine|safe|ok(?:ay)?)\b|\bdon'?t worry\b"
    r"|\bno problem\b|\bnever (?:had|been) (?:a )?(?:problem|issue|complaint)s?\b|\bbest (?:builder|contractor|in)\b"
    r"|\bwe know what we(?:'re| are) doing\b|\bi know what i(?:'m| am) doing\b|\bbeen doing this\b", re.I)
_JOKE = re.compile(
    r"\b(?:lol|lmao|rofl|haha\w*|your mom|yo mama|banana|pizza|unicorn|dragon|wizard|magic|aliens?|zombies?"
    r"|turtles?|kittens?|puppies|meme|bruh|yolo)\b", re.I)
_MASH_ROWS = ('qwert', 'asdfg', 'zxcvb', 'yuiop', 'hjkl', 'sdfgh', 'dfghj', 'fghjk', 'jkl;')
_WORD = re.compile(r"[a-zA-ZÀ-ÿ]+(?:'[a-z]+)?")


def _mash(text: str) -> bool:
    low = text.casefold()
    letters = [c for c in low if c.isalpha()]
    if not letters:
        return True
    if any(row in low for row in _MASH_ROWS):
        return True
    if re.search(r'([a-z])\1{3,}', low):
        return True
    words = _WORD.findall(low)
    long_words = [w for w in words if len(w) >= 5]
    # A long word without a vowel ("xkcdfgh") or text that is mostly symbols is not writing.
    if long_words and sum(not re.search(r'[aeiouy]', w) for w in long_words) * 2 >= len(long_words):
        return True
    return len(letters) < 0.5 * len(re.sub(r'\s', '', low))


def _generic(text: str, kind: Kind) -> Verdict | None:
    """Rules every free-text answer shares. None: nothing generic is wrong."""
    stripped = text.strip()
    if not stripped:
        return Verdict('rejected', 'Write an answer, or choose Not sure.')
    norm = _norm(stripped)
    if norm in _FILLER or not norm:
        return Verdict('rejected', 'That isn’t an answer to this question. Answer it, or choose Not sure.')
    # Numbers and codes ("M12345", "SW-12-24-1-W5") are the answer for registrations and land.
    if kind in ('statement', 'qualifications', 'person') and _mash(stripped):
        return Verdict('rejected', 'That doesn’t read as an answer. Write it in words.')
    return None


# Credentials and registrations. Each names a body, a protected title, or a recognised designation.
_CREDENTIAL = re.compile(
    r"\bp\.?\s?eng\b|\bp\.?\s?l\.?\s?\(?eng\)?|\bp\.?\s?tech\b|\bp\.?\s?geo\b|\bc\.?\s?eng\b|\bf\.?\s?eng\b|\bpe\b"
    r"|\bapega\b|\begbc\b|\bpeo\b|\bapegs\b|\boiq\b|\bengineers? canada\b"
    r"|\baaa\b|\balberta association of architects\b|\braic\b|\bmraic\b|\bfraic\b|\baibc\b|\boaa\b|\bnaab\b|\bncarb\b"
    r"|\b(?:registered|licen[cs]ed|professional|chartered|certified|accredited)\s+(?:\w+\s+){0,3}"
    r"(?:engineers?|architects?|technologists?|designers?|geoscientists?|inspectors?|professionals?)\b"
    r"|\bengineer of record\b|\barchitect of record\b|\bfire protection engineer\b"
    r"|\bsafety codes? officer\b|\bsco\b|\bsafety codes council\b"
    r"|\bred seal\b|\bjourneyperson\b|\bjourneyman\b|\bcet\b|\bascet\b|\basct\b|\bcfps\b|\bset\b(?= certif)"
    r"|\bcertified building (?:designer|official|code)\b|\bbcin\b|\bicc\b(?= cert)|\bsfpe\b|\bnicet\b"
    r"|\b(?:apega|aaa|registration|member(?:ship)?|licen[cs]e|permit to practi[cs]e)\s*(?:no\.?|number|#)?\s*:?\s*[a-z]?\d{3,}",
    re.I)
_TRAINEE = re.compile(r"\be\.?\s?i\.?\s?t\b|\bengineer[- ]in[- ]training\b|\bintern architect\b|\barchitect in training\b", re.I)
# A clear "nobody yet": honest, and enough for now (the professional screen decides whether one is needed).
_NONE_YET = re.compile(
    r"^\s*(?:none|nobody|no one)\b(?: yet)?\s*[.!]?\s*$"
    r"|\b(?:none|nobody|no one|not)\s+(?:yet|retained|engaged|hired|selected|chosen|appointed)\b"
    r"|\bno (?:engineer|architect|professional|designer|one)\b(?: (?:yet|retained|engaged|hired|involved))?"
    r"|\b(?:will|going to|plan to|intend to|are going to|need to|still need to)\s+(?:retain|hire|engage|find|appoint|bring in)\b"
    r"|\b(?:to be|yet to be|not yet)\s+(?:retained|engaged|hired|appointed|named|selected)\b"
    r"|\bhaven'?t (?:retained|hired|engaged|found|chosen)\b|\bhave not (?:retained|hired|engaged|found|chosen)\b"
    r"|\bno (?:licen[cs]e|registration|credential|designation|professional registration)s?\b",
    re.I)
# Volume, tenure, reputation: experience, not a qualification.
_EXPERIENCE = re.compile(
    r"\b\d[\d,]*\+?\s*(?:homes?|houses?|buildings?|projects?|units?|builds?|jobs?|years?|yrs?|decades?)\b"
    r"|\b(?:years?|decades?) (?:of )?(?:experience|in (?:the )?(?:business|industry|trade))\b"
    r"|\bexperience[ds]?\b|\bbuil[dt]s?\b|\bbuilding (?:homes|houses)\b|\bin business\b|\bsince (?:19|20)\d\d\b"
    r"|\bfamily[- ]owned\b|\baward\b|\bbest\b|\btop\b|\bnumber one\b|#1\b|\bleading\b|\bbiggest\b|\blargest\b",
    re.I)


# Who is responsible for which part: the form's own question. A named role with its scope answers it
# when no registration is involved (a Part 9 designer, a manufacturer for its product data).
_RESPONSIBILITY = re.compile(
    r"\bresponsible (?:designer|engineer|architect|person|professional|party)\b"
    r"|\b(?:responsible for|takes? responsibility for|in charge of|coordinat\w+)\b.{0,80}?\b(?:design|analysis|documentation"
    r"|drawings?|calculations?|installation|inspection|product data|testing|review|work)\b", re.I)
_ROLE = re.compile(r"\b(?:designer|engineer|architect|consultant|technologist|contractor|manufacturer|inspector"
                   r"|coordinator|firm|company|ltd|inc|corp|staff)\b", re.I)


def _qualifications(text: str, case: Case | None) -> Verdict:
    if _NONE_YET.search(text) and not _CREDENTIAL.search(text):
        if case is not None and _professional_on_case(case):
            return Verdict('rejected', 'You named a registered professional earlier. Name them here, or change that answer.')
        return OK
    if _CREDENTIAL.search(text):
        return OK
    if _TRAINEE.search(text):
        return Verdict('rejected', 'A trainee can’t take responsibility. Name the supervising P.Eng. or architect.')
    if _EXPERIENCE.search(text) or _BRAVADO.search(text):
        return Verdict('rejected', 'That’s experience, not a qualification. Name a registration, like P.Eng. with '
                                   'APEGA, or say none yet.')
    if _RESPONSIBILITY.search(text) and _ROLE.search(text):
        return OK
    return Verdict('unclear', 'Name a credential or registration, like P.Eng. with APEGA, or say none yet.')


def _registration(text: str) -> Verdict:
    if _NONE_YET.search(text):
        return Verdict('rejected', 'No registration yet? Choose Not engaged yet instead.')
    if not re.search(r'\d', text):
        return Verdict('rejected', 'A registration number has digits. Copy it from the stamp or the register.')
    return OK


def _person(text: str) -> Verdict:
    norm = _norm(text)
    if norm in {'me', 'myself', 'i', 'owner', 'the owner', 'us', 'we', 'you', 'them', 'him', 'her', 'same', 'self'}:
        return Verdict('rejected', 'Write the full name as it should appear on the form.')
    if re.fullmatch(r'[\d\s#.-]+', text.strip()) or len(_WORD.findall(text)) == 0:
        return Verdict('rejected', 'Write a name in letters.')
    if _JOKE.search(text):
        return Verdict('rejected', 'Write the real name as it should appear on the form.')
    return OK


def _address(text: str) -> Verdict:
    if re.search(r'\bsame as (?:the )?(?:site|project|municipal|civic|property) address\b', text, re.I):
        return OK
    if not re.search(r'\d', text) or not _WORD.search(text):
        return Verdict('rejected', 'Write a full address with its street number.')
    if _JOKE.search(text):
        return Verdict('rejected', 'Write the real address.')
    return OK


def _legal(text: str) -> Verdict:
    if not re.search(r'\d', text):
        return Verdict('rejected', 'Write the lot, block and plan, or the ATS location (they include numbers).')
    return OK


# Words that tie a statement to a building, its people, its risks or its upkeep. A statement with
# none of them is unclear: the judge reads it, or, with AI off, it is asked again.
_DOMAIN = re.compile(
    r"\b(?:build\w*|house|home|dwelling|suite|unit|storey|stor(?:y|ies)|floor|roof|wall|stair\w*|exit\w*|door\w*|window\w*"
    r"|ceiling|basement|garage|deck|foundation|footing|beam|joist|stud|truss\w*|column|slab|frame\w*|structur\w*"
    r"|load\w*|span\w*|snow|wind|seismic|fire\w*|smoke|flame|sprinkler\w*|alarm\w*|detector\w*|separation|rating|rated"
    r"|spatial|limiting|distance|property|lot|line|neighbou?r\w*|occupan\w*|people|person|resident\w*|tenant\w*"
    r"|owner\w*|user\w*|child\w*|egress|escape|evacuat\w*|access\w*|barrier|guard\w*|railing|height|area|width|depth"
    r"|metre\w*|meter\w*|mm|cm|m2|m²|ft|feet|inch\w*|insulat\w*|vapou?r|moisture|water|damp|mou?ld|rot|air\w*"
    r"|thermal|heat\w*|energy|ventilat\w*|duct\w*|hvac|furnace|boiler|electric\w*|plumb\w*|drain\w*|sewer|septic"
    r"|gas|combust\w*|material\w*|product\w*|panel\w*|board\w*|membrane|cladding|siding|sheathing|concrete|steel"
    r"|wood|timber|clt|glulam|masonry|brick|gypsum|drywall|code|nbc|rule\w*|requirement\w*|acceptable|solution"
    r"|alternative|variance|departure|design\w*|engineer\w*|architect\w*|professional|test\w*|standard\w*|astm|can/ulc"
    r"|ulc|csa|ccmc|certif\w*|evaluat\w*|report\w*|inspect\w*|maint\w*|clean\w*|check\w*|monitor\w*|repair\w*"
    r"|replac\w*|service\w*|commission\w*|annual\w*|monthly|yearly|interval|schedule\w*|risk\w*|hazard\w*|fail\w*"
    r"|damage\w*|injur\w*|collapse|spread|leak\w*|crack\w*|safe\w*|safety|protect\w*|mitigat\w*|reduc\w*|prevent\w*"
    r"|limit\w*|condition\w*|assum\w*|climate|cold|temperature|install\w*|construct\w*|contractor|site|permit"
    r"|cost\w*|cheap\w*|expens\w*|price\w*|budget\w*|money|time|faster|quicker|slower|easier|simpler|stronger"
    r"|weaker|lighter|heavier|thinner|thicker|wider|narrower|taller|shorter|space|layout|plan\w*|drawing\w*|perform\w*|equivalent|level|same|better|instead|replace\w*|existing"
    r"|renovat\w*|addition|extend\w*|convert\w*|use|uses|used|work\w*)\b", re.I)
_STOREYS = re.compile(r'\b(\d{1,2}|one|two|three|four|five|six)[\s-]*(?:storeys?|stor(?:y|ies))\b', re.I)
_WORDS = {'one': 1, 'two': 2, 'three': 3, 'four': 4, 'five': 5, 'six': 6}


def _statement(text: str) -> Verdict:
    if _JOKE.search(text):
        return Verdict('rejected', 'That reads as a joke. Answer the question about your building.')
    if _BRAVADO.search(text) and len(_WORD.findall(text)) < 12:
        return Verdict('rejected', 'Give a reason the officer can check, not reassurance.')
    words = _WORD.findall(text)
    if len(words) < 2 or sum(len(w) for w in words) < 6:
        return Verdict('rejected', 'Too short to answer this. Add a sentence.')
    if not _DOMAIN.search(text):
        return Verdict('unclear', 'This doesn’t say anything about your building. Answer the question asked.')
    return OK


def _latest_confirmed(case: Case, *fields: str):
    fact = next((f for f in reversed(case.facts) if f.field in fields), None)
    if fact is None or fact.status != 'confirmed' or fact.kind == 'proposed':
        return None
    return fact.value


def _professional_on_case(case: Case) -> bool:
    role = _latest_confirmed(case, 'professional.role', 'registered_professional.role')
    registration = _latest_confirmed(case, 'professional.registration_number', 'professional.registration',
                                     'registered_professional.registration_number', 'apega_number', 'aaa_number')
    return (isinstance(role, str) and bool(re.search(r'engineer|architect|p\.?\s?eng', role, re.I))
            and isinstance(registration, str) and bool(re.search(r'\d', registration)))


def _contradiction(text: str, case: Case | None) -> Verdict | None:
    """A statement that disagrees with a fact already confirmed on the case."""
    if case is None:
        return None
    storeys = _latest_confirmed(case, 'storeys', 'building.storeys', 'professional.storeys')
    if isinstance(storeys, int) and not isinstance(storeys, bool):
        for match in _STOREYS.finditer(text):
            raw = match.group(1).lower()
            said = int(raw) if raw.isdigit() else _WORDS[raw]
            # "a two-storey wall" in a neighbour's building is rare; a different count is worth one look.
            if said != storeys and not re.search(r'neighbou?r|adjacent|next door', text, re.I):
                return Verdict('rejected', f'This says {said} storeys, but your application says {storeys}. Fix one of them.')
    sprinklered = _latest_confirmed(case, 'sprinklered', 'professional.fire_suppression', 'fire_suppression')
    if sprinklered in ('no', False) and re.search(r'(?<!not )(?<!un)(?<!non-)\b(?:fully )?sprinklered\b', text, re.I) \
            and not re.search(r'\b(?:not|un|non-?)\s?sprinklered\b|\bno sprinklers?\b', text, re.I):
        return Verdict('rejected', 'This says the building is sprinklered, but your application says it isn’t. Fix one of them.')
    return None


_NO_REPRESENTATIVE = {'n/a', 'na', 'none', 'no representative', 'not applicable', 'owner only', 'no rep'}


def rules(field: str, value, *, question: str = '', case: Case | None = None) -> Verdict:
    """Deterministic verdict. `unclear` means a rule cannot tell, never that the answer passed."""
    kind = kind_of(field, question)
    if kind is None or value is None or isinstance(value, (bool, int, float)):
        return OK
    text = str(value)
    if canonical(field) == 'owner_rep_name' and _norm(text) in _NO_REPRESENTATIVE:
        return OK                                         # "N/A" is the form's own answer: owner only
    generic = _generic(text, kind)
    if generic is not None:
        # "None" is a clear answer to who is qualified; elsewhere it is filler.
        if not (kind == 'qualifications' and _NONE_YET.search(text)):
            return generic
    if kind == 'qualifications':
        return _contradiction(text, case) or _qualifications(text, case)
    if kind == 'registration':
        return _registration(text)
    if kind == 'person':
        return _person(text)
    if kind == 'address':
        return _address(text)
    if kind == 'legal':
        return _legal(text)
    return _contradiction(text, case) or _statement(text)


# ---- the AI judge -------------------------------------------------------------------------------

Judge = Callable[[str, str, str], tuple[bool, str]]   # (question, answer, case context) -> (responsive, reason)

_CACHE: OrderedDict[str, Verdict] = OrderedDict()
_CACHE_LOCK = threading.Lock()
_CACHE_SIZE = 2048
JUDGE_MODEL = os.environ.get('BATATIS_ANSWER_CHECK_MODEL') or 'claude-sonnet-5-5'
_SYSTEM = (
    'You check whether an applicant\'s typed answer actually answers a question on an Alberta building-code '
    'variance application. You never judge whether the design is correct, safe or code-compliant, and never '
    'add facts. Reject an answer that is off-topic, a joke, filler, evasive, reassurance instead of content, or '
    'that contradicts the case facts given. For a question about qualifications, only a named credential or '
    'registration (for example P.Eng. with APEGA, an architect registered with the AAA, a Safety Codes Officer '
    'designation) or a clear "none yet" is responsive; volume, years in business or reputation is experience, '
    'not a qualification. Accept a short but real answer. The reason is one plain sentence under 90 characters '
    'telling the applicant what to write instead; leave it empty when the answer is responsive.')
_SCHEMA = {'type': 'object', 'additionalProperties': False, 'required': ['responsive', 'reason'],
           'properties': {'responsive': {'type': 'boolean'}, 'reason': {'type': 'string'}}}


def _key(field: str, question: str, text: str, context: str) -> str:
    # A fixed field's kind does not depend on the wording the card shows, so the deck's check and the
    # completeness check (which has no card title) share one verdict.
    key = canonical(field)
    asked = '' if key in KINDS else question
    return hashlib.sha256(json.dumps([key, asked, text.strip(), context]).encode()).hexdigest()


def cached(field: str, value, *, question: str = '', case: Case | None = None) -> Verdict | None:
    with _CACHE_LOCK:
        return _CACHE.get(_key(field, question, str(value or ''), _context(case)))


def _remember(key: str, verdict: Verdict) -> None:
    with _CACHE_LOCK:
        _CACHE[key] = verdict
        _CACHE.move_to_end(key)
        while len(_CACHE) > _CACHE_SIZE:
            _CACHE.popitem(last=False)


def clear_cache() -> None:
    with _CACHE_LOCK:
        _CACHE.clear()


def _context(case: Case | None) -> str:
    """The few confirmed facts a contradiction could involve, never names or addresses."""
    if case is None:
        return ''
    picked = {}
    for name in ('storeys', 'occupancy', 'building_area_m2', 'dwelling_units', 'sprinklered', 'applicant_role',
                 'professional.role', 'alternative_description'):
        value = _latest_confirmed(case, name)
        if value not in (None, ''):
            picked[name] = str(value)[:300]
    return json.dumps(picked, sort_keys=True) if picked else ''


def _label(field: str, question: str) -> str:
    if question.strip():
        return question.strip()
    from .process_fields import _FIELDS
    key = canonical(field).removeprefix('process.')
    return next((prompt for fid, _label, prompt, *_ in _FIELDS if fid == key), key.replace('_', ' '))


def check(field: str, value, *, question: str = '', case: Case | None = None, judge: Judge | None = None) -> Verdict:
    """The verdict for one answer. Rules decide when they can; the judge reads the rest, and the
    statements rules let through. With no judge, an unclear answer is asked again."""
    verdict = rules(field, value, question=question, case=case)
    kind = kind_of(field, question)
    if verdict.state == 'rejected' or kind is None:
        return verdict
    # A named credential decides a qualification. Rules only catch garbage in a statement, so the judge
    # still reads one that passed them for off-topic words ("the building is blue").
    if verdict.state == 'ok' and kind != 'statement':
        return verdict
    text = str(value or '')
    context = _context(case)
    key = _key(field, question, text, context)
    with _CACHE_LOCK:
        known = _CACHE.get(key)
    if known is not None:
        return known
    if judge is None:
        return verdict if verdict.state == 'ok' else Verdict('rejected', verdict.reason, 'fallback')
    try:
        responsive, reason = judge(_label(field, question), text, context)
    except Exception:                                       # a failed call never accepts an unclear answer
        return verdict if verdict.state == 'ok' else Verdict('rejected', verdict.reason, 'fallback')
    reason = ' '.join(str(reason or '').split())[:160]
    result = (Verdict('ok', '', 'ai') if responsive else
              Verdict('rejected', reason or verdict.reason or 'That doesn’t answer the question.', 'ai'))
    _remember(key, result)
    return result


def configured_judge(client_ip: str | None = None, *, known: list[str] | None = None) -> Judge | None:
    """The live judge, or None when this deployment has no authorized AI (rules then decide). Names,
    contact details and addresses it recognizes (`known`, plus the usual patterns) never leave."""
    from . import llm_gate
    if os.environ.get('BATATIS_PROVIDER') == 'fake' or not llm_gate.live_enabled('anthropic'):
        return None
    from . import anthropic_json
    from .identify.providers import estimate_tokens, metered

    def judge(question: str, answer: str, context: str) -> tuple[bool, str]:
        from .redact import scrub
        personal = sorted(set(known or []), key=len, reverse=True)
        user = json.dumps({'question': question, 'answer': scrub(answer[:2000], personal), 'case_facts': context})
        with metered('anthropic', JUDGE_MODEL, estimate_tokens(_SYSTEM + user), 400, client_ip=client_ip) as settle:
            try:
                payload, usage = anthropic_json.call(_SYSTEM, user, _SCHEMA, model=JUDGE_MODEL, effort='low',
                                                     max_output_tokens=400, timeout=20)
            except anthropic_json.UnreadableJson as error:
                settle(error.usage['input_tokens'], error.usage['output_tokens'])
                raise
            settle(usage['input_tokens'], usage['output_tokens'])
        return bool(payload.get('responsive')), str(payload.get('reason') or '')
    return judge


# ---- the case: open items for answers already saved ---------------------------------------------

def _question_text(case: Case, field: str) -> str:
    if field.startswith('drafting.questions.') and case.drafting:
        _, _, draft_id, index = field.split('.', 3)
        draft = next((d for d in case.drafting.drafts if d.id == draft_id), None)
        if draft is not None and index.isdigit() and int(index) < len(draft.questions):
            return draft.questions[int(index)].text
    return ''


def saved_answers(case: Case) -> list[tuple[str, str, str]]:
    """(fact field, question, value): the latest applicant-typed answer per checked field."""
    latest: dict[str, tuple[str, str, str]] = {}
    for fact in case.facts:
        if fact.source.type not in ('user_text', 'user_click'):
            continue
        key = canonical(fact.field)
        question = _question_text(case, fact.field)
        if kind_of(fact.field, question) is None:
            continue
        if fact.status != 'confirmed' or fact.kind == 'proposed' or not isinstance(fact.value, str):
            latest.pop(key, None)
            continue
        if not fact.value.strip() or fact.source.ref.startswith('applicant-draft:'):
            latest.pop(key, None)                            # withdrawn, or accepted sourced wording
            continue
        latest[key] = (fact.field, question, fact.value)
    return list(latest.values())


def settled(field: str, value, *, question: str = '', case: Case | None = None) -> Verdict:
    """The verdict already reached for this exact answer (a judge's, when one read it), else the rules'.
    Never a provider call; an unclear answer here is not accepted."""
    return cached(field, value, question=question, case=case) or rules(field, value, question=question, case=case)


def answer_gaps(case: Case) -> list[tuple[str, str, str]]:
    """(fact field, value, reason) for each saved answer that is not an answer. Rules, plus any judge
    verdict already reached for that exact text; never a provider call."""
    out = []
    for field, question, value in saved_answers(case):
        verdict = settled(field, value, question=question, case=case)
        # An unclear statement the judge may have accepted on another server instance is not locked
        # here; the check route asked the judge before it was saved. A qualification needs a credential.
        if verdict.state == 'rejected' or (verdict.state == 'unclear' and kind_of(field, question) == 'qualifications'):
            out.append((field, value, verdict.reason))
    return out
