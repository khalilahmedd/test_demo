"""Offline source ZIP -> preserved source -> graph -> Qwen-context smoke test."""
import hashlib
import io
import os
import sys
import types
import zipfile
from fastapi import FastAPI

os.environ['KALIL_SOURCE_RUNNER']='false'
stub=types.ModuleType('app')
stub.tenant_context=lambda: ('00000000-0000-0000-0000-000000000001','fixture-owner')
stub.scoped_connection=lambda *args: None
stub.require_portal_role=lambda *args,**kwargs: None
stub.portal_audit=lambda *args,**kwargs: None
sys.modules['app']=stub

from code_explorer import install_code_explorer, validate_snapshot
from architecture_qwen import install_explanations, build_context
from source_intake.analyzer import analyze_archive, retrieve_ranges
from source_intake.source_intake import install_source_intake, validate_analysis
from source_intake.source_worker import analyze_isolated

source='\n'.join(['# Fictional fixture']*200)+'\n\ndef calculate_total(items):\n    return sum(item["price"] for item in items)\n'
data=io.BytesIO()
with zipfile.ZipFile(data,'w',zipfile.ZIP_DEFLATED) as archive:
    archive.writestr('service/orders.py',source)
raw=data.getvalue()
revision='archive:sha256:'+hashlib.sha256(raw).hexdigest()
kwargs={'application':'Fictional sample','revision':revision,'label':'Source smoke fixture',
        'captured_at':'2026-12-18T00:00:00Z','strip_root':False,'subpath':''}
result=analyze_isolated(raw,**kwargs)
validate_analysis(result,application=kwargs['application'],revision=revision,label=kwargs['label'])
graph=validate_snapshot(result['snapshot'])
file=result['files'][0]
assert file['text']==source and file['sha256']==hashlib.sha256(source.encode()).hexdigest()
node=next(n for n in graph['nodes'] if n['kind']=='function')
ranges=retrieve_ranges(result['files'],node,'How is the total calculated?')
context,prompt,digest=build_context(graph,node['id'],'How is the total calculated?',source_evidence=ranges)
assert any('return sum' in part['text'] and part['start_line']>200 for part in context['source_evidence'])
assert digest==hashlib.sha256(prompt).hexdigest()
app=FastAPI()
repo=install_code_explorer(app)
install_explanations(app,repo,stub.tenant_context)
source_repo=install_source_intake(app)
assert app.state.source_intake_repository is source_repo
paths={route.path for route in app.routes}
assert '/api/source-code/uploads' in paths
assert '/api/source-code/jobs' in paths
assert '/api/code-explorer/snapshots/{snapshot_id}/explain' in paths
print('Offline source acquisition, isolated analysis, exact source retrieval and route registration passed.')
