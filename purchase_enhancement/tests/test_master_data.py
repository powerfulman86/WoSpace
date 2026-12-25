from odoo.tests import tagged

from odoo.addons.base_enhancement.tests.common import MasterDataCase


@tagged('post_install', '-at_install')
class TestMasterData(MasterDataCase):

    def test_master_data_is_read_only(self):
        self.check_master_data('purchase_enhancement', ['purchase.group_purchase_user'])
