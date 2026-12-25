{
    'name': 'WoSpace Financial Reports',
    'summary': 'Interactive financial reports for Odoo Community',
    'description': """
Interactive accounting reports for Odoo Community: balance sheet, profit and loss, cash flow,
executive summary, trial balance, general ledger, partner ledger, aged balances and tax reports.
Every report opens on screen with drill-down and exports to Excel and PDF.
    """,
    'author': 'CubicIt',
    'category': 'Accounting/Accounting',
    'version': '18.0.1.0.0',
    'license': 'LGPL-3',
    'depends': ['account', 'web'],
    'data': [
        'report/financial_report_templates.xml',
        'views/financial_report_menus.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'wospace_financial_reports/static/src/**/*',
        ],
    },
    'images': ['static/description/icon.png'],
    'installable': True,
}
