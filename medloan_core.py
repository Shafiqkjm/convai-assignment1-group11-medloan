import json, re, time, platform, copy, difflib
from datetime import date, timedelta
from uuid import uuid4
from pydantic import BaseModel, Field, ConfigDict, ValidationError
REFERENCE_DATE = date.today()

INVENTORY = [
    dict(equipment_id="EQ001", name="standard wheelchair", category="wheelchair", total_quantity=3),
    dict(equipment_id="EQ002", name="lightweight wheelchair", category="wheelchair", total_quantity=2),
    dict(equipment_id="EQ003", name="electric wheelchair", category="wheelchair", total_quantity=1),
    dict(equipment_id="EQ004", name="standard walker", category="walker", total_quantity=4),
    dict(equipment_id="EQ005", name="foldable walker", category="walker", total_quantity=2),
    dict(equipment_id="EQ006", name="manual hospital bed", category="hospital bed", total_quantity=2),
    dict(equipment_id="EQ007", name="electric hospital bed", category="hospital bed", total_quantity=1),
    dict(equipment_id="EQ008", name="adjustable crutches", category="crutches", total_quantity=5),
]
SEED = [dict(reservation_id="MED-1001", equipment_id="EQ003", start_date=str(REFERENCE_DATE + timedelta(days=3)),
             end_date=str(REFERENCE_DATE + timedelta(days=10)), quantity=1, status="confirmed")]

def normalize_name(text):
    """Lowercase, collapse spaces and singularise each word so 'Crutches', 'crutch'
    and 'wheelchairs' compare equal to inventory names and categories."""
    words = []
    for word in text.strip().lower().split():
        if word.endswith(('ches', 'shes', 'sses', 'xes')):
            word = word[:-2]
        elif word.endswith('s') and not word.endswith('ss') and len(word) > 3:
            word = word[:-1]
        words.append(word)
    return ' '.join(words)

def search_equipment(equipment):
    query = normalize_name(equipment)
    return [item for item in INVENTORY
            if query in (normalize_name(item['name']), normalize_name(item['category']), item['equipment_id'].lower())]
    # Expanded equivalent:
    # matches = []
    # for item in INVENTORY:
    #     if query in (normalized name, normalized category, lowercase ID):
    #         matches.append(item)
    # return matches

def loan_period(start_date, duration_days):
    start = date.fromisoformat(start_date)
    if start < REFERENCE_DATE or type(duration_days) is not int or not 1 <= duration_days <= 90:
        raise ValueError('Use a start date on/after the reference date and 1–90 loan days.')
    return start, start + timedelta(days=duration_days)

class InventoryService:
    def __init__(self):
        self.reservations = copy.deepcopy(SEED)

    def available(self, equipment_id, start, end):
        item = next((x for x in INVENTORY if x['equipment_id'] == equipment_id), None)
        # Expanded: item = None; loop through INVENTORY, assign matching row and break.
        if item is None:
            return 0
        peak = 0
        day = start
        while day < end:
            occupied = 0
            for r in self.reservations:
                if r['equipment_id'] == equipment_id and r['status'] == 'confirmed':
                    if date.fromisoformat(r['start_date']) <= day < date.fromisoformat(r['end_date']):
                        occupied += r['quantity']
            peak = max(peak, occupied)
            day += timedelta(days=1)
        return max(0, item['total_quantity'] - peak)

    def check_availability(self, equipment: str, start_date: str, duration_days: int) -> dict:
        """Check stock for an equipment name or category.

        Args:
            equipment: Exact equipment name, category or ID.
            start_date: Loan start in YYYY-MM-DD format.
            duration_days: Number of loan days, 1 to 90.
        """
        start, end = loan_period(start_date, duration_days)
        items = []
        for item in search_equipment(equipment):
            items.append(dict(equipment_id=item['equipment_id'], name=item['name'],
                              available_quantity=self.available(item['equipment_id'], start, end)))
        status = 'not_found' if not items else 'unavailable'
        if any(x['available_quantity'] > 0 for x in items):
            status = 'available'
        # Expanded any(): loop over items; if quantity > 0, set status and break.
        return dict(status=status, items=items, start_date=str(start), end_date_exclusive=str(end))

    def find_alternatives(self, equipment: str, start_date: str, duration_days: int) -> dict:
        """Find available stock in the same category, excluding requested items.

        Args:
            equipment: Original equipment name, category or ID.
            start_date: Loan start in YYYY-MM-DD format.
            duration_days: Number of loan days, 1 to 90.
        """
        start, end = loan_period(start_date, duration_days)
        matches = search_equipment(equipment)
        if not matches:
            return dict(status='not_found', items=[])
        excluded = {x['equipment_id'] for x in matches}
        # Expanded: excluded = set(); for each match, excluded.add(match['equipment_id']).
        items = []
        for item in INVENTORY:
            if item['category'] == matches[0]['category'] and item['equipment_id'] not in excluded:
                qty = self.available(item['equipment_id'], start, end)
                if qty > 0:
                    items.append(dict(equipment_id=item['equipment_id'], name=item['name'], available_quantity=qty))
        return dict(status='alternatives_found' if items else 'no_alternatives', items=items)

    def reserve(self, equipment_id, start_date, duration_days):
        start, end = loan_period(start_date, duration_days)
        if self.available(equipment_id, start, end) < 1:
            return dict(status='failed', reason='No stock available.')
        record = dict(reservation_id='MED-'+uuid4().hex[:8].upper(), equipment_id=equipment_id,
                      start_date=str(start), end_date=str(end), quantity=1, status='confirmed')
        self.reservations.append(record)
        return dict(status='success', reservation=record)

class TurnUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    equipment: str | None = Field(default=None, max_length=100)
    start_date: date | None = None
    duration_days: int | None = Field(default=None, strict=True, ge=1, le=90)

class ToolArgs(BaseModel):
    model_config = ConfigDict(extra='forbid')
    equipment: str = Field(min_length=1, max_length=100)
    start_date: date
    duration_days: int = Field(strict=True, ge=1, le=90)

NLU_PROMPT = f"""Extract only equipment, start_date, duration_days explicitly supplied or corrected in the latest user message.
Reference date: {REFERENCE_DATE}. Resolve relative dates against this date. Normalize equipment to lowercase singular names where possible.
Return one JSON object with those three keys; use null for absent fields. Do not copy previous slots.
Do not invent dates or durations. Preserve invalid numeric durations so validation can reject them.
Examples:
User: I need a wheelchair
Output: {{"equipment":"wheelchair","start_date":null,"duration_days":null}}
User: change to 10 days
Output: {{"equipment":null,"start_date":null,"duration_days":10}}
User: for seven days
Output: {{"equipment":null,"start_date":null,"duration_days":7}}
"""

class ModelOutputError(ValueError):
    """The NLU model's reply could not be used as a slot update."""

DATE_HINT_RE = re.compile(r"\d{1,4}[-/.]\d{1,2}|\b\d{1,2}(?:st|nd|rd|th)\b|"
                          r"\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\b|"
                          r"\b(?:mon|tues|wednes|thurs|fri|satur|sun)day\b|"
                          r"\b(?:today|tomorrow|tonight|next|this|coming|weekend)\b")
SLOT_KEYS = ('equipment', 'start_date', 'duration_days')

COUNT_WORDS = {'a': 1, 'an': 1, 'one': 1, 'two': 2, 'three': 3, 'four': 4, 'five': 5, 'six': 6, 'seven': 7,
               'eight': 8, 'nine': 9, 'ten': 10, 'eleven': 11, 'twelve': 12, 'fourteen': 14, 'fifteen': 15,
               'twenty': 20, 'thirty': 30}
NUM = r"(\d{1,3}|" + '|'.join(sorted(COUNT_WORDS, key=len, reverse=True)) + r")"
UNIT_DAYS = {'day': 1, 'week': 7, 'fortnight': 14, 'month': 30}
# after 4 days / in 2 weeks / 3 days from now -> start date, not loan length
OFFSET_RE = re.compile(rf"\b(?:after|in)\s+{NUM}\s+(day|week|fortnight|month)s?\b"
                       rf"|(?<![\d-]){NUM}\s+(day|week|fortnight|month)s?\s+(?:from\s+(?:now|today)|later|hence)\b")
# 7 days / two weeks / a month (lookbehind skips digits inside dates)
SPAN_RE = re.compile(rf"(?<![\d-]){NUM}\s*-?\s*(day|week|fortnight|month)s?\b")

# a full date typed by the user; "until 2026-12-20" is an end date, so it is left out
ISO_DATE_RE = re.compile(r"(?<![\d-])(\d{4}-\d{2}-\d{2})(?![\d-])")
END_DATE_RE = re.compile(r"\b(?:until|till|through|to|by)\s+\d{4}-\d{2}-\d{2}")

def typed_start_date(lower):
    """Return the start date if the message has exactly one full date, else None."""
    found = ISO_DATE_RE.findall(lower)
    if len(found) != 1 or END_DATE_RE.search(lower):
        return None
    try:
        return date.fromisoformat(found[0])
    except ValueError:  # e.g. 2026-02-31
        return None

def to_number(word):
    if word.isdigit():
        return int(word)
    return COUNT_WORDS[word]

def start_offset(lower):
    m = OFFSET_RE.search(lower)
    if m is None:
        return None
    if m.group(1):
        return to_number(m.group(1)) * UNIT_DAYS[m.group(2)]
    return to_number(m.group(3)) * UNIT_DAYS[m.group(4)]

def stated_durations(lower):
    # remove the offset part first so "after 4 days" is not read as a 4 day loan
    text = OFFSET_RE.sub(' ', lower)
    spans = []
    for m in SPAN_RE.finditer(text):
        spans.append(to_number(m.group(1)) * UNIT_DAYS[m.group(2)])
    return spans

def duration_matches(lower, value):
    for days in stated_durations(lower):
        if value == days:
            return True
        if days % 30 == 0 and days // 30 * 28 <= value <= days // 30 * 31:  # months are 28-31 days
            return True
    return False

def fuzzy_equipment(text):
    """Resolve a mistyped item ("wheel chiar", "walkr") to a unique inventory name or category."""
    words = normalize_name(text).split()
    targets = {}
    for item in INVENTORY:
        for key in ('name', 'category'):
            targets[normalize_name(item[key]).replace(' ', '')] = normalize_name(item[key])
    best = {}
    for size in (1, 2, 3):
        for i in range(len(words) - size + 1):
            gram = ''.join(words[i:i + size])
            if len(gram) < 5:
                continue
            for match in difflib.get_close_matches(gram, targets, n=2, cutoff=0.82):
                best[targets[match]] = max(best.get(targets[match], 0), difflib.SequenceMatcher(None, gram, match).ratio())
    if not best:
        return None
    ranked = sorted(best.items(), key=lambda kv: -kv[1])
    if len(ranked) > 1 and ranked[0][1] - ranked[1][1] < 0.05:
        # Close scores are fine when one match contains the other ("standard wheelchair" vs "wheelchair"):
        # the more specific name wins. Otherwise the typo is ambiguous.
        first, second = ranked[0][0], ranked[1][0]
        if first in second or second in first:
            return max(first, second, key=len)
        return None
    return ranked[0][0]

def extract_update(generate, text, state):
    # Resolve common relative dates with Python, not model arithmetic.
    # Use REFERENCE_DATE (not date.today()) so parsing and the past-date check agree.
    today = REFERENCE_DATE
    lower = text.lower()
    start_match = re.search(r"\b(today|tomorrow)\b", lower)
    start = None
    if start_match:
        start = today + timedelta(days=int(start_match.group(1) == 'tomorrow'))
    end_match = re.search(r"\b(?:until|through|to)\s+(monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b", lower)
    duration = re.search(r"\bfor\s+(-?\d+)\s+days?\b", lower)
    calendar = '\n'.join(f'{today + timedelta(days=i):%A}: {today + timedelta(days=i)}' for i in range(14))
    messages = [{'role':'system','content':NLU_PROMPT + '\nCurrent calendar (overrides examples):\n' + calendar + '\nUntil means exclusive return date.'},
                {'role':'user','content':text}]
    raw = generate(messages)
    raw = re.sub(r'^```(?:json)?\s*|\s*```$', '', raw.strip())
    raw = re.sub(r':\s*(\d{4}-\d{2}-\d{2})(?=\s*[,}])', r': "\1"', raw)  # small model sometimes forgets the quotes
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ModelOutputError('The language model did not return a JSON object')
    # Keep only the expected slots: an extra key must never make the whole turn fail.
    data = {key: data.get(key) for key in SLOT_KEYS}
    # Ground dates and durations too: drop values the user's message gives no sign of.
    offset = start_offset(lower)
    if offset is not None and start is None:
        start = today + timedelta(days=offset)
    if start is None:
        start = typed_start_date(lower)  # do not depend on the model to copy the date
    if data['start_date'] is not None and not DATE_HINT_RE.search(lower):
        data['start_date'] = None
    # model duration is kept only if the user actually wrote it (7 days, 2 weeks) or replied with just a number.
    # "3 quantities" was earlier taken as 3 days.
    if data['duration_days'] is not None:
        just_number = re.fullmatch(r"\s*-?\d{1,3}\s*", lower) is not None
        written = isinstance(data['duration_days'], int) and duration_matches(lower, data['duration_days'])
        if not just_number and not written:
            data['duration_days'] = None
    if data['duration_days'] is None:
        spans = set(stated_durations(lower))
        if len(spans) == 1:
            data['duration_days'] = spans.pop()
    # Ground the equipment in the user's own words: small models sometimes invent an item
    # (e.g. "wheelchair" for the message "26-12-12"), which would overwrite the real selection.
    if isinstance(data.get('equipment'), str):
        said_words = set(normalize_name(text).split())
        if not set(normalize_name(data['equipment']).split()) <= said_words:
            data['equipment'] = None
    if data.get('equipment') is None and not search_equipment_mentions(text):
        data['equipment'] = fuzzy_equipment(text)
    if start is not None:
        data['start_date'] = str(start)
    if duration:
        data['duration_days'] = int(duration.group(1))
    if end_match:
        base = start or (date.fromisoformat(data['start_date']) if data.get('start_date') else None)
        if base is not None:
            weekdays = ['monday','tuesday','wednesday','thursday','friday','saturday','sunday']
            delta = (weekdays.index(end_match.group(1)) - base.weekday()) % 7
            inclusive = 'through' in lower
            if delta == 0 and not inclusive:
                delta = 7  # "until <same weekday>" means next week's weekday, not zero days.
            data['duration_days'] = delta + int(inclusive)
    # Small models sometimes drop qualifiers ("lightweight wheelchair" -> "wheelchair").
    # If the message names exactly one inventory item in full, keep that item whenever
    # the model returned nothing or a less specific name contained in it.
    said = f" {normalize_name(text)} "
    named = [item['name'] for item in INVENTORY if f" {normalize_name(item['name'])} " in said]
    if len(named) == 1:
        extracted = normalize_name(data.get('equipment') or '')
        if not extracted or extracted in normalize_name(named[0]):
            data['equipment'] = named[0]
    # "the lightweight one" / "electric please": resolve a qualifier against the category already
    # in the dialogue state when the model returned nothing usable for equipment.
    if state.get('equipment') and not search_equipment(data.get('equipment') or ''):
        context = search_equipment(state['equipment'])
        if context:
            category_words = set(normalize_name(context[0]['category']).split())
            said_words = set(normalize_name(text).split())
            hits = []
            for item in INVENTORY:
                qualifier = set(normalize_name(item['name']).split()) - category_words
                if item['category'] == context[0]['category'] and qualifier and qualifier <= said_words:
                    hits.append(item['name'])
            if len(hits) == 1:
                data['equipment'] = hits[0]
    # Equipment IDs ("EQ003") are resolved deterministically, wherever they appear in the message.
    id_match = re.search(r"\beq\d{3}\b", lower)
    if id_match and search_equipment(id_match.group(0)):
        data['equipment'] = search_equipment(id_match.group(0))[0]['name']
    # Store a single matching inventory item under its canonical name (not the raw text or ID).
    single = search_equipment(data.get('equipment') or '')
    if len(single) == 1:
        data['equipment'] = single[0]['name']
    # Exact inventory selections are deterministic and retain previous dates.
    selection = text.strip().rstrip('.!')
    if search_equipment(selection):
        data = dict(equipment=normalize_name(selection), start_date=None, duration_days=None)
    return TurnUpdate.model_validate(data)

TOOL_RE = re.compile(r'<tool_call>\s*(.*?)\s*</tool_call>', re.S)

def parse_calls(raw):
    calls = []
    for match in TOOL_RE.finditer(raw):
        call = json.loads(match.group(1))
        if not isinstance(call, dict) or not isinstance(call.get('name'), str) or not isinstance(call.get('arguments'), dict):
            raise ValueError('Malformed tool call')
        calls.append(call)
    if raw.count('<tool_call>') != len(calls) or raw.count('</tool_call>') != len(calls):
        raise ValueError('Incomplete tool call')
    return calls

def react_read(generate, service, slots, history, max_steps=5):
    from transformers.utils import get_json_schema
    registry = {'check_availability':service.check_availability, 'find_alternatives':service.find_alternatives}
    # Bound methods omit self from the inspected signature.
    tools = [get_json_schema(service.check_availability), get_json_schema(service.find_alternatives)]
    for tool in tools:
        params = tool['function']['parameters']
        params.get('properties', {}).pop('self', None)
        if 'self' in params.get('required', []):
            params['required'].remove('self')
    messages = [{'role':'system','content':'Check availability first using the exact validated slots. If unavailable, find alternatives. Then finish. Never reserve. History is context only.'}]
    messages.extend(history[-6:])
    messages.append({'role':'user','content':'Validated current request: '+json.dumps(slots)})
    seen = set()
    observations = {}
    trace = []
    try:
        for step in range(max_steps):
            raw = generate(messages, tools=tools)
            calls = parse_calls(raw)
            if not calls:
                break
            messages.append({'role':'assistant','content':'','tool_calls':[{'type':'function','function':c} for c in calls]})
            for call in calls:
                name = call['name']
                if name not in registry:
                    raise ValueError('Unauthorized tool')
                args = ToolArgs.model_validate(call['arguments']).model_dump(mode='json')
                if args != slots:
                    raise ValueError('Tool arguments differ from validated dialogue state')
                signature = json.dumps(call, sort_keys=True)
                if signature in seen:
                    raise ValueError('Repeated tool call')
                seen.add(signature)
                if name == 'find_alternatives' and observations.get('check_availability', {}).get('status') != 'unavailable':
                    raise ValueError('Check availability before alternatives')
                result = registry[name](**args)
                # Expanded **args: registry[name](equipment=args['equipment'], start_date=args['start_date'], duration_days=args['duration_days'])
                observations[name] = result
                trace.append(dict(step=step+1, tool=name, arguments=args, observation=result, execution_mode="native"))
                messages.append({'role':'tool','name':name,'content':json.dumps(result)})
    except (ValueError, TypeError, RuntimeError) as exc:
        trace.append(dict(execution_mode="agent_error", error=str(exc)))
    if 'check_availability' not in observations:
        result = service.check_availability(**slots)
        observations['check_availability'] = result
        trace.append(dict(tool='check_availability', arguments=slots, observation=result, execution_mode='deterministic_fallback'))
    if observations['check_availability']['status'] == 'unavailable' and 'find_alternatives' not in observations:
        result = service.find_alternatives(**slots)
        observations['find_alternatives'] = result
        trace.append(dict(tool='find_alternatives', arguments=slots, observation=result, execution_mode='deterministic_fallback'))
    return observations, trace

FIELD_MESSAGES = {
    'duration_days': 'loan duration must be a whole number from 1 to 90 days',
    'start_date': 'start date must be a valid date (YYYY-MM-DD, today or tomorrow)',
    'equipment': 'equipment name must be 1–100 characters',
}

def friendly_error(exc):
    """Turn validation/parsing exceptions into a short user-facing reason."""
    if isinstance(exc, ValidationError):
        reasons = []
        for err in exc.errors():
            field = err['loc'][0] if err['loc'] else None
            if err['type'] == 'extra_forbidden':
                reason = 'the language model returned an unexpected field'
            else:
                reason = FIELD_MESSAGES.get(field, 'the request has an invalid value')
            if reason not in reasons:
                reasons.append(reason)
        return '; '.join(reasons)
    if isinstance(exc, json.JSONDecodeError):
        return 'the language model returned output that could not be read'
    return str(exc).rstrip('.')

# ---- Conversation phrasing -------------------------------------------------
# Short control phrases are matched exactly (after normalising case/punctuation),
# so "yes, but make it 10 days" still goes to the NLU as a correction.
CONFIRM_PHRASES = {
    'confirm', 'confirm it', 'please confirm', 'confirm please', 'yes', 'yes confirm', 'yes please',
    'y', 'yep', 'yeah', 'sure', 'ok', 'okay', 'ok confirm', 'okay confirm', 'go ahead', 'yes go ahead',
    'book it', 'book it please', 'please book it', 'ok book it', 'yes book it', 'reserve it',
    'yes reserve it', 'please reserve it', 'do it', 'sounds good', 'that works', 'perfect',
}
CANCEL_PHRASES = {
    'cancel', 'cancel it', 'no', 'n', 'nope', 'no thanks', 'no thank you', 'never mind', 'nevermind',
    "don't book it", 'dont book it', 'do not book it', 'stop', 'not now',
}
RESET_PHRASES = {'reset', 'start over', 'start again', 'new request', 'clear'}
GREETING_PHRASES = {'hi', 'hello', 'hey', 'hi there', 'hello there', 'good morning', 'good afternoon', 'good evening'}
THANKS_PHRASES = {'thanks', 'thank you', 'thanks a lot', 'thank you so much', 'thx', 'ty', 'great thanks',
                  'ok thanks', 'okay thanks', 'cool thanks', 'thanks bye', 'bye', 'goodbye'}
HELP_RE = re.compile(r"\b(help|what can you do|how does this work|what (equipment|items|stock)|"
                     r"what do you (have|stock|offer)|which (equipment|items)|list|inventory|catalog(ue)?|options)\b")
SLOT_QUESTIONS = {
    'equipment': 'which equipment you need (wheelchair, walker, hospital bed or crutches)',
    'start_date': 'the start date (for example 2026-12-20, today or tomorrow)',
    'duration_days': 'how many days you need it (1–90)',
}

def normalize_command(text):
    return ' '.join(re.sub(r"[^\w\s']", ' ', text.lower()).split())

def fmt_day(value):
    day = date.fromisoformat(value) if isinstance(value, str) else value
    return f"{day:%a} {day.day} {day:%b %Y}"

def describe_period(start_date, end_date):
    days = (date.fromisoformat(end_date) - date.fromisoformat(start_date)).days
    return f"{fmt_day(start_date)} → {fmt_day(end_date)} (return date {end_date}, {days} day{'s' if days != 1 else ''})"

def item_name(equipment_id):
    return next(x['name'] for x in INVENTORY if x['equipment_id'] == equipment_id)

def search_equipment_mentions(command):
    """True if the message names any inventory item or category (so it is a request, not a help question)."""
    said = f" {normalize_name(command)} "
    return any(f" {normalize_name(x[key])} " in said for x in INVENTORY for key in ('name', 'category'))

def catalogue_text():
    groups = {}
    for item in INVENTORY:
        groups.setdefault(item['category'], []).append(item['name'])
    lines = [f"- **{category}**: {', '.join(names)}" for category, names in groups.items()]
    return 'I can check stock and simulate loans for:\n\n' + '\n'.join(lines) + '\n'

ANOTHER_DATE_RE = re.compile(r"\b(another|different|other|new|later|earlier)\s+(date|dates|day|days|time|period)\b|\bchange (the )?(date|dates)\b")

NUMBER_WORDS = dict(one=1, two=2, three=3, four=4, five=5, six=6, seven=7, eight=8, nine=9, ten=10)
QUANTITY_RE = re.compile(r"\b(\d+|one|two|three|four|five|six|seven|eight|nine|ten)\s+(?:numbers?|units?|pieces?|pcs|items?|copies|quantit(?:y|ies)|of them|of these)\b"
                         r"|\b(?:x\s?|qty\s*:?\s*|quantity\s*(?:of|:|=)?\s*)(\d+)\b", re.I)
RECAP_RE = re.compile(r"\b(booked|reserved|reservation|booking|reference)\b")

HOW_TO_ASK = "Tell me the item, the start date and how many days you need it, e.g. \"foldable walker from tomorrow for 5 days\"."

class MedLoan:
    def __init__(self, generate, reader=react_read):
        self.generate = generate
        self.reader = reader
        self.service = InventoryService()
        self.history = []
        self.slots = dict(equipment=None, start_date=None, duration_days=None)
        self.pending = None
        self.last_reservation = None
        self.trace = []
        self.last_observations = {}

    def reply(self, text):
        try:
            note = ''
            match = QUANTITY_RE.search(text)
            if match:
                raw = match.group(1) or match.group(2)
                quantity = NUMBER_WORDS.get(raw.lower(), int(raw) if raw.isdigit() else 1) if raw else 1
                text = ' '.join(QUANTITY_RE.sub(' ', text).split())  # a quantity must not be read as a duration
                if quantity > 1:
                    note = (f" Note: I can reserve only one unit per request, so I can't book {quantity} at once. "
                            "Make a separate request for each unit.")
            answer = 'Okay.' if match and not text.strip() else self._handle(text.strip())
            answer += note
        except (ValueError, TypeError, RuntimeError) as exc:
            self.pending = None
            self.trace.append(dict(execution_mode='turn_error', error=str(exc)))  # full detail kept for debugging
            answer = 'Unable to process the request: '+friendly_error(exc)+'. Please restate the equipment, date and duration.'
        self.history.extend([{'role':'user','content':text}, {'role':'assistant','content':answer}])
        self.history = self.history[-12:]
        return answer

    def _handle(self, text):
        if not text or len(text) > 500:
            raise ValueError('Enter a message of 1–500 characters')
        command = normalize_command(text)
        if command in CONFIRM_PHRASES:
            if self.pending is None:
                return "No pending reservation to confirm yet. " + HOW_TO_ASK
            pending = self.pending
            self.pending = None  # Consume confirmation once, even if stock changed.
            result = self.service.reserve(**pending)
            if result['status'] == 'success':
                r = result['reservation']
                self.last_reservation = r
                return (f"Reservation confirmed: {item_name(r['equipment_id']).capitalize()}, "
                        f"{describe_period(r['start_date'], r['end_date'])}. Reference {r['reservation_id']}. "
                        "This is a simulated booking; no real equipment is reserved. Anything else I can check?")
            return "Sorry, that item is no longer available for those dates, so nothing was booked. Try other dates or an alternative."
        if command in CANCEL_PHRASES:
            if self.pending is None:
                return "There's no pending reservation to cancel. " + HOW_TO_ASK
            name = item_name(self.pending['equipment_id'])
            self.pending = None
            return f"Okay, I won't reserve the {name}. Pending reservation canceled. You can change the dates or ask for another item."
        if command in RESET_PHRASES:
            self.slots = dict(equipment=None, start_date=None, duration_days=None)
            self.pending = None
            self.history = []
            self.last_observations = {}
            return 'Request cleared. Existing reservations are unchanged. ' + HOW_TO_ASK
        if command in GREETING_PHRASES:
            return 'Hello! I can check medical equipment loan availability. ' + HOW_TO_ASK
        if command in THANKS_PHRASES:
            return "You're welcome! Let me know if you need another item or different dates."
        if RECAP_RE.search(command) and not search_equipment_mentions(command) and ('?' in text or 'reference' in command):
            if self.last_reservation is None:
                return "You haven't made a reservation in this session yet. " + HOW_TO_ASK
            r = self.last_reservation
            return (f"Your reservation: one {item_name(r['equipment_id'])}, {describe_period(r['start_date'], r['end_date'])}. "
                    f"Reference {r['reservation_id']}. This is a simulated booking.")
        if HELP_RE.search(command) and not search_equipment_mentions(command) and not re.search(r'\d', command):
            return catalogue_text() + '\n' + HOW_TO_ASK
        try:
            update = extract_update(self.generate, text, self.slots).model_dump(mode='json', exclude_none=True)
        except (json.JSONDecodeError, ModelOutputError) as exc:
            # Unreadable model output means "not understood": change nothing and keep any open offer.
            self.trace.append(dict(execution_mode='nlu_unreadable', error=str(exc)))
            update = {}
        # "another date": forget the old start date (keep the item and duration) and ask for a new one.
        if ANOTHER_DATE_RE.search(command) and 'start_date' not in update and (self.slots['equipment'] or 'equipment' in update):
            update['start_date'] = None
        if not update:
            if self.pending is not None:  # keep the offer open rather than silently dropping it
                return (f"Sorry, I didn't catch that. Reply yes to reserve the {item_name(self.pending['equipment_id'])}, "
                        "no to cancel, or tell me what to change.")
            return "Sorry, I didn't catch an equipment name, date or duration. " + HOW_TO_ASK
        self.pending = None  # Any change to the request must receive a fresh confirmation.
        candidate = dict(self.slots)
        candidate.update(update)
        if candidate['start_date'] and date.fromisoformat(candidate['start_date']) < REFERENCE_DATE:
            raise ValueError('Start date cannot be in the past')
        self.slots = candidate
        self.last_observations = {}
        missing = [key for key, value in self.slots.items() if value is None]
        # Expanded: missing = []; loop through slots.items(), append keys with None values.
        if missing:
            known = []
            if self.slots['equipment']:
                known.append(self.slots['equipment'])
            if self.slots['start_date']:
                known.append('from ' + fmt_day(self.slots['start_date']))
            if self.slots['duration_days']:
                known.append(f"for {self.slots['duration_days']} days")
            asks = [SLOT_QUESTIONS[key] for key in missing]
            ask = asks[0] if len(asks) == 1 else ', '.join(asks[:-1]) + ' and ' + asks[-1]
            prefix = f"Got it: {' '.join(known)}. " if known else ''
            return f"{prefix}To check stock, please provide {ask}."
        slots = ToolArgs.model_validate(self.slots).model_dump(mode='json')
        observations, trace = self.reader(self.generate, self.service, slots, self.history)
        self.trace.extend(trace)
        self.last_observations = observations
        result = observations['check_availability']
        if result['status'] == 'not_found':
            categories = sorted({x['category'] for x in INVENTORY})
            return (f"Sorry, \"{slots['equipment']}\" was not found in the loan inventory. "
                    f"We stock: {', '.join(categories)}. Which of these do you need?")
        period = describe_period(result['start_date'], result['end_date_exclusive'])
        items = result['items']
        available = [x for x in items if x['available_quantity'] > 0]
        if not available:
            alternatives = observations.get('find_alternatives', {}).get('items', [])
            if not alternatives:
                return (f"Unavailable: no {slots['equipment']} is free for {period}, and nothing else in that "
                        "category is either. Try different dates or a shorter loan.")
            options = ', '.join(f"{x['name']}: {x['available_quantity']}" for x in alternatives)
            return (f"Unavailable: the {slots['equipment']} is fully booked for {period}. "
                    f"Available alternatives in the same category: {options}. "
                    "These are stock options, not medical recommendations. Type a name to choose one, or change the dates.")
        summary = ', '.join(f"{x['name']}: {x['available_quantity']}" for x in available)
        if len(items) == 1 and len(available) == 1:
            self.pending = dict(equipment_id=available[0]['equipment_id'], start_date=slots['start_date'], duration_days=slots['duration_days'])
            return (f"Good news! Available for {period}: {summary} in stock. "
                    "Shall I reserve one for you? Reply yes to confirm or no to cancel.")
        return f"For {period}, these are available: {summary}. Which one would you like? Just type its name."

    def scratchpad(self):
        return dict(slots=copy.deepcopy(self.slots), pending=copy.deepcopy(self.pending), observations=copy.deepcopy(self.last_observations))

# ---- Model loading -------------------------------------------------------
# Loaded lazily on first use so the dialogue logic above can be imported and
# unit-tested without torch, a GPU or a model download.
GPU_MODEL_ID = 'Qwen/Qwen3-4B-Instruct-2507'
CPU_MODEL_ID = 'Qwen/Qwen2.5-1.5B-Instruct'
MODEL_ID = None
tokenizer = None
model = None

def load_model():
    """Load the Qwen tokenizer/model once and return the run configuration."""
    global MODEL_ID, tokenizer, model
    import torch, transformers, pydantic
    from transformers import AutoTokenizer, AutoModelForCausalLM
    gpu = torch.cuda.is_available()
    if model is None:
        MODEL_ID = GPU_MODEL_ID if gpu else CPU_MODEL_ID
        dtype = torch.float16 if gpu else torch.float32
        tokenizer = AutoTokenizer.from_pretrained(MODEL_ID)
        model = AutoModelForCausalLM.from_pretrained(MODEL_ID, torch_dtype=dtype, device_map='auto')
        model.eval()
    config = dict(model=MODEL_ID, dtype=str(model.dtype), quantization='none', batch_size=1,
                  python=platform.python_version(), torch=torch.__version__, transformers=transformers.__version__,
                  pydantic=pydantic.__version__, device=str(model.device), gpu=torch.cuda.get_device_name(0) if gpu else None)
    print(config)
    return config

def generate(messages, tools=None):
    import torch
    if model is None:
        load_model()
    prompt = tokenizer.apply_chat_template(messages, tools=tools, tokenize=False, add_generation_prompt=True)
    inputs = tokenizer(prompt, return_tensors='pt', add_special_tokens=False).to(model.device)
    with torch.inference_mode():
        output = model.generate(**inputs, max_new_tokens=256, do_sample=False, pad_token_id=tokenizer.eos_token_id)
    new_tokens = output[0, inputs['input_ids'].shape[1]:]
    # Preserve tool-call delimiters; remove only end-of-message markers.
    text = tokenizer.decode(new_tokens, skip_special_tokens=False)
    for marker in ('<|im_end|>', '<|endoftext|>'):
        text = text.replace(marker, '')
    return text.strip()