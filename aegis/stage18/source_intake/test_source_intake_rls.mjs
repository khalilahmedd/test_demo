// Local PostgreSQL checks: private scope, durable states, byte integrity and atomic completion.
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {createHash,randomUUID} from 'node:crypto';
import {createRequire} from 'node:module';
import {spawn} from 'node:child_process';
import {createInterface} from 'node:readline';
import {fileURLToPath} from 'node:url';
const require=createRequire(import.meta.url);
const {PGlite}=require('@electric-sql/pglite');
const db=new PGlite();
const hash=x=>createHash('sha256').update(x).digest('hex');
const org='10000000-0000-4000-8000-000000000001';
const otherOrg='10000000-0000-4000-8000-000000000002';
const app='20000000-0000-4000-8000-000000000001';
const otherApp='20000000-0000-4000-8000-000000000002';
const project='30000000-0000-4000-8000-000000000001';
const otherProject='30000000-0000-4000-8000-000000000002';
const archive=Buffer.from('PK-synthetic-test');
const archiveSha=hash(archive),revision='archive:sha256:'+archiveSha;
const path='src/app.py',content='def hello():\r\n    return "ready"\r\n';
const fileId='file:'+hash(path).slice(0,24),contentSha=hash(content);
let checks=0;

async function scoped(owner,fn,organization=org){return db.transaction(async tx=>{
  await tx.exec('SET LOCAL ROLE aegis_runtime');
  await tx.query("SELECT set_config('aegis.organization_id',$1,true),set_config('kalisec.code_subject',$2,true)",[organization,owner]);
  return fn(tx);
});}
async function rejected(fn,code){let got;try{await fn();}catch(error){got=error;}
  assert.ok(got,'Expected rejection');if(code)assert.equal(got.code,code,got.message);checks++;
}
async function enqueue(tx,{owner='alice',id=randomUUID(),organization=org,application=app,assessment=project}={}){
  await tx.query(`INSERT INTO source_intake.jobs(id,organization_id,owner_subject,application_id,assessment_id,application_name,
    source_kind,subpath,source_label,archive_bytes) VALUES($1,$2,$3,$4,$5,'Sample','zip','','Sample',$6)`,[id,organization,owner,application,assessment,archive]);
  return id;
}
async function claim(tx,id,owner='alice',expired=false){
  const token=randomUUID();
  await tx.query(`UPDATE source_intake.jobs SET status='running',stage='analyzing',worker_token=$1,started_at=now(),
    lease_until=now()+($2 || ' seconds')::interval WHERE organization_id=$3 AND owner_subject=$4 AND id=$5`,[token,expired?'-1':'600',org,owner,id]);
  return token;
}
function graph(){return {schema_version:'kalisec.architecture.v1',application:'Sample',
  source:{kind:'local_snapshot',revision,label:'Sample',captured_at:'2026-12-18T17:00:00Z'},
  generator:{name:'source-native',version:'1'},coverage:{languages:['python'],files_analyzed:1,files_total:1,limitations:['Static'],excluded:[]},
  nodes:[{id:fileId,label:'app.py',kind:'file',path,line:1,end_line:2,language:'python',evidence:'static'}],edges:[]};}
async function insertGraph(tx,owner,snapshot){
  const raw=Buffer.from(JSON.stringify(graph()));
  await tx.query(`INSERT INTO architecture.snapshots(id,organization_id,owner_subject,application_id,assessment_id,application_name,
    source_revision,source_label,generator_name,generator_version,node_count,edge_count,content_sha256,original_json,snapshot_json)
    VALUES($1,$2,$3,$4,$5,'Sample',$6,'Sample','source-native','1',1,0,$7,$8,$9::jsonb)`,[snapshot,org,owner,app,project,revision,hash(raw),raw,raw.toString()]);
}
async function insertCapture(tx,owner,job,snapshot,capture){
  await tx.query(`INSERT INTO source_intake.captures(id,organization_id,owner_subject,job_id,snapshot_id,application_id,assessment_id,
    application_name,source_kind,subpath,source_revision,source_label,archive_sha256,manifest_sha256,file_count,total_bytes,coverage_json)
    VALUES($1,$2,$3,$4,$5,$6,$7,'Sample','zip','',$8,'Sample',$9,$10,1,$11,'{}'::jsonb)`,
    [capture,org,owner,job,snapshot,app,project,revision,archiveSha,hash('manifest'),Buffer.byteLength(content)]);
}
async function insertFile(tx,owner,capture,{sha=contentSha,filePath=path}={}){
  await tx.query(`INSERT INTO source_intake.files(organization_id,owner_subject,capture_id,id,path,language,content_text,
    content_sha256,size_bytes,line_count,symbols_json) VALUES($1,$2,$3,$4,$5,'python',$6,$7,$8,2,'[]'::jsonb)`,
    [org,owner,capture,'file:'+hash(filePath).slice(0,24),filePath,content,sha,Buffer.byteLength(content)]);
}
async function success(tx,owner,job,capture){
  await tx.query(`UPDATE source_intake.jobs SET status='succeeded',stage='complete',capture_id=$1,source_revision=$2,
    archive_sha256=$3,archive_bytes=NULL,lease_until=NULL,finished_at=now(),updated_at=now()
    WHERE organization_id=$4 AND owner_subject=$5 AND id=$6`,[capture,revision,archiveSha,org,owner,job]);
}
async function prepared(tx,owner,options={}){
  const job=await enqueue(tx,{owner}),token=await claim(tx,job,owner,options.expired),snapshot=randomUUID(),capture=randomUUID();
  await insertGraph(tx,owner,snapshot);await insertCapture(tx,owner,job,snapshot,capture);
  return {job,token,snapshot,capture};
}

async function repositoryIntegration(){
  await db.exec(`CREATE SCHEMA audit;CREATE TABLE audit.events(organization_id uuid,actor_subject text,event_type text,resource_reference text);
    GRANT USAGE ON SCHEMA audit TO aegis_runtime;GRANT INSERT ON audit.events TO aegis_runtime;`);
  const stageRoot=fileURLToPath(new URL('../',import.meta.url));
  const child=spawn(process.env.CODEX_PRIMARY_RUNTIME_PYTHON||'python',
    ['-m','source_intake.test_source_intake','--bridge'],
    {env:{...process.env,PYTHONPATH:stageRoot+':'+stageRoot+'prerequisites/stage17/code_explorer'},stdio:['pipe','pipe','pipe']});
  const lines=createInterface({input:child.stdout});
  let stderr='',count=0;
  child.stderr.on('data',part=>{stderr+=part.toString();});
  const decode=x=>x&&typeof x==='object'&&Object.keys(x).length===1&&x.__bytes__?Buffer.from(x.__bytes__,'base64'):x;
  const encode=x=>x instanceof Uint8Array?{__bytes__:Buffer.from(x).toString('base64')}:x;
  for await(const line of lines){
    const message=JSON.parse(line);
    if(message.done){count=message.done;continue;}
    try{
      const result=await db.query(message.query,message.params.map(decode));
      const rows=result.rows.map(row=>Object.fromEntries(Object.entries(row).map(([name,value])=>[name,encode(value)])));
      child.stdin.write(JSON.stringify({rows,fields:result.fields.map(field=>field.name)})+'\n');
    }catch(error){child.stdin.write(JSON.stringify({error:error.code})+'\n');}
  }
  const exit=await new Promise(resolve=>child.exitCode!==null?resolve(child.exitCode):child.once('exit',resolve));
  assert.equal(exit,0,stderr);assert.ok(count>0);return count;
}

try{
  await db.exec(`CREATE SCHEMA identity;CREATE SCHEMA assessment;CREATE SCHEMA platform;
    CREATE TABLE identity.organizations(id uuid PRIMARY KEY);
    CREATE TABLE assessment.projects(id uuid PRIMARY KEY,organization_id uuid NOT NULL);
    CREATE TABLE assessment.applications(id uuid PRIMARY KEY,organization_id uuid NOT NULL,project_id uuid NOT NULL,name text NOT NULL);
    CREATE TABLE platform.schema_migrations(version text PRIMARY KEY);
    CREATE ROLE aegis_runtime NOLOGIN NOSUPERUSER NOBYPASSRLS;
    GRANT USAGE ON SCHEMA assessment TO aegis_runtime;
    GRANT SELECT ON assessment.applications,assessment.projects TO aegis_runtime;`);
  await db.query('INSERT INTO identity.organizations VALUES($1),($2)',[org,otherOrg]);
  await db.query('INSERT INTO assessment.projects VALUES($1,$2),($3,$4)',[project,org,otherProject,otherOrg]);
  await db.query("INSERT INTO assessment.applications VALUES($1,$2,$3,'Sample'),($4,$5,$6,'Sample')",[app,org,project,otherApp,otherOrg,otherProject]);
  await db.exec(await readFile(new URL('../prerequisites/stage17/code_explorer/V006__code_explorer.sql',import.meta.url),'utf8'));
  const sql=await readFile(new URL('./V007__source_intake.sql',import.meta.url),'utf8');
  await db.exec(sql);await db.exec(sql);checks++;
  let complete;
  await scoped('alice',async tx=>{complete=await prepared(tx,'alice');await insertFile(tx,'alice',complete.capture);await success(tx,'alice',complete.job,complete.capture);});checks++;
  await scoped('alice',async tx=>{
    const job=(await tx.query('SELECT status,archive_bytes,lease_until FROM source_intake.jobs')).rows[0];
    assert.equal(job.status,'succeeded');assert.equal(job.archive_bytes,null);assert.equal(job.lease_until,null);
    assert.equal((await tx.query('SELECT content_text FROM source_intake.files')).rows[0].content_text,content);checks++;
  });
  for(const [organization,owner] of [[org,'bob'],[otherOrg,'alice'],['','']])await scoped(owner,async tx=>{
    for(const table of ['jobs','captures','files']){assert.equal((await tx.query('SELECT count(*)::int AS n FROM source_intake.'+table)).rows[0].n,0);checks++;}
  },organization);
  await rejected(()=>scoped('alice',tx=>enqueue(tx,{owner:'bob'})),'42501');
  await rejected(()=>scoped('alice',tx=>enqueue(tx,{application:otherApp,assessment:otherProject})),'P0001');
  for(const table of ['captures','files']){
    await rejected(()=>scoped('alice',tx=>tx.query('DELETE FROM source_intake.'+table)),'42501');
    await rejected(()=>db.query('DELETE FROM source_intake.'+table),'P0001');
  }
  await rejected(()=>scoped('alice',tx=>tx.query("UPDATE source_intake.files SET content_text='changed'")),'42501');
  await rejected(()=>db.query("UPDATE source_intake.captures SET source_label='changed'"),'P0001');
  await rejected(()=>scoped('alice',tx=>tx.query("UPDATE source_intake.jobs SET status='queued' WHERE id=$1",[complete.job])),'P0001');
  await rejected(()=>scoped('incomplete',async tx=>{const p=await prepared(tx,'incomplete');await insertFile(tx,'incomplete',p.capture);}),'P0001');
  await scoped('incomplete',async tx=>{
    for(const table of ['jobs','captures','files'])assert.equal((await tx.query('SELECT count(*)::int AS n FROM source_intake.'+table)).rows[0].n,0);
    assert.equal((await tx.query('SELECT count(*)::int AS n FROM architecture.snapshots')).rows[0].n,0);checks++;
  });
  await rejected(()=>scoped('digest',async tx=>{const p=await prepared(tx,'digest');await insertFile(tx,'digest',p.capture,{sha:'0'.repeat(64)});await success(tx,'digest',p.job,p.capture);}),'23514');
  await rejected(()=>scoped('path',async tx=>{const p=await prepared(tx,'path');await insertFile(tx,'path',p.capture,{filePath:'../app.py'});await success(tx,'path',p.job,p.capture);}),'23514');
  await rejected(()=>scoped('expired',tx=>prepared(tx,'expired',{expired:true})),'P0001');
  await scoped('quota',async tx=>{await enqueue(tx,{owner:'quota'});await enqueue(tx,{owner:'quota'});});
  await rejected(()=>scoped('quota',tx=>enqueue(tx,{owner:'quota'})),'P0001');
  let interrupted;
  await scoped('interrupted',async tx=>{interrupted=await enqueue(tx,{owner:'interrupted'});await claim(tx,interrupted,'interrupted',true);});
  await scoped('interrupted',async tx=>{
    await tx.query(`UPDATE source_intake.jobs SET status='failed',stage='failed',error_code='SOURCE_JOB_INTERRUPTED',archive_bytes=NULL,
      lease_until=NULL,finished_at=now(),updated_at=now() WHERE id=$1 AND status='running' AND lease_until<=now()`,[interrupted]);
    const row=(await tx.query('SELECT status,error_code,archive_bytes FROM source_intake.jobs WHERE id=$1',[interrupted])).rows[0];
    assert.equal(row.status,'failed');assert.equal(row.error_code,'SOURCE_JOB_INTERRUPTED');assert.equal(row.archive_bytes,null);checks++;
  });
  await rejected(()=>scoped('interrupted',tx=>tx.query("UPDATE source_intake.jobs SET error_code='SOURCE_REPLACED' WHERE id=$1",[interrupted])),'P0001');
  const repositoryChecks=await repositoryIntegration();
  console.log(JSON.stringify({passed:checks,pythonRepositoryChecks:repositoryChecks,database:(await db.query('SELECT version()')).rows[0].version}));
}catch(error){console.error(JSON.stringify({code:error.code,message:error.message,detail:error.detail}));process.exitCode=1;}
finally{await db.close();}
