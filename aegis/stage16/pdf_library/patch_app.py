"""Add the private report routes to the existing image without replacing app.py."""
from pathlib import Path

path = Path('/app/app.py')
source = path.read_text()
if 'install_report_library' in source:
    raise SystemExit('Report library routes are already installed')
required = ('def scoped_connection(', 'def tenant_context(',
            'def require_portal_role(', 'def portal_audit(')
if not all(item in source for item in required):
    raise SystemExit('Expected Core authorization helpers are missing')
addition = '\nfrom report_library import install_report_library\ninstall_report_library(app)\n'
compile(source + addition, str(path), 'exec')
path.write_text(source + addition)
