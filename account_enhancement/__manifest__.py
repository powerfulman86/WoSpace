{
    'name': "Account Enhancements",

    'summary': "Short (1 phrase/line) summary of the module's purpose",

    'description': """
Long description of module's purpose
    """,
    'author': "CubitIt",
    'summary': 'Invoices & Payments',
    'version': '18.0.0.2',
    'installable': True,
    'application': False,
    'auto_install': False,
    'license': 'LGPL-3',
    # any module necessary for this one to work correctly
    'depends': ['web', 'account', 'base', 'base_enhancement', 'om_account_accountant'],

    # always loaded
    'data': [
        'report/account_invoice_line_number.xml',
        'security/ir.model.access.csv',
        'views/master_data_menus.xml',
        'views/views.xml',
        'views/templates.xml',
    ],
    # only loaded in demonstration mode
    'demo': [
        'demo/demo.xml',
    ],
    'images': ['static/description/icon.png'],
    'assets': {
        'web.assets_backend': [
            'account_enhancement/static/src/js/list_line_number.js',
            ('after', 'web/static/src/views/list/list_renderer.xml',
             'account_enhancement/static/src/xml/list_line_number.xml'),
        ],
    },
}
