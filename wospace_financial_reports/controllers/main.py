import io
import json
import logging
from datetime import date

from odoo import http
from odoo.exceptions import UserError
from odoo.http import content_disposition, request, serialize_exception
from odoo.tools.misc import html_escape, xlsxwriter

_logger = logging.getLogger(__name__)


class FinancialReportController(http.Controller):

    @http.route('/wospace_financial_reports/export', type='http', auth='user', methods=['POST'], readonly=True)
    def export(self, report, options, file_format, company_ids='[]', unfolded='[]', unfold_all='false', **_kwargs):
        # Downloads do not carry the company selection of the web client: without this,
        # every company of the user would be added up. Companies the user has no access to
        # are refused by `env.companies`.
        companies = [int(company_id) for company_id in json.loads(company_ids)]
        request.update_context(allowed_company_ids=companies or request.env.user.company_id.ids)
        try:
            return self._export(report, json.loads(options), file_format, json.loads(unfolded), unfold_all == 'true')
        except UserError as error:
            _logger.info("Financial report export refused: %s", error)
            # The format the web client turns into a readable message.
            return request.make_response(html_escape(json.dumps({
                'code': 200, 'message': 'Odoo Server Error', 'data': serialize_exception(error)})))

    def _export(self, report, options, file_format, unfolded, unfold_all):
        engine = request.env['wospace.financial.report']
        data = engine._export_data(report, options, unfolded, unfold_all)
        filename = f"{data['title']} {data['options']['date_to']}"
        if file_format == 'pdf':
            content = request.env['ir.actions.report']._render_qweb_pdf(
                'wospace_financial_reports.action_report_pdf', [request.env.company.id], data={'report': data})[0]
            mimetype, extension = 'application/pdf', 'pdf'
        else:
            content = self._xlsx(data)
            mimetype = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
            extension = 'xlsx'
        return request.make_response(content, headers=[
            ('Content-Type', mimetype),
            ('Content-Disposition', content_disposition(f'{filename}.{extension}')),
        ])

    def _xlsx(self, data):
        output = io.BytesIO()
        workbook = xlsxwriter.Workbook(output, {'in_memory': True})
        sheet = workbook.add_worksheet(data['title'][:31].replace('/', '-'))
        lang = request.env['res.lang']._get_data(code=request.env.lang or 'en_US')
        if lang.direction == 'rtl':
            sheet.right_to_left()
        digits = request.env.company.currency_id.decimal_places
        money = '#,##0' + ('.' + '0' * digits if digits else '')
        numbers = {'monetary': money, 'percent': '0.0"%"', 'number': '#,##0.00', 'date': 'yyyy-mm-dd', 'text': '@'}
        formats = {}

        def style(kind, level, value_type=None):
            key = (kind, min(level, 8), value_type)
            if key not in formats:
                props = {'font_name': 'Arial', 'font_size': 10}
                if kind in ('section', 'total', 'subtotal'):
                    props['bold'] = True
                if kind in ('section', 'total'):
                    props['bg_color'] = '#EEF1F4'
                if kind == 'total':
                    props['top'] = 1
                if value_type:
                    props['num_format'] = numbers[value_type]
                else:
                    props['indent'] = key[1]
                formats[key] = workbook.add_format(props)
            return formats[key]

        header = workbook.add_format({
            'font_name': 'Arial', 'font_size': 10, 'bold': True, 'bottom': 1, 'align': 'center', 'text_wrap': True})
        sheet.write_string(0, 0, data['title'], workbook.add_format({'font_name': 'Arial', 'font_size': 14, 'bold': True}))
        sheet.write_string(1, 0, data['company'], style('line', 0))
        sheet.write_string(2, 0, data['subtitle'], style('line', 0))
        row = 4
        if data['column_groups']:
            column = 1
            for group in data['column_groups']:
                if group['span'] > 1:
                    sheet.merge_range(row, column, row, column + group['span'] - 1, group['label'], header)
                else:
                    sheet.write_string(row, column, group['label'], header)
                column += group['span']
            row += 1
        sheet.write_string(row, 0, '', header)
        for index, column in enumerate(data['columns'], 1):
            sheet.write_string(row, index, column['label'], header)
        sheet.freeze_panes(row + 1, 1)
        for line in data['lines']:
            row += 1
            # write_string never interprets the text as a formula.
            sheet.write_string(row, 0, line['name'] or '', style(line['kind'], line['level']))
            for index, cell in enumerate(line['cells'], 1):
                fmt = style(line['kind'], line['level'], cell['type'])
                value = cell['value']
                if value is None or value == '':
                    sheet.write_blank(row, index, None, fmt)
                elif cell['type'] == 'date':
                    sheet.write_datetime(row, index, date.fromisoformat(value), fmt)
                elif cell['type'] == 'text':
                    sheet.write_string(row, index, str(value), fmt)
                else:
                    sheet.write_number(row, index, value, fmt)
        sheet.set_column(0, 0, 48)
        for index, column in enumerate(data['columns'], 1):
            sheet.set_column(index, index, {'date': 12, 'text': 26}.get(column['type'], 18))
        workbook.close()
        return output.getvalue()
