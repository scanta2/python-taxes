from datetime import date
from decimal import Decimal
import unittest

from f1040 import F1040
from f2210 import F2210
from form import FilingStatus, Form


def federal_form(income_tax=9000, **lines):
    federal = Form({})
    federal['22'] = income_tax
    for line, amount in lines.items():
        federal[line.removeprefix('line_')] = amount
    return federal


class TestF2210(unittest.TestCase):
    def test_partial_payments_pay_earlier_installment_first(self):
        form = F2210(dict(disable_rounding=True, safe_harbor_tax=4000,
                          estimated_payments_dated=[
                              ('2025-04-30', 400), ('2025-06-10', 1600),
                              ('2025-09-15', 1000), ('2026-01-15', 1000),
                          ]), federal_form())
        self.assertEqual(form['17a'], 1000)
        self.assertEqual(form['14b'], 1000)
        self.assertEqual(form['17b'], 0)
        self.assertAlmostEqual(form['19'], 7.59)

    def test_june_weekend_and_april_rate_change(self):
        form = F2210(dict(disable_rounding=True, safe_harbor_tax=4000,
                          estimated_payments_dated=[
                              ('2025-04-15', 1000), ('2025-06-16', 1000), ('2025-09-15', 1000),
                          ]), federal_form())
        self.assertEqual(form['11b'], 1000)
        self.assertEqual(form['17b'], 0)
        self.assertEqual(form['17d'], 1000)
        self.assertAlmostEqual(form['19'], 16.85)  # 75 days at 7%, 15 at 6%

    def test_refundable_credit_and_prior_year_thresholds(self):
        federal = federal_form(line_28=1500, s3_11=100, s2_4=1000)
        form = F2210(dict(prior_year_tax=4000, prior_year_agi=75001,
                          status=FilingStatus.SEPARATE, estimated_payments_dated=[]), federal)
        self.assertEqual((form['4'], form['6'], form['8'], form['9']), (8500, 100, 4400, 4400))
        joint = F2210(dict(prior_year_tax=4000, prior_year_agi=150000,
                           status=FilingStatus.JOINT), federal)
        self.assertEqual(joint['8'], 4000)
        under_thousand = F2210({'estimated_payments_dated': []}, federal_form(1800, line_28=801))
        self.assertEqual(under_thousand['4'], 999)
        self.assertEqual(under_thousand['19'], 0)
        self.assertEqual(len(under_thousand.worksheet['rows']), 4)

    def test_date_of_actual_withholding_and_balance_payment(self):
        form = F2210(dict(disable_rounding=True, safe_harbor_tax=4000,
                          withholding_payments_dated=[('2025-12-01', 3000)],
                          balance_due_payments=[(date(2026, 2, 1), 1000)]),
                     federal_form(line_25a=3000, line_25d=3000))
        self.assertTrue(form.props['Form 2210 box D'])
        self.assertAlmostEqual(form['19'], float(Decimal(230 + 169 + 77 + 17) * 70 / 365), places=2)

    def test_1040_reports_penalty_and_reduces_refund(self):
        inputs = dict(wages=100000, wages_ss=100000, wages_medicare=100000,
                      status=FilingStatus.SINGLE, safe_harbor_tax=4000)
        tax = F1040(dict(inputs, estimated_payments_dated=[('2026-04-15', 20000)]))
        self.assertEqual(tax['26'], 20000)
        self.assertGreater(tax['38'], 0)
        self.assertEqual(tax['35a'], tax['34'] - tax['38'])
        self.assertEqual(tax.tax_due(), -tax['35a'])
        owes = F1040(dict(inputs, estimated_payments_dated=[]))
        self.assertEqual(owes['37'], owes['24'] + owes['38'])
        legacy = F1040(dict(inputs, estimated_payments=[0, 0, 0, 0]))
        self.assertEqual(legacy['38'], owes['38'])

    def test_2026_announced_rates_and_pending_april_rate(self):
        inputs = dict(tax_year=2026, disable_rounding=True, safe_harbor_tax=4000,
                      estimated_payments_dated=[
                          ('2026-04-15', 1000), ('2026-06-15', 1000), ('2026-09-15', 1000),
                      ])
        form = F2210(inputs, federal_form())
        self.assertFalse(form.worksheet['complete'])
        self.assertEqual(form.worksheet['rates_through'], '2027-03-31')
        self.assertAlmostEqual(float(form.worksheet['penalty']), 16.44)  # 75 days at 8%
        self.assertNotIn('19', form)
        paid = F2210(dict(inputs, balance_due_payments=[('2027-02-01', 1000)]), federal_form())
        self.assertTrue(paid.worksheet['complete'])
        self.assertAlmostEqual(paid['19'], 3.73)  # 17 days at 8%
        covered = F2210(dict(inputs, estimated_payments_dated=[
            ('2026-04-15', 1000), ('2026-06-15', 1000), ('2026-09-15', 1000), ('2027-01-15', 1000),
        ]), federal_form())
        self.assertTrue(covered.worksheet['complete'])
        self.assertEqual(covered['19'], 0)
        self.assertEqual(covered.worksheet['rows'][-1]['due'], '2027-01-15')
        self.assertEqual(covered.worksheet['rows'][-1]['estimated'], 1000)


if __name__ == '__main__':
    unittest.main()
