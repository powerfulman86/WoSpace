import ast
import calendar
import re
from collections import defaultdict
from datetime import date, timedelta

from dateutil.relativedelta import relativedelta

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.tools import SQL, date_utils, float_is_zero

EARNINGS_TYPES = (
    'income', 'income_other', 'expense', 'expense_depreciation', 'expense_direct_cost',
)
LEDGER_PAGE = 80
EXPORT_LIMIT = 50000
PRESETS = (
    'today', 'this_month', 'this_quarter', 'this_year',
    'last_month', 'last_quarter', 'last_year', 'custom',
)
# Which filters each report offers. `as_of` reports only use the end date.
REPORTS = {
    'balance_sheet': {'as_of': True, 'compare': True, 'preset': 'today'},
    'profit_loss': {'compare': True, 'analytic': True, 'preset': 'this_year'},
    'cash_flow': {'compare': True, 'preset': 'this_year'},
    'executive_summary': {'compare': True, 'preset': 'this_year'},
    'trial_balance': {'compare': True, 'preset': 'this_year', 'hierarchy': True},
    'general_ledger': {'preset': 'this_year', 'lazy': True},
    'partner_ledger': {'preset': 'this_year', 'lazy': True, 'partners': True, 'account_kind': True},
    'aged_receivable': {'as_of': True, 'preset': 'today', 'partners': True, 'aging': True},
    'aged_payable': {'as_of': True, 'preset': 'today', 'partners': True, 'aging': True},
    'tax_summary': {'compare': True, 'preset': 'last_month'},
    'tax_return': {'compare': True, 'preset': 'last_month', 'variants': True},
}


class WospaceFinancialReport(models.AbstractModel):
    """Computes every report as a plain list of lines, shared by the screen, Excel and PDF.

    Journal items are always read through the ORM (or an ORM-built sub-query), so record rules
    and the companies selected by the user apply.
    """
    _name = 'wospace.financial.report'
    _description = 'Interactive Financial Report'

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    @api.model
    def get_report(self, code, options=None):
        self._check_report_access(code)
        options = self._normalize_options(code, options)
        report = getattr(self, f'_report_{code}')(options)
        currency = self.env.company.currency_id
        excluded = self.env.companies - self._companies()
        warnings = report.get('warnings', [])
        if excluded:
            warnings.append(_(
                "Not included because they use another currency: %s",
                ', '.join(excluded.mapped('name')),
            ))
        if options['draft'] and self.env['account.move'].search_count(
            [('state', '=', 'draft'), ('company_id', 'in', self._companies().ids),
             ('date', '<=', options['date_to'])], limit=1,
        ):
            warnings.append(_("This report includes draft entries."))
        return {
            'code': code,
            'title': self._report_titles()[code],
            'subtitle': self._subtitle(code, options),
            'company': ', '.join(self._companies().mapped('name')),
            'currency_id': currency.id,
            'options': options,
            'features': REPORTS[code],
            'column_groups': report.get('column_groups', []),
            'columns': report['columns'],
            'lines': report['lines'],
            'warnings': warnings,
            'variants': report.get('variants', []),
        }

    @api.model
    def get_children(self, code, options, line_id, offset=0, limit=LEDGER_PAGE):
        """Journal items of one ledger line. Returns `more` when another page is available."""
        self._check_report_access(code)
        if not REPORTS[code].get('lazy'):
            raise UserError(_("This report has no details to load."))
        options = self._normalize_options(code, options)
        offset = max(int(offset or 0), 0)
        limit = min(max(int(limit or LEDGER_PAGE), 1), EXPORT_LIMIT)
        return self._ledger_children(code, options, line_id, offset, limit)

    @api.model
    def open_line(self, code, options, line_id, period=0):
        """Action showing what is behind a line."""
        self._check_report_access(code)
        options = self._normalize_options(code, options)
        key = str(line_id).rsplit('/', 1)[-1]
        if key.startswith('aml:'):
            line = self.env['account.move.line'].browse(int(key[4:])).exists()
            line.check_access('read')
            return {
                'type': 'ir.actions.act_window',
                'res_model': 'account.move',
                'res_id': line.move_id.id,
                'views': [(False, 'form')],
                'name': line.move_id.display_name,
            }
        periods = self._periods(code, options)
        period = periods[min(max(int(period or 0), 0), len(periods) - 1)]
        model, domain = self._line_domain(code, options, str(line_id), period)
        return {
            'type': 'ir.actions.act_window',
            'name': _("Journal Items") if model == 'account.move.line' else _("Analytic Items"),
            'res_model': model,
            'views': [(False, 'list'), (False, 'form')],
            'domain': domain,
            'context': {'create': False, 'edit': False, 'delete': False},
        }

    # ------------------------------------------------------------------
    # Access, options and periods
    # ------------------------------------------------------------------

    @api.model
    def _check_report_access(self, code):
        if code not in REPORTS:
            raise UserError(_("Unknown report."))
        if not self.env.user.has_group('account.group_account_readonly'):
            raise AccessError(_("You are not allowed to see financial reports."))

    @api.model
    def _report_titles(self):
        return {
            'balance_sheet': _("Balance Sheet"),
            'profit_loss': _("Profit and Loss"),
            'cash_flow': _("Cash Flow Statement"),
            'executive_summary': _("Executive Summary"),
            'trial_balance': _("Trial Balance"),
            'general_ledger': _("General Ledger"),
            'partner_ledger': _("Partner Ledger"),
            'aged_receivable': _("Aged Receivable"),
            'aged_payable': _("Aged Payable"),
            'tax_summary': _("Tax Summary"),
            'tax_return': _("Tax Return"),
        }

    @api.model
    def _companies(self):
        """Selected companies that can be added up: those sharing the main company's currency."""
        main = self.env.company
        return self.env.companies.filtered(lambda c: c.currency_id == main.currency_id)

    @api.model
    def _normalize_options(self, code, options):
        """Never trust the client: keep known keys only, with the right types."""
        raw = dict(options or {})
        features = REPORTS[code]

        def ids(key):
            return [int(i) for i in raw.get(key) or [] if str(i).isdigit()]

        def pick(key, allowed):
            return raw[key] if raw.get(key) in allowed else allowed[0]

        preset = raw.get('preset') if raw.get('preset') in PRESETS else features['preset']
        date_from, date_to = self._preset_dates(preset)
        if preset == 'custom':
            date_to = fields.Date.to_date(raw.get('date_to')) or fields.Date.context_today(self)
            date_from = fields.Date.to_date(raw.get('date_from'))
            if features.get('as_of') or not date_from:
                date_from = self.env.company.compute_fiscalyear_dates(date_to)['date_from']
            if date_from > date_to:
                raise UserError(_("The start date must be before the end date."))
        try:
            count = min(max(int(raw.get('compare_count') or 1), 1), 12)
            aging_days = min(max(int(raw.get('aging_days') or 30), 1), 365)
        except (TypeError, ValueError):
            count, aging_days = 1, 30
        return {
            'preset': preset,
            'date_from': fields.Date.to_string(date_from),
            'date_to': fields.Date.to_string(date_to),
            'compare': pick('compare', ('none', 'previous', 'last_year')) if features.get('compare') else 'none',
            'compare_count': count,
            'draft': bool(raw.get('draft')),
            'show_zero': bool(raw.get('show_zero')),
            'hierarchy': bool(raw.get('hierarchy')) and bool(features.get('hierarchy')),
            'journal_ids': ids('journal_ids'),
            'partner_ids': ids('partner_ids') if features.get('partners') else [],
            'analytic_ids': ids('analytic_ids') if features.get('analytic') else [],
            'account_kind': pick('account_kind', ('both', 'receivable', 'payable')),
            'aging_basis': pick('aging_basis', ('due', 'invoice')),
            'aging_days': aging_days,
            'variant_id': int(raw['variant_id']) if str(raw.get('variant_id') or '').isdigit() else False,
        }

    @api.model
    def _preset_dates(self, preset):
        today = fields.Date.context_today(self)
        company = self.env.company
        if preset == 'this_month':
            return date_utils.get_month(today)
        if preset == 'last_month':
            return date_utils.get_month(today - relativedelta(months=1))
        if preset == 'this_quarter':
            return date_utils.get_quarter(today)
        if preset == 'last_quarter':
            return date_utils.get_quarter(today - relativedelta(months=3))
        year = company.compute_fiscalyear_dates(today)
        if preset == 'last_year':
            year = company.compute_fiscalyear_dates(year['date_from'] - timedelta(days=1))
        if preset == 'today':
            return year['date_from'], today
        return year['date_from'], year['date_to']

    @api.model
    def _shift_period(self, start, end, mode):
        """Same-length period before (or one year before) the given one."""
        def last_day(day):
            return day.day == calendar.monthrange(day.year, day.month)[1]

        def shift(months):
            new_end = end - relativedelta(months=months)
            if last_day(end):
                new_end = new_end.replace(day=calendar.monthrange(new_end.year, new_end.month)[1])
            return start - relativedelta(months=months), new_end

        if mode == 'last_year':
            return shift(12)
        if start.day == 1 and last_day(end):
            return shift((end.year - start.year) * 12 + end.month - start.month + 1)
        length = end - start + timedelta(days=1)
        return start - length, end - length

    @api.model
    def _periods(self, code, options):
        start, end = fields.Date.to_date(options['date_from']), fields.Date.to_date(options['date_to'])
        as_of = REPORTS[code].get('as_of')
        periods = [(start, end)]
        if options['compare'] != 'none':
            for _index in range(options['compare_count']):
                previous = self._shift_period(*periods[-1], options['compare'])
                if as_of and options['compare'] == 'previous' and options['preset'] in ('today', 'custom'):
                    # "Previous period" of a single date: the end of the month before.
                    last_end = periods[-1][1].replace(day=1) - timedelta(days=1)
                    previous = (self.env.company.compute_fiscalyear_dates(last_end)['date_from'], last_end)
                periods.append(previous)
        return [
            {'from': p[0], 'to': p[1], 'label': self._period_label(p[0], p[1], as_of)} for p in periods
        ]

    @api.model
    def _period_label(self, start, end, as_of=False):
        fmt = lambda day: self.env['ir.qweb.field.date'].value_to_html(day, {})  # noqa: E731
        if as_of:
            return _("As of %s", fmt(end))
        return _("%(start)s to %(end)s", start=fmt(start), end=fmt(end))

    @api.model
    def _subtitle(self, code, options):
        return self._periods(code, dict(options, compare='none'))[0]['label']

    # ------------------------------------------------------------------
    # Reading the ledger
    # ------------------------------------------------------------------

    @api.model
    def _base_domain(self, options, start=None, end=None):
        domain = [
            ('company_id', 'in', self._companies().ids),
            ('parent_state', 'in', ('posted', 'draft') if options['draft'] else ('posted',)),
            ('display_type', 'not in', ('line_section', 'line_note')),
            ('account_id', '!=', False),
        ]
        if start:
            domain.append(('date', '>=', start))
        if end:
            domain.append(('date', '<=', end))
        if options['journal_ids']:
            domain.append(('journal_id', 'in', options['journal_ids']))
        if options['partner_ids']:
            domain.append(('partner_id', 'in', options['partner_ids']))
        return domain

    @api.model
    def _account_balances(self, domain):
        """{account_id: (debit, credit, balance)}"""
        return {
            account.id: (debit, credit, balance)
            for account, debit, credit, balance in self.env['account.move.line']._read_group(
                domain, ['account_id'], ['debit:sum', 'credit:sum', 'balance:sum'],
            )
        }

    @api.model
    def _accounts(self, account_ids):
        accounts = self.env['account.account'].browse(account_ids)
        return accounts.sorted(lambda a: (a.code or '~', a.name or '', a.id))

    @api.model
    def _account_label(self, account):
        return f"{account.code} {account.name}" if account.code else account.name

    @api.model
    def _is_zero(self, *values):
        digits = self.env.company.currency_id.decimal_places
        return all(float_is_zero(value or 0.0, precision_digits=digits) for value in values)

    @api.model
    def _fiscal_start(self, day):
        return self.env.company.compute_fiscalyear_dates(day)['date_from']

    # ------------------------------------------------------------------
    # Building blocks for lines
    # ------------------------------------------------------------------

    @api.model
    def _line(self, line_id, name, values, level=0, parent=None, kind='line', types=None, **extra):
        types = types or ['monetary'] * len(values)
        return {
            'id': line_id,
            'parent': parent,
            'name': name,
            'level': level,
            'kind': kind,
            'cells': [{'value': v, 'type': t} for v, t in zip(values, types)],
            'has_children': False,
            'lazy': False,
            'can_open': False,
            **extra,
        }

    @api.model
    def _finish(self, lines):
        parents = {line['parent'] for line in lines if line['parent']}
        for line in lines:
            line['has_children'] = line['lazy'] or line['id'] in parents
        return lines

    @api.model
    def _statement_columns(self, periods, column_type='monetary'):
        columns = [{'label': p['label'], 'type': column_type, 'period': i} for i, p in enumerate(periods)]
        if len(periods) == 2:
            columns.append({'label': _("Change"), 'type': 'percent', 'period': None})
        return columns

    @api.model
    def _statement_cells(self, values):
        """Values per period plus, for a single comparison, the growth percentage."""
        if len(values) != 2:
            return list(values), ['monetary'] * len(values)
        current, previous = values
        growth = None if self._is_zero(previous) else (current - previous) / abs(previous) * 100
        return [*values, growth], ['monetary', 'monetary', 'percent']

    @api.model
    def _build_statement(self, options, spec, balances, account_types):
        """Turn a layout into lines.

        :param spec: list of dicts with `id`, `name`, `level`, optional `parent` and one of
            `types` (account types, listed account by account), `values` (computed amounts) or
            `sum` ([(line id, factor)]). `sign` is the sign shown for a debit balance.
        :param balances: one {account_id: balance} per period.
        """
        totals, details = {}, {}
        for item in spec:
            if 'types' in item:
                sign = item.get('sign', 1)
                amounts = {}
                for index, period in enumerate(balances):
                    for account_id, balance in period.items():
                        if account_types.get(account_id) in item['types']:
                            amounts.setdefault(account_id, [0.0] * len(balances))[index] += sign * balance
                details[item['id']] = amounts
                totals[item['id']] = [sum(v[i] for v in amounts.values()) for i in range(len(balances))]
            elif 'values' in item:
                totals[item['id']] = item['values']

        def total(line_id):
            if line_id not in totals:
                parts = next(i['sum'] for i in spec if i['id'] == line_id)
                values = [(total(child), factor) for child, factor in parts]
                totals[line_id] = [sum(v[i] * f for v, f in values) for i in range(len(balances))]
            return totals[line_id]

        lines = []
        for item in spec:
            values, types = self._statement_cells(total(item['id']))
            lines.append(self._line(
                item['id'], item['name'], values, item['level'], item.get('parent'),
                item.get('kind', 'line'), types, can_open=item.get('can_open', 'types' in item),
            ))
            amounts = details.get(item['id'], {})
            for account in self._accounts(list(amounts)):
                if not options['show_zero'] and self._is_zero(*amounts[account.id]):
                    continue
                values, types = self._statement_cells(amounts[account.id])
                lines.append(self._line(
                    f"{item['id']}/acc:{account.id}", self._account_label(account), values,
                    item['level'] + 1, item['id'], 'account', types, can_open=True,
                ))
        return self._finish(lines), totals

    @api.model
    def _types_of(self, balances):
        ids = {account_id for period in balances for account_id in period}
        return {a.id: a.account_type for a in self.env['account.account'].browse(ids)}

    # ------------------------------------------------------------------
    # Balance sheet
    # ------------------------------------------------------------------

    @api.model
    def _balance_sheet_data(self, options, periods):
        balances, current, previous = [], [], []
        for period in periods:
            data = self._account_balances(self._base_domain(options, end=period['to']))
            types = self._types_of([data])
            earnings = self._account_balances(
                self._base_domain(options, self._fiscal_start(period['to']), period['to'])
                + [('account_id.account_type', 'in', EARNINGS_TYPES)]
            )
            this_year = -sum(v[2] for v in earnings.values())
            all_years = -sum(v[2] for a, v in data.items() if types[a] in EARNINGS_TYPES)
            unaffected = -sum(v[2] for a, v in data.items() if types[a] == 'equity_unaffected')
            balances.append({a: v[2] for a, v in data.items()})
            current.append(this_year)
            previous.append(all_years - this_year + unaffected)
        return balances, current, previous

    @api.model
    def _report_balance_sheet(self, options):
        periods = self._periods('balance_sheet', options)
        balances, current, previous = self._balance_sheet_data(options, periods)
        spec = [
            {'id': 'assets', 'name': _("Assets"), 'level': 0, 'kind': 'section',
             'sum': [('current_assets', 1), ('fixed_assets', 1), ('non_current_assets', 1)]},
            {'id': 'current_assets', 'name': _("Current Assets"), 'level': 1, 'parent': 'assets', 'kind': 'subtotal',
             'sum': [('bank', 1), ('receivable', 1), ('other_current', 1), ('prepayments', 1)]},
            {'id': 'bank', 'name': _("Bank and Cash"), 'level': 2, 'parent': 'current_assets', 'types': ['asset_cash']},
            {'id': 'receivable', 'name': _("Receivables"), 'level': 2, 'parent': 'current_assets', 'types': ['asset_receivable']},
            {'id': 'other_current', 'name': _("Other Current Assets"), 'level': 2, 'parent': 'current_assets', 'types': ['asset_current']},
            {'id': 'prepayments', 'name': _("Prepayments"), 'level': 2, 'parent': 'current_assets', 'types': ['asset_prepayments']},
            {'id': 'fixed_assets', 'name': _("Fixed Assets"), 'level': 1, 'parent': 'assets', 'types': ['asset_fixed']},
            {'id': 'non_current_assets', 'name': _("Non-current Assets"), 'level': 1, 'parent': 'assets', 'types': ['asset_non_current']},
            {'id': 'liabilities', 'name': _("Liabilities"), 'level': 0, 'kind': 'section',
             'sum': [('current_liabilities', 1), ('non_current_liabilities', 1)]},
            {'id': 'current_liabilities', 'name': _("Current Liabilities"), 'level': 1, 'parent': 'liabilities', 'kind': 'subtotal',
             'sum': [('payable', 1), ('credit_card', 1), ('other_liabilities', 1)]},
            {'id': 'payable', 'name': _("Payables"), 'level': 2, 'parent': 'current_liabilities', 'types': ['liability_payable'], 'sign': -1},
            {'id': 'credit_card', 'name': _("Credit Cards"), 'level': 2, 'parent': 'current_liabilities', 'types': ['liability_credit_card'], 'sign': -1},
            {'id': 'other_liabilities', 'name': _("Other Current Liabilities"), 'level': 2, 'parent': 'current_liabilities', 'types': ['liability_current'], 'sign': -1},
            {'id': 'non_current_liabilities', 'name': _("Non-current Liabilities"), 'level': 1, 'parent': 'liabilities', 'types': ['liability_non_current'], 'sign': -1},
            {'id': 'equity', 'name': _("Equity"), 'level': 0, 'kind': 'section',
             'sum': [('capital', 1), ('current_earnings', 1), ('previous_earnings', 1)]},
            {'id': 'capital', 'name': _("Capital and Reserves"), 'level': 1, 'parent': 'equity', 'types': ['equity'], 'sign': -1},
            {'id': 'current_earnings', 'name': _("Current Year Earnings"), 'level': 1, 'parent': 'equity', 'values': current, 'can_open': True},
            {'id': 'previous_earnings', 'name': _("Previous Years Unallocated Earnings"), 'level': 1, 'parent': 'equity', 'values': previous, 'can_open': True},
            {'id': 'liabilities_equity', 'name': _("Liabilities + Equity"), 'level': 0, 'kind': 'total',
             'sum': [('liabilities', 1), ('equity', 1)]},
        ]
        lines, totals = self._build_statement(options, spec, balances, self._types_of(balances))
        warnings = []
        if not self._is_zero(*(a - b for a, b in zip(totals['assets'], totals['liabilities_equity']))):
            warnings.append(_("Assets do not equal liabilities plus equity. Check for entries using off-balance accounts."))
        return {'columns': self._statement_columns(periods), 'lines': lines, 'warnings': warnings}

    # ------------------------------------------------------------------
    # Profit and loss
    # ------------------------------------------------------------------

    @api.model
    def _analytic_domain(self, options, period):
        """Analytic items carry the exact share of each journal item, so split lines stay right."""
        by_plan = defaultdict(list)
        for account in self.env['account.analytic.account'].browse(options['analytic_ids']).exists():
            by_plan[account.plan_id._column_name()].append(account.id)
        leaves = [(column, 'in', ids) for column, ids in by_plan.items()] or [(0, '=', 1)]
        domain = ['|'] * (len(leaves) - 1) + leaves + [
            ('company_id', 'in', self._companies().ids),
            ('date', '>=', period['from']), ('date', '<=', period['to']),
            ('move_line_id', '!=', False),
            ('general_account_id.account_type', 'in', EARNINGS_TYPES),
        ]
        if options['journal_ids']:
            domain.append(('move_line_id.journal_id', 'in', options['journal_ids']))
        return domain

    @api.model
    def _profit_loss_balances(self, options, period):
        if options['analytic_ids']:
            return {
                account.id: -amount
                for account, amount in self.env['account.analytic.line']._read_group(
                    self._analytic_domain(options, period), ['general_account_id'], ['amount:sum'],
                )
            }
        domain = self._base_domain(options, period['from'], period['to'])
        domain.append(('account_id.account_type', 'in', EARNINGS_TYPES))
        return {a: v[2] for a, v in self._account_balances(domain).items()}

    @api.model
    def _profit_loss_spec(self):
        return [
            {'id': 'revenue', 'name': _("Revenue"), 'level': 0, 'types': ['income'], 'sign': -1},
            {'id': 'cost_of_revenue', 'name': _("Less: Cost of Revenue"), 'level': 0, 'types': ['expense_direct_cost']},
            {'id': 'gross_profit', 'name': _("Gross Profit"), 'level': 0, 'kind': 'total',
             'sum': [('revenue', 1), ('cost_of_revenue', -1)]},
            {'id': 'expenses', 'name': _("Less: Operating Expenses"), 'level': 0, 'types': ['expense']},
            {'id': 'depreciation', 'name': _("Less: Depreciation"), 'level': 0, 'types': ['expense_depreciation']},
            {'id': 'operating_profit', 'name': _("Operating Profit"), 'level': 0, 'kind': 'total',
             'sum': [('gross_profit', 1), ('expenses', -1), ('depreciation', -1)]},
            {'id': 'other_income', 'name': _("Plus: Other Income"), 'level': 0, 'types': ['income_other'], 'sign': -1},
            {'id': 'net_profit', 'name': _("Net Profit"), 'level': 0, 'kind': 'total',
             'sum': [('operating_profit', 1), ('other_income', 1)]},
        ]

    @api.model
    def _report_profit_loss(self, options):
        periods = self._periods('profit_loss', options)
        balances = [self._profit_loss_balances(options, p) for p in periods]
        lines, _totals = self._build_statement(options, self._profit_loss_spec(), balances, self._types_of(balances))
        warnings = []
        if options['analytic_ids'] and options['draft']:
            warnings.append(_("Draft entries have no analytic items, so they are not part of this filtered view."))
        return {'columns': self._statement_columns(periods), 'lines': lines, 'warnings': warnings}

    # ------------------------------------------------------------------
    # Cash flow (direct method)
    # ------------------------------------------------------------------

    @api.model
    def _cash_flow_sections(self):
        return {
            'asset_receivable': 'customers',
            'liability_payable': 'suppliers',
            'asset_fixed': 'investing',
            'asset_non_current': 'investing',
            'equity': 'financing',
            'equity_unaffected': 'financing',
            'liability_non_current': 'financing',
            'off_balance': 'unclassified',
        }

    @api.model
    def _cash_flow_data(self, options, period):
        """Explain the change in cash by the other side of every entry that moves cash.

        Payments go through an outstanding account until the bank statement is matched. Those are
        followed one step back to the payment, to find out whether it was a customer or a vendor.
        :return: {(section, account_id): [amount, ids of the journal items explained]}
        """
        Line = self.env['account.move.line']
        domain = self._base_domain(options, period['from'], period['to']) + [
            ('move_id.line_ids.account_id.account_type', '=', 'asset_cash'),
            ('account_id.account_type', '!=', 'asset_cash'),
        ]
        journals = self.env['account.journal'].with_context(active_test=False).search(
            [('company_id', 'in', self._companies().ids), ('type', 'in', ('bank', 'cash', 'credit'))])
        outstanding = (
            journals.inbound_payment_method_line_ids | journals.outbound_payment_method_line_ids
        ).payment_account_id.filtered(lambda a: a.account_type != 'asset_cash')
        for xmlid in ('account_journal_payment_debit_account_id', 'account_journal_payment_credit_account_id'):
            for company in self._companies():
                account = self.env['account.chart.template'].with_company(company).ref(xmlid, raise_if_not_found=False)
                outstanding |= account or self.env['account.account']
        waiting = journals.suspense_account_id | self._companies().transfer_account_id
        sections = self._cash_flow_sections()
        result = defaultdict(lambda: [0.0, []])

        for account, amount in Line._read_group(
            domain + [('account_id', 'not in', outstanding.ids)], ['account_id'], ['balance:sum'],
        ):
            section = 'unclassified' if account in waiting else sections.get(account.account_type, 'operating')
            result[section, account.id][0] -= amount

        for line in Line.search(domain + [('account_id', 'in', outstanding.ids)]):
            left = line.balance
            partials = [(p.amount, p.credit_move_id) for p in line.matched_credit_ids]
            partials += [(-p.amount, p.debit_move_id) for p in line.matched_debit_ids]
            for amount, other in partials:
                sources = other.move_id.line_ids.filtered(
                    lambda l: l.account_id and l.account_id not in outstanding and l.account_id.account_type != 'asset_cash')
                weight = sum(sources.mapped('balance'))
                if self._is_zero(weight):
                    continue
                left -= amount
                for source in sources:
                    section = sections.get(source.account_id.account_type, 'operating')
                    entry = result[section, source.account_id.id]
                    entry[0] -= amount * source.balance / weight
                    entry[1].append(line.id)
            if not self._is_zero(left):
                entry = result['unclassified', line.account_id.id]
                entry[0] -= left
                entry[1].append(line.id)
        return dict(result)

    @api.model
    def _cash_balance(self, options, day):
        domain = self._base_domain(options, end=day) + [('account_id.account_type', '=', 'asset_cash')]
        return sum(v[2] for v in self._account_balances(domain).values())

    @api.model
    def _report_cash_flow(self, options):
        periods = self._periods('cash_flow', options)
        data = [self._cash_flow_data(options, p) for p in periods]
        opening = [self._cash_balance(options, p['from'] - timedelta(days=1)) for p in periods]
        closing = [self._cash_balance(options, p['to']) for p in periods]
        size = range(len(periods))

        def total(*sections):
            return [sum(v[0] for (s, _a), v in d.items() if s in sections) for d in data]

        change = total('customers', 'suppliers', 'operating', 'investing', 'financing', 'unclassified')
        layout = [
            ('opening', _("Cash at Beginning of Period"), 0, None, 'total', opening),
            ('net', _("Net Change in Cash"), 0, None, 'section', change),
            ('operations', _("Cash Flow from Operating Activities"), 1, 'net', 'subtotal', total('customers', 'suppliers', 'operating')),
            ('customers', _("Received from Customers"), 2, 'operations', 'line', total('customers')),
            ('suppliers', _("Paid to Vendors"), 2, 'operations', 'line', total('suppliers')),
            ('operating', _("Other Operating Receipts and Payments"), 2, 'operations', 'line', total('operating')),
            ('investing', _("Cash Flow from Investing Activities"), 1, 'net', 'subtotal', total('investing')),
            ('financing', _("Cash Flow from Financing Activities"), 1, 'net', 'subtotal', total('financing')),
            ('unclassified', _("Not Yet Classified (Unreconciled)"), 1, 'net', 'subtotal', total('unclassified')),
            ('closing', _("Cash at End of Period"), 0, None, 'total', closing),
        ]
        lines = []
        for line_id, name, level, parent, kind, values in layout:
            cells, types = self._statement_cells(values)
            lines.append(self._line(line_id, name, cells, level, parent, kind, types))
            account_ids = {a for d in data for (s, a) in d if s == line_id}
            for account in self._accounts(list(account_ids)):
                amounts = [data[i].get((line_id, account.id), [0.0])[0] for i in size]
                if not options['show_zero'] and self._is_zero(*amounts):
                    continue
                cells, types = self._statement_cells(amounts)
                lines.append(self._line(
                    f'{line_id}/acc:{account.id}', self._account_label(account), cells,
                    level + 1, line_id, 'account', types, can_open=True))
        warnings = []
        if not self._is_zero(*(opening[i] + change[i] - closing[i] for i in size)):
            warnings.append(_("The cash movement does not explain the closing balance."))
        return {'columns': self._statement_columns(periods), 'lines': self._finish(lines), 'warnings': warnings}

    # ------------------------------------------------------------------
    # Executive summary
    # ------------------------------------------------------------------

    @api.model
    def _report_executive_summary(self, options):
        periods = self._periods('executive_summary', options)
        balances = [self._profit_loss_balances(options, p) for p in periods]
        _lines, profit = self._build_statement(options, self._profit_loss_spec(), balances, self._types_of(balances))
        position = []
        for period in periods:
            data = self._account_balances(self._base_domain(options, end=period['to']))
            types = self._types_of([data])
            by_type = defaultdict(float)
            for account_id, values in data.items():
                by_type[types[account_id]] += values[2]
            cash = self._account_balances(
                self._base_domain(options, period['from'], period['to'])
                + [('account_id.account_type', '=', 'asset_cash')])
            position.append({
                'received': sum(v[0] for v in cash.values()),
                'spent': sum(v[1] for v in cash.values()),
                'cash': by_type['asset_cash'],
                'receivable': by_type['asset_receivable'],
                'payable': -by_type['liability_payable'],
                'current_assets': sum(by_type[t] for t in (
                    'asset_cash', 'asset_receivable', 'asset_current', 'asset_prepayments')),
                'current_liabilities': -sum(by_type[t] for t in (
                    'liability_payable', 'liability_credit_card', 'liability_current')),
                'net_assets': sum(v for t, v in by_type.items() if t.startswith(('asset', 'liability'))),
                'days': (period['to'] - period['from']).days + 1,
            })
        size = range(len(periods))

        def ratio(top, bottom, factor=1):
            return [None if self._is_zero(b) else t / b * factor for t, b in zip(top, bottom)]

        def get(key):
            return [p[key] for p in position]

        spending = [profit['cost_of_revenue'][i] + profit['expenses'][i] + profit['depreciation'][i] for i in size]
        costs = [profit['cost_of_revenue'][i] + profit['expenses'][i] for i in size]
        days = get('days')
        layout = [
            (_("Cash"), [
                (_("Cash Received"), get('received'), 'monetary'),
                (_("Cash Spent"), get('spent'), 'monetary'),
                (_("Cash Surplus"), [p['received'] - p['spent'] for p in position], 'monetary'),
                (_("Closing Bank Balance"), get('cash'), 'monetary'),
            ]),
            (_("Profitability"), [
                (_("Revenue"), profit['revenue'], 'monetary'),
                (_("Gross Profit"), profit['gross_profit'], 'monetary'),
                (_("Costs and Expenses"), spending, 'monetary'),
                (_("Net Profit"), profit['net_profit'], 'monetary'),
            ]),
            (_("Financial Position"), [
                (_("Receivables"), get('receivable'), 'monetary'),
                (_("Payables"), get('payable'), 'monetary'),
                (_("Working Capital"), [p['current_assets'] - p['current_liabilities'] for p in position], 'monetary'),
                (_("Net Assets"), get('net_assets'), 'monetary'),
            ]),
            (_("Performance"), [
                (_("Gross Margin"), ratio(profit['gross_profit'], profit['revenue'], 100), 'percent'),
                (_("Net Margin"), ratio(profit['net_profit'], profit['revenue'], 100), 'percent'),
                (_("Return on Net Assets"), ratio(profit['net_profit'], get('net_assets'), 100), 'percent'),
                (_("Current Ratio"), ratio(get('current_assets'), get('current_liabilities')), 'number'),
                (_("Average Days to Collect"), ratio([p['receivable'] * p['days'] for p in position], profit['revenue']), 'number'),
                (_("Average Days to Pay"), ratio([p['payable'] * d for p, d in zip(position, days)], costs), 'number'),
            ]),
        ]
        lines = []
        for number, (title, rows) in enumerate(layout):
            lines.append(self._line(f'group{number}', title, [None] * len(periods), 0, None, 'section'))
            for index, (name, values, value_type) in enumerate(rows):
                lines.append(self._line(
                    f'group{number}/{index}', name, values, 1, f'group{number}', 'line', [value_type] * len(periods)))
        columns = [{'label': p['label'], 'type': 'monetary', 'period': i} for i, p in enumerate(periods)]
        return {'columns': columns, 'lines': self._finish(lines)}

    # ------------------------------------------------------------------
    # Trial balance
    # ------------------------------------------------------------------

    @api.model
    def _opening_balances(self, options, start):
        """Balances brought forward. Income and expenses restart each fiscal year; what they left
        behind is returned separately so that the trial balance still balances."""
        domain = self._base_domain(options, end=start - timedelta(days=1))
        not_earnings = [('account_id.account_type', 'not in', EARNINGS_TYPES)]
        earnings = [('account_id.account_type', 'in', EARNINGS_TYPES)]
        fiscal_start = self._fiscal_start(start)
        opening = self._account_balances(domain + not_earnings)
        opening.update(self._account_balances(domain + earnings + [('date', '>=', fiscal_start)]))
        older = self._account_balances(domain + earnings + [('date', '<', fiscal_start)])
        return {a: v[2] for a, v in opening.items()}, sum(v[2] for v in older.values())

    @api.model
    def _report_trial_balance(self, options):
        periods = self._periods('trial_balance', options)
        rows, brought_forward = defaultdict(dict), []
        for index, period in enumerate(periods):
            opening, older = self._opening_balances(options, period['from'])
            moves = self._account_balances(self._base_domain(options, period['from'], period['to']))
            brought_forward.append(older)
            for account_id in opening.keys() | moves.keys():
                debit, credit, balance = moves.get(account_id, (0.0, 0.0, 0.0))
                start = opening.get(account_id, 0.0)
                rows[account_id][index] = (start, debit, credit, start + balance)
        empty = (0.0, 0.0, 0.0, 0.0)

        def split(value):
            return (value, 0.0) if value > 0 else (0.0, -value)

        def cells(row):
            start, debit, credit, end = row.get(0, empty)
            values = [*split(start), debit, credit, *split(end)]
            for index in range(1, len(periods)):
                values += split(row.get(index, empty)[3])
            return values

        def add(row, other):
            for index, values in other.items():
                row[index] = tuple(a + b for a, b in zip(row.get(index, empty), values))

        lines, total = [], None
        accounts = self._accounts(list(rows))
        if not options['show_zero']:
            accounts = accounts.filtered(lambda a: not self._is_zero(*(v for r in rows[a.id].values() for v in r)))
        groups = {}
        for account in accounts:
            values = cells(rows[account.id])
            total = [a + b for a, b in zip(total, values)] if total else values
            parent, level = None, 0
            if options['hierarchy']:
                chain, group = [], account.group_id
                while group:
                    chain.insert(0, group)
                    group = group.parent_id
                for level, group in enumerate(chain):  # noqa: B007
                    key = f'group:{group.id}'
                    if key not in groups:
                        name = ' '.join(filter(None, (group.code_prefix_start, group.name)))
                        groups[key] = ({}, self._line(key, name, [], level, parent, 'subtotal'))
                        lines.append(groups[key][1])
                    add(groups[key][0], rows[account.id])
                    parent = key
                level = len(chain)
            lines.append(self._line(
                f'acc:{account.id}', self._account_label(account), values, level, parent, 'account', can_open=True))
        for row, line in groups.values():
            line['cells'] = [{'value': v, 'type': 'monetary'} for v in cells(row)]
        if not self._is_zero(*brought_forward):
            row = {i: (v, 0.0, 0.0, v) for i, v in enumerate(brought_forward)}
            values = cells(row)
            total = [a + b for a, b in zip(total, values)] if total else values
            lines.append(self._line('older_earnings', _("Previous Years Unallocated Earnings"), values, 0, None, 'account'))
        lines.append(self._line('total', _("Total"), total or cells({}), 0, None, 'total'))
        debit, credit = _("Debit"), _("Credit")
        groups = [_("Opening Balance"), periods[0]['label'], _("Closing Balance")]
        for period in periods[1:]:
            groups.append(_("Closing Balance: %s", period['label']))
        columns = []
        for index, _label in enumerate(groups):
            period = 0 if index < 3 else index - 2
            columns += [{'label': name, 'type': 'monetary', 'period': period} for name in (debit, credit)]
        return {
            'column_groups': [{'label': g, 'span': 2} for g in groups],
            'columns': columns,
            'lines': self._finish(lines),
        }

    # ------------------------------------------------------------------
    # General ledger and partner ledger
    # ------------------------------------------------------------------

    LEDGER_TYPES = ('date', 'text', 'text', 'date', 'text', 'monetary', 'monetary', 'monetary')

    @api.model
    def _ledger_domain(self, code, options):
        if code == 'general_ledger':
            return []
        kinds = {
            'receivable': ['asset_receivable'],
            'payable': ['liability_payable'],
            'both': ['asset_receivable', 'liability_payable'],
        }
        return [('account_id.account_type', 'in', kinds[options['account_kind']])]

    @api.model
    def _ledger_columns(self, code):
        other = _("Partner") if code == 'general_ledger' else _("Account")
        labels = [_("Date"), other, _("Label"), _("Due Date"), _("Currency"), _("Debit"), _("Credit"), _("Balance")]
        return [{'label': l, 'type': t, 'period': 0} for l, t in zip(labels, self.LEDGER_TYPES)]

    @api.model
    def _ledger_cells(self, debit, credit, balance, day=None, other='', label='', due=None, currency=''):
        return [day, other, label, due, currency, debit, credit, balance]

    @api.model
    def _report_general_ledger(self, options):
        period = self._periods('general_ledger', options)[0]
        opening, older = self._opening_balances(options, period['from'])
        moves = self._account_balances(self._base_domain(options, period['from'], period['to']))
        lines, totals = [], [0.0, 0.0, 0.0]
        for account in self._accounts(list(opening.keys() | moves.keys())):
            debit, credit, balance = moves.get(account.id, (0.0, 0.0, 0.0))
            end = opening.get(account.id, 0.0) + balance
            if not options['show_zero'] and self._is_zero(opening.get(account.id, 0.0), debit, credit):
                continue
            totals = [t + v for t, v in zip(totals, (debit, credit, end))]
            lines.append(self._line(
                f'acc:{account.id}', self._account_label(account), self._ledger_cells(debit, credit, end),
                0, None, 'account', self.LEDGER_TYPES, lazy=True, can_open=True))
        if not self._is_zero(older):
            totals[2] += older
            lines.append(self._line(
                'older_earnings', _("Previous Years Unallocated Earnings"), self._ledger_cells(0.0, 0.0, older),
                0, None, 'account', self.LEDGER_TYPES))
        lines.append(self._line('total', _("Total"), self._ledger_cells(*totals), 0, None, 'total', self.LEDGER_TYPES))
        return {'columns': self._ledger_columns('general_ledger'), 'lines': self._finish(lines)}

    @api.model
    def _report_partner_ledger(self, options):
        period = self._periods('partner_ledger', options)[0]
        Line = self.env['account.move.line']
        extra = self._ledger_domain('partner_ledger', options)
        aggregates = ['debit:sum', 'credit:sum', 'balance:sum']
        opening = {
            partner: balance for partner, balance in Line._read_group(
                self._base_domain(options, end=period['from'] - timedelta(days=1)) + extra, ['partner_id'], ['balance:sum'])
        }
        moves = {
            partner: values for partner, *values in Line._read_group(
                self._base_domain(options, period['from'], period['to']) + extra, ['partner_id'], aggregates)
        }
        partners = sorted(opening.keys() | moves.keys(), key=lambda p: (not p, (p.display_name or '').lower(), p.id or 0))
        lines, totals = [], [0.0, 0.0, 0.0]
        for partner in partners:
            debit, credit, balance = moves.get(partner, (0.0, 0.0, 0.0))
            end = opening.get(partner, 0.0) + balance
            if not options['show_zero'] and self._is_zero(opening.get(partner, 0.0), debit, credit):
                continue
            totals = [t + v for t, v in zip(totals, (debit, credit, end))]
            lines.append(self._line(
                f'partner:{partner.id or 0}', partner.display_name or _("No Partner"),
                self._ledger_cells(debit, credit, end), 0, None, 'account', self.LEDGER_TYPES, lazy=True, can_open=True))
        lines.append(self._line('total', _("Total"), self._ledger_cells(*totals), 0, None, 'total', self.LEDGER_TYPES))
        return {'columns': self._ledger_columns('partner_ledger'), 'lines': self._finish(lines)}

    @api.model
    def _ledger_children(self, code, options, line_id, offset, limit):
        match = re.fullmatch(r'(acc|partner):(\d+)', str(line_id))
        if not match or (match[1] == 'acc') != (code == 'general_ledger'):
            raise UserError(_("This line has no details to load."))
        period = self._periods(code, options)[0]
        Line = self.env['account.move.line']
        record_id = int(match[2])
        target = [('account_id' if match[1] == 'acc' else 'partner_id', '=', record_id or False)]
        extra = target + self._ledger_domain(code, options)
        before = self._base_domain(options, end=period['from'] - timedelta(days=1)) + extra
        if code == 'general_ledger' and self.env['account.account'].browse(record_id).account_type in EARNINGS_TYPES:
            before.append(('date', '>=', self._fiscal_start(period['from'])))
        balance = Line._read_group(before, [], ['balance:sum'])[0][0] or 0.0
        domain = self._base_domain(options, period['from'], period['to']) + extra
        order = 'date, move_name, id'
        lines = []
        if offset:
            skipped = Line.search(domain, order=order, limit=offset)
            balance += sum(skipped.mapped('balance'))
        else:
            lines.append(self._line(
                f'{line_id}/opening', _("Opening Balance"), self._ledger_cells(None, None, balance),
                1, line_id, 'opening', self.LEDGER_TYPES))
        records = Line.search(domain, order=order, offset=offset, limit=limit + 1)
        company_currency = self.env.company.currency_id
        for record in records[:limit]:
            balance += record.balance
            other = record.partner_id.display_name if code == 'general_ledger' else record.account_id.display_name
            foreign = ''
            if record.currency_id != company_currency:
                foreign = f'{record.currency_id.format(record.amount_currency)}'
            lines.append(self._line(
                f'{line_id}/aml:{record.id}', record.move_name or '/',
                self._ledger_cells(
                    record.debit, record.credit, balance, fields.Date.to_string(record.date), other or '',
                    ' - '.join(dict.fromkeys(filter(None, (record.ref, record.name)))),
                    fields.Date.to_string(record.date_maturity) if record.date_maturity else None, foreign),
                1, line_id, 'item', self.LEDGER_TYPES, can_open=True))
        return {'lines': lines, 'more': len(records) > limit, 'offset': offset + min(len(records), limit)}

    # ------------------------------------------------------------------
    # Aged balances
    # ------------------------------------------------------------------

    @api.model
    def _aged_items(self, options, account_type, day):
        """Open amount of each item on a given day: later payments are ignored."""
        self.env['account.move.line'].flush_model()
        self.env['account.partial.reconcile'].flush_model()
        domain = self._base_domain(options, end=day) + [('account_id.account_type', '=', account_type)]
        query = self.env['account.move.line']._search(domain)
        aged_on = SQL('COALESCE(aml.date_maturity, aml.date)') if options['aging_basis'] == 'due' \
            else SQL('COALESCE(aml.invoice_date, aml.date)')
        self.env.cr.execute(SQL("""
            SELECT aml.id, aml.partner_id, %(aged_on)s,
                   aml.balance - COALESCE(debit.amount, 0) + COALESCE(credit.amount, 0) AS residual
              FROM account_move_line aml
         LEFT JOIN LATERAL (
                   SELECT SUM(amount) AS amount FROM account_partial_reconcile
                    WHERE debit_move_id = aml.id AND max_date <= %(day)s) debit ON TRUE
         LEFT JOIN LATERAL (
                   SELECT SUM(amount) AS amount FROM account_partial_reconcile
                    WHERE credit_move_id = aml.id AND max_date <= %(day)s) credit ON TRUE
             WHERE aml.id IN %(items)s
               AND ROUND(aml.balance - COALESCE(debit.amount, 0) + COALESCE(credit.amount, 0), %(digits)s) != 0
          ORDER BY %(aged_on)s, aml.id
        """, aged_on=aged_on, day=day, items=query.subselect(), digits=self.env.company.currency_id.decimal_places))
        return self.env.cr.fetchall()

    @api.model
    def _aged_report(self, code, options, account_type, sign):
        day = fields.Date.to_date(options['date_to'])
        step = options['aging_days']
        items = self._aged_items(options, account_type, day)
        by_partner = defaultdict(list)
        for item in items:
            by_partner[item[1] or 0].append(item)
        types = ['date'] + ['monetary'] * 7

        def bucket(aged_on, residual):
            values = [0.0] * 7
            late = (day - aged_on).days
            values[0 if late <= 0 else min((late - 1) // step + 1, 5)] = sign * residual
            values[6] = sign * residual
            return values

        records = self.env['account.move.line'].browse([i[0] for i in items])
        names = {r.id: r.move_name or r.move_id.display_name for r in records}
        partners = {p.id: p.display_name for p in self.env['res.partner'].browse([p for p in by_partner if p])}
        lines, grand = [], [0.0] * 7
        for partner_id in sorted(by_partner, key=lambda p: (not p, (partners.get(p) or '').lower(), p)):
            key, total, children = f'partner:{partner_id}', [0.0] * 7, []
            for line_id, _partner, aged_on, residual in by_partner[partner_id]:
                values = bucket(aged_on, float(residual))
                total = [a + b for a, b in zip(total, values)]
                children.append(self._line(
                    f'{key}/aml:{line_id}', names[line_id], [fields.Date.to_string(aged_on), *values],
                    1, key, 'item', types, can_open=True))
            grand = [a + b for a, b in zip(grand, total)]
            lines.append(self._line(
                key, partners.get(partner_id) or _("No Partner"), [None, *total], 0, None, 'account', types, can_open=True))
            lines += children
        lines.append(self._line('total', _("Total"), [None, *grand], 0, None, 'total', types))
        labels = [
            _("Due Date") if options['aging_basis'] == 'due' else _("Invoice Date"), _("Not Due"),
            *(f'{step * i + 1} - {step * (i + 1)}' for i in range(4)), _("Older"), _("Total"),
        ]
        return {
            'columns': [{'label': l, 'type': t, 'period': 0} for l, t in zip(labels, types)],
            'lines': self._finish(lines),
        }

    @api.model
    def _report_aged_receivable(self, options):
        return self._aged_report('aged_receivable', options, 'asset_receivable', 1)

    @api.model
    def _report_aged_payable(self, options):
        return self._aged_report('aged_payable', options, 'liability_payable', -1)

    # ------------------------------------------------------------------
    # Taxes
    # ------------------------------------------------------------------

    @api.model
    def _tax_domain(self, options, period):
        return self._base_domain(options, period['from'], period['to']) + \
            self.env['account.move.line']._get_tax_exigible_domain()

    @api.model
    def _report_tax_summary(self, options):
        periods = self._periods('tax_summary', options)
        Line = self.env['account.move.line']
        amounts = defaultdict(lambda: [[0.0, 0.0] for _p in periods])
        for index, period in enumerate(periods):
            domain = self._tax_domain(options, period)
            for tax, balance in Line._read_group(domain + [('tax_line_id', '!=', False)], ['tax_line_id'], ['balance:sum']):
                amounts[tax][index][1] += balance
            for tax, balance in Line._read_group(domain + [('tax_ids', '!=', False)], ['tax_ids'], ['balance:sum']):
                for child in tax.children_tax_ids if tax.amount_type == 'group' else tax:
                    amounts[child][index][0] += balance
        lines, net = [], [0.0] * len(periods)
        for use, title, sign in (('sale', _("Sales Taxes"), -1), ('purchase', _("Purchase Taxes"), 1), ('none', _("Other Taxes"), -1)):
            taxes = sorted((t for t in amounts if t.type_tax_use == use), key=lambda t: (t.sequence, t.name, t.id))
            if not taxes:
                continue
            total, children = [0.0] * len(periods), []
            for tax in taxes:
                values = []
                for index, (base, amount) in enumerate(amounts[tax]):
                    values += [sign * base, sign * amount]
                    total[index] += sign * amount
                    net[index] -= amount
                if options['show_zero'] or not self._is_zero(*values):
                    children.append(self._line(f'{use}/tax:{tax.id}', tax.display_name, values, 1, use, 'line', can_open=True))
            lines.append(self._line(use, title, [v for t in total for v in (None, t)], 0, None, 'section'))
            lines += children
        lines.append(self._line(
            'net', _("Net Tax Payable"), [v for n in net for v in (None, n)], 0, None, 'total'))
        labels = (_("Base"), _("Tax"))
        return {
            'column_groups': [{'label': p['label'], 'span': 2} for p in periods],
            'columns': [
                {'label': label, 'type': 'monetary', 'period': i}
                for i in range(len(periods)) for label in labels
            ],
            'lines': self._finish(lines),
        }

    @api.model
    def _tax_return_variants(self):
        """Official tax returns shipped with the country's accounting package."""
        country = self.env.company.account_fiscal_country_id or self.env.company.country_id
        generic = self.env.ref('account.generic_tax_report', raise_if_not_found=False)
        if not country or not generic:
            return self.env['account.report']
        return self.env['account.report'].sudo().search(
            [('root_report_id', '=', generic.id), ('country_id', '=', country.id)], order='sequence, id'
        ).filtered(lambda r: r.line_ids)

    @api.model
    def _report_tax_return(self, options):
        periods = self._periods('tax_return', options)
        variants = self._tax_return_variants()
        if not variants:
            return {
                'columns': self._statement_columns(periods), 'lines': [],
                'warnings': [_("The accounting package of your country has no tax return. Use the Tax Summary instead.")],
            }
        report = variants.filtered(lambda r: r.id == options['variant_id']) or variants[0]
        options['variant_id'] = report.id
        values = [self._tax_return_values(report, options, p) for p in periods]
        skipped = sorted({name for v in values for name in v['skipped']})
        lines = []

        def visit(line, level, parent):
            amounts = [v['lines'].get(line.id) for v in values]
            key = f'tline:{line.id}'
            has_value = any(a is not None for a in amounts)
            cells, types = self._statement_cells([a or 0.0 for a in amounts]) if has_value \
                else ([None] * len(self._statement_columns(periods)), None)
            tagged = any(e.engine == 'tax_tags' for e in line.expression_ids)
            lines.append(self._line(
                key, line.name, cells, level, parent, 'section' if line.children_ids else 'line', types, can_open=tagged))
            for child in line.children_ids.sorted('sequence'):
                visit(child, level + 1, key)

        for line in report.line_ids.filtered(lambda l: not l.parent_id).sorted('sequence'):
            visit(line, 0, None)
        warnings = []
        if skipped:
            warnings.append(_("These lines need manual input and are not calculated: %s", ', '.join(skipped)))
        return {
            'columns': self._statement_columns(periods), 'lines': self._finish(lines), 'warnings': warnings,
            'variants': [{'id': v.id, 'name': v.name} for v in variants],
        }

    @api.model
    def _tax_return_values(self, report, options, period):
        """Evaluate the lines of an official return: tax tags first, then the formulas on top."""
        by_tag = defaultdict(float)
        for tag, inverted, balance in self.env['account.move.line']._read_group(
            self._tax_domain(options, period) + [('tax_tag_ids', '!=', False)],
            ['tax_tag_ids', 'tax_tag_invert'], ['balance:sum'],
        ):
            by_tag[tag.id] += (-balance if inverted else balance) * (-1 if tag.tax_negate else 1)
        expressions = report.line_ids.expression_ids
        by_name = {(e.report_line_id.code, e.label): e for e in expressions if e.report_line_id.code}
        cache, skipped = {}, set()

        def evaluate(expression):
            if expression.id in cache:
                return cache[expression.id]
            cache[expression.id] = 0.0  # guards against formulas referring to each other
            value = 0.0
            if expression.engine == 'tax_tags':
                tags = self.env['account.account.tag']._get_tax_tags(expression.formula, report.country_id.id)
                value = sum(by_tag[tag.id] for tag in tags)
            elif expression.engine == 'aggregation':
                value = self._evaluate_formula(expression, by_name, evaluate, skipped)
            else:
                skipped.add(expression.report_line_name)
            cache[expression.id] = value
            return value

        columns = report.column_ids.mapped('expression_label') or ['balance']
        lines = {}
        for line in report.line_ids:
            expression = line.expression_ids.filtered(lambda e: e.label == columns[0])[:1]
            if expression:
                lines[line.id] = evaluate(expression)
        return {'lines': lines, 'skipped': skipped}

    @api.model
    def _evaluate_formula(self, expression, by_name, evaluate, skipped):
        """Safely compute `CODE.label + 2 * OTHER.label` without running it as Python."""
        if expression.formula == 'sum_children':
            children = expression.report_line_id.children_ids.expression_ids
            return sum(evaluate(e) for e in children if e.label == expression.label)
        operators = {
            ast.Add: lambda a, b: a + b, ast.Sub: lambda a, b: a - b,
            ast.Mult: lambda a, b: a * b, ast.Div: lambda a, b: a / b if b else 0.0,
        }

        def compute(node):
            if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
                return node.value
            if isinstance(node, ast.BinOp) and type(node.op) in operators:
                return operators[type(node.op)](compute(node.left), compute(node.right))
            if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
                return -compute(node.operand) if isinstance(node.op, ast.USub) else compute(node.operand)
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
                target = by_name.get((node.value.id, node.attr))
                if target:
                    return evaluate(target)
            raise ValueError

        try:
            value = compute(ast.parse(expression.formula.strip(), mode='eval').body)
        except (ValueError, SyntaxError):
            skipped.add(expression.report_line_name)
            return 0.0
        condition = expression.subformula
        if condition:
            match = re.fullmatch(r'(if_above|if_below)\(\w+\((-?[\d.]+)\)\)', condition.strip())
            if not match:
                skipped.add(expression.report_line_name)
            elif (match[1] == 'if_above') != (value > float(match[2])):
                value = 0.0
        return value

    # ------------------------------------------------------------------
    # Drill-down
    # ------------------------------------------------------------------

    @api.model
    def _line_domain(self, code, options, line_id, period):
        """(model, domain) of the records behind a line."""
        section, _sep, key = line_id.rpartition('/')
        base = self._base_domain(options, period['from'], period['to'])
        as_of = self._base_domain(options, end=period['to'])
        kind, _sep, number = key.partition(':')
        record_id = int(number) if number.isdigit() else 0
        model = 'account.move.line'

        if code == 'balance_sheet':
            if key == 'current_earnings':
                domain = as_of + [
                    ('date', '>=', self._fiscal_start(period['to'])), ('account_id.account_type', 'in', EARNINGS_TYPES)]
            elif key == 'previous_earnings':
                domain = as_of + [
                    '|', ('account_id.account_type', '=', 'equity_unaffected'),
                    '&', ('account_id.account_type', 'in', EARNINGS_TYPES),
                    ('date', '<', self._fiscal_start(period['to']))]
            elif kind == 'acc':
                domain = as_of + [('account_id', '=', record_id)]
            else:
                types = {
                    'bank': 'asset_cash', 'receivable': 'asset_receivable', 'other_current': 'asset_current',
                    'prepayments': 'asset_prepayments', 'fixed_assets': 'asset_fixed',
                    'non_current_assets': 'asset_non_current', 'payable': 'liability_payable',
                    'credit_card': 'liability_credit_card', 'other_liabilities': 'liability_current',
                    'non_current_liabilities': 'liability_non_current', 'capital': 'equity',
                }
                domain = as_of + [('account_id.account_type', '=', types.get(key))]
        elif code == 'profit_loss':
            types = next((i['types'] for i in self._profit_loss_spec() if i['id'] == key), [])
            if options['analytic_ids']:
                model = 'account.analytic.line'
                domain = self._analytic_domain(options, period) + (
                    [('general_account_id', '=', record_id)] if kind == 'acc'
                    else [('general_account_id.account_type', 'in', types)])
            else:
                domain = base + (
                    [('account_id', '=', record_id)] if kind == 'acc' else [('account_id.account_type', 'in', types)])
        elif code == 'cash_flow':
            traced = self._cash_flow_data(options, period).get((section, record_id), [0.0, []])[1]
            domain = base + [
                '|', ('id', 'in', traced),
                '&', ('account_id', '=', record_id),
                ('move_id.line_ids.account_id.account_type', '=', 'asset_cash')]
        elif code in ('trial_balance', 'general_ledger'):
            domain = base + [('account_id', '=', record_id)]
        elif code == 'partner_ledger':
            domain = base + self._ledger_domain(code, options) + [('partner_id', '=', record_id or False)]
        elif code in ('aged_receivable', 'aged_payable'):
            account_type = 'asset_receivable' if code == 'aged_receivable' else 'liability_payable'
            items = self._aged_items(options, account_type, fields.Date.to_date(options['date_to']))
            domain = [('id', 'in', [i[0] for i in items if (i[1] or 0) == record_id])]
        elif code == 'tax_summary':
            tax = self.env['account.tax'].browse(record_id)
            groups = self.env['account.tax'].search([('children_tax_ids', 'in', tax.ids)])
            domain = self._tax_domain(options, period) + [
                '|', ('tax_line_id', '=', record_id), ('tax_ids', 'in', (tax | groups).ids)]
        elif code == 'tax_return':
            line = self._tax_return_variants().line_ids.filtered(lambda l: l.id == record_id)
            tags = self.env['account.account.tag']
            for expression in line.expression_ids.filtered(lambda e: e.engine == 'tax_tags'):
                tags |= tags._get_tax_tags(expression.formula, line.report_id.country_id.id)
            domain = self._tax_domain(options, period) + [('tax_tag_ids', 'in', tags.ids)]
        else:
            raise UserError(_("This line has no details to show."))
        return model, [
            (leaf[0], leaf[1], fields.Date.to_string(leaf[2])) if isinstance(leaf, tuple) and isinstance(leaf[2], date) else leaf
            for leaf in domain
        ]

    # ------------------------------------------------------------------
    # Exports
    # ------------------------------------------------------------------

    @api.model
    def _export_data(self, code, options, unfolded, unfold_all):
        """The report as shown on screen: only the lines the user has unfolded."""
        report = self.get_report(code, options)
        unfolded = set(unfolded or [])
        visible, open_ids, count = [], set(), 0
        for line in report['lines']:
            if line['parent'] and line['parent'] not in open_ids:
                continue
            visible.append(line)
            is_open = line['has_children'] and (unfold_all or line['id'] in unfolded)
            if is_open:
                open_ids.add(line['id'])
            if is_open and line['lazy']:
                children = self.get_children(code, options, line['id'], 0, EXPORT_LIMIT)
                visible += children['lines']
                count += len(children['lines'])
                if children['more'] or count > EXPORT_LIMIT:
                    raise UserError(_("This export is too large. Choose a shorter period or unfold fewer lines."))
        report['lines'] = visible
        return report
