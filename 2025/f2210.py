"""Form 2210 using the 2025 form layout for calendar-year Form 1040 filers, regular method.

https://www.irs.gov/instructions/i2210
https://www.irs.gov/payments/quarterly-interest-rates
"""

from collections import defaultdict
from datetime import date
from decimal import Decimal

from form import FilingStatus, Form


# Inclusive ends of rate periods. Only IRS-published rates are used.
RATES = (
    (date(2025, 12, 31), Decimal('.07')),
    (date(2026, 3, 31), Decimal('.07')),
    (date(2026, 6, 30), Decimal('.06')),
    (date(2026, 12, 31), Decimal('.07')),
    (date(2027, 3, 31), Decimal('.08')),
)
ZERO = Decimal(0)


def installment_dates(year):
    return (date(year, 4, 15), date(year, 6, 15), date(year, 9, 15), date(year + 1, 1, 15))


def timely_dates(year):
    nominal = installment_dates(year)
    if year == 2025:  # June 15 fell on a Sunday.
        return nominal[0], date(2025, 6, 16), *nominal[2:]
    if year == 2027:  # January 15 fell on a Saturday, followed by MLK Day.
        return *nominal[:3], date(2028, 1, 18)
    return nominal


def money(value):
    amount = Decimal(str(value))
    if not amount.is_finite() or amount < 0:
        raise ValueError('Form 2210 payment and prior-year tax amounts must be finite and nonnegative.')
    return amount


def payment_dates(rows):
    """Accept (date or ISO date string, amount) pairs without early rounding."""
    payments = []
    for day, amount in rows:
        day = date.fromisoformat(day) if isinstance(day, str) else day
        if type(day) is not date:
            raise ValueError('Form 2210 payments require a date or an ISO date string.')
        payments.append((day, money(amount)))
    return payments


def equal_installments(total, disable_rounding):
    """Keep installments additive even when the annual figure is not divisible by four."""
    cumulative = [total * i / 4 for i in range(5)]
    if not disable_rounding:
        cumulative = [round(amount) for amount in cumulative]
    return [b - a for a, b in zip(cumulative, cumulative[1:])]


def regular_penalty(year, installments, payments):
    """Accrue simple daily charges on the net unpaid installments.

    Paying oldest shortfalls first yields the same daily outstanding balance
    as the worksheet because every open installment uses the same daily rate.
    """
    due_dates = installment_dates(year)
    return_due = date(year + 1, 4, 15)
    changes = defaultdict(Decimal)
    for day, amount in zip(due_dates, installments):
        changes[day] += amount
    for day, amount in payments:
        if day <= return_due:
            changes[day] -= amount
    for end, _ in RATES:
        if due_dates[0] < end <= return_due:
            changes[end] += ZERO
    changes[return_due] += ZERO

    balance = penalty = ZERO
    complete = True
    previous = due_dates[0]
    for day, change in sorted(changes.items()):
        if day > previous and balance > 0:
            rate = next((rate for end, rate in RATES if day <= end), None)
            if rate is None:
                complete = False
            else:
                days_in_year = (date(day.year + 1, 1, 1) - date(day.year, 1, 1)).days
                penalty += balance * rate * (day - previous).days / days_in_year
        balance += change
        previous = day
    return penalty.quantize(Decimal(".01")), complete


class F2210(Form):
    def __init__(self, inputs, federal, dated_estimates=None):
        super().__init__(inputs)
        self.addForm(self)

        actual_withholding = inputs.get('withholding_payments_dated')
        year = inputs.get('tax_year', 2025)
        due_dates = installment_dates(year)
        timely = timely_dates(year)
        if dated_estimates is None and 'estimated_payments_dated' in inputs:
            dated_estimates = payment_dates(inputs['estimated_payments_dated'])
        if dated_estimates is not None and 'estimated_payments' in inputs:
            totals = self.period_amounts(inputs['estimated_payments'], 'Estimated payments')
            self.check_total(sum(totals), sum(amount for _, amount in dated_estimates), 'Estimated payments')

        self['1'] = federal['22']
        if '2' not in self:
            self['2'] = federal.rowsum(['s2_(4|8|9|11|12|14|15|16|17[acdefghijlz]|19)'])
        if '3' not in self:
            self['3'] = -sum(federal[line] for line in ('27a', '28', '29', '30', 's3_9', 's3_12', 's3_13b'))
        self['4'] = self['1'] + self['2'] - abs(self['3'])
        self['5'] = max(ZERO, Decimal(str(self['4']))) * Decimal('.90')
        self['6'] = federal.rowsum(['25d', 's3_11'])
        self['7'] = self['4'] - self['6']
        if 'safe_harbor_tax' in inputs:
            self['8'] = money(inputs['safe_harbor_tax'])
        elif 'prior_year_tax' in inputs:
            threshold = 75000 if inputs.get('status') == FilingStatus.SEPARATE else 150000
            prior_tax = money(inputs['prior_year_tax'])
            if prior_tax and 'prior_year_agi' not in inputs:
                raise ValueError('Enter prior_year_agi with prior_year_tax, or supply safe_harbor_tax.')
            higher_income = Decimal(str(inputs.get('prior_year_agi', 0))) > threshold
            self['8'] = prior_tax * Decimal('1.10') if higher_income else prior_tax
        exempt = self['7'] < 1000
        self['9'] = 0 if exempt else (min(self['5'], self['8']) if '8' in self else self['5'])

        # Actual withholding can differ from the default 25% deemed paid on each date.
        by_period = inputs.get('withholding_by_period')
        rounding = self.disable_rounding
        if actual_withholding is not None:
            if by_period is not None:
                raise ValueError('Supply either dated or by-period withholding, not both.')
            withholding = payment_dates(actual_withholding)
            self.check_total(sum(amount for _, amount in withholding), self['6'], 'Dated withholding')
            self.props['Form 2210 box D'] = True
        elif by_period is not None:
            values = self.period_amounts(by_period, 'Withholding')
            # The older input supplies Form 1040 line 25a only. Spread other withholding credits evenly.
            self.check_total(sum(values), inputs.get('withholding', federal['25a']),
                             'By-period withholding')
            extra = equal_installments(Decimal(str(self['6'] - federal['25a'])), rounding)
            withholding = [(day, value + supplement)
                           for day, value, supplement in zip(due_dates, values, extra)]
        else:
            withholding = list(zip(due_dates, equal_installments(Decimal(str(self['6'])), rounding)))

        if dated_estimates is not None:
            # Payments during a weekend or holiday grace period count on the nominal date.
            estimates = [(next((due for due, limit in zip(due_dates, timely)
                                if due < day <= limit), day), amount)
                         for day, amount in dated_estimates]
        else:
            estimates = list(zip(due_dates, self.period_amounts(inputs.get('estimated_payments', ()), 'Estimated payments')))
        balance_payments = payment_dates(inputs.get('balance_due_payments', ()))
        payments = withholding + estimates + balance_payments
        installments = equal_installments(Decimal(str(self['9'])), rounding)

        overpayment = underpayment = ZERO
        previous = date.min
        rows = []
        for letter, due, deadline, installment in zip('abcd', due_dates, timely, installments):
            self['10' + letter] = installment
            withheld = sum(amount for day, amount in withholding if previous < day <= due)
            estimated = sum(amount for day, amount in estimates + balance_payments if previous < day <= due)
            received = withheld + estimated
            self['11' + letter] = received
            self['12' + letter] = overpayment or None
            self['13' + letter] = available = received + overpayment
            self['14' + letter] = underpayment or None
            self['15' + letter] = remaining = max(ZERO, available - underpayment)
            self['16' + letter] = older_unpaid = max(ZERO, underpayment - available)
            shortfall = max(ZERO, installment - remaining)
            overpayment = max(ZERO, remaining - installment)
            underpayment = older_unpaid + shortfall
            self['17' + letter] = shortfall or None
            self['18' + letter] = overpayment or None
            self.comment['17' + letter] = f'Underpayment through {due}'
            rows.append(dict(due=deadline.isoformat(), required=installment, withholding=withheld,
                             estimated=estimated, shortfall=shortfall, outstanding=underpayment))
            previous = due

        self.must_file = any(self['17' + letter] for letter in 'abcd') or actual_withholding is not None or by_period is not None
        penalty, complete = regular_penalty(year, installments, payments)
        if complete:
            self['19'] = penalty
            self.comment['19'] = 'Estimated tax penalty (regular method)'
        self.worksheet = dict(rows=rows, required=self['9'], penalty=penalty, complete=complete,
                              exempt=exempt, prior_year_used='8' in self,
                              rates_through=RATES[-1][0].isoformat())
        if '8' not in self:
            self.comment['9'] = 'Required annual payment using current-year tax only; prior-year amount not supplied'
        if dated_estimates is None or by_period is not None:
            self.comment['11a'] = 'Period totals without exact dates are treated as paid on installment due dates'

    @staticmethod
    def period_amounts(values, label):
        if not values:
            return [ZERO] * 4
        if len(values) != 4:
            raise ValueError(f'{label} must contain four installment totals.')
        return [money(value) for value in values]

    @staticmethod
    def check_total(actual, expected, label):
        if abs(Decimal(str(actual)) - Decimal(str(expected))) >= Decimal('.01'):
            raise ValueError(f'{label} totals disagree: {actual} versus {expected}.')

    def title(self):
        return 'Form 2210'
