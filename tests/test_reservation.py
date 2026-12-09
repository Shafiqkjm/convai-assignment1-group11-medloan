"""Additional model-free tests for MedLoan (run: python -m unittest discover -s tests -v).

A stub replaces the Qwen model so these run without torch, a GPU or a download.
"""
import json, os, re, sys, unittest
from datetime import timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import medloan_core as core
from medloan_core import MedLoan, InventoryService, ToolArgs, REFERENCE_DATE, INVENTORY

D = str(REFERENCE_DATE + timedelta(days=3))   # seeded electric wheelchair is booked D .. D+7
TOMORROW = str(REFERENCE_DATE + timedelta(days=1))


def stub_generate(messages, tools=None):
    """Return the first inventory name/category found in the text, plus any ISO date and 'N days'."""
    if tools:
        return ''  # no native tool call -> deterministic fallback runs
    text = messages[-1]['content'].lower()
    names = sorted({x[k] for x in INVENTORY for k in ('name', 'category')}, key=len, reverse=True)
    found = next((n for n in names if n in text), None)
    date_m = re.search(r'\d{4}-\d{2}-\d{2}', text)
    days_m = re.search(r'(-?\d+)\s+days?', text)
    return json.dumps(dict(equipment=found, start_date=date_m.group(0) if date_m else None,
                           duration_days=int(days_m.group(1)) if days_m else None))


def agent():
    return MedLoan(stub_generate)


class ConversationControlTests(unittest.TestCase):
    def test_greeting(self):
        self.assertIn('Hello', agent().reply('hi'))

    def test_thanks(self):
        self.assertIn("welcome", agent().reply('thank you').lower())

    def test_catalogue_question_lists_all_categories(self):
        reply = agent().reply('what do you have?')
        for category in ('wheelchair', 'walker', 'hospital bed', 'crutches'):
            self.assertIn(category, reply)

    def test_reset_clears_slots_and_pending_but_keeps_reservations(self):
        a = agent()
        a.reply(f'Lightweight wheelchair from {D} for 7 days')
        a.reply('confirm')
        a.reply(f'Foldable walker from {D} for 3 days')
        self.assertIn('cleared', a.reply('start over').lower())
        self.assertEqual(a.slots, dict(equipment=None, start_date=None, duration_days=None))
        self.assertIsNone(a.pending)
        self.assertEqual(len(a.service.reservations), 2)  # seed + the confirmed booking

    def test_cancel_then_confirm_does_not_book(self):
        a = agent()
        a.reply(f'Foldable walker from {D} for 5 days')
        self.assertIn('canceled', a.reply('no thanks').lower())
        self.assertIn('No pending', a.reply('yes'))
        self.assertEqual(len(a.service.reservations), 1)

    def test_cancel_with_nothing_pending(self):
        self.assertIn("no pending", agent().reply('cancel').lower())

    def test_confirmation_is_case_and_punctuation_insensitive(self):
        a = agent()
        a.reply(f'Foldable walker from {D} for 5 days')
        self.assertIn('confirmed', a.reply('  YES!!  '))


class SlotFillingTests(unittest.TestCase):
    def test_equipment_only_asks_for_date_and_duration(self):
        reply = agent().reply('I need a walker')
        self.assertIn('start date', reply)
        self.assertIn('how many days', reply)

    def test_date_and_duration_only_asks_for_equipment(self):
        reply = agent().reply(f'{D} for 4 days')
        self.assertIn('equipment', reply)

    def test_tomorrow_keyword_resolves_start_date(self):
        a = agent()
        a.reply('crutches from tomorrow for 2 days')
        self.assertEqual(a.slots['start_date'], TOMORROW)

    def test_until_weekday_sets_duration(self):
        a = agent()
        a.reply('standard walker from tomorrow until Monday')
        start = REFERENCE_DATE + timedelta(days=1)
        expected = (0 - start.weekday()) % 7 or 7
        self.assertEqual(a.slots['duration_days'], expected)

    def test_switching_item_keeps_dates(self):
        a = agent()
        a.reply(f'Foldable walker from {D} for 5 days')
        reply = a.reply('crutches instead')
        self.assertEqual(a.slots['equipment'], 'adjustable crutches')  # single-item category -> full name
        self.assertEqual(a.slots['start_date'], D)
        self.assertEqual(a.slots['duration_days'], 5)
        self.assertIn('adjustable crutches', reply)

    def test_choosing_alternative_by_exact_name_keeps_dates(self):
        a = agent()
        a.reply(f'Electric wheelchair from {D} for 7 days')
        reply = a.reply('lightweight wheelchair')
        self.assertEqual(a.slots['start_date'], D)
        self.assertEqual(a.slots['duration_days'], 7)
        self.assertIn('lightweight wheelchair: 2', reply)

    def test_equipment_id_resolves_to_item(self):
        a = agent()
        a.reply(f'eq005 from {D} for 3 days')
        self.assertEqual(a.slots['equipment'], 'foldable walker')


class AvailabilityTests(unittest.TestCase):
    def test_category_request_lists_every_item_in_category(self):
        reply = agent().reply(f'wheelchair from {D} for 2 days')
        for name in ('standard wheelchair', 'lightweight wheelchair'):
            self.assertIn(name, reply)

    def test_two_bookings_of_single_unit_second_is_refused(self):
        a = agent()
        a.reply(f'electric hospital bed from {D} for 3 days')
        a.reply('confirm')
        reply = a.reply(f'electric hospital bed from {D} for 3 days')
        self.assertIn('Unavailable', reply)
        self.assertIn('manual hospital bed', reply)

    def test_back_to_back_booking_is_allowed(self):
        svc = InventoryService()
        self.assertEqual(svc.reserve('EQ007', D, 3)['status'], 'success')
        next_start = str(REFERENCE_DATE + timedelta(days=6))
        self.assertEqual(svc.check_availability('EQ007', next_start, 2)['status'], 'available')

    def test_stock_exhausted_by_repeated_reservations(self):
        svc = InventoryService()
        for _ in range(2):  # EQ002 has total_quantity 2
            self.assertEqual(svc.reserve('EQ002', D, 2)['status'], 'success')
        self.assertEqual(svc.reserve('EQ002', D, 2)['status'], 'failed')

    def test_confirm_fails_if_stock_taken_in_meantime(self):
        a = agent()
        a.reply(f'electric hospital bed from {D} for 3 days')
        a.service.reserve('EQ007', D, 3)           # someone else books it first
        self.assertIn('no longer available', a.reply('confirm'))
        self.assertEqual(len([r for r in a.service.reservations if r['equipment_id'] == 'EQ007']), 1)

    def test_loan_period_boundaries(self):
        core.loan_period(D, 1)
        core.loan_period(D, 90)
        with self.assertRaises(ValueError):
            core.loan_period(D, 91)

    def test_no_alternatives_message(self):
        svc = InventoryService()
        svc.reserve('EQ008', D, 3)
        for _ in range(4):
            svc.reserve('EQ008', D, 3)
        result = svc.find_alternatives('adjustable crutches', D, 3)
        self.assertEqual(result['status'], 'no_alternatives')


class ValidationTests(unittest.TestCase):
    def test_tool_args_reject_unknown_field(self):
        with self.assertRaises(Exception):
            ToolArgs.model_validate(dict(equipment='walker', start_date=D, duration_days=3, quantity=5))

    def test_tool_args_reject_string_duration(self):
        with self.assertRaises(Exception):
            ToolArgs.model_validate(dict(equipment='walker', start_date=D, duration_days='3'))

    def test_parse_calls_accepts_valid_and_rejects_malformed(self):
        ok = '<tool_call>{"name": "check_availability", "arguments": {"equipment": "walker"}}</tool_call>'
        self.assertEqual(core.parse_calls(ok)[0]['name'], 'check_availability')
        with self.assertRaises(ValueError):
            core.parse_calls('<tool_call>{"name": "x"}</tool_call>')
        with self.assertRaises(ValueError):
            core.parse_calls('<tool_call>{"name": "x", "arguments": {}}')

    def test_unauthorized_tool_falls_back_and_never_reserves(self):
        def gen(messages, tools=None):
            if tools:
                return '<tool_call>{"name": "reserve", "arguments": {"equipment_id": "EQ001"}}</tool_call>'
            return stub_generate(messages)
        a = MedLoan(gen)
        reply = a.reply(f'Standard wheelchair from {D} for 3 days')
        self.assertIn('standard wheelchair: 3', reply)
        self.assertEqual(len(a.service.reservations), 1)  # nothing written
        self.assertTrue(any(t.get('execution_mode') == 'agent_error' for t in a.trace))

    def test_model_returning_non_object_is_not_understood(self):
        a = MedLoan(lambda m, tools=None: '[1, 2, 3]')
        self.assertIn("didn't catch", a.reply('blah'))

    def test_fenced_json_is_accepted(self):
        a = MedLoan(lambda m, tools=None: '```json\n{"equipment": "walker", "start_date": null, "duration_days": null}\n```')
        a.reply('I need a walker')
        self.assertEqual(a.slots['equipment'], 'walker')

    def test_empty_message_rejected(self):
        self.assertIn('Unable to process', agent().reply('   '))

    def test_long_message_rejected(self):
        self.assertIn('Unable to process', agent().reply('a' * 501))


if __name__ == '__main__':
    unittest.main()
