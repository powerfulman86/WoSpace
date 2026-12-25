from odoo import api, fields, models
from odoo.tools import format_amount, format_date


class FinancialReportPdf(models.AbstractModel):
    _name = 'report.wospace_financial_reports.report_pdf'
    _description = 'Financial Report PDF'

    @api.model
    def _get_report_values(self, docids, data=None):
        # The controller already computed the report with the user's own access rights.
        report = (data or {}).get('report') or {}
        currency = self.env.company.currency_id

        def show(cell):
            value, kind = cell['value'], cell['type']
            if value is None or value == '':
                return ''
            if kind == 'monetary':
                return format_amount(self.env, currency.round(value) + 0.0, currency).replace(currency.symbol, '').strip()
            if kind == 'percent':
                return f'{value:,.1f}%'
            if kind == 'number':
                return f'{value:,.2f}'
            if kind == 'date':
                return format_date(self.env, fields.Date.to_date(value))
            return value

        # wkhtmltopdf does not know the CSS logical properties (padding-inline-start).
        rtl = self.env['res.lang']._get_data(code=self.env.lang or 'en_US').direction == 'rtl'
        return {
            'docs': self.env.company, 'report': report, 'show': show, 'currency': currency,
            'indent_side': 'right' if rtl else 'left',
        }
