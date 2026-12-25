# Copyright 2019 Ecosoft Co., Ltd. (http://ecosoft.co.th)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl.html).

from datetime import date
from zipfile import is_zipfile

from odoo.tests import common
from odoo.addons.stock_card_report.controllers.main import StockCardReportXlsxController


class TestStockCard(common.TransactionCase):
    def setUp(self):
        super().setUp()

        # Create uom:
        uom_id = self.ref("uom.product_uom_unit")

        # Create products:
        self.product_A = self.env["product.product"].create(
            {
                "name": "Product A",
                "type": "consu",
                "is_storable": True,
                "uom_id": uom_id,
                "uom_po_id": uom_id,
            }
        )

        # Create location:
        self.location_1 = self.env.ref("stock.stock_location_stock")
        self.location_2 = self.env.ref("stock.stock_location_customers")

        # Create operation type:
        operation_type = self.env.ref("stock.picking_type_in")

        # Create stock picking:
        picking = self.env["stock.picking"].create(
            {
                "location_id": self.location_2.id,
                "location_dest_id": self.location_1.id,
                "picking_type_id": operation_type.id,
            }
        )
        self.env["stock.move"].create(
            {
                "name": self.product_A.name,
                "product_id": self.product_A.id,
                "product_uom_qty": 50.000,
                "product_uom": self.product_A.uom_id.id,
                "picking_id": picking.id,
                "location_id": self.location_2.id,
                "location_dest_id": self.location_1.id,
            }
        )
        picking.action_confirm()
        picking.move_ids_without_package.quantity = 50.000
        picking.button_validate()

        self.report = self.env["report.stock.card.report"].create(
            {"product_ids": [(6, 0, self.product_A.ids)], "location_id": self.location_1.id}
        )

    def test_html(self):
        html = self.report.get_html(given_context={"active_id": self.report.id})["html"]
        self.assertIn(self.product_A.name, html)

    def test_qweb(self):
        self.report.action_generate_lines()
        action = self.env.ref("stock_card_report.action_stock_card_report_pdf")
        html, report_format = action._render_qweb_html(action.report_name, self.report.ids)
        self.assertEqual(report_format, "html")
        self.assertIn(self.product_A.name.encode(), html)

    def test_xlsx(self):
        output = StockCardReportXlsxController()._build_stock_card_xlsx(self.report)
        self.assertTrue(is_zipfile(output))

    def test_print(self):
        self.assertEqual(self.report.print_report("qweb")["report_type"], "qweb-pdf")
        self.assertEqual(self.report.print_report("xlsx")["type"], "ir.actions.act_url")


class TestStockCardReport(common.TransactionCase):
    def setUp(self):
        super().setUp()

        # Create uom:
        uom_id = self.ref("uom.product_uom_unit")

        # Create products:
        self.product_A = self.env["product.product"].create(
            {
                "name": "Product A",
                "type": "consu",
                "is_storable": True,
                "uom_id": uom_id,
                "uom_po_id": uom_id,
            }
        )
        self.product_B = self.env["product.product"].create(
            {
                "name": "Product B",
                "type": "consu",
                "is_storable": True,
                "uom_id": uom_id,
                "uom_po_id": uom_id,
            }
        )

        # Create location:
        self.location_1 = self.env.ref("stock.stock_location_stock")
        self.location_2 = self.env.ref("stock.stock_location_customers")

        # Create operation type:
        operation_type = self.env.ref("stock.picking_type_in")

        # Create stock picking:
        picking_1 = self.env["stock.picking"].create(
            {
                "location_id": self.location_2.id,
                "location_dest_id": self.location_1.id,
                "picking_type_id": operation_type.id,
            }
        )
        self.env["stock.move"].create(
            {
                "name": self.product_A.name,
                "product_id": self.product_A.id,
                "product_uom_qty": 50.000,
                "product_uom": self.product_A.uom_id.id,
                "picking_id": picking_1.id,
                "location_id": self.location_2.id,
                "location_dest_id": self.location_1.id,
            }
        )
        picking_1.action_confirm()
        picking_1.move_ids_without_package.quantity = 50.000
        picking_1.button_validate()

        picking_2 = self.env["stock.picking"].create(
            {
                "location_id": self.location_2.id,
                "location_dest_id": self.location_1.id,
                "picking_type_id": operation_type.id,
            }
        )
        self.env["stock.move"].create(
            {
                "name": self.product_B.name,
                "product_id": self.product_B.id,
                "product_uom_qty": 100.000,
                "product_uom": self.product_B.uom_id.id,
                "picking_id": picking_2.id,
                "location_id": self.location_2.id,
                "location_dest_id": self.location_1.id,
            }
        )
        picking_2.action_confirm()
        picking_2.move_ids_without_package.quantity = 100.000
        picking_2.button_validate()

    def test_reports(self):
        report = self.env["report.stock.card.report"].create(
            {
                "product_ids": [(6, 0, [self.product_A.id, self.product_B.id])],
                "location_id": self.location_1.id,
            }
        )
        report.action_generate_lines()
        self.assertEqual(sum(report.line_ids.mapped("product_in")), 150.0)
        report.print_report("qweb")
        report.print_report("xlsx")

    def test_get_report_html(self):
        report = self.env["report.stock.card.report"].create(
            {
                "product_ids": [(6, 0, [self.product_A.id, self.product_B.id])],
                "location_id": self.location_1.id,
            }
        )
        report._compute_results()
        report.get_html(given_context={"active_id": report.id})

    def test_wizard_date_range(self):
        warehouse = self.env.ref("stock.warehouse0")
        wizard = self.env["stock.card.report.wizard"].create(
            {
                "date_from": date(2025, 1, 1),
                "date_to": date(2025, 1, 28),
                "product_ids": [(6, 0, (self.product_A | self.product_B).ids)],
                "warehouse_id": warehouse.id,
            }
        )
        values = wizard._prepare_stock_card_report()
        self.assertEqual(values["date_from"], wizard.date_from)
        self.assertEqual(values["date_to"], wizard.date_to)
        self.assertEqual(values["location_id"], warehouse.lot_stock_id.id)
        self.assertEqual(wizard.button_export_html()["type"], "ir.actions.client")
        self.assertEqual(wizard.button_export_pdf()["report_type"], "qweb-pdf")
        self.assertEqual(wizard.button_export_xlsx()["type"], "ir.actions.act_url")
