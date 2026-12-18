import hashlib
import io
import json
import unittest
import zipfile
from fastapi import HTTPException

from source_intake.analyzer import analyze_archive, retrieve_ranges
from architecture_qwen import build_context


def sample():
    source='\n'.join(['# documentation']*300)+'\n\ndef total(items):\n    return sum(items)\n'
    stream=io.BytesIO()
    with zipfile.ZipFile(stream,'w',zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('app.py',source)
    raw=stream.getvalue()
    return analyze_archive(raw,'Sample','archive:sha256:'+hashlib.sha256(raw).hexdigest(),
        'Fixture','2026-12-18T00:00:00Z')


class SourceQwenTest(unittest.TestCase):
    def test_relevant_function_beyond_file_prefix_is_supplied_and_hashed(self):
        result=sample()
        node=next(n for n in result['snapshot']['nodes'] if n['kind']=='function')
        ranges=retrieve_ranges(result['files'],node,'How is total computed?')
        context,raw,digest=build_context(result['snapshot'],node['id'],'How is total computed?',source_evidence=ranges)
        self.assertIn('return sum(items)',context['source_evidence'][0]['text'])
        self.assertGreater(context['source_evidence'][0]['start_line'],300)
        self.assertEqual(digest,hashlib.sha256(raw).hexdigest())
        self.assertEqual(json.loads(raw),context)
        self.assertEqual(context['generation_profile']['version'],'source-comprehension-v2')

    def test_ranges_from_other_files_are_rejected(self):
        result=sample();node=result['snapshot']['nodes'][0]
        ranges=retrieve_ranges(result['files'],node,'Explain total')
        ranges[0]['path']='other.py'
        with self.assertRaises(HTTPException) as raised:
            build_context(result['snapshot'],node['id'],'Explain total',source_evidence=ranges)
        self.assertEqual(raised.exception.detail,'EXPLAIN_SOURCE_INVALID')

    def test_original_imported_graph_still_works_without_source_capture(self):
        result=sample();node=result['snapshot']['nodes'][0]
        context,raw,_=build_context(result['snapshot'],node['id'],'Explain this file')
        self.assertNotIn('source_evidence',context)
        self.assertEqual(context['generation_profile']['version'],'code-comprehension-v1')
        self.assertLessEqual(len(raw),12000)

    def test_source_ranges_are_preserved_when_long_graph_metadata_is_trimmed(self):
        result=sample();graph=result['snapshot'];node=graph['nodes'][0]
        graph['coverage']['limitations']=['界'*490 for _ in range(8)]
        ranges=retrieve_ranges(result['files'],node,'Explain total')
        context,raw,_=build_context(graph,node['id'],'Explain total',source_evidence=ranges)
        self.assertEqual(context['source_evidence'],ranges)
        self.assertLessEqual(len(raw),12000)
        self.assertLess(context['limits']['coverage_limitations_supplied'],8)


if __name__=='__main__':
    unittest.main()
