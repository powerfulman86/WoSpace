from lxml import etree

from odoo.tests import TransactionCase, new_test_user
from odoo.tools.safe_eval import safe_eval


class MasterDataCase(TransactionCase):
    """Checks the read-only Master Data menu of an application."""

    def check_master_data(self, module, groups):
        root = self.env.ref(f'{module}.menu_master_data')
        menus = self.env['ir.ui.menu'].with_context(**{'ir.ui.menu.full_list': True}).search(
            [('id', 'child_of', root.id), ('action', '!=', False)])
        self.assertTrue(menus)
        features = menus.groups_id.filtered(lambda group: group not in root.groups_id)

        outsider = new_test_user(self.env, f'{module}_outsider', 'base.group_user')
        outsider.groups_id += features
        self.assertNotIn(root.id, self.env['ir.ui.menu'].with_user(outsider).load_menus(False))

        for group in groups:
            user = new_test_user(self.env, f'{module}_{group}', group)
            user.groups_id += features
            visible = self.env['ir.ui.menu'].with_user(user).load_menus(False)
            for menu in menus:
                with self.subTest(group=group, menu=menu.complete_name):
                    self.assertIn(menu.id, visible)
                    action = menu.action
                    context = safe_eval(action.context, {'uid': user.id})
                    for key in ('create', 'edit', 'delete'):
                        self.assertIs(context[key], False)
                    self.assertTrue(context['master_data_readonly'])
                    # Open the screens as this user, with the columns they show.
                    model = self.env[action.res_model].with_user(user).with_context(**context)
                    domain = safe_eval(action.domain or '[]', {'uid': user.id})
                    views = model.get_views([*action.views, (False, 'search')])
                    for view_type in action.view_mode.split(','):
                        arch = etree.fromstring(views['views'][view_type]['arch'])
                        names = {node.get('name') for node in arch.xpath('//field[not(ancestor::field)]')}
                        model.search(domain, limit=3).read(list(names))
