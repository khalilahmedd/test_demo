// Narrow PostgreSQL check for the exact PDF excerpt SELECT used by Stage20.
// Requires @electric-sql/pglite@0.6.3; only synthetic local data is used.
// node validation/test_report_context_rls.mjs /path/to/V005__private_report_library.sql
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {createHash} from 'node:crypto';
import {PGlite} from '@electric-sql/pglite';

if (!process.argv[2]) throw new Error('Supply the existing V005 PDF migration path.');
const migration = await readFile(process.argv[2], 'utf8');
const source = await readFile(process.argv[3] || new URL('../integrations/report_context.py', import.meta.url), 'utf8');
const matches = [...source.matchAll(/cur\.execute\("""(SELECT d\.id::text,[\s\S]*?FOR SHARE OF d)"""/g)];
assert.equal(matches.length, 1, 'Expected one reviewed PDF excerpt query.');
let parameter = 0;
const query = matches[0][1].replace(/%s/g, () => '$' + (++parameter));
assert.equal(parameter, 7);
const db = new PGlite();
let passed = 0;
const orgA = '10000000-0000-4000-8000-000000000001';
const orgB = '10000000-0000-4000-8000-000000000002';
const reviewed = '20000000-0000-4000-8000-000000000001';
const pending = '20000000-0000-4000-8000-000000000002';
async function scoped(org, owner, fn) {
  return db.transaction(async tx => {
    await tx.exec('SET LOCAL ROLE aegis_runtime');
    await tx.query("SELECT set_config('aegis.organization_id',$1,true),set_config('kalisec.library_subject',$2,true)", [org, owner]);
    return fn(tx);
  });
}
async function selected(scopeOrg, scopeOwner, doc, group, expected) {
  await scoped(scopeOrg, scopeOwner, async tx => {
    const result = await tx.query(query, [scopeOrg, scopeOwner, doc, scopeOrg, scopeOwner, 1, group]);
    assert.equal(result.rows.length, expected);
  });
  passed++;
}
try {
  await db.exec(`CREATE SCHEMA identity; CREATE SCHEMA knowledge; CREATE SCHEMA platform;
    CREATE TABLE identity.organizations(id uuid PRIMARY KEY);
    CREATE TABLE platform.schema_migrations(version text PRIMARY KEY);
    CREATE ROLE aegis_runtime NOLOGIN NOSUPERUSER NOBYPASSRLS;`);
  await db.query('INSERT INTO identity.organizations(id) VALUES($1),($2)', [orgA, orgB]);
  await db.exec(migration);
  await scoped(orgA, 'alice', async tx => {
    for (const [id, state] of [[reviewed, 'reviewed'], [pending, 'pending_review']]) {
      const bytes = Buffer.from('%PDF synthetic ' + id);
      await tx.query(`INSERT INTO knowledge.private_report_documents
        (id,organization_id,owner_subject,filename,title,source_group,content_sha256,size_bytes,original_pdf,
         page_count,extracted_chars,extractable_page_count,review_state,reviewed_at)
        VALUES($1,$2,'alice','fixture.pdf','Fictional report','Sample Client',$3,$4,$5,1,16,1,$6,
               CASE WHEN $6='reviewed' THEN now() ELSE NULL END)`,
        [id, orgA, createHash('sha256').update(bytes).digest('hex'), bytes.length, bytes, state]);
      await tx.query(`INSERT INTO knowledge.private_report_pages
        (organization_id,owner_subject,document_id,page_number,page_text,extracted_chars,extraction_status)
        VALUES($1,'alice',$2,1,'Review reference',16,'text_extracted')`, [orgA, id]);
    }
    const grants = (await tx.query(`SELECT
      has_table_privilege('aegis_runtime','knowledge.private_report_documents','UPDATE') AS full_update,
      has_column_privilege('aegis_runtime','knowledge.private_report_documents','review_state','UPDATE') AS review_update`)).rows[0];
    assert.equal(grants.full_update, false);
    assert.equal(grants.review_update, true);
  });
  passed++;
  await selected(orgA, 'alice', reviewed, 'Sample Client', 1);
  await selected(orgA, 'bob', reviewed, 'Sample Client', 0);
  await selected(orgB, 'alice', reviewed, 'Sample Client', 0);
  await selected(orgA, 'alice', reviewed, 'Different Client', 0);
  await selected(orgA, 'alice', pending, 'Sample Client', 0);
  const rls = (await db.query(`SELECT bool_and(c.relrowsecurity AND c.relforcerowsecurity) AS forced
    FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
    WHERE n.nspname='knowledge' AND c.relname IN ('private_report_documents','private_report_pages')`)).rows[0];
  assert.equal(rls.forced, true); passed++;
  console.log(JSON.stringify({passed, database:(await db.query('SELECT version()')).rows[0].version,
    migration_sha256:createHash('sha256').update(migration).digest('hex'),
    query_source_sha256:createHash('sha256').update(matches[0][1]).digest('hex')}));
} finally {
  await db.close();
}
