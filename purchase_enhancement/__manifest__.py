{
    'name': 'purchase_enhancement',
    'summary': "Short (1 phrase/line) summary of the module's purpose",
    'description': "\nLong description of module's purpose\n    ",
    'author': 'My Company',
    'website': 'https://www.yourcompany.com',
    'category': 'Supply Chain/Purchase',
    'version': '18.0.1.2.0',
    'depends': ['purchase_stock', 'base_enhancement'],
    'data': [
        'report/order_line_number_templates.xml',
        'views/order_line_number_views.xml',
        'security/ir_rule.xml',
             'security/ir.model.access.csv',
             'views/supervisor_menus.xml', 'views/master_data_menus.xml', 'views/views.xml', 'views/templates.xml'],
    'demo': ['demo/demo.xml'],
}
