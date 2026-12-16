"""Stage13 on-demand, non-executing Python scenario planner integrated with PostgreSQL."""
import uuid
from fastapi import Depends, HTTPException
from psycopg.types.json import Jsonb
from kalil_planner import Operation, propose

MAX_PLAN_OPERATIONS = 400
MAX_PLAN_CANDIDATES = 6000


def install_planner(app):
    from app import scoped_connection, tenant_context, require_portal_role, portal_audit

    @app.post("/api/assessments/{assessment_id}/plan")
    def generate_plan(assessment_id:uuid.UUID,
                      ctx:tuple[str,str]=Depends(tenant_context)):
        org,subject=ctx
        with scoped_connection(org) as conn:
            require_portal_role(conn,org,subject,write=True)
            with conn.cursor() as cur:
                cur.execute("""SELECT EXISTS(SELECT 1 FROM assessment.projects
                    WHERE organization_id=%s AND id=%s)""",(org,assessment_id))
                if not cur.fetchone():
                    raise HTTPException(404,"Assessment not found")
                # Serialize generation within a project so candidate uniqueness
                # does not cause duplicate inserts under concurrent requests.
                cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s),hashtext(%s))",
                            ("kalil-planner",str(assessment_id)))
                cur.execute("""SELECT o.id::text,o.application_id::text,o.method,
                        o.path,o.operation_name,o.surface,o.imported_from
                    FROM assessment.operations o
                    JOIN assessment.applications a
                      ON a.id=o.application_id AND a.organization_id=o.organization_id
                    WHERE o.organization_id=%s AND a.project_id=%s
                    ORDER BY o.created_at LIMIT %s""",
                    (org,assessment_id,MAX_PLAN_OPERATIONS+1))
                rows=cur.fetchall()
                if not rows:
                    raise HTTPException(409,"Import an API specification or web inventory first. No endpoints found.")
                if len(rows)>MAX_PLAN_OPERATIONS:
                    raise HTTPException(422,"Too many operations for one planning batch. Narrow the assessment scope.")
                proposed=0
                added=0
                for operation_id,application_id,method,path,name,surface,source in rows:
                    # Imported Stage12 operations have normalized method/path/name.
                    # Parameter schema enrichment will be a separate capability.
                    op=Operation(surface,method,path,name,[],source)
                    for candidate in propose(op):
                        proposed+=1
                        if proposed>MAX_PLAN_CANDIDATES:
                            raise HTTPException(422,"Candidate plan exceeds configured size limit")
                        cur.execute("""INSERT INTO assessment.plan_candidates
                            (organization_id,project_id,application_id,operation_id,
                             rule_id,title,category,priority,baseline,variation,
                             expected_secure_behavior,verification,prerequisites)
                            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                            ON CONFLICT (organization_id,operation_id,rule_id) DO NOTHING
                            RETURNING id""",
                            (org,assessment_id,application_id,operation_id,candidate["rule_id"],
                             candidate["title"],candidate["category"],candidate["priority"],
                             Jsonb(candidate["baseline"]),Jsonb(candidate["variation"]),
                             candidate["expected_secure_behavior"],candidate["verification"],
                             Jsonb(candidate["prerequisites"])))
                        if cur.fetchone():
                            added+=1
                portal_audit(cur,org,subject,"plan.generated",str(assessment_id))
                return {"assessment_id":str(assessment_id),"operations":len(rows),
                        "proposed":proposed,"added":added,
                        "executed":0,"status":"DRAFT_NOT_EXECUTED",
                        "message":"Candidate payloads proposed only. No traffic sent."}

    @app.get("/api/assessments/{assessment_id}/plan")
    def get_plan(assessment_id:uuid.UUID,
                 ctx:tuple[str,str]=Depends(tenant_context)):
        org,subject=ctx
        with scoped_connection(org) as conn:
            require_portal_role(conn,org,subject)
            with conn.cursor() as cur:
                cur.execute("""SELECT EXISTS(SELECT 1 FROM assessment.projects
                    WHERE id=%s AND organization_id=%s)""",(assessment_id,org))
                if not cur.fetchone():
                    raise HTTPException(404,"Assessment not found")
                cur.execute("""SELECT p.id::text,a.name,o.method,o.path,p.rule_id,
                        p.title,p.category,p.priority,p.baseline,p.variation,
                        p.expected_secure_behavior,p.verification,p.prerequisites,
                        p.approval_state,p.execution_state,p.created_at
                    FROM assessment.plan_candidates p
                    JOIN assessment.applications a
                      ON a.id=p.application_id AND a.organization_id=p.organization_id
                    JOIN assessment.operations o
                      ON o.id=p.operation_id AND o.organization_id=p.organization_id
                    WHERE p.organization_id=%s AND p.project_id=%s
                    ORDER BY p.created_at,p.rule_id LIMIT %s""",
                    (org,assessment_id,MAX_PLAN_CANDIDATES))
                rows=cur.fetchall()
                return {"assessment_id":str(assessment_id),"candidates":[{
                    "id":r[0],"application_name":r[1],"method":r[2],"path":r[3],
                    "rule_id":r[4],"title":r[5],"category":r[6],"priority":r[7],
                    "baseline":r[8],"variation":r[9],
                    "expected_secure_behavior":r[10],"verification":r[11],
                    "prerequisites":r[12],"approval_state":r[13],
                    "execution_state":r[14],"created_at":r[15].isoformat()}
                    for r in rows]}
