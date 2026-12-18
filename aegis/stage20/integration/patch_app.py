"""Register Settings integrations on the verified Stage19 private-PDF base."""
from pathlib import Path


def patched(source):
    if any(marker in source for marker in ('install_gitlab_settings', 'install_capabilities', 'install_report_context', 'KALIL_INTEGRATIONS_V1')):
        raise ValueError('Settings integration registration is already present')
    required = ('code_explorer_repository = install_code_explorer(app)',
                'source_intake_repository = install_source_intake(app)',
                'assessment_context_repository = install_assessment_context(app)',
                'install_report_library(app)', 'def scoped_connection(', 'def tenant_context(',
                'def require_portal_role(', 'def portal_audit(')
    if not all(value in source for value in required):
        raise ValueError('The supported Stage19 private-PDF integration is missing')
    result = source + ('\n# KALIL_INTEGRATIONS_V1: private Settings integrations.\n'
        'from integrations.gitlab_settings import install_gitlab_settings\n'
        'from integrations.capabilities import install_capabilities\n'
        'from integrations.report_context import install_report_context\n'
        'install_gitlab_settings(app)\n'
        'install_capabilities(app)\n'
        'install_report_context(app)\n')
    compile(result, '/app/app.py', 'exec')
    return result


if __name__ == '__main__':
    path = Path('/app/app.py')
    path.write_text(patched(path.read_text()))
