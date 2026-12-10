"""Model-free tests for MedLoan (run: python -m unittest discover -s tests -v).

A stub replaces the Qwen model: it returns a JSON slot update whose equipment field is the
first inventory category/name mentioned, plus any ISO date and "N days" in the text. Dates and durations come from the regex rules in
extract_update, and react_read falls back to deterministic tool calls when the stub returns
no tool calls. So these tests exercise the backend, validation and dialogue logic, not model quality.
"""
import json, os, re, sys, unittest
from datetime import timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import medloan_core as core
from medloan_core import MedLoan, InventoryService, loan_period, REFERENCE_DATE, INVENTORY

D = str(REFERENCE_DATE + timedelta(days=3))
D7 = str(REFERENCE_DATE + timedelta(days=10))
D10 = str(REFERENCE_DATE + timedelta(days=13))


def stub_generate(messages, tools=None):
    if tools:  # tool-calling step: emit no calls, forcing the deterministic fallback
        return ''
    text = messages[-1]['content'].lower()
    names = sorted({x[k] for x in INVENTORY for k in ('name', 'category')}, key=len, reverse=True)
    found = next((n for n in names if n in text), None)
    date_m = re.search(r'\d{4}-\d{2}-\d{2}', text)
    days_m = re.search(r'(-?\d+)\s+days?', text)
    return json.dumps(dict(equipment=found, start_date=date_m.group(0) if date_m else None,
                           duration_days=int(days_m.group(1)) if days_m else None))


class BackendTests(unittest.TestCase):
    def setUp(self):
        self.svc = InventoryService()

    def test_electric_wheelchair_unavailable_during_seeded_booking(self):
        self.assertEqual(self.svc.check_availability('electric wheelchair', D, 7)['status'], 'unavailable')

    def test_return_date_is_exclusive(self):
        item = self.svc.check_availability('electric wheelchair', D7, 1)['items'][0]
        self.assertEqual(item['available_quantity'], 1)

    def test_alternatives_same_category(self):
        names = {x['name'] for x in self.svc.find_alternatives('electric wheelchair', D, 7)['items']}
        self.assertEqual(names, {'standard wheelchair', 'lightweight wheelchair'})

    def test_reserve_reduces_stock(self):
        self.assertEqual(self.svc.reserve('EQ002', D, 7)['status'], 'success')
        self.assertEqual(self.svc.check_availability('lightweight wheelchair', D, 7)['items'][0]['available_quantity'], 1)

    def test_reserve_fails_when_no_stock(self):
        self.assertEqual(self.svc.reserve('EQ003', D, 7)['status'], 'failed')

    def test_invalid_loan_periods_rejected(self):
        for days in (-1, 0, 91):
            with self.assertRaises(ValueError):
                loan_period(D, days)
        with self.assertRaises(ValueError):
            loan_period(str(REFERENCE_DATE - timedelta(days=1)), 3)

    def test_unknown_equipment_not_found(self):
        self.assertEqual(self.svc.check_availability('oxygen cylinder', D, 3)['status'], 'not_found')

    def test_plural_and_category_matching(self):
        self.assertEqual(len(core.search_equipment('Crutches')), 1)
        self.assertEqual(len(core.search_equipment('wheelchairs')), 3)


class ScenarioTests(unittest.TestCase):
    def agent(self):
        return MedLoan(stub_generate)

    def test_s1_availability(self):
        a = self.agent()
        self.assertIn('foldable walker: 2', a.reply(f'Foldable walker from {D} for 5 days'))

    def test_s2_missing_info_keeps_context(self):
        a = self.agent()
        first = a.reply('I need a wheelchair')
        self.assertIn('provide', first.lower())
        second = a.reply(f'{D} for 7 days')
        self.assertEqual(a.slots['equipment'], 'wheelchair')
        self.assertIn('standard wheelchair: 3', second)

    def test_s3_alternatives(self):
        reply = self.agent().reply(f'Electric wheelchair from {D} for 7 days')
        self.assertIn('Unavailable', reply)
        self.assertIn('lightweight wheelchair: 2', reply)

    def test_s4_correction(self):
        a = self.agent()
        a.reply(f'Standard wheelchair from {D} for 7 days')
        reply = a.reply('change to 10 days')
        self.assertEqual(a.slots['duration_days'], 10)
        self.assertIn(D10, reply)

    def test_s5_reservation_confirmed_once(self):
        a = self.agent()
        a.reply(f'Lightweight wheelchair from {D} for 7 days')
        self.assertIn('confirmed', a.reply('confirm'))
        self.assertIn('No pending', a.reply('confirm'))
        self.assertEqual(len(a.service.reservations), 2)  # seed + one booking

    def test_correction_clears_pending_confirmation(self):
        a = self.agent()
        a.reply(f'Lightweight wheelchair from {D} for 7 days')
        self.assertIsNotNone(a.pending)
        a.reply('change to 10 days')
        self.assertEqual(a.pending['duration_days'], 10)  # old offer replaced; needs fresh confirmation
        self.assertEqual(len(a.service.reservations), 1)


class IdAndDateChangeTests(unittest.TestCase):
    def test_equipment_id_resolves_to_item_name(self):
        a = MedLoan(stub_generate)
        a.reply(f'i need eq003 from {D} for 7 days')
        self.assertEqual(a.slots['equipment'], 'electric wheelchair')

    def test_id_inside_sentence_without_model_help(self):
        a = MedLoan(lambda m, tools=None: json.dumps(dict(equipment=None, start_date=None, duration_days=None)))
        a.reply('eq003 for another date')
        self.assertEqual(a.slots['equipment'], 'electric wheelchair')

    def test_another_date_asks_for_new_start_date(self):
        a = MedLoan(stub_generate)
        a.reply(f'Standard wheelchair from {D} for 10 days')
        reply = a.reply('i need for another date')
        self.assertIsNone(a.slots['start_date'])
        self.assertEqual(a.slots['equipment'], 'standard wheelchair')
        self.assertEqual(a.slots['duration_days'], 10)
        self.assertIn('start date', reply)


class GroundingTests(unittest.TestCase):
    def test_hallucinated_equipment_does_not_overwrite_selection(self):
        # The model "invents" an item for a date-only message; the stored item must survive.
        a = MedLoan(lambda m, tools=None: json.dumps(dict(equipment='wheelchair', start_date=D, duration_days=None)))
        a.slots['equipment'] = 'electric wheelchair'
        a.reply(D)
        self.assertEqual(a.slots['equipment'], 'electric wheelchair')

    def test_eq003_flow_reports_unavailable(self):
        # Model always hallucinates "wheelchair"; dates/durations come from the text.
        def gen(m, tools=None):
            text = m[-1]['content'].lower()
            d = re.search(r'\d{4}-\d{2}-\d{2}', text)
            n = re.fullmatch(r'\d+', text.strip())
            return json.dumps(dict(equipment='eq003' if 'eq003' in text else 'wheelchair',
                                   start_date=d.group(0) if d else None,
                                   duration_days=int(n.group(0)) if n else None))
        a = MedLoan(gen)
        a.reply('i need eq003')
        a.reply(D)
        self.assertEqual(a.slots['equipment'], 'electric wheelchair')
        self.assertIn('Unavailable', a.reply('5'))


class RobustnessTests(unittest.TestCase):
    def test_invented_start_date_ignored_when_message_has_no_date(self):
        a = MedLoan(lambda m, tools=None: json.dumps(dict(equipment=None, start_date=str(REFERENCE_DATE + timedelta(days=5)), duration_days=14)))
        a.slots.update(equipment='standard walker', start_date=D)
        a.reply('for 2 weeks')
        self.assertEqual(a.slots['start_date'], D)
        self.assertEqual(a.slots['duration_days'], 14)

    def test_invented_duration_ignored(self):
        a = MedLoan(lambda m, tools=None: json.dumps(dict(equipment=None, start_date=None, duration_days=30)))
        a.slots.update(equipment='standard walker', duration_days=3)
        a.reply('starting tomorrow')
        self.assertEqual(a.slots['duration_days'], 3)

    def test_extra_model_field_is_not_a_hard_error(self):
        a = MedLoan(lambda m, tools=None: json.dumps(dict(equipment=None, start_date=None, duration_days=None, answer='x')))
        self.assertIn("didn't catch", a.reply('tell me a joke please'))

    def test_typos_resolved(self):
        for typo, expected in [('need a wheel chiar', 'wheelchair'), ('a walkr please', 'walker'), ('crutchs', 'crutches')]:
            a = MedLoan(lambda m, tools=None: json.dumps(dict(equipment=None, start_date=None, duration_days=None)))
            a.reply(typo)
            found = core.search_equipment(a.slots['equipment'] or '')
            self.assertTrue(found and found[0]['category'] in (expected, 'crutches'), typo)

    def test_typo_with_qualifier_prefers_specific_item(self):
        self.assertEqual(core.fuzzy_equipment('ok standard wheel chairrr'), 'standard wheelchair')

    def test_unrelated_words_not_fuzzy_matched(self):
        self.assertIsNone(core.fuzzy_equipment('what is the weather like tomorrow'))
        self.assertIsNone(core.fuzzy_equipment('reservation reference please'))


class QuantityAndRecapTests(unittest.TestCase):
    def test_quantity_is_not_read_as_duration_and_user_is_told(self):
        a = MedLoan(stub_generate)
        a.reply(f'Standard wheelchair from {D} for 5 days')
        reply = a.reply('ok standard wheelchair - 2 numbers')
        self.assertEqual(a.slots['duration_days'], 5)
        self.assertIn('only one unit', reply)

    def test_quantity_only_message(self):
        reply = MedLoan(stub_generate).reply('2 units')
        self.assertIn('only one unit', reply)

    def test_question_about_booking_does_not_create_new_offer(self):
        a = MedLoan(stub_generate)
        a.reply(f'Standard wheelchair from {D} for 2 days')
        a.reply('yes')
        reply = a.reply('so you booked for 2 days?')
        self.assertIsNone(a.pending)
        self.assertIn('MED-', reply)
        self.assertIn('2 days', reply)
        self.assertEqual(len(a.service.reservations), 2)  # seed + one booking

    def test_recap_without_booking(self):
        self.assertIn("haven't made a reservation", MedLoan(stub_generate).reply('what is my reservation reference?'))


class NegativeTests(unittest.TestCase):
    def agent(self):
        return MedLoan(stub_generate)

    def test_negative_duration_rejected_no_booking(self):
        a = self.agent()
        reply = a.reply(f'Wheelchair from {D} for -5 days')
        self.assertIn('Unable to process', reply)
        self.assertIsNone(a.pending)
        self.assertEqual(len(a.service.reservations), 1)

    def test_confirm_without_pending(self):
        a = self.agent()
        self.assertIn('No pending', a.reply('confirm'))
        self.assertEqual(len(a.service.reservations), 1)

    def test_unknown_equipment(self):
        a = MedLoan(lambda m, tools=None: json.dumps(dict(equipment='oxygen cylinder', start_date=D, duration_days=5)))
        self.assertIn('not found', a.reply(f'Oxygen cylinder from {D} for 5 days').lower())

    def test_past_start_date_rejected(self):
        a = self.agent()
        a.generate = lambda m, tools=None: json.dumps(dict(equipment='wheelchair', start_date='2020-01-01', duration_days=3))
        self.assertIn('Unable to process', a.reply('wheelchair from 2020-01-01 for 3 days'))

    def test_overlong_input_rejected(self):
        self.assertIn('Unable to process', self.agent().reply('x' * 501))

    def test_unreadable_model_output_changes_nothing(self):
        a = MedLoan(lambda m, tools=None: 'not json')
        self.assertIn("didn't catch", a.reply('blah blah'))
        self.assertEqual(a.slots, dict(equipment=None, start_date=None, duration_days=None))


if __name__ == '__main__':
    unittest.main()
