import io
import json
import zipfile

from odoo import Command, http
from odoo.exceptions import AccessError, UserError
from odoo.tests import HttpCase, new_test_user, tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon


class ReportCase(AccountTestInvoicingCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.engine = cls.env['wospace.financial.report']
        cls.year = {'preset': 'custom', 'date_from': '2024-01-01', 'date_to': '2024-12-31'}
        data = cls.company_data
        cls.receivable = data['default_account_receivable']
        cls.payable = data['default_account_payable']
        cls.revenue = data['default_account_revenue']
        cls.expense = data['default_account_expense']
        cls.bank = data['default_journal_bank'].default_account_id
        cls.capital = cls.env['account.account'].create(
            {'code': '999001', 'name': 'Test Capital', 'account_type': 'equity'})
        cls.fixed = cls.env['account.account'].create(
            {'code': '999002', 'name': 'Test Machine', 'account_type': 'asset_fixed'})
        cls.entry('2023-01-01', (cls.bank, 10000), (cls.capital, -10000))
        cls.entry('2023-06-01', (cls.bank, 700), (cls.revenue, -700))
        cls.sale = cls.entry('2024-02-10', (cls.receivable, 1000), (cls.revenue, -1000), partner=cls.partner_a, due='2024-03-10')
        cls.entry('2024-03-01', (cls.expense, 300), (cls.payable, -300), partner=cls.partner_b, due='2024-04-01')
        cls.receipt = cls.entry('2024-04-15', (cls.bank, 400), (cls.receivable, -400), partner=cls.partner_a)
        cls.entry('2024-05-01', (cls.fixed, 2000), (cls.bank, -2000))
        (cls.sale + cls.receipt).line_ids.filtered(lambda l: l.account_id == cls.receivable).reconcile()

    @classmethod
    def entry(cls, day, *lines, partner=None, due=None, post=True, **line_values):
        move = cls.env['account.move'].create({
            'move_type': 'entry', 'date': day, 'journal_id': cls.company_data['default_journal_misc'].id,
            'line_ids': [Command.create({
                'account_id': account.id, 'name': 'test', 'partner_id': partner.id if partner else False,
                'debit': max(amount, 0), 'credit': max(-amount, 0), 'date_maturity': due, **line_values,
            }) for account, amount in lines],
        })
        if post:
            move.action_post()
        return move

    def lines(self, code, **options):
        self.report = self.engine.get_report(code, {**self.year, **options})
        return {line['id']: [c['value'] for c in line['cells']] for line in self.report['lines']}


@tagged('post_install', '-at_install')
class TestFinancialReports(ReportCase):

    def test_profit_and_loss(self):
        lines = self.lines('profit_loss')
        self.assertEqual(lines['revenue'], [1000])
        self.assertEqual(lines['net_profit'], [700])
        lines = self.lines('profit_loss', compare='last_year')
        self.assertEqual(lines['revenue'][:2], [1000, 700])
        self.assertAlmostEqual(lines['revenue'][2], 42.857, 2)

    def test_balance_sheet_balances(self):
        lines = self.lines('balance_sheet', compare='last_year')
        self.assertEqual(lines['assets'], lines['liabilities_equity'])
        self.assertEqual(lines['bank'][:2], [9100, 10700])
        self.assertEqual(lines['current_earnings'][:2], [700, 700])
        self.assertEqual(lines['previous_earnings'][:2], [700, 0])
        self.assertFalse(self.report['warnings'])

    def test_cash_flow_explains_cash(self):
        lines = self.lines('cash_flow')
        self.assertEqual(lines['opening'], [10700])
        self.assertEqual(lines['customers'], [400])
        self.assertEqual(lines['investing'], [-2000])
        self.assertEqual(lines['closing'], [9100])
        self.assertFalse(self.report['warnings'])
        self.assertEqual(self.lines('cash_flow', date_from='2023-01-01', date_to='2023-12-31')['financing'], [10000])

    def test_cash_flow_follows_outstanding_payments(self):
        """bank statement -> outstanding account -> payment -> customer"""
        journal = self.company_data['default_journal_bank']
        outstanding = self.env['account.account'].create(
            {'code': '999003', 'name': 'Outstanding', 'account_type': 'asset_current', 'reconcile': True})
        journal.inbound_payment_method_line_ids.payment_account_id = outstanding
        payment = self.entry('2024-07-01', (outstanding, 250), (self.receivable, -250), partner=self.partner_a)
        statement = self.entry('2024-07-05', (self.bank, 250), (outstanding, -250))
        before = self.lines('cash_flow')
        self.assertEqual((before['customers'], before['unclassified']), ([400], [250]))
        (payment + statement).line_ids.filtered(lambda l: l.account_id == outstanding).reconcile()
        after = self.lines('cash_flow')
        self.assertEqual((after['customers'], after['unclassified']), ([650], [0]))
        action = self.engine.open_line('cash_flow', self.year, f'customers/acc:{self.receivable.id}')
        self.assertIn(statement, self.env['account.move.line'].search(action['domain']).move_id)

    def test_trial_balance(self):
        lines = self.lines('trial_balance')
        total = lines['total']
        self.assertEqual(total[0], total[1])
        self.assertEqual(total[2:4], [3700, 3700])
        self.assertEqual(total[4], total[5])
        self.assertEqual(lines[f'acc:{self.revenue.id}'], [0, 0, 0, 1000, 0, 1000])
        self.assertEqual(lines['older_earnings'][1], 700)
        grouped = self.lines('trial_balance', hierarchy=True, compare='last_year')
        self.assertEqual(grouped['total'][:6], total)

    def test_general_ledger_running_balance(self):
        lines = self.lines('general_ledger')
        key = f'acc:{self.bank.id}'
        self.assertEqual(lines[key][-3:], [400, 2000, 9100])
        self.assertAlmostEqual(lines['total'][-1], 0)
        everything = self.engine.get_children('general_ledger', self.year, key)
        self.assertEqual([l['cells'][-1]['value'] for l in everything['lines']], [10700, 11100, 9100])
        first = self.engine.get_children('general_ledger', self.year, key, 0, 1)
        self.assertTrue(first['more'])
        second = self.engine.get_children('general_ledger', self.year, key, first['offset'], 1)
        self.assertEqual(second['lines'][0]['cells'][-1]['value'], 9100)

    def test_partner_ledger(self):
        lines = self.lines('partner_ledger')
        self.assertEqual(lines[f'partner:{self.partner_a.id}'][-3:], [1000, 400, 600])
        self.assertEqual(lines[f'partner:{self.partner_b.id}'][-1], -300)
        self.assertNotIn(f'partner:{self.partner_b.id}', self.lines('partner_ledger', account_kind='receivable'))
        children = self.engine.get_children('partner_ledger', self.year, f'partner:{self.partner_a.id}')
        self.assertEqual(children['lines'][-1]['cells'][-1]['value'], 600)

    def test_aged_balance_ignores_later_payments(self):
        key = f'partner:{self.partner_a.id}'
        # date, not due, 1-30, 31-60, 61-90, 91-120, older, total
        self.assertEqual(self.lines('aged_receivable', date_to='2024-03-01')[key], [None, 1000, 0, 0, 0, 0, 0, 1000])
        self.assertEqual(self.lines('aged_receivable', date_to='2024-04-14')[key], [None, 0, 0, 1000, 0, 0, 0, 1000])
        self.assertEqual(self.lines('aged_receivable', date_to='2024-12-31')[key], [None, 0, 0, 0, 0, 0, 600, 600])
        self.assertEqual(self.lines('aged_payable', date_to='2024-04-11')[f'partner:{self.partner_b.id}'][2], 300)

    def test_reports_agree(self):
        """The same amount must be found wherever it is shown."""
        sheet = self.lines('balance_sheet')
        self.assertEqual(self.lines('aged_receivable')['total'][-1], sheet['receivable'][0])
        self.assertEqual(self.lines('aged_payable')['total'][-1], sheet['payable'][0])
        self.assertEqual(self.lines('cash_flow')['closing'][0], sheet['bank'][0])
        self.assertEqual(self.lines('profit_loss')['net_profit'][0], sheet['current_earnings'][0])
        self.assertEqual(self.lines('partner_ledger')['total'][-1], sheet['receivable'][0] - sheet['payable'][0])
        self.lines('executive_summary')
        summary = {l['name']: l['cells'][0]['value'] for l in self.report['lines']}
        self.assertEqual(summary['Closing Bank Balance'], sheet['bank'][0])
        self.assertEqual(summary['Net Assets'], sheet['equity'][0])

    def test_drill_down_matches_amount(self):
        Item = self.env['account.move.line']
        for code, line_id, column in (
            ('balance_sheet', 'bank', 0), ('balance_sheet', 'previous_earnings', 0), ('balance_sheet', 'current_earnings', 0),
            ('profit_loss', f'revenue/acc:{self.revenue.id}', 0), ('profit_loss', 'expenses', 0),
            ('cash_flow', f'investing/acc:{self.fixed.id}', 0),
        ):
            with self.subTest(code=code, line=line_id):
                amount = self.lines(code)[line_id][column]
                domain = self.engine.open_line(code, self.year, line_id)['domain']
                self.assertAlmostEqual(abs(sum(Item.search(domain).mapped('balance'))), abs(amount))
        action = self.engine.open_line('general_ledger', self.year, f'acc:1/aml:{self.sale.line_ids[0].id}')
        self.assertEqual(action['res_id'], self.sale.id)

    def test_draft_and_journal_filters(self):
        self.entry('2024-08-01', (self.receivable, 50), (self.revenue, -50), post=False)
        self.assertEqual(self.lines('profit_loss')['revenue'], [1000])
        self.assertEqual(self.lines('profit_loss', draft=True)['revenue'], [1050])
        self.assertTrue(self.report['warnings'])
        sales = self.company_data['default_journal_sale'].ids
        self.assertEqual(self.lines('profit_loss', journal_ids=sales)['revenue'], [0])

    def test_analytic_filter_uses_the_share(self):
        plan = self.env['account.analytic.plan'].create({'name': 'Sites'})
        site, other = self.env['account.analytic.account'].create(
            [{'name': name, 'plan_id': plan.id} for name in ('Site A', 'Site B')])
        self.entry('2024-09-01', (self.expense, 200), (self.bank, -200),
                   analytic_distribution={site.id: 25, other.id: 75})
        self.assertEqual(self.lines('profit_loss', analytic_ids=site.ids)['expenses'], [50])
        self.assertEqual(self.lines('profit_loss', analytic_ids=(site + other).ids)['expenses'], [200])

    def test_tax_reports(self):
        tax = self.company_data['default_tax_sale']
        invoice = self.init_invoice('out_invoice', self.partner_a, '2024-10-01', amounts=[500], taxes=tax, post=True)
        refund = self.init_invoice('out_refund', self.partner_a, '2024-10-05', amounts=[100], taxes=tax, post=True)
        lines = self.lines('tax_summary')
        expected = [400, invoice.amount_tax - refund.amount_tax]
        self.assertEqual(lines[f'sale/tax:{tax.id}'], expected)
        self.assertEqual(lines['net'][1], expected[1])
        self.lines('tax_return')

    def test_tax_return_formulas(self):
        """An official return: signed tags and a formula on top of them."""
        country = self.env.company.account_fiscal_country_id
        report = self.env['account.report'].create({
            'name': 'Test Return', 'country_id': country.id, 'availability_condition': 'country',
            'root_report_id': self.env.ref('account.generic_tax_report').id,
            'column_ids': [Command.create({'name': 'Balance', 'expression_label': 'balance'})],
            'line_ids': [
                Command.create({'name': 'Sales', 'code': 'WFR_S', 'sequence': 1, 'expression_ids': [Command.create(
                    {'label': 'balance', 'engine': 'tax_tags', 'formula': 'wfr_sales'})]}),
                Command.create({'name': 'Half', 'code': 'WFR_H', 'sequence': 2, 'expression_ids': [Command.create(
                    {'label': 'balance', 'engine': 'aggregation', 'formula': 'WFR_S.balance / 2 - (1 + 1)'})]}),
            ],
        })
        plus = self.env['account.account.tag']._get_tax_tags('wfr_sales', country.id).filtered(lambda t: not t.tax_negate)
        self.assertEqual(len(plus), 1)
        tax = self.env['account.tax'].create({
            'name': 'WFR 10', 'amount': 10, 'type_tax_use': 'sale', 'country_id': country.id,
            'invoice_repartition_line_ids': [
                Command.create({'repartition_type': 'base', 'tag_ids': plus.ids}),
                Command.create({'repartition_type': 'tax'})],
            'refund_repartition_line_ids': [
                Command.create({'repartition_type': 'base'}), Command.create({'repartition_type': 'tax'})],
        })
        self.init_invoice('out_invoice', self.partner_a, '2024-10-01', amounts=[500], taxes=tax, post=True)
        lines = self.lines('tax_return', variant_id=report.id)
        sales, half = report.line_ids.sorted('sequence')
        self.assertEqual(lines[f'tline:{sales.id}'], [500])
        self.assertEqual(lines[f'tline:{half.id}'], [248])
        domain = self.engine.open_line('tax_return', {**self.year, 'variant_id': report.id}, f'tline:{sales.id}')['domain']
        self.assertEqual(sum(self.env['account.move.line'].search(domain).mapped('balance')), -500)

    def test_periods(self):
        def periods(start, end, mode, count=1):
            options = self.engine._normalize_options('profit_loss', {
                'preset': 'custom', 'date_from': start, 'date_to': end, 'compare': mode, 'compare_count': count})
            return [(str(p['from']), str(p['to'])) for p in self.engine._periods('profit_loss', options)][1:]
        self.assertEqual(periods('2024-03-01', '2024-03-31', 'previous', 2),
                         [('2024-02-01', '2024-02-29'), ('2024-01-01', '2024-01-31')])
        self.assertEqual(periods('2024-02-01', '2024-02-29', 'last_year'), [('2023-02-01', '2023-02-28')])
        self.assertEqual(periods('2024-01-10', '2024-01-19', 'previous'), [('2023-12-31', '2024-01-09')])

    def test_other_company_is_not_visible(self):
        other = self.setup_other_company(name='Other')
        move = self.env['account.move'].with_company(other['company']).create({
            'move_type': 'entry', 'date': '2024-02-01', 'journal_id': other['default_journal_misc'].id,
            'line_ids': [
                Command.create({'account_id': other['default_account_receivable'].id, 'debit': 5000}),
                Command.create({'account_id': other['default_account_revenue'].id, 'credit': 5000})]})
        move.action_post()
        engine = self.engine.with_context(allowed_company_ids=self.env.company.ids)
        report = engine.get_report('profit_loss', self.year)
        self.assertEqual(report['lines'][0]['cells'][0]['value'], 1000)

    def test_access(self):
        invoicing = new_test_user(self.env, 'wfr_invoicing', 'account.group_account_invoice', company_id=self.env.company.id)
        with self.assertRaises(AccessError):
            self.engine.with_user(invoicing).get_report('profit_loss', self.year)
        with self.assertRaises(AccessError):
            self.engine.with_user(invoicing).open_line('profit_loss', self.year, 'revenue')
        reader = new_test_user(self.env, 'wfr_reader', 'account.group_account_readonly', company_id=self.env.company.id)
        for code in self.engine._report_titles():
            with self.subTest(code=code):
                self.engine.with_user(reader).get_report(code, self.year)
        with self.assertRaises(UserError):
            self.engine.get_report('check_report_access')


@tagged('post_install', '-at_install')
class TestFinancialReportExport(ReportCase, HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        new_test_user(cls.env, 'wfr_export', 'account.group_account_readonly', company_id=cls.env.company.id)

    def export(self, code, file_format='xlsx', company_ids=(), **options):
        self.authenticate('wfr_export', 'wfr_export')
        return self.url_open('/wospace_financial_reports/export', data={
            'csrf_token': http.Request.csrf_token(self), 'report': code, 'file_format': file_format,
            'options': json.dumps({**self.year, **options}), 'unfold_all': 'true',
            'company_ids': json.dumps(list(company_ids))})

    def test_xlsx(self):
        self.sale.line_ids.name = '=1+1'  # must stay text, never become a formula
        for code in self.engine._report_titles():
            with self.subTest(code=code):
                response = self.export(code)
                self.assertEqual(response.status_code, 200)
                with zipfile.ZipFile(io.BytesIO(response.content)) as book:
                    self.assertIn('xl/worksheets/sheet1.xml', book.namelist())
                    self.assertNotIn(b'<f>', book.read('xl/worksheets/sheet1.xml'))

    def test_export_follows_the_company_selection(self):
        other = self.setup_other_company(name='Second Co')['company']
        stranger = self.env['res.company'].create({'name': 'Stranger Co'})
        user = self.env['res.users'].search([('login', '=', 'wfr_export')])
        user.company_ids += other
        def names(company_ids):
            response = self.export('balance_sheet', company_ids=company_ids)
            if not response.content.startswith(b'PK'):
                return response.text
            with zipfile.ZipFile(io.BytesIO(response.content)) as book:
                return book.read('xl/sharedStrings.xml').decode()
        self.assertNotIn('Second Co', names([]))
        self.assertNotIn('Second Co', names(self.env.company.ids))
        self.assertIn('Second Co', names([self.env.company.id, other.id]))
        self.assertIn('AccessError', names(stranger.ids))

    def test_pdf_template(self):
        for code in self.engine._report_titles():
            with self.subTest(code=code):
                data = self.engine._export_data(code, self.year, [], True)
                html = self.env['ir.actions.report']._render_qweb_html(
                    'wospace_financial_reports.action_report_pdf', self.env.company.ids, data={'report': data})[0].decode()
                self.assertIn(data['title'], html)
        self.assertIn('9,100.00', self.env['ir.actions.report']._render_qweb_html(
            'wospace_financial_reports.action_report_pdf', self.env.company.ids,
            data={'report': self.engine._export_data('balance_sheet', self.year, [], True)})[0].decode())
