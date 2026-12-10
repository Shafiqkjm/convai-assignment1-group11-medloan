"""Tests for start offsets ("after 4 days"), durations in weeks/words and quantities.

run: python -m unittest discover -s tests -v
"""
import json, os, re, sys, unittest
from datetime import timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import medloan_core as core
from medloan_core import MedLoan, REFERENCE_DATE


# small model mistake we saw in the UI: it puts the last number in the message into duration_days
def bad_model(messages, tools=None):
    if tools:
        return ''
    numbers = re.findall(r'\d+', messages[-1]['content'])
    duration = int(numbers[-1]) if numbers else None
    return json.dumps(dict(equipment=None, start_date=None, duration_days=duration))


def empty_model(messages, tools=None):
    if tools:
        return ''
    return json.dumps(dict(equipment=None, start_date=None, duration_days=None))


def day(n):
    return str(REFERENCE_DATE + timedelta(days=n))


class StartOffsetTests(unittest.TestCase):
    def test_ui_example_after_4_days_with_3_quantities(self):
        a = MedLoan(bad_model)
        reply = a.reply('i want to book eq005 after 4 days with 3 quantities')
        self.assertEqual(a.slots['equipment'], 'foldable walker')
        self.assertEqual(a.slots['start_date'], day(4))
        self.assertIsNone(a.slots['duration_days'])
        self.assertIn('only one unit', reply)
        self.assertIn('how many days', reply)

    def test_offset_phrases(self):
        self.assertEqual(core.start_offset('in 2 days'), 2)
        self.assertEqual(core.start_offset('after a week'), 7)
        self.assertEqual(core.start_offset('5 days from now'), 5)
        self.assertEqual(core.start_offset('in two weeks'), 14)
        self.assertIsNone(core.start_offset('for 5 days'))

    def test_offset_and_duration_together(self):
        a = MedLoan(bad_model)
        a.reply('standard walker after 3 days for 5 days')
        self.assertEqual(a.slots['start_date'], day(3))
        self.assertEqual(a.slots['duration_days'], 5)


class TypedDateTests(unittest.TestCase):
    def test_date_kept_when_model_misses_it(self):
        a = MedLoan(empty_model)
        reply = a.reply(f'foldable walker from {day(3)} for 5 days')
        self.assertEqual(a.slots['start_date'], day(3))
        self.assertIn('foldable walker: 2', reply)

    def test_unquoted_date_from_model(self):
        def unquoted(messages, tools=None):
            return '' if tools else f'{{"equipment":"wheelchair","start_date":{day(3)},"duration_days":7}}'
        a = MedLoan(unquoted)
        self.assertIn('standard wheelchair: 3', a.reply(f'wheelchair from {day(3)} for 7 days'))

    def test_end_date_two_dates_and_bad_date_are_not_start(self):
        for text in [f'until {day(5)}', f'from {day(3)} to {day(5)}', f'{day(3)} or {day(5)}', 'from 2026-02-31']:
            self.assertIsNone(core.typed_start_date(text), text)

    def test_past_date_still_refused(self):
        a = MedLoan(empty_model)
        self.assertIn('past', a.reply(f'crutches from {day(-5)} for 3 days'))
        self.assertIsNone(a.pending)


class DurationTests(unittest.TestCase):
    def test_weeks_and_words(self):
        cases = [('standard walker from tomorrow for 2 weeks', 14),
                 ('standard walker from tomorrow for a week', 7),
                 ('standard walker from tomorrow for seven days', 7)]
        for text, expected in cases:
            a = MedLoan(empty_model)
            a.reply(text)
            self.assertEqual(a.slots['duration_days'], expected, text)

    def test_units_not_taken_as_duration(self):
        a = MedLoan(bad_model)
        a.slots.update(equipment='standard walker', start_date=day(3))
        a.reply('2 units please')
        self.assertIsNone(a.slots['duration_days'])

    def test_only_number_reply_is_duration(self):
        a = MedLoan(bad_model)
        a.slots.update(equipment='standard walker', start_date=day(3))
        a.reply('6')
        self.assertEqual(a.slots['duration_days'], 6)

    def test_date_is_not_duration(self):
        self.assertEqual(core.stated_durations('from ' + day(3) + ' please'), [])


class QuantityTests(unittest.TestCase):
    def test_quantity_phrases_get_note(self):
        for text in ['3 quantities', 'quantity: 2', 'two units', 'qty 4', '2 Quantities']:
            self.assertIn('only one unit', MedLoan(bad_model).reply(text), text)

    def test_one_unit_no_note(self):
        self.assertNotIn('only one unit', MedLoan(bad_model).reply('1 unit of crutches'))


if __name__ == '__main__':
    unittest.main()
