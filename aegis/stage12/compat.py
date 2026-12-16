"""KALIL/SEC v0.2 blueprint-compatible endpoints backed exclusively by PostgreSQL.

Not an emulation of SQLite; do not import the prototype's local database.
"""
import uuid
from fastapi import Depends, HTTPException
from pydantic import BaseModel, Field
from typing import Literal
from psycopg import errors

SOURCES = [
    ('cisa-kev','CISA KEV','Exploitation priority'),
    ('historical-assessments','Historical Assessments','Prior verified assessments'),
    ('mitre-capec','MITRE CAPEC','Attack patterns'),
    ('mitre-cwe','MITRE CWE','Weaknesses'),
    ('nuclei-templates','Nuclei Templates','Reviewed detection templates'),
    ('osv','OSV','Package vulnerability data'),
    ('owasp-api-security','OWASP API Security','API risk categories'),
    ('owasp-asvs','OWASP ASVS','Verification standard'),
    ('owasp-cheat-sheets','OWASP Cheat Sheets','Remediation practices'),
    ('owasp-wstg','OWASP WSTG','Testing guide'),
    ('retire-js','Retire.js','JS component advisories'),
    ('soap-ws-security','SOAP / WS-Security','Protocol standards'),
]

class AssessmentInput(BaseModel):
    name: str = Field(min_length=3, max_length=120)
    target: str = Field(default='', max_length=180)
    surface: Literal['web','rest','soap'] = 'rest'
    environment: str = Field(default='UAT',min_length=1,max_length=40)


class ApplicationInput(BaseModel):
    project_id: uuid.UUID
    name: str = Field(min_length=2, max_length=200)
    target: str = Field(min_length=2, max_length=180)
    surface: Literal['web','rest','soap']
    environment: Literal['UAT','TEST','STAGE','LAB','PROD'] = 'UAT'


def install(app):
    from app import scoped_connection, tenant_context, require_portal_role, portal_audit

    @app.get('/api/overview')
    def overview(ctx:tuple[str,str]=Depends(tenant_context)):
        org, sub = ctx
        with scoped_connection(org) as conn:
            require_portal_role(conn,org,sub)
            with conn.cursor() as cur:
                cur.execute('SELECT count(*) FROM assessment.projects')
                projects = cur.fetchone()[0]
                cur.execute('SELECT count(*) FROM assessment.operations')
                operations = cur.fetchone()[0]
                cur.execute('SELECT count(*) FROM assessment.test_cases')
                tests = cur.fetchone()[0]
                cur.execute("SELECT count(*) FROM assessment.findings")
                findings = cur.fetchone()[0]
                cur.execute("SELECT count(*) FROM assessment.findings WHERE status='Retest Pending'")
                retests = cur.fetchone()[0]
                cur.execute("SELECT count(*) FROM assessment.test_cases WHERE result='Needs Confirmation'")
                pending = cur.fetchone()[0]
                cur.execute("SELECT count(*) FROM assessment.findings WHERE status='Needs Confirmation'")
                pending += cur.fetchone()[0]
                cur.execute('SELECT count(*) FROM knowledge.sources')
                sources = cur.fetchone()[0]
                cur.execute('SELECT count(*) FROM knowledge.sources WHERE last_success_at IS NOT NULL')
                imported = cur.fetchone()[0]
                cur.execute("""SELECT f.id::text,f.title,p.name,f.category,f.severity,f.status
                    FROM assessment.findings f JOIN assessment.projects p
                    ON p.organization_id=f.organization_id AND p.id=f.project_id
                    WHERE f.organization_id=%s
                    ORDER BY f.updated_at DESC LIMIT 10""",(org,))
                recent_findings=[{'id':f[0],'title':f[1],'assessment_name':f[2],
                     'category':f[3],'severity':f[4],'status':f[5]} for f in cur.fetchall()]
        return {
            'counts': {'assessments': projects, 'operations':operations,
                       'findings':findings,'needs_confirmation':pending,
                       'sources_ready':imported,'sources_total':max(sources,len(SOURCES)),
                       'retests':retests,'tests':tests},
            'recent_findings':recent_findings, 'assessments':[], 'activity':[],
            'ai':{'model':'No model configured','status':'Not connected','mode':'Offline-first'},
            'burp':{'status':'Integration not connected','mode':'No direct traffic collection'},
        }

    @app.get('/api/knowledge')
    def knowledge(ctx:tuple[str,str]=Depends(tenant_context)):
        org,sub=ctx
        with scoped_connection(org) as conn:
            require_portal_role(conn,org,sub)
            with conn.cursor() as cur:
                cur.execute('SELECT source_key,version,last_success_at FROM knowledge.sources')
                data={str(k).lower().replace('_','-'):(v,t) for k,v,t in cur.fetchall()}
        result=[]
        for slug,title,category in SOURCES:
            version,last_import = data.get(slug,(None,None))
            result.append({'slug':slug,'title':title,'category':category,
                           'source_url':'', 'status':'Imported' if last_import else 'Awaiting import',
                           'version':version, 'record_count':0,
                           'updated_at':last_import.isoformat() if last_import else None})
        return {'sources':result,'update_runs':[],'total_records':0}

    @app.get('/api/assessments')
    def assessments(ctx:tuple[str,str]=Depends(tenant_context)):
        org,sub=ctx
        with scoped_connection(org) as conn:
            require_portal_role(conn,org,sub)
            with conn.cursor() as cur:
                cur.execute('''
                    SELECT p.id::text,p.name,p.status,p.created_at,
                           a.surface,a.environment,a.target_reference,
                           (SELECT count(*) FROM assessment.operations o
                            JOIN assessment.applications ax
                              ON ax.id=o.application_id AND ax.organization_id=o.organization_id
                            WHERE o.organization_id=p.organization_id AND ax.project_id=p.id),
                           (SELECT count(*) FROM assessment.test_cases t
                            JOIN assessment.applications ax
                              ON ax.id=t.application_id AND ax.organization_id=t.organization_id
                            WHERE t.organization_id=p.organization_id AND ax.project_id=p.id),
                           (SELECT count(*) FROM assessment.applications ax
                            WHERE ax.organization_id=p.organization_id AND ax.project_id=p.id),
                           (SELECT count(*) FROM assessment.findings f
                            WHERE f.organization_id=p.organization_id AND f.project_id=p.id)
                    FROM assessment.projects p
                    LEFT JOIN LATERAL (
                        SELECT * FROM assessment.applications a
                        WHERE a.organization_id=p.organization_id AND a.project_id=p.id
                        ORDER BY a.created_at LIMIT 1
                    ) a ON true ORDER BY p.created_at DESC LIMIT 100
                ''')
                rows=cur.fetchall()
        return [{'id':r[0],'name':r[1],'status':r[2],
                 'created_at':r[3].isoformat(),'updated_at':r[3].isoformat(),
                 'surface':r[4] or 'unassigned', 'environment':r[5] or '',
                 'target':r[6] or 'Target not registered',
                 'operations':int(r[7] or 0),'tests':int(r[8] or 0), 'applications':int(r[9] or 0), 'findings':int(r[10] or 0)}
                for r in rows]

    @app.post('/api/assessments',status_code=201)
    def add_assessment(payload:AssessmentInput,ctx:tuple[str,str]=Depends(tenant_context)):
        org,sub=ctx
        name=' '.join(payload.name.split())
        if len(name)<3:
            raise HTTPException(status_code=422,detail='Assessment name must contain at least 3 characters')
        with scoped_connection(org) as conn:
            require_portal_role(conn,org,sub,write=True)
            with conn.cursor() as cur:
                # Match /v1/projects duplicate normalization and locking.
                cur.execute('SELECT pg_advisory_xact_lock(hashtext(%s), hashtext(%s))',
                            ('aegis-project-name',org))
                cur.execute("""SELECT 1 FROM assessment.projects WHERE organization_id=%s
                    AND lower(regexp_replace(btrim(name),'[[:space:]]+',' ','g'))=lower(%s)
                    LIMIT 1""", (org,name))
                if cur.fetchone():
                    raise HTTPException(status_code=409,detail='A project with this name already exists')
                cur.execute('''SELECT u.id FROM identity.users u
                    JOIN identity.role_assignments r ON r.organization_id=u.organization_id
                      AND r.user_id=u.id
                    WHERE u.organization_id=%s AND u.external_subject=%s
                      AND u.status='active' AND r.role_key IN ('org_admin','assessor') LIMIT 1''',(org,sub))
                owner=cur.fetchone()
                if not owner:
                    raise HTTPException(status_code=403,detail='Insufficient permissions')
                cur.execute('''INSERT INTO assessment.projects(organization_id,name,owner_user_id)
                    VALUES (%s,%s,%s) RETURNING id::text''',(org,name,owner[0]))
                pid=cur.fetchone()[0]
                # Assessment is a parent project; applications are created separately.
                portal_audit(cur,org,sub,'assessment.created',pid)
                return {'id':pid}


    @app.get('/api/applications')
    def list_applications(ctx:tuple[str,str]=Depends(tenant_context)):
        org, sub = ctx
        with scoped_connection(org) as conn:
            require_portal_role(conn,org,sub)
            with conn.cursor() as cur:
                cur.execute("""
                    SELECT a.id::text,a.project_id::text,p.name,a.name,a.surface,
                           a.environment,a.target_reference,a.status,a.created_at
                    FROM assessment.applications a JOIN assessment.projects p
                      ON p.id=a.project_id AND p.organization_id=a.organization_id
                    WHERE a.organization_id=%s
                    ORDER BY a.created_at DESC LIMIT 300
                """,(org,))
                return [{'id':r[0],'assessment_id':r[1],'assessment_name':r[2],
                         'name':r[3],'surface':r[4],'environment':r[5],
                         'target':r[6],'status':r[7],
                         'created_at':r[8].isoformat()} for r in cur.fetchall()]

    @app.post('/api/applications',status_code=201)
    def register_application(payload:ApplicationInput,
                             ctx:tuple[str,str]=Depends(tenant_context)):
        org, sub = ctx
        name=' '.join(payload.name.split())
        target=payload.target.strip()
        if len(name)<2 or not target:
            raise HTTPException(422,'Application name and target label are required')
        with scoped_connection(org) as conn:
            require_portal_role(conn,org,sub,write=True)
            with conn.cursor() as cur:
                cur.execute('SELECT id FROM assessment.projects WHERE id=%s AND organization_id=%s',
                            (payload.project_id,org))
                if not cur.fetchone():
                    raise HTTPException(404,'Selected assessment does not exist')
                cur.execute('''INSERT INTO assessment.applications
                    (organization_id,project_id,name,surface,environment,target_reference)
                    VALUES (%s,%s,%s,%s,%s,%s) RETURNING id::text''',
                    (org,payload.project_id,name,payload.surface,payload.environment,target))
                app_id=cur.fetchone()[0]
                portal_audit(cur,org,sub,'application.created',app_id)
                return {'id':app_id,'assessment_id':str(payload.project_id),
                        'surface':payload.surface}

    @app.get('/api/assessments/{assessment_id}')
    def assessment_detail(assessment_id:uuid.UUID,ctx:tuple[str,str]=Depends(tenant_context)):
        org,sub=ctx
        with scoped_connection(org) as conn:
            require_portal_role(conn,org,sub)
            with conn.cursor() as cur:
                cur.execute('''SELECT p.id::text,p.name,p.status,p.created_at,
                    a.id::text,a.surface,a.environment,a.target_reference
                    FROM assessment.projects p
                    LEFT JOIN LATERAL (SELECT * FROM assessment.applications a
                      WHERE a.project_id=p.id AND a.organization_id=p.organization_id
                      ORDER BY a.created_at LIMIT 1) a ON true
                    WHERE p.id=%s AND p.organization_id=%s''',(assessment_id,org))
                r=cur.fetchone()
                if not r: raise HTTPException(404,'Assessment not found')
                cur.execute("""SELECT id::text,name,surface,environment,target_reference
                    FROM assessment.applications
                    WHERE organization_id=%s AND project_id=%s
                    ORDER BY created_at""",(org,assessment_id))
                applications=[{'id':a[0],'name':a[1],'surface':a[2],
                               'environment':a[3],'target':a[4]} for a in cur.fetchall()]
                application_ids=[uuid.UUID(x['id']) for x in applications]
                operations=[];tests=[];passive=[]
                if application_ids:
                    cur.execute('''SELECT id::text,method,path,operation_name,imported_from,surface,application_id::text
                        FROM assessment.operations WHERE organization_id=%s AND application_id=ANY(%s)
                        ORDER BY created_at DESC LIMIT 300''',(org,application_ids))
                    operations=[{'id':o[0],'method':o[1],'path':o[2],'name':o[3],
                                 'source':o[4],'surface':o[5],'application_id':o[6]} for o in cur.fetchall()]
                    cur.execute('''SELECT id::text,operation_id::text,title,category,priority,result,
                        rationale,expected,observed,provenance FROM assessment.test_cases
                        WHERE organization_id=%s AND application_id=ANY(%s) ORDER BY created_at DESC LIMIT 500''',(org,application_ids))
                    tests=[{'id':t[0],'operation_id':t[1],'title':t[2], 'category':t[3],
                            'priority':t[4], 'status':t[5], 'rationale':t[6],
                            'expected':t[7], 'observed':t[8], 'source':t[9]}
                           for t in cur.fetchall()]
                    cur.execute('''SELECT id::text,kind,technology,version,title,severity,
                        validation_state,confidence,evidence_reference,advisory_ids
                        FROM assessment.passive_observations
                        WHERE organization_id=%s AND application_id=ANY(%s) ORDER BY created_at DESC LIMIT 200''',(org,application_ids))
                    passive=[{'id':o[0],'kind':o[1],'technology':o[2],'version':o[3],
                              'title':o[4],'severity':o[5],'status':o[6],'confidence':o[7],
                              'source':'Imported evidence','evidence':o[8] or '',
                              'advisory_ids':o[9] or []} for o in cur.fetchall()]
        with scoped_connection(org) as fconn:
            with fconn.cursor() as fcur:
                fcur.execute("""SELECT id::text,title,category,severity,status,description,
                        remediation,updated_at
                    FROM assessment.findings WHERE project_id=%s AND organization_id=%s
                    ORDER BY updated_at DESC LIMIT 200""",(assessment_id,org))
                findings=[{'id':f[0],'title':f[1],'category':f[2],'severity':f[3],
                           'status':f[4],'description':f[5],'remediation':f[6],
                           'updated_at':f[7].isoformat()} for f in fcur.fetchall()]
        return {'assessment':{'id':r[0],'name':r[1],'status':r[2],
                 'created_at':r[3].isoformat(),'updated_at':r[3].isoformat(),
                 'surface':r[5] or 'unassigned','environment':r[6] or '',
                 'target':r[7] or 'Target not registered'},
                'applications':applications,'operations':operations,'tests':tests,'findings':findings,
                'passive_observations':passive}

    @app.delete('/api/assessments/{assessment_id}')
    def delete_assessment(assessment_id:uuid.UUID,ctx:tuple[str,str]=Depends(tenant_context)):
        org,sub=ctx
        with scoped_connection(org) as conn:
            with conn.cursor() as cur:
                cur.execute('''SELECT EXISTS(SELECT 1 FROM identity.users u
                    JOIN identity.role_assignments r ON r.organization_id=u.organization_id
                      AND r.user_id=u.id
                    WHERE u.organization_id=%s AND u.external_subject=%s
                    AND u.status='active' AND r.role_key='org_admin')''',(org,sub))
                if not cur.fetchone()[0]: raise HTTPException(403,'Only organization administrators can delete assessments')
                cur.execute('SELECT id FROM assessment.projects WHERE id=%s AND organization_id=%s',(assessment_id,org))
                if not cur.fetchone():raise HTTPException(404,'Assessment not found')
                cur.execute('''SELECT a.id FROM assessment.applications a
                    WHERE a.project_id=%s AND a.organization_id=%s''',(assessment_id,org))
                application_ids=[x[0] for x in cur.fetchall()]
                if application_ids:
                    for table in ('operations','test_cases','passive_observations','comment_inspections'):
                        cur.execute('SELECT EXISTS(SELECT 1 FROM assessment.'+table+' WHERE organization_id=%s AND application_id=ANY(%s))',
                                    (org,application_ids))
                        if cur.fetchone()[0]:
                            raise HTTPException(409,'Assessment contains security inventory or evidence and cannot be deleted')
                # No cascade: only empty application shells are removed with the
                # assessment. Any test, evidence or inventory blocks deletion.
                try:
                    with conn.transaction():
                        cur.execute('DELETE FROM assessment.applications WHERE project_id=%s AND organization_id=%s',(assessment_id,org))
                        cur.execute('DELETE FROM assessment.projects WHERE id=%s AND organization_id=%s',(assessment_id,org))
                except errors.ForeignKeyViolation:
                    raise HTTPException(409,'Assessment is referenced by protected records')
                portal_audit(cur,org,sub,'assessment.deleted',str(assessment_id))
                return {'deleted':True,'id':str(assessment_id)}

    @app.get('/api/tests')
    def list_tests(ctx:tuple[str,str]=Depends(tenant_context)):
        org,sub=ctx
        with scoped_connection(org) as conn:
            require_portal_role(conn,org,sub)
            with conn.cursor() as cur:
                cur.execute('''SELECT t.id::text,t.title,t.category,t.priority,t.result,
                        t.rationale,t.expected,t.observed,a.name,p.name,t.operation_id::text,
                        o.method,o.path,a.project_id::text,a.id::text
                    FROM assessment.test_cases t JOIN assessment.applications a
                    ON a.id=t.application_id AND a.organization_id=t.organization_id
                    JOIN assessment.projects p ON p.id=a.project_id AND p.organization_id=a.organization_id
                    LEFT JOIN assessment.operations o ON o.id=t.operation_id
                      AND o.organization_id=t.organization_id
                    ORDER BY t.created_at DESC LIMIT 500''')
                return [{'id':r[0],'title':r[1],'category':r[2],'priority':r[3],
                         'status':r[4],'rationale':r[5],'expected':r[6],'observed':r[7],
                         'application_name':r[8],'assessment_name':r[9],
                         'operation_id':r[10],'operation_method':r[11] or '',
                         'operation_path':r[12] or '','assessment_id':r[13],
                         'application_id':r[14]} for r in cur.fetchall()]

    @app.get('/api/findings')
    def list_findings(ctx:tuple[str,str]=Depends(tenant_context)):
        org,sub=ctx
        with scoped_connection(org) as conn:
            require_portal_role(conn,org,sub)
            with conn.cursor() as cur:
                cur.execute("""SELECT f.id::text,f.project_id::text,p.name,f.application_id::text,
                        f.title,f.category,f.severity,f.status,f.description,f.remediation,
                        f.created_at,f.updated_at
                    FROM assessment.findings f JOIN assessment.projects p
                      ON p.organization_id=f.organization_id AND p.id=f.project_id
                    WHERE f.organization_id=%s
                    ORDER BY f.updated_at DESC LIMIT 500""",(org,))
                return [{'id':r[0],'assessment_id':r[1],'assessment_name':r[2],
                         'application_id':r[3],'title':r[4],'category':r[5],
                         'severity':r[6],'status':r[7],'description':r[8],
                         'remediation':r[9],'created_at':r[10].isoformat(),
                         'updated_at':r[11].isoformat()} for r in cur.fetchall()]

    @app.get('/api/history/search')
    def history_search(q:str='', ctx:tuple[str,str]=Depends(tenant_context)):
        org,sub=ctx
        with scoped_connection(org) as conn:
            require_portal_role(conn,org,sub)
        return {'results':[]}

# Only allow bounded deterministic document parsing. No outbound requests, no
# external XML entities, no raw payload retention.
class ImportDocument(BaseModel):
    filename: str = Field(min_length=1,max_length=180)
    content: str = Field(min_length=1,max_length=2_000_000)
    application_id: uuid.UUID | None = None


def parse_inventory(filename:str,content:str):
    import json
    import re
    import xml.etree.ElementTree as ET
    from urllib.parse import urlparse
    name=filename.lower()
    ops=[]
    if name.endswith(('.wsdl','.xml','.xsd')):
        if re.search(r'<!\s*(DOCTYPE|ENTITY)',content,re.I):
            raise HTTPException(400,'XML document type and entities are forbidden')
        try: root=ET.fromstring(content)
        except ET.ParseError: raise HTTPException(400,'Invalid WSDL/XML')
        for el in root.iter():
            if el.tag.rsplit('}',1)[-1]=='operation' and el.attrib.get('name'):
                op=el.attrib['name'].split(':')[-1][:150]
                ops.append(('SOAP',f'SOAP operation: {op}',op,'soap'))
        kind='WSDL/SOAP'
    else:
        try: doc=json.loads(content)
        except (ValueError,TypeError):raise HTTPException(400,'Expected valid JSON or WSDL')
        if not isinstance(doc,dict):raise HTTPException(400,'Expected a JSON object')
        if isinstance(doc.get('log'),dict):
            for entry in doc['log'].get('entries',[])[:1500]:
                if not isinstance(entry,dict):continue
                req=entry.get('request') or {}
                if not isinstance(req,dict):continue
                method=str(req.get('method','GET')).upper()
                path=urlparse(str(req.get('url',''))).path or '/'
                if method in {'GET','POST','PUT','DELETE','PATCH','HEAD','OPTIONS'}:
                    ops.append((method,path[:1024],path[:200],'web'))
            kind='HAR'
        elif 'openapi' in doc or 'swagger' in doc:
            for path,methods in list((doc.get('paths') or {}).items())[:1500]:
                if not isinstance(methods,dict):continue
                for method,entry in methods.items():
                    if method.lower() in {'get','post','put','delete','patch','head','options'} and isinstance(entry,dict):
                        name=str(entry.get('operationId') or entry.get('summary') or path)
                        ops.append((method.upper(),str(path)[:1024],name[:200],'rest'))
            kind='OpenAPI'
        elif 'info' in doc and isinstance(doc.get('item'),list):
            def walk(items,depth=0):
                if depth>12:return
                for item in items[:1500]:
                    if not isinstance(item,dict):continue
                    if isinstance(item.get('item'),list): walk(item['item'],depth+1)
                    request=item.get('request')
                    if not isinstance(request,dict):continue
                    method=str(request.get('method','GET')).upper()
                    url=request.get('url',{})
                    if isinstance(url,dict):
                        path=url.get('path',[])
                        if isinstance(path,list):path='/'+ '/'.join(map(str,path))
                        else:path=str(path)
                        if path in ('','/'):path=urlparse(str(url.get('raw',''))).path or '/'
                    else:path=urlparse(str(url)).path or '/'
                    if method in {'GET','POST','PUT','DELETE','PATCH','HEAD','OPTIONS'}:
                        ops.append((method,str(path)[:1024],str(item.get('name') or path)[:200],'rest'))
            walk(doc['item'])
            kind='Postman'
        else:raise HTTPException(400,'Supported formats: OpenAPI, Postman, HAR and WSDL')
    # Limit DB writes and deduplicate parsed operation metadata.
    return list(dict.fromkeys(ops))[:1500],kind


def install_import(app):
    from app import scoped_connection,tenant_context,require_portal_role,portal_audit

    @app.post('/api/assessments/{assessment_id}/import')
    def import_inventory(assessment_id:uuid.UUID,body:ImportDocument,
                         ctx:tuple[str,str]=Depends(tenant_context)):
        ops,kind=parse_inventory(body.filename,body.content)
        if not ops:raise HTTPException(400,'No supported operations were found')
        org,sub=ctx
        with scoped_connection(org) as conn:
            require_portal_role(conn,org,sub,write=True)
            with conn.cursor() as cur:
                cur.execute('''SELECT id FROM assessment.applications
                    WHERE organization_id=%s AND project_id=%s
                      AND (%s::uuid IS NULL OR id=%s::uuid)
                    ORDER BY created_at LIMIT 2''',
                    (org,assessment_id,body.application_id,body.application_id))
                apps=cur.fetchall()
                if not apps:
                    raise HTTPException(404,'Register or select an application under this assessment before importing')
                if len(apps)>1:
                    raise HTTPException(422,'Select the specific application for this import')
                aid=apps[0][0]
                added=0
                for method,path,name,surface in ops:
                    # Preserve the originating surface of the assessment, even
                    # when the source document is a cross-format import.
                    cur.execute('''INSERT INTO assessment.operations
                        (organization_id,application_id,surface,method,path,operation_name,imported_from)
                        SELECT %s,%s,a.surface,%s,%s,%s,%s
                        FROM assessment.applications a WHERE a.organization_id=%s AND a.id=%s
                        ON CONFLICT (organization_id,application_id,method,path,operation_name) DO NOTHING
                        RETURNING id''',
                        (org,aid,method,path,name,kind,org,aid))
                    if cur.fetchone():added+=1
                portal_audit(cur,org,sub,'inventory.imported',str(assessment_id))
        return {'format':kind,'discovered':len(ops),'added':added,
                'passive_observations':0,
                'message':'Only normalized operation metadata stored; raw import not retained.'}