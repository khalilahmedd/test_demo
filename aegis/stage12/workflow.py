"""KALIL/SEC Stage12 — PostgreSQL manual tests, findings and reports.
No automatic exploitation or fabricated findings.
"""
import uuid
from typing import Literal
from fastapi import Depends, HTTPException
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

Result = Literal['Not Tested','PASS','FAIL','Needs Confirmation','Inconclusive','Skipped']
Severity = Literal['critical','high','medium','low','informational']
FindingStatus = Literal['Open','Needs Confirmation','Retest Pending','Fixed','Accepted Risk','False Positive']

class ManualTest(BaseModel):
    assessment_id: uuid.UUID
    application_id: uuid.UUID
    operation_id: uuid.UUID | None = None
    title: str = Field(min_length=3,max_length=250)
    category: str = Field(min_length=2,max_length=120)
    priority: Severity = 'high'
    status: Result = 'Not Tested'
    expected: str = Field(default='',max_length=10000)
    observed: str = Field(default='',max_length=10000)

class TestUpdate(BaseModel):
    status: Result
    observed: str = Field(default='',max_length=10000)

class FindingInput(BaseModel):
    assessment_id: uuid.UUID
    application_id: uuid.UUID | None = None
    title: str = Field(min_length=3,max_length=250)
    category: str = Field(default='Authorization',min_length=2,max_length=120)
    severity: Severity = 'medium'
    status: FindingStatus = 'Needs Confirmation'
    description: str = Field(min_length=5,max_length=12000)
    remediation: str = Field(default='',max_length=12000)

class FindingUpdate(BaseModel):
    status: FindingStatus


def install_workflow(app):
    from app import scoped_connection, tenant_context, require_portal_role, portal_audit

    @app.post('/api/tests',status_code=201)
    def create_manual_test(payload:ManualTest,ctx:tuple[str,str]=Depends(tenant_context)):
        org,sub=ctx
        if payload.status in ('PASS','FAIL') and len(payload.observed.strip()) < 10:
            raise HTTPException(422,'PASS/FAIL requires a meaningful observed result or sanitized evidence reference')
        with scoped_connection(org) as conn:
            require_portal_role(conn,org,sub,write=True)
            with conn.cursor() as cur:
                cur.execute("""SELECT EXISTS(
                     SELECT 1 FROM assessment.applications
                     WHERE id=%s AND organization_id=%s AND project_id=%s)
                     """,(payload.application_id,org,payload.assessment_id))
                if not cur.fetchone()[0]:
                    raise HTTPException(404,'Application does not belong to the selected assessment')
                if payload.operation_id:
                    cur.execute("""SELECT EXISTS(SELECT 1 FROM assessment.operations
                        WHERE id=%s AND organization_id=%s AND application_id=%s)""",
                        (payload.operation_id,org,payload.application_id))
                    if not cur.fetchone()[0]:
                        raise HTTPException(422,'Operation does not belong to the selected application')
                cur.execute("""INSERT INTO assessment.test_cases
                    (organization_id,application_id,operation_id,title,category,priority,
                     result,expected,observed,provenance)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,'manual')
                    RETURNING id::text""",
                    (org,payload.application_id,payload.operation_id,payload.title.strip(),
                     payload.category.strip(),payload.priority,payload.status,
                     payload.expected,payload.observed))
                new_id=cur.fetchone()[0]
                portal_audit(cur,org,sub,'test.created',new_id)
                return {'id':new_id,'status':payload.status}

    @app.get('/api/tests/{test_id}')
    def get_test(test_id:uuid.UUID,ctx:tuple[str,str]=Depends(tenant_context)):
        org,sub=ctx
        with scoped_connection(org) as conn:
            require_portal_role(conn,org,sub)
            with conn.cursor() as cur:
                cur.execute("""SELECT id::text,title,category,priority,result,expected,
                    observed,application_id::text,operation_id::text,created_at,updated_at
                    FROM assessment.test_cases WHERE organization_id=%s AND id=%s""",(org,test_id))
                r=cur.fetchone()
                if not r:raise HTTPException(404,'Test not found')
                return {'id':r[0],'title':r[1],'category':r[2],'priority':r[3],
                        'status':r[4],'expected':r[5],'observed':r[6],
                        'application_id':r[7],'operation_id':r[8],
                        'created_at':r[9].isoformat(),'updated_at':r[10].isoformat()}

    @app.patch('/api/tests/{test_id}')
    def update_test(test_id:uuid.UUID,payload:TestUpdate,
                    ctx:tuple[str,str]=Depends(tenant_context)):
        org,sub=ctx
        if payload.status in ('PASS','FAIL') and len(payload.observed.strip()) < 10:
            raise HTTPException(422,'PASS/FAIL requires a meaningful observed result or sanitized evidence reference')
        with scoped_connection(org) as conn:
            require_portal_role(conn,org,sub,write=True)
            with conn.cursor() as cur:
                cur.execute("""UPDATE assessment.test_cases
                    SET result=%s,observed=%s,updated_at=now()
                    WHERE organization_id=%s AND id=%s
                    RETURNING id::text""",(payload.status,payload.observed,org,test_id))
                row=cur.fetchone()
                if not row:raise HTTPException(404,'Test not found')
                portal_audit(cur,org,sub,'test.updated',row[0])
                return {'id':row[0],'status':payload.status}

    @app.post('/api/findings',status_code=201)
    def create_finding(payload:FindingInput,ctx:tuple[str,str]=Depends(tenant_context)):
        org,sub=ctx
        with scoped_connection(org) as conn:
            require_portal_role(conn,org,sub,write=True)
            with conn.cursor() as cur:
                cur.execute("""SELECT EXISTS(SELECT 1 FROM assessment.projects
                    WHERE organization_id=%s AND id=%s)""",(org,payload.assessment_id))
                if not cur.fetchone()[0]:raise HTTPException(404,'Assessment not found')
                if payload.application_id:
                    cur.execute("""SELECT EXISTS(SELECT 1 FROM assessment.applications
                        WHERE organization_id=%s AND id=%s AND project_id=%s)""",
                        (org,payload.application_id,payload.assessment_id))
                    if not cur.fetchone()[0]:
                        raise HTTPException(422,'Application does not belong to this assessment')
                if payload.status=='Open' and len(payload.description.strip())<20:
                    raise HTTPException(422,'Confirmed Open findings require a substantive evidence summary')
                cur.execute("""INSERT INTO assessment.findings
                    (organization_id,project_id,application_id,title,category,
                     severity,status,description,remediation)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id::text""",
                    (org,payload.assessment_id,payload.application_id,
                     payload.title.strip(),payload.category.strip(),payload.severity,
                     payload.status,payload.description.strip(),payload.remediation))
                new_id=cur.fetchone()[0]
                portal_audit(cur,org,sub,'finding.created',new_id)
                return {'id':new_id,'status':payload.status}

    @app.patch('/api/findings/{finding_id}')
    def update_finding(finding_id:uuid.UUID,payload:FindingUpdate,
                       ctx:tuple[str,str]=Depends(tenant_context)):
        org,sub=ctx
        with scoped_connection(org) as conn:
            require_portal_role(conn,org,sub,write=True)
            with conn.cursor() as cur:
                if payload.status=='Open':
                    cur.execute("""SELECT length(btrim(description)) FROM assessment.findings
                        WHERE organization_id=%s AND id=%s""",(org,finding_id))
                    observed=cur.fetchone()
                    if not observed:
                        raise HTTPException(404,'Finding not found')
                    if observed[0]<20:
                        raise HTTPException(422,'Confirmed Open finding requires a substantive evidence summary')
                cur.execute("""UPDATE assessment.findings SET status=%s,updated_at=now()
                    WHERE organization_id=%s AND id=%s RETURNING id::text""",
                    (payload.status,org,finding_id))
                row=cur.fetchone()
                if not row:raise HTTPException(404,'Finding not found')
                portal_audit(cur,org,sub,'finding.status_changed',row[0])
                return {'id':row[0],'status':payload.status}

    @app.get('/api/report/{assessment_id}',response_class=PlainTextResponse)
    def assessment_report(assessment_id:uuid.UUID,ctx:tuple[str,str]=Depends(tenant_context)):
        org,sub=ctx
        with scoped_connection(org) as conn:
            require_portal_role(conn,org,sub)
            with conn.cursor() as cur:
                cur.execute("""SELECT name,status,created_at FROM assessment.projects
                    WHERE id=%s AND organization_id=%s""",(assessment_id,org))
                project=cur.fetchone()
                if not project:raise HTTPException(404,'Assessment not found')
                cur.execute("""SELECT a.name,a.surface,a.environment,a.target_reference,
                    (SELECT count(*) FROM assessment.operations o
                     WHERE o.organization_id=a.organization_id AND o.application_id=a.id)
                    FROM assessment.applications a
                    WHERE a.project_id=%s AND a.organization_id=%s ORDER BY a.created_at""",
                    (assessment_id,org))
                applications=cur.fetchall()
                cur.execute("""SELECT t.title,t.category,t.priority,t.result,t.expected,t.observed
                    FROM assessment.test_cases t JOIN assessment.applications a
                      ON a.id=t.application_id AND a.organization_id=t.organization_id
                    WHERE a.project_id=%s AND t.organization_id=%s
                    ORDER BY t.created_at""",(assessment_id,org))
                tests=cur.fetchall()
                cur.execute("""SELECT title,category,severity,status,description,remediation
                    FROM assessment.findings WHERE project_id=%s AND organization_id=%s
                    ORDER BY created_at""",(assessment_id,org))
                findings=cur.fetchall()
        def clean(s):
            return str(s or '').replace('\r',' ').replace('\n',' ').replace('|','\\|')[:12000]
        lines=['# KALIL/SEC — Assessment Draft Report','',
               '> DRAFT: analyst review and scope validation required before distribution.','',
               '## Assessment',f'- Name: {clean(project[0])}',
               f'- Status: {clean(project[1])}',
               f'- Created: {project[2].isoformat()}','','## Applications']
        for name,surface,env,target,count in applications:
            lines.append(f'- {clean(name)} ({clean(surface)}, {clean(env)}): {clean(target)} — {count} operations')
        if not applications:lines.append('- No applications registered.')
        lines+=['','## All manual test cases (including uncertain and skipped)','',
                 '| Test | Category | Priority | Result | Expected | Observed |',
                 '|---|---|---|---|---|---|']
        for title,cat,priority,result,expected,observed in tests:
            lines.append('| '+' | '.join(map(clean,[title,cat,priority,result,expected,observed]))+' |')
        if not tests:lines.append('| No tests recorded | — | — | — | — | — |')
        lines+=['','## Analyst findings','']
        for title,cat,severity,status,desc,rem in findings:
            lines += [f'### {clean(title)}',f'- Category: {clean(cat)}',
                      f'- Severity: {clean(severity)}',f'- Status: {clean(status)}',
                      f'- Evidence summary: {clean(desc)}',
                      f'- Remediation: {clean(rem)}','']
        if not findings:lines.append('No analyst findings recorded.')
        lines+=['','_Automatically generated draft from stored assessment records. No automated exploit confirmation._']
        return PlainTextResponse('\n'.join(lines),headers={'Cache-Control':'no-store',
                       'Content-Disposition':f'attachment; filename="assessment-{assessment_id}.md"'})
