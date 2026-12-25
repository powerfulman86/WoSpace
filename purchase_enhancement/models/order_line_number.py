from odoo import api, fields, models


class PurchaseOrderLine(models.Model):
    _inherit = 'purchase.order.line'

    order_line_number = fields.Integer(string='Line No.', compute='_compute_order_line_number')

    @api.depends('order_id.order_line.sequence', 'order_id.order_line.display_type',
                 'order_id.order_line.is_downpayment')
    def _compute_order_line_number(self):
        numbers = {}
        for order in self.order_id:
            lines = order.order_line.filtered(
                lambda line: not line.display_type and not line.is_downpayment
            ).sorted('sequence')
            numbers.update((line, number) for number, line in enumerate(lines, start=1))
        for line in self:
            line.order_line_number = numbers.get(line, 0)
