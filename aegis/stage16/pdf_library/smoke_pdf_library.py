"""Offline image check using only installed production dependencies."""
import io
import json
import pathlib
import subprocess
import sys
import types

from pypdf import PdfWriter
from pypdf.generic import DictionaryObject, NameObject, DecodedStreamObject
from fastapi import FastAPI

assert sys.version_info >= (3, 10)
writer = PdfWriter()
page = writer.add_blank_page(width=612, height=792)
font = DictionaryObject({NameObject('/Type'): NameObject('/Font'),
                         NameObject('/Subtype'): NameObject('/Type1'),
                         NameObject('/BaseFont'): NameObject('/Helvetica')})
page[NameObject('/Resources')] = DictionaryObject({NameObject('/Font'):
    DictionaryObject({NameObject('/F1'): writer._add_object(font)})})
stream = DecodedStreamObject()
stream.set_data(b'BT /F1 12 Tf 50 700 Td (KALIL private library fixture) Tj ET')
page[NameObject('/Contents')] = writer._add_object(stream)
blob = io.BytesIO()
writer.write(blob)
worker = pathlib.Path(__file__).with_name('pdf_worker.py')
result = subprocess.run([sys.executable, '-I', str(worker)], input=blob.getvalue(),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60,
                        env={'LANG': 'C.UTF-8'})
payload = json.loads(result.stdout)
assert result.returncode == 0 and payload['ok'] and payload['version'] == 1
assert payload['page_count'] == 1
assert 'KALIL private library fixture' in payload['pages'][0]['text']

# Registration is checked with isolated auth helpers; no live DB or model access.
stub = types.ModuleType('app')
stub.tenant_context = lambda: ('fixture-org', 'fixture-owner')
stub.scoped_connection = lambda *args: None
stub.require_portal_role = lambda *args, **kwargs: None
stub.portal_audit = lambda *args, **kwargs: None
sys.modules['app'] = stub
from report_library import install_report_library
app = FastAPI()
install_report_library(app)
paths = {route.path for route in app.routes}
assert '/api/report-library/documents' in paths
assert '/api/report-library/search' in paths
print('Private PDF extraction and report-library route registration passed.')
