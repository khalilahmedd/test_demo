"""Register additive Code Explorer routes without replacing existing app code."""
from pathlib import Path

path = Path('/app/app.py')
source = path.read_text()
if 'install_code_explorer' in source:
    raise SystemExit('Code Explorer routes are already installed')
required = ('def scoped_connection(', 'def tenant_context(',
            'def require_portal_role(', 'def portal_audit(')
if not all(item in source for item in required):
    raise SystemExit('Expected Core authorization helpers are missing')
addition = ('\nfrom code_explorer import install_code_explorer\n'
            'from architecture_qwen import install_explanations\n'
            'code_explorer_repository = install_code_explorer(app)\n'
            'install_explanations(app, code_explorer_repository, tenant_context)\n')
compile(source + addition, str(path), 'exec')
path.write_text(source + addition)
