from odoo.tests.common import TransactionCase


class TestExpectedCost(TransactionCase):
    def test_overhead_changes_recompute_expected_cost_and_invoice(self):
        partner = self.env.user.partner_id
        template = self.env["contracting.order.template"].create(
            {"name": "Cost test", "code": "CST"}
        )
        contract = self.env["contracting.order"].create({
            "partner_id": partner.id,
            "advisor_id": partner.id,
            "contractor_id": partner.id,
            "template_id": template.id,
            "contract_amount": 1000.0,
        })
        product = self.env["product.product"].create({"name": "Site overhead"})
        line = self.env["contracting.order.line"].create({
            "contract_id": contract.id,
            "product_id": product.id,
            "line_type": "overhead",
            "product_qty": 2.0,
            "price_unit": 100.0,
        })
        line.amount_to_invoice = 50.0
        self.assertEqual(contract.cost_expected, 200.0)
        self.assertEqual(contract.margin_expected, 800.0)
        self.assertEqual(contract.amount_to_invoice_expected, 250.0)

        line.product_qty = 4.0
        self.assertEqual(contract.cost_expected, 400.0)
        self.assertEqual(contract.margin_expected, 600.0)
        line.amount_to_invoice = 50.0
        self.assertEqual(contract.amount_to_invoice_expected, 125.0)

        # Preserve the simulated billing amount while changing only the contract total.
        contract.with_context(skip_contract_statistics_refresh=True).contract_amount = 1200.0
        self.assertEqual(contract.margin_expected, 800.0)
        self.assertEqual(contract.amount_to_invoice_expected, 150.0)
