'use strict';
// Offline tests for the actual UI handler. All requests and timers are simulated.
const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
const source = fs.readFileSync(process.argv[2] || path.join(__dirname, 'app.js'), 'utf8');
new Function(source);
const start = source.indexOf("case 'ai-generate':{");
const end = source.indexOf("case 'generate-plan':", start);
assert(start >= 0 && end > start, 'AI handler must exist');
const handler = source.slice(start, end);
const factory = new Function(
  'S', 'api', 'document', 'showToast', 'refreshPlannerCandidates', 'route', 'setTimeout', 'Date',
  "return async function(el){switch('ai-generate'){" + handler + "}}"
);
async function runCase(total, failures = [], custom = null) {
  const state = {page:'AI Planner', planAssessmentId:'fixture', aiPlanning:false};
  const offsets = [], select = {disabled:false};
  const button = {dataset:{id:'fixture'}, innerHTML:'Generate', disabled:false, textContent:''};
  let now = 0, calls = 0, refreshes = 0;
  const api = async (url) => {
    calls++;
    const offset = Number(url.split('offset=')[1]);
    if (failures.length) throw Object.assign(Error('fixture'), {status:failures.shift()});
    offsets.push(offset);
    if (custom) return custom(offset);
    const processed = Math.min(offset + 2, total);
    return {processed_operations:processed, total_operations:total,
      generated:processed-offset, added:processed-offset, discarded:0,
      next_offset:processed<total?processed:null};
  };
  const run = factory(state, api, {getElementById:()=>select}, ()=>{},
    async()=>{refreshes++;}, async()=>{}, (callback, ms)=>{now+=ms; callback();}, {now:()=>now});
  let error = null;
  try { await run(button); } catch (exception) { error = exception.message; }
  assert.equal(state.aiPlanning, false);
  assert.equal(button.disabled, false);
  assert.equal(select.disabled, false);
  return {offsets, calls, refreshes, error};
}
async function main() {
  for (const total of [1, 16, 240]) {
    const result = await runCase(total);
    assert.equal(result.error, null);
    assert.equal(result.calls, Math.ceil(total/2));
    assert.equal(result.refreshes, Math.ceil(total/2));
    assert.deepEqual(result.offsets, Array.from({length:Math.ceil(total/2)}, (_, i)=>i*2));
    console.log('PASS pagination: '+total+' operations');
  }
  const busy = await runCase(2, [429,429]);
  assert.equal(busy.error, null);
  assert.equal(busy.calls, 3);
  console.log('PASS busy then success');
  const timeout = await runCase(2, [504]);
  assert(timeout.error);
  assert.equal(timeout.calls, 1);
  console.log('PASS timeout is not resubmitted');
  const exhausted = await runCase(2, Array(100).fill(429));
  assert(exhausted.error);
  assert(exhausted.calls <= 42);
  console.log('PASS bounded busy wait');
  const invalid = await runCase(2, [], ()=>({
    processed_operations:0, total_operations:2, next_offset:0}));
  assert(invalid.error);
  console.log('PASS invalid cursor is rejected');
}
main().catch(error=>{console.error(error); process.exitCode=1;});
