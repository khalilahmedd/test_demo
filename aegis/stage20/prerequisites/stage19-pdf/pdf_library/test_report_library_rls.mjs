// Real PostgreSQL policy checks via an isolated PGlite database. Synthetic data only.
// npm install --ignore-scripts --no-audit --no-fund @electric-sql/pglite@0.6.3
// node test_report_library_rls.mjs
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {createHash} from 'node:crypto';
import {PGlite} from '@electric-sql/pglite';

const db=new PGlite();
const orgA='10000000-0000-4000-8000-000000000001';
const orgB='10000000-0000-4000-8000-000000000002';
const docA='20000000-0000-4000-8000-000000000001';
const docB='20000000-0000-4000-8000-000000000002';
const docC='20000000-0000-4000-8000-000000000003';
const bytes=Buffer.from('%PDF-1.4 synthetic database fixture');
const hash=createHash('sha256').update(bytes).digest('hex');
let checks=0;

async function scoped(org,owner,fn){
  return db.transaction(async tx=>{
    await tx.exec('SET LOCAL ROLE aegis_runtime');
    await tx.query("SELECT set_config('aegis.organization_id',$1,true), set_config('kalisec.library_subject',$2,true)",[org,owner]);
    return fn(tx);
  });
}
async function rejectCode(fn,code){
  let caught;
  try{await fn();}catch(error){caught=error;}
  assert.ok(caught, 'Expected database rejection');
  assert.equal(caught.code,code);
  checks++;
}
async function insertDoc(tx,id,org,owner,group='Client One',extractable=1){
  await tx.query(`INSERT INTO knowledge.private_report_documents
    (id,organization_id,owner_subject,filename,title,source_group,content_sha256,size_bytes,
     original_pdf,page_count,extracted_chars,extractable_page_count)
    VALUES($1,$2,$3,'fixture.pdf','Synthetic report',$4,$5,$6,$7,1,22,$8)`,
    [id,org,owner,group,hash,bytes.length,bytes,extractable]);
}

try{
  await db.exec(`CREATE SCHEMA identity; CREATE SCHEMA knowledge; CREATE SCHEMA platform;
    CREATE TABLE identity.organizations(id uuid PRIMARY KEY);
    CREATE TABLE platform.schema_migrations(version text PRIMARY KEY);
    CREATE ROLE aegis_runtime NOLOGIN NOSUPERUSER NOBYPASSRLS;`);
  await db.query('INSERT INTO identity.organizations(id) VALUES($1),($2)',[orgA,orgB]);
  const migration=await readFile(new URL('./V005__private_report_library.sql',import.meta.url),'utf8');
  await db.exec(migration);
  await db.exec(migration);
  checks++;
  await scoped(orgA,'alice',async tx=>{
    await insertDoc(tx,docA,orgA,'alice');
    await tx.query(`INSERT INTO knowledge.private_report_pages
      (organization_id,owner_subject,document_id,page_number,page_text,extracted_chars,extraction_status)
      VALUES($1,$2,$3,1,'A remediation example.',22,'text_extracted')`,[orgA,'alice',docA]);
    assert.equal((await tx.query('SELECT count(*)::int AS n FROM knowledge.private_report_documents')).rows[0].n,1);
    assert.equal((await tx.query('SELECT count(*)::int AS n FROM knowledge.private_report_pages')).rows[0].n,1);
    checks++;
  });
  for(const [org,owner] of [[orgA,'bob'],[orgB,'alice'],['','']]){
    await scoped(org,owner,async tx=>{
      assert.equal((await tx.query('SELECT count(*)::int AS n FROM knowledge.private_report_documents')).rows[0].n,0);
      assert.equal((await tx.query('SELECT count(*)::int AS n FROM knowledge.private_report_pages')).rows[0].n,0);
      checks++;
    });
  }
  await rejectCode(()=>scoped(orgA,'alice',tx=>insertDoc(tx,docB,orgB,'alice')),'42501');
  await rejectCode(()=>scoped(orgA,'alice',tx=>insertDoc(tx,docB,orgA,'bob')),'42501');
  await rejectCode(()=>scoped(orgA,'alice',tx=>tx.query(
    'UPDATE knowledge.private_report_documents SET filename=$1 WHERE id=$2',['changed.pdf',docA])),'42501');
  await rejectCode(()=>scoped(orgA,'alice',tx=>tx.query(
    'DELETE FROM knowledge.private_report_documents WHERE id=$1',[docA])),'42501');
  await rejectCode(()=>scoped(orgA,'bob',tx=>tx.query(`INSERT INTO knowledge.private_report_pages
    (organization_id,owner_subject,document_id,page_number,page_text,extracted_chars,extraction_status)
    VALUES($1,$2,$3,2,'x',1,'text_extracted')`,[orgA,'bob',docA])),'23503');
  await scoped(orgA,'bob',async tx=>{
    assert.equal((await tx.query("UPDATE knowledge.private_report_documents SET review_state='reviewed' WHERE id=$1",[docA])).affectedRows,0);
    checks++;
  });
  await scoped(orgA,'alice',async tx=>{
    const search=`SELECT p.page_number FROM knowledge.private_report_pages p
      JOIN knowledge.private_report_documents d
        ON d.id=p.document_id AND d.organization_id=p.organization_id AND d.owner_subject=p.owner_subject
      WHERE d.source_group=$1 AND d.review_state='reviewed'
        AND to_tsvector('simple',p.page_text) @@ plainto_tsquery('simple',$2)`;
    assert.equal((await tx.query(search,['Client One','remediation'])).rows.length,0);
    await tx.query("UPDATE knowledge.private_report_documents SET review_state='reviewed',review_notes='Reviewed synthetic page',reviewed_at=now(),updated_at=now() WHERE id=$1",[docA]);
    assert.equal((await tx.query(search,['Client One','remediation'])).rows.length,1);
    assert.equal((await tx.query(search,['Client Two','remediation'])).rows.length,0);
    assert.equal(Buffer.from((await tx.query('SELECT original_pdf FROM knowledge.private_report_documents WHERE id=$1',[docA])).rows[0].original_pdf).compare(bytes),0);
    checks++;
  });
  await rejectCode(()=>scoped(orgA,'alice',tx=>insertDoc(tx,docB,orgA,'alice')),'23505');
  await scoped(orgA,'bob',tx=>insertDoc(tx,docB,orgA,'bob'));
  await scoped(orgA,'alice',tx=>insertDoc(tx,docC,orgA,'alice','Client Two',0));
  checks++;
  await rejectCode(()=>scoped(orgA,'alice',tx=>tx.query(
    "UPDATE knowledge.private_report_documents SET review_state='reviewed' WHERE id=$1",[docC])),'23514');
  await rejectCode(()=>db.query('UPDATE knowledge.private_report_documents SET title=$1 WHERE id=$2',['changed',docA]),'P0001');
  console.log(JSON.stringify({passed:checks,database:(await db.query('select version()')).rows[0].version}));
}catch(error){
  console.error(JSON.stringify({code:error.code,message:error.message}));
  process.exitCode=1;
}finally{await db.close();}
