// Local PostgreSQL acceptance checks. No target or external service is contacted.
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {createHash, randomUUID} from 'node:crypto';
import {createRequire} from 'node:module';
import {spawn} from 'node:child_process';
import {createInterface} from 'node:readline';
import {fileURLToPath} from 'node:url';

const require = createRequire(import.meta.url);
const {PGlite} = require('@electric-sql/pglite');
const db = new PGlite();
const hash = value => createHash('sha256').update(value).digest('hex');
const org = '10000000-0000-4000-8000-000000000001';
const otherOrg = '10000000-0000-4000-8000-000000000002';
const app = '20000000-0000-4000-8000-000000000001';
const otherApp = '20000000-0000-4000-8000-000000000002';
const foreignApp = '20000000-0000-4000-8000-000000000003';
const project = '30000000-0000-4000-8000-000000000001';
const foreignProject = '30000000-0000-4000-8000-000000000003';
const operation = '40000000-0000-4000-8000-000000000001';
const otherOperation = '40000000-0000-4000-8000-000000000002';
const scenario = '50000000-0000-4000-8000-000000000001';
const otherScenario = '50000000-0000-4000-8000-000000000002';
const snapshot = '60000000-0000-4000-8000-000000000001';
const otherSnapshot = '60000000-0000-4000-8000-000000000002';
const tables = ['imports', 'records', 'contexts', 'jobs', 'reviews'];
const rawXml = await readFile(new URL('../samples/fictional-burp-items.xml', import.meta.url));
const artifactSha = hash(rawXml);
const requestSha = hash('fictional request bytes'), responseSha = hash('fictional response bytes');
let checks = 0;

async function scoped(owner, fn, organization = org) {
  return db.transaction(async tx => {
    await tx.exec('SET LOCAL ROLE aegis_runtime');
    await tx.query("SELECT set_config('aegis.organization_id',$1,true),set_config('kalisec.code_subject',$2,true)", [organization, owner]);
    return fn(tx);
  });
}

async function rejected(fn, code) {
  let got;
  try { await fn(); } catch (error) { got = error; }
  assert.ok(got, 'Expected rejection');
  if (code) assert.equal(got.code, code, got.message);
  checks++;
}

function record(index) {
  // SQL fixtures test provenance constraints; actual HTTP parsing is covered in test_burp_xml.py.
  return {index, method: 'GET', path: '/v1/profile/fixture', status: 200,
    captured_at: '2026-12-18T12:00:00Z', request_sha256: requestSha, response_sha256: responseSha,
    request_preview: 'GET /v1/profile/fixture HTTP/1.1\nAuthorization: [REDACTED]\n\n',
    response_preview: 'HTTP/1.1 200 OK\n\n{"display_name":"Fixture"}', limitations: []};
}

async function insertRecord(tx, owner, artifact, index, options = {}) {
  const id = options.id || randomUUID();
  await tx.query(`INSERT INTO assessment_context.records(id,organization_id,owner_subject,artifact_id,
    application_id,item_index,record_json) VALUES($1,$2,$3,$4,$5,$6,$7::jsonb)`,
  [id, org, owner, artifact.id, options.application || artifact.application, index, JSON.stringify(record(index))]);
  return {id, artifact_id: artifact.id, artifact_sha256: artifactSha, ...record(index)};
}

async function insertImport(tx, owner, options = {}) {
  const artifact = {id: options.id || randomUUID(), application: options.application || app, records: []};
  const count = options.count ?? 2;
  await tx.query(`INSERT INTO assessment_context.imports(id,organization_id,owner_subject,application_id,assessment_id,label,
    content_sha256,original_bytes,item_count,parser_version,limitations_json,idempotency_key,request_sha256)
    VALUES($1,$2,$3,$4,$5,'Fictional saved evidence',$6,$7,$8,'burp-saved-items-v1','[]'::jsonb,$9,$10)`,
  [artifact.id, options.organization || org, owner, artifact.application, options.assessment || project,
    options.sha || artifactSha, rawXml, count, options.key || randomUUID(), hash('fictional request fingerprint')]);
  for (let index = 1; index <= (options.records ?? count); index++) {
    artifact.records.push(await insertRecord(tx, owner, artifact, index));
  }
  return artifact;
}

function manifest(options = {}) {
  const application = options.application || app;
  const op = options.operation || operation;
  const declared = {title: options.title || 'Observed fixture response', role_label: 'Fixture reader',
    workflow_step: 'Read fictional profile', scenario_id: options.scenario ?? null, source_selection: options.source ?? null};
  if (options.source) declared.source_revision = options.revision || 'archive:sha256:' + '6'.repeat(64);
  return {schema_version: 'kalisec.context.v1',
    operation: {id: op, application_id: application, assessment_id: project, method: 'GET', path: '/v1/profile/{id}'},
    declared_context: declared, evidence: options.evidence || [], source_evidence: [], missing_context: [], limitations: [],
    references: [{id: 'operation:' + op, kind: 'operation', label: 'Registered fixture operation'}], coverage: {}};
}

async function insertContext(tx, owner, options = {}) {
  const value = options.manifest || manifest(options);
  const raw = JSON.stringify(value), id = options.id || randomUUID();
  const declared = value.declared_context;
  await tx.query(`INSERT INTO assessment_context.contexts(id,organization_id,owner_subject,application_id,assessment_id,
    operation_id,scenario_id,title,role_label,workflow_step,manifest_json,manifest_sha256,idempotency_key,request_sha256)
    VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14)`,
  [id, org, owner, options.application || app, project, options.operation || operation, options.scenario ?? null,
    declared.title, declared.role_label, declared.workflow_step, raw, options.sha || hash(raw), options.key || randomUUID(), hash('context request')]);
  return {id, manifest: value, raw, title: declared.title};
}

async function enqueue(tx, owner, context, options = {}) {
  const id = options.id || randomUUID();
  await tx.query(`INSERT INTO assessment_context.jobs(id,organization_id,owner_subject,context_id,title,idempotency_key,created_at)
    VALUES($1,$2,$3,$4,$5,$6,now()+($7 || ' seconds')::interval)`,
  [id, org, owner, context.id, context.title, options.key || randomUUID(), String(options.createdOffset || 0)]);
  return id;
}

async function claim(tx, owner, id, options = {}) {
  const token = randomUUID();
  await tx.query(`UPDATE assessment_context.jobs SET status='running',stage='reviewing',attempts=attempts+1,
    worker_token=$1,started_at=COALESCE(started_at,now()),lease_until=now()+($2 || ' seconds')::interval,
    updated_at=now() WHERE organization_id=$3 AND owner_subject=$4 AND id=$5`,
  [token, options.expired ? '-1' : '900', org, owner, id]);
  return token;
}

async function insertReview(tx, owner, context, job, options = {}) {
  const id = randomUUID();
  const input = options.input || {...context.manifest,
    generation_profile: {version: 'assessment-evidence-v1', model: 'Qwen3-32B'}};
  const raw = JSON.stringify(input);
  const response = {summary: 'The supplied fixture has an observed response.',
    observations: [{text: 'An observation was supplied.', reference_ids: options.references || [context.manifest.references[0].id]}],
    missing_context: ['No independent verification was supplied.'], conclusion: 'evidence_insufficient', limitations: []};
  await tx.query(`INSERT INTO assessment_context.reviews(id,organization_id,owner_subject,context_id,job_id,response_json,
    model,input_json,input_sha256,profile_version) VALUES($1,$2,$3,$4,$5,$6::jsonb,'Qwen3-32B',$7,$8,'assessment-evidence-v1')`,
  [id, org, owner, context.id, job, JSON.stringify(response), raw, options.sha || hash(raw)]);
  return id;
}

async function finish(tx, owner, job, review) {
  await tx.query(`UPDATE assessment_context.jobs SET status='succeeded',stage='complete',review_id=$1,
    lease_until=NULL,finished_at=now(),updated_at=now() WHERE organization_id=$2 AND owner_subject=$3 AND id=$4`,
  [review, org, owner, job]);
}

async function cancel(tx, job) {
  await tx.query("UPDATE assessment_context.jobs SET status='cancelled',stage='cancelled',finished_at=now(),updated_at=now() WHERE id=$1", [job]);
}

async function assertEmpty(owner) {
  await scoped(owner, async tx => {
    for (const table of tables) assert.equal((await tx.query('SELECT count(*)::int AS n FROM assessment_context.' + table)).rows[0].n, 0);
  });
  checks++;
}

async function repositoryIntegration() {
  const stageRoot = fileURLToPath(new URL('../', import.meta.url));
  const sourceRoot = fileURLToPath(new URL('../../aegis-stage17/code_explorer', import.meta.url));
  const packagedSource = stageRoot + 'prerequisites/stage17/code_explorer';
  const child = spawn(process.env.CODEX_PRIMARY_RUNTIME_PYTHON || 'python3',
    ['-m', 'assessment_context.test_evidence', '--bridge'],
    {env: {...process.env, PYTHONPATH: [stageRoot, packagedSource, sourceRoot].join(':'),
      PYTHONDONTWRITEBYTECODE: '1', KALIL_EVIDENCE_RUNNER: 'false'}, stdio: ['pipe', 'pipe', 'pipe']});
  const lines = createInterface({input: child.stdout});
  let stderr = '', count = 0, lastQuery = '';
  const exited = new Promise(resolve => {
    child.once('exit', (code, signal) => resolve({code, signal}));
    child.once('error', error => {
      stderr = 'Unable to start the local Python repository bridge: ' + error.code;
      resolve({code: null, signal: 'spawn_error'});
    });
  });
  const timeout = setTimeout(() => child.kill('SIGKILL'), 60000);
  child.stderr.on('data', part => { stderr = (stderr + part.toString()).slice(-16000); });
  const decode = value => value && typeof value === 'object' && Object.keys(value).length === 1 && typeof value.__bytes__ === 'string'
    ? Buffer.from(value.__bytes__, 'base64') : value;
  const encode = value => value instanceof Uint8Array ? {__bytes__: Buffer.from(value).toString('base64')} : value;
  try {
    for await (const line of lines) {
      const message = JSON.parse(line);
      if (message.done) { count = message.done; continue; }
      lastQuery = message.query;
      try {
        const result = await db.query(message.query, message.params.map(decode));
        const rows = result.rows.map(row => Object.fromEntries(Object.entries(row).map(([name, value]) => [name, encode(value)])));
        child.stdin.write(JSON.stringify({rows, fields: result.fields.map(field => field.name)}) + '\n');
      } catch (error) {
        child.stdin.write(JSON.stringify({error: error.code || 'DB_BRIDGE_FAILURE'}) + '\n');
      }
    }
    const exit = await exited;
    assert.equal(exit.code, 0, stderr + '\nBridge signal: ' + exit.signal + '\nLast bridge query: ' + lastQuery);
    assert.ok(count > 0, 'Python repository acceptance checks did not complete');
    const audits = (await db.query("SELECT count(*)::int AS n FROM audit.events WHERE actor_subject='bridge-main'")).rows[0].n;
    assert.ok(audits >= 4, 'Expected evidence, context and review audit records');
    checks++;
    return count;
  } finally {
    clearTimeout(timeout);
    if (child.exitCode === null) child.kill('SIGKILL');
  }
}

try {
  await db.exec(`CREATE SCHEMA identity; CREATE SCHEMA assessment; CREATE SCHEMA architecture; CREATE SCHEMA platform; CREATE SCHEMA audit;
    CREATE TABLE identity.organizations(id uuid PRIMARY KEY);
    CREATE TABLE assessment.projects(id uuid PRIMARY KEY,organization_id uuid NOT NULL);
    CREATE TABLE assessment.applications(id uuid PRIMARY KEY,organization_id uuid NOT NULL,project_id uuid NOT NULL,name text NOT NULL);
    CREATE TABLE assessment.operations(id uuid PRIMARY KEY,organization_id uuid NOT NULL,application_id uuid NOT NULL,
      operation_name text NOT NULL,method text NOT NULL,path text NOT NULL,imported_from text NOT NULL,created_at timestamptz NOT NULL DEFAULT now());
    CREATE TABLE assessment.plan_candidates(id uuid PRIMARY KEY,organization_id uuid NOT NULL,operation_id uuid NOT NULL,
      application_id uuid NOT NULL,project_id uuid NOT NULL,title text NOT NULL);
    CREATE TABLE architecture.snapshots(id uuid PRIMARY KEY,organization_id uuid NOT NULL,owner_subject text NOT NULL,
      application_id uuid NOT NULL,assessment_id uuid NOT NULL,source_revision text NOT NULL);
    CREATE TABLE platform.schema_migrations(version text PRIMARY KEY);
    CREATE TABLE audit.events(organization_id uuid,actor_subject text,event_type text,resource_reference text);
    CREATE ROLE aegis_runtime NOLOGIN NOSUPERUSER NOBYPASSRLS;
    GRANT USAGE ON SCHEMA assessment,architecture,audit TO aegis_runtime;
    GRANT SELECT ON assessment.applications,assessment.projects,assessment.operations,assessment.plan_candidates,architecture.snapshots TO aegis_runtime;
    GRANT INSERT ON audit.events TO aegis_runtime;`);
  await db.query('INSERT INTO identity.organizations VALUES($1),($2)', [org, otherOrg]);
  await db.query('INSERT INTO assessment.projects VALUES($1,$2),($3,$4)', [project, org, foreignProject, otherOrg]);
  await db.query("INSERT INTO assessment.applications VALUES($1,$2,$3,'Fixture'),($4,$2,$3,'Other fixture'),($5,$6,$7,'Foreign fixture')",
    [app, org, project, otherApp, foreignApp, otherOrg, foreignProject]);
  await db.query(`INSERT INTO assessment.operations(id,organization_id,application_id,operation_name,method,path,imported_from)
    VALUES($1,$2,$3,'Profile','GET','/v1/profile/{id}','openapi'),($4,$2,$5,'Other profile','GET','/v1/profile/{id}','openapi')`,
  [operation, org, app, otherOperation, otherApp]);
  await db.query('INSERT INTO assessment.plan_candidates VALUES($1,$2,$3,$4,$5,$6),($7,$2,$8,$9,$5,$10)',
    [scenario, org, operation, app, project, 'Fixture scenario', otherScenario, otherOperation, otherApp, 'Other fixture scenario']);
  await db.query("INSERT INTO architecture.snapshots VALUES($1,$2,'bridge-main',$3,$4,$5),($6,$2,'bridge-main',$7,$4,$5)",
    [snapshot, org, app, project, 'archive:sha256:' + '6'.repeat(64), otherSnapshot, otherApp]);
  const migration = await readFile(new URL('./V008__assessment_context.sql', import.meta.url), 'utf8');
  await db.exec(migration); await db.exec(migration); checks++;
  assert.equal((await db.query("SELECT count(*)::int AS n FROM platform.schema_migrations WHERE version='V008__assessment_context'")).rows[0].n, 1); checks++;
  const protections = (await db.query("SELECT relname,relrowsecurity,relforcerowsecurity FROM pg_class WHERE relnamespace='assessment_context'::regnamespace AND relkind='r'")).rows;
  assert.equal(protections.length, 5);
  assert.ok(protections.every(row => row.relrowsecurity && row.relforcerowsecurity)); checks++;

  let complete;
  await scoped('db-alice', async tx => {
    const imported = await insertImport(tx, 'db-alice');
    const context = await insertContext(tx, 'db-alice', {evidence: imported.records, scenario});
    const job = await enqueue(tx, 'db-alice', context);
    await claim(tx, 'db-alice', job);
    const review = await insertReview(tx, 'db-alice', context, job);
    await finish(tx, 'db-alice', job, review);
    complete = {imported, context, job, review};
  }); checks++;
  await scoped('db-alice', async tx => {
    const imported = (await tx.query('SELECT original_bytes,content_sha256 FROM assessment_context.imports')).rows[0];
    assert.deepEqual(Buffer.from(imported.original_bytes), rawXml); assert.equal(imported.content_sha256, artifactSha); checks++;
    assert.equal((await tx.query('SELECT count(*)::int AS n FROM assessment_context.records')).rows[0].n, 2); checks++;
    const context = (await tx.query('SELECT manifest_json,manifest_sha256 FROM assessment_context.contexts')).rows[0];
    assert.equal(hash(context.manifest_json), context.manifest_sha256); checks++;
    const job = (await tx.query('SELECT status,lease_until,review_id FROM assessment_context.jobs')).rows[0];
    assert.equal(job.status, 'succeeded'); assert.equal(job.lease_until, null); assert.equal(job.review_id, complete.review); checks++;
    assert.equal((await tx.query('SELECT review_state FROM assessment_context.reviews')).rows[0].review_state, 'unreviewed'); checks++;
  });
  for (const [organization, owner] of [[org, 'db-bob'], [otherOrg, 'db-alice'], ['', '']]) {
    await scoped(owner, async tx => {
      for (const table of tables) {
        assert.equal((await tx.query('SELECT count(*)::int AS n FROM assessment_context.' + table)).rows[0].n, 0); checks++;
      }
    }, organization);
  }
  await rejected(() => scoped('db-alice', tx => insertImport(tx, 'db-forged')), '42501');
  await rejected(() => scoped('db-alice', tx => insertImport(tx, 'db-alice', {application: foreignApp, assessment: foreignProject})), 'P0001');
  for (const table of ['imports', 'records', 'contexts', 'reviews']) {
    await rejected(() => scoped('db-alice', tx => tx.query('UPDATE assessment_context.' + table + ' SET created_at=created_at')), '42501');
    await rejected(() => scoped('db-alice', tx => tx.query('DELETE FROM assessment_context.' + table)), '42501');
    await rejected(() => db.query('UPDATE assessment_context.' + table + ' SET created_at=created_at'), 'P0001');
    await rejected(() => db.query('DELETE FROM assessment_context.' + table), 'P0001');
  }
  await rejected(() => scoped('db-alice', tx => tx.query('DELETE FROM assessment_context.jobs')), '42501');
  await rejected(() => db.query('DELETE FROM assessment_context.jobs'), 'P0001');
  await rejected(() => scoped('db-alice', tx => tx.query('UPDATE assessment_context.jobs SET attempts=attempts+1 WHERE id=$1', [complete.job])), 'P0001');

  await rejected(() => scoped('db-incomplete', tx => insertImport(tx, 'db-incomplete', {records: 1})), 'P0001');
  await assertEmpty('db-incomplete');
  await rejected(() => scoped('db-digest', tx => insertImport(tx, 'db-digest', {sha: '0'.repeat(64)})), '23514');
  await assertEmpty('db-digest');
  await rejected(() => scoped('db-duplicate', async tx => {
    const imported = await insertImport(tx, 'db-duplicate', {records: 1});
    await insertRecord(tx, 'db-duplicate', imported, 1);
  }), '23505');
  await assertEmpty('db-duplicate');
  await rejected(() => scoped('db-record-scope', async tx => {
    const imported = await insertImport(tx, 'db-record-scope', {records: 1});
    await insertRecord(tx, 'db-record-scope', imported, 2, {application: otherApp});
  }), 'P0001');
  await rejected(() => scoped('db-context-sha', tx => insertContext(tx, 'db-context-sha', {sha: '0'.repeat(64)})), '23514');
  await rejected(() => scoped('db-scenario', tx => insertContext(tx, 'db-scenario', {scenario: otherScenario})), 'P0001');
  await rejected(() => scoped('db-operation', tx => insertContext(tx, 'db-operation', {application: otherApp})), 'P0001');
  await rejected(() => scoped('db-manifest', tx => insertContext(tx, 'db-manifest', {manifest: manifest({operation: otherOperation})})), 'P0001');
  await rejected(() => scoped('db-evidence-scope', async tx => {
    const imported = await insertImport(tx, 'db-evidence-scope', {application: otherApp});
    await insertContext(tx, 'db-evidence-scope', {evidence: imported.records});
  }), 'P0001');
  await rejected(() => scoped('db-source-scope', tx => insertContext(tx, 'db-source-scope', {source: {snapshot_id: snapshot}})), 'P0001');

  let pendingContext, firstJob, secondJob;
  await scoped('db-queue', async tx => {
    pendingContext = await insertContext(tx, 'db-queue');
    firstJob = await enqueue(tx, 'db-queue', pendingContext);
    secondJob = await enqueue(tx, 'db-queue', pendingContext);
  });
  await rejected(() => scoped('db-queue', tx => enqueue(tx, 'db-queue', pendingContext)), 'P0001');
  await scoped('db-queue', tx => claim(tx, 'db-queue', firstJob)); checks++;
  await rejected(() => scoped('db-queue', tx => claim(tx, 'db-queue', secondJob)), 'P0001');
  await rejected(() => scoped('db-queue', tx => cancel(tx, firstJob)), 'P0001');
  await rejected(() => scoped('db-queue', tx => tx.query("UPDATE assessment_context.jobs SET worker_token=$1 WHERE id=$2", [randomUUID(), firstJob])), 'P0001');
  await rejected(() => scoped('db-queue', tx => insertReview(tx, 'db-queue', pendingContext, firstJob)), 'P0001');
  await scoped('db-queue', async tx => {
    assert.equal((await tx.query('SELECT count(*)::int AS n FROM assessment_context.reviews')).rows[0].n, 0);
    assert.equal((await tx.query('SELECT status FROM assessment_context.jobs WHERE id=$1', [firstJob])).rows[0].status, 'running'); checks++;
  });
  await rejected(() => scoped('db-queue', tx => insertReview(tx, 'db-queue', pendingContext, firstJob, {references: ['evidence:invented']})), 'P0001');
  await rejected(() => scoped('db-queue', tx => insertReview(tx, 'db-queue', pendingContext, firstJob, {sha: '0'.repeat(64)})), '23514');
  const alteredInput = {...pendingContext.manifest, declared_context: {...pendingContext.manifest.declared_context, role_label: 'Altered'},
    generation_profile: {version: 'assessment-evidence-v1', model: 'Qwen3-32B'}};
  await rejected(() => scoped('db-queue', tx => insertReview(tx, 'db-queue', pendingContext, firstJob, {input: alteredInput})), 'P0001');
  await scoped('db-queue', async tx => {
    await tx.query(`UPDATE assessment_context.jobs SET status='queued',stage='waiting_for_model',worker_token=NULL,
      lease_until=NULL,next_attempt_at=now()+interval '15 seconds',updated_at=now() WHERE id=$1`, [firstJob]);
    const waiting = (await tx.query('SELECT status,stage,attempts FROM assessment_context.jobs WHERE id=$1', [firstJob])).rows[0];
    assert.deepEqual(waiting, {status: 'queued', stage: 'waiting_for_model', attempts: 1}); checks++;
    await claim(tx, 'db-queue', secondJob);
    const saved = await insertReview(tx, 'db-queue', pendingContext, secondJob);
    await finish(tx, 'db-queue', secondJob, saved);
    await cancel(tx, firstJob);
  }); checks++;

  let expiredContext, expiredJob;
  await scoped('db-expired', async tx => {
    expiredContext = await insertContext(tx, 'db-expired');
    expiredJob = await enqueue(tx, 'db-expired', expiredContext);
    await claim(tx, 'db-expired', expiredJob, {expired: true});
  });
  await rejected(() => scoped('db-expired', tx => insertReview(tx, 'db-expired', expiredContext, expiredJob)), 'P0001');
  await scoped('db-expired', async tx => {
    await tx.query(`UPDATE assessment_context.jobs SET status='failed',stage='failed',error_code='EVIDENCE_JOB_INTERRUPTED',
      lease_until=NULL,finished_at=now(),updated_at=now() WHERE id=$1 AND lease_until<=now()`, [expiredJob]);
    assert.equal((await tx.query('SELECT error_code FROM assessment_context.jobs WHERE id=$1', [expiredJob])).rows[0].error_code, 'EVIDENCE_JOB_INTERRUPTED'); checks++;
  });
  await rejected(() => scoped('db-expired', tx => tx.query("UPDATE assessment_context.jobs SET error_code='EVIDENCE_CHANGED' WHERE id=$1", [expiredJob])), 'P0001');
  let staleJob;
  await scoped('db-wait-expired', async tx => {
    const context = await insertContext(tx, 'db-wait-expired');
    staleJob = await enqueue(tx, 'db-wait-expired', context, {createdOffset: -601});
    await claim(tx, 'db-wait-expired', staleJob);
  });
  await rejected(() => scoped('db-wait-expired', tx => tx.query(`UPDATE assessment_context.jobs SET status='queued',stage='waiting_for_model',
    worker_token=NULL,lease_until=NULL,next_attempt_at=now()+interval '15 seconds' WHERE id=$1`, [staleJob])), 'P0001');
  await scoped('db-wait-expired', tx => tx.query(`UPDATE assessment_context.jobs SET status='failed',stage='failed',error_code='EVIDENCE_MODEL_WAIT_EXPIRED',
    worker_token=NULL,lease_until=NULL,finished_at=now(),updated_at=now() WHERE id=$1`, [staleJob])); checks++;

  await scoped('db-import-quota', async tx => { for (let n = 0; n < 20; n++) await insertImport(tx, 'db-import-quota'); });
  await rejected(() => scoped('db-import-quota', tx => insertImport(tx, 'db-import-quota')), 'P0001');
  await scoped('db-context-quota', async tx => { for (let n = 0; n < 100; n++) await insertContext(tx, 'db-context-quota'); });
  await rejected(() => scoped('db-context-quota', tx => insertContext(tx, 'db-context-quota')), 'P0001');
  let totalContext;
  await scoped('db-job-total', async tx => {
    totalContext = await insertContext(tx, 'db-job-total');
    for (let n = 0; n < 100; n++) await cancel(tx, await enqueue(tx, 'db-job-total', totalContext));
  });
  await rejected(() => scoped('db-job-total', tx => enqueue(tx, 'db-job-total', totalContext)), 'P0001');

  const repositoryChecks = await repositoryIntegration();
  console.log(JSON.stringify({passed: checks, pythonRepositoryChecks: repositoryChecks,
    database: (await db.query('SELECT version()')).rows[0].version}));
} catch (error) {
  console.error(JSON.stringify({code: error.code, message: error.message, detail: error.detail, completedChecks: checks}));
  process.exitCode = 1;
} finally {
  await db.close();
}
