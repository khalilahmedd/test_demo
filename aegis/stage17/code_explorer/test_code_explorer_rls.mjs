// Synthetic PostgreSQL policy and immutable evidence checks; no target requests.
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {createHash} from 'node:crypto';
import {createRequire} from 'node:module';
const require=createRequire(import.meta.url);
const {PGlite}=require('@electric-sql/pglite');
const db=new PGlite();
const orgA='10000000-0000-4000-8000-000000000001';
const orgB='10000000-0000-4000-8000-000000000002';
const appA='20000000-0000-4000-8000-000000000001';
const appB='20000000-0000-4000-8000-000000000002';
const projectA='30000000-0000-4000-8000-000000000001';
const projectB='30000000-0000-4000-8000-000000000002';
const snapA='40000000-0000-4000-8000-000000000001';
const snapB='40000000-0000-4000-8000-000000000002';
const graph={schema_version:'kalisec.architecture.v1',application:'Sample',
  source:{kind:'local_snapshot',revision:'sample-revision',label:'Sample',captured_at:'2026-12-18T12:00:00Z'},
  generator:{name:'fixture',version:'1'},coverage:{languages:['python'],files_analyzed:1,files_total:1,limitations:['static'],excluded:[]},
  nodes:[{id:'n1',label:'Sample',kind:'file',path:'sample.py',line:1,end_line:5,language:'python',evidence:'static'}],edges:[]};
const raw=Buffer.from(JSON.stringify(graph));
const sha=createHash('sha256').update(raw).digest('hex');
let checks=0;

async function scoped(org,owner,fn){return db.transaction(async tx=>{
  await tx.exec('SET LOCAL ROLE aegis_runtime');
  await tx.query("SELECT set_config('aegis.organization_id',$1,true),set_config('kalisec.code_subject',$2,true)",[org,owner]);
  return fn(tx);
});}
async function rejected(fn,code){let caught;try{await fn();}catch(error){caught=error;}
  assert.ok(caught,'Expected database rejection');if(code)assert.equal(caught.code,code);checks++;
}
async function insert(tx,id,org,owner,app=appA,project=projectA,hash=sha){
  return tx.query(`INSERT INTO architecture.snapshots(id,organization_id,owner_subject,
    application_id,assessment_id,application_name,source_revision,source_label,generator_name,
    generator_version,node_count,edge_count,content_sha256,original_json,snapshot_json)
    VALUES($1,$2,$3,$4,$5,'Sample','sample-revision','Sample','fixture','1',1,0,$6,$7,$8::jsonb)`,
    [id,org,owner,app,project,hash,raw,raw.toString()]);
}
async function link(tx,org,owner,node='n1',snapshot=snapA){return tx.query(`INSERT INTO architecture.context_links
  (organization_id,owner_subject,snapshot_id,node_id,link_type,title,description,reference,review_state,author_subject)
  VALUES($1,$2,$3,$4,'requirement','Approval rule','Reviewed text','POLICY-1','reviewed',$2)`,[org,owner,snapshot,node]);}
async function explanation(tx,{org=orgA,owner='alice',hash=null,revision='sample-revision'}={}){
  const input=JSON.stringify({source_revision:revision,selected_node_id:'n1',question:'Explain',nodes:[{id:'n1'}]});
  const digest=hash||createHash('sha256').update(input).digest('hex');
  return tx.query(`INSERT INTO architecture.explanations
    (organization_id,owner_subject,snapshot_id,node_id,model,question,input_sha256,input_json,source_revision,response_json)
    VALUES($1,$2,$3,'n1','Qwen3-32B','Explain',$4,$5,$6,'{"summary":"Draft","observations":[],"unknowns":[]}'::jsonb)`,
    [org,owner,snapA,digest,input,revision]);
}

try{
  await db.exec(`CREATE SCHEMA identity; CREATE SCHEMA assessment; CREATE SCHEMA platform;
    CREATE TABLE identity.organizations(id uuid PRIMARY KEY);
    CREATE TABLE assessment.projects(id uuid PRIMARY KEY,organization_id uuid NOT NULL);
    CREATE TABLE assessment.applications(id uuid PRIMARY KEY,organization_id uuid NOT NULL,project_id uuid NOT NULL,name text NOT NULL);
    CREATE TABLE platform.schema_migrations(version text PRIMARY KEY);
    CREATE ROLE aegis_runtime NOLOGIN NOSUPERUSER NOBYPASSRLS;
    GRANT USAGE ON SCHEMA assessment TO aegis_runtime;
    GRANT SELECT ON assessment.applications,assessment.projects TO aegis_runtime;`);
  await db.query('INSERT INTO identity.organizations VALUES($1),($2)',[orgA,orgB]);
  await db.query('INSERT INTO assessment.projects VALUES($1,$2),($3,$4)',[projectA,orgA,projectB,orgB]);
  await db.query("INSERT INTO assessment.applications VALUES($1,$2,$3,'Sample'),($4,$5,$6,'Sample')",[appA,orgA,projectA,appB,orgB,projectB]);
  const migration=await readFile(new URL('./V006__code_explorer.sql',import.meta.url),'utf8');
  await db.exec(migration);await db.exec(migration);checks++;
  await scoped(orgA,'alice',tx=>insert(tx,snapA,orgA,'alice'));checks++;
  await scoped(orgA,'alice',async tx=>{
    assert.equal((await tx.query('SELECT count(*)::int AS n FROM architecture.snapshots')).rows[0].n,1);
    assert.equal(Buffer.from((await tx.query('SELECT original_json FROM architecture.snapshots')).rows[0].original_json).compare(raw),0);
    await link(tx,orgA,'alice');
    await explanation(tx);
    const draft=(await tx.query('SELECT review_state FROM architecture.explanations')).rows[0];
    assert.equal(draft.review_state,'unreviewed');checks++;
  });
  for(const [org,owner] of [[orgA,'bob'],[orgB,'alice'],['','']])await scoped(org,owner,async tx=>{
    for(const table of ['snapshots','context_links','explanations']){
      assert.equal((await tx.query('SELECT count(*)::int AS n FROM architecture.'+table)).rows[0].n,0);checks++;
    }
  });
  await rejected(()=>scoped(orgA,'alice',tx=>insert(tx,snapB,orgA,'bob')),'42501');
  await rejected(()=>scoped(orgA,'alice',tx=>insert(tx,snapB,orgB,'alice',appB,projectB)),'42501');
  await rejected(()=>scoped(orgA,'alice',tx=>insert(tx,snapB,orgA,'alice',appB,projectB)),'P0001');
  await rejected(()=>scoped(orgA,'alice',tx=>insert(tx,snapB,orgA,'alice',appA,projectA,'0'.repeat(64))),'23514');
  await rejected(()=>scoped(orgA,'bob',tx=>link(tx,orgA,'bob')),'P0001');
  await rejected(()=>scoped(orgA,'alice',tx=>link(tx,orgA,'alice','missing')),'P0001');
  await rejected(()=>scoped(orgA,'alice',tx=>explanation(tx,{hash:'0'.repeat(64)})),'23514');
  await rejected(()=>scoped(orgA,'alice',tx=>explanation(tx,{revision:'wrong'})),'P0001');
  for(const table of ['snapshots','context_links','explanations']){
    await rejected(()=>scoped(orgA,'alice',tx=>tx.query('DELETE FROM architecture.'+table)),'42501');
    await rejected(()=>db.query('DELETE FROM architecture.'+table),'P0001');
  }
  await rejected(()=>scoped(orgA,'alice',tx=>tx.query("UPDATE architecture.snapshots SET source_label='changed'")),'42501');
  await rejected(()=>db.query("UPDATE architecture.snapshots SET source_label='changed'"),'P0001');
  await rejected(()=>db.query("UPDATE architecture.explanations SET review_state='confirmed'"),'P0001');
  await scoped(orgA,'bob',tx=>insert(tx,snapB,orgA,'bob'));checks++;
  await scoped(orgA,'bob',async tx=>{assert.equal((await tx.query('SELECT count(*)::int AS n FROM architecture.snapshots')).rows[0].n,1);checks++;});
  console.log(JSON.stringify({passed:checks,database:(await db.query('select version()')).rows[0].version}));
}catch(error){console.error(JSON.stringify({code:error.code,message:error.message}));process.exitCode=1;}
finally{await db.close();}
