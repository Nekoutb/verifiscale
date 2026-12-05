{
    "name": "VeriFiscale",
    "version": "19.0.1.4.0",
    "summary": "Fiscal audit for Cameroon: taxpayers, audit cases, "
    "accounting imports, legal controls (CGI, SYSCOHADA, LPF)",
    "description": """
VeriFiscale
===========
Fiscal-audit application for Cameroon (CGI 2025, SYSCOHADA Révisé, LPF).
Manages taxpayers and audit cases, imports accounting files or reads the
same-instance General Ledger when allowed, and runs legal controls that
return findings with a legal reference and an estimated impact in XAF.
""",
    "category": "Accounting/Fiscal Audit",
    "author": "VeriFiscale",
    "license": "LGPL-3",
    "depends": ["base", "mail", "web", "auth_signup"],
    "data": [
        "security/verifiscale_security.xml",
        "security/ir.model.access.csv",
        "security/verifiscale_rules.xml",
        "security/verifiscale_case_rules.xml",
        "data/verifiscale_cron.xml",
        "data/verifiscale_control_data.xml",
        "views/res_config_settings_views.xml",
        "views/verifiscale_dataset_views.xml",
        "views/verifiscale_payroll_views.xml",
        "views/verifiscale_file_views.xml",
        "views/verifiscale_gl_pull_views.xml",
        "views/verifiscale_control_views.xml",
        "views/verifiscale_is_analysis_views.xml",
        "views/verifiscale_compliance_views.xml",
        "views/verifiscale_audit_case_views.xml",
        "views/verifiscale_taxpayer_views.xml",
        "views/verifiscale_brigade_views.xml",
        "views/verifiscale_sector_benchmark_views.xml",
        "views/verifiscale_audit_log_views.xml",
        "views/verifiscale_invite_views.xml",
        "views/verifiscale_legacy_import_views.xml",
        "report/verifiscale_case_report.xml",
        "views/verifiscale_menus.xml",
    ],
    "demo": ["demo/verifiscale_demo.xml"],
    "assets": {
        "web.assets_backend": ["verifiscale/static/src/**/*"],
        "web.assets_tests": ["verifiscale/static/tests/tours/**/*"],
    },
    "application": True,
    "installable": True,
}
