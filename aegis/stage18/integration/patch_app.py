"""Add source intake to the verified Stage17 app; preserve existing routes."""
from pathlib import Path

path = Path('/app/app.py')
source = path.read_text()
if 'install_source_intake' in source:
    raise SystemExit('Source Code Intake is already installed')
required = ('code_explorer_repository = install_code_explorer(app)',
            'install_explanations(app, code_explorer_repository, tenant_context)',
            'def scoped_connection(', 'def require_portal_role(')
if not all(value in source for value in required):
    raise SystemExit('Expected Stage17 Core integration is missing')
addition = ('\nfrom source_intake.source_intake import install_source_intake\n'
            'source_intake_repository = install_source_intake(app)\n')
compile(source + addition, str(path), 'exec')
path.write_text(source + addition)
