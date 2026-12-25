{
    'name': "Product Enhancements",

    'summary': "Short (1 phrase/line) summary of the module's purpose",

    'description': """
Long description of module's purpose
    """,

    'author': "CubitIt",
    'category': 'Sales/Sales',
    'version': '18.0.0.1',
    'installable': True,
    'application': False,
    'auto_install': False,
    'license': 'LGPL-3',
    # any module necessary for this one to work correctly
    'depends': ['web', 'product'],

    # always loaded
    'data': [
        # 'security/ir.model.access.csv',
        'views/product_product_views.xml',
        'views/product_template_views.xml',
    ],
    # only loaded in demonstration mode
    'demo': [
        'demo/demo.xml',
    ],
    'images': ['static/description/icon.png'],
    'assets': {
        'web.assets_backend': [
            'product_enhancement/static/src/js/list_line_number.js',
            ('after', 'web/static/src/views/list/list_renderer.xml',
             'product_enhancement/static/src/xml/list_line_number.xml'),
        ],
    },
}
