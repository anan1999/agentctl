import test from 'node:test';
import {execFileSync} from 'node:child_process';
import {fileURLToPath} from 'node:url';
import {readFileSync} from 'node:fs';
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {mkdtempSync,mkdirSync,writeFileSync,rmSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {openSession,prepare,receipt} from './agentctl_data/pi_adapter.mjs';

const job = {schema:'agentctl.job.v1',harness:'pi',synthetic:false,job_id:'a'.repeat(32),
  kind:'benchmark',task:'Review the change',model:'test-model',effort:'low',timeout_seconds:30,skills:[]};
const answer = {role:'assistant',provider:'openai-codex',api:'openai-codex-responses',
  stopReason:'stop',model:job.model,content:[{type:'thinking',thinking:'private'},{type:'text',text:'OK'}],
  usage:{input:7,cacheRead:5,cacheWrite:2,output:4,totalTokens:18}};

test('single-turn usage includes cached input exactly once',()=>{
  const {result}=receipt(job,[answer]);
  assert.equal(result.input_tokens,14);
  assert.equal(result.output_tokens,4);
  assert.equal(result.final,'OK');
  assert.equal(result.skills_read,undefined);
  assert.ok(!JSON.stringify(result).includes('private'));
  assert.equal(prepare(job).text,job.task);
});

test('reject failed turns, mismatched providers and broken counters',()=>{
  for(const diff of [{stopReason:'error'},{stopReason:'length'},{provider:'other'},{model:'other'},
    {api:'other'},{content:[{type:'toolCall'}]},{usage:{...answer.usage,input:-1}},
    {usage:{...answer.usage,cacheRead:undefined}},{usage:{...answer.usage,totalTokens:99}}]) {
    assert.throws(()=>receipt(job,[{...answer,...diff}]));
  }
  assert.throws(()=>receipt(job,[answer,answer]));
  for(const diff of [{harness:'other'},{synthetic:true},{job_id:'../test'},{effort:'invalid'},
    {model:'remote/other'},{timeout_seconds:0}]) assert.throws(()=>prepare({...job,...diff}));
});

test('only include explicitly pinned local SKILL.md files in role jobs',()=>{
  const dir=mkdtempSync(join(tmpdir(),'pi-adapter-test-'));
  try {
    const hash=s=>createHash('sha256').update(s).digest('hex');
    mkdirSync(join(dir,'review'));
    const file=join(dir,'review','SKILL.md');
    writeFileSync(file,'local rule');
    const sha256=hash(JSON.stringify({'SKILL.md':hash('local rule')}));
    const role={...job,kind:'execute',role:'reviewer',skills:[{name:'review',sha256}]};
    assert.throws(()=>prepare(role));
    assert.throws(()=>prepare({...role,skills:[{name:'../review',sha256}]},dir));
    const {text,reads}=prepare(role,dir);
    assert.ok(text.includes('local rule'));
    const {result}=receipt(role,[answer],reads);
    assert.deepEqual(result.skills_read,['review']);
    assert.ok(!('final' in result));
    assert.equal(prepare({...role,kind:'benchmark'},dir).text,job.task);
    writeFileSync(file,'changed');
    assert.throws(()=>prepare(role,dir),/hash/);
  } finally {rmSync(dir,{recursive:true,force:true});}
});

test('decline API credentials and alternate endpoints before creating a session',async()=>{
  for (const [oauth,url] of [[false,'https://chatgpt.com/backend-api'],[true,'https://example.org']]) {
    const pi={ModelRuntime:{create:async()=>({getModel:()=>({id:job.model,provider:'openai-codex',
      api:answer.api,baseUrl:url}),isUsingOAuth:()=>oauth})}};
    await assert.rejects(openSession(pi,'.',job.model,'low'),/auth/);
  }
});

test('profile and role output work through stdin with an isolated SDK test double',()=>{
  const root=mkdtempSync(join(tmpdir(),'pi-sdk-test-'));
  try {
    mkdirSync(join(root,'dist'));
    writeFileSync(join(root,'package.json'),JSON.stringify({
      name:'@earendil-works/pi-coding-agent',version:'1.5.0',type:'module'}));
    writeFileSync(join(root,'dist','index.js'),[
      "export const ModelRuntime={create:async()=>({isUsingOAuth:()=>true,getModel:(provider,id)=>({",
      "  id,provider,api:'openai-codex-responses',baseUrl:'https://chatgpt.com/backend-api'})})};",
      "export class DefaultResourceLoader {async reload(){}}",
      "export const SettingsManager={inMemory:()=>({})}, SessionManager=SettingsManager;",
      "export async function createAgentSession(args){",
      "  if(args.tools.length||args.noTools!=='all') throw Error('tools');",
      "  return {session:{...args,setAutoRetryEnabled(){},getActiveToolNames:()=>[],dispose(){},",
      "    async prompt(text){if(!text.includes('Review the change'))throw Error('prompt');},",
      "    messages:["+JSON.stringify(answer)+"]}};",
      "}"
    ].join('\n'));
    const script=fileURLToPath(new URL('./agentctl_data/pi_adapter.mjs',import.meta.url));
    const env={...process.env,AGENTCTL_RESULT_FILE:join(root,'result.json')};
    for(const key of Object.keys(env)) if(/^(OPENAI_|CODEX_API_KEY)/i.test(key)) delete env[key];
    const profile=JSON.parse(execFileSync(process.execPath,
      [script,'--profile','--sdk',root,'--answers',root],{env,timeout:15000}));
    assert.ok(profile.capabilities.includes('execute'));
    const [exe,...args]=profile.argv;
    execFileSync(exe,args,{env,input:JSON.stringify({...job,kind:'execute',role:'reviewer'}),timeout:15000});
    const result=JSON.parse(readFileSync(env.AGENTCTL_RESULT_FILE,'utf8'));
    assert.equal(result.job_id,job.job_id);
    assert.equal(result.status,'completed');
    assert.deepEqual(result.skills_read,[]);
    assert.ok(!('final' in result));
    assert.equal(readFileSync(join(root,job.job_id+'.txt'),'utf8'),'OK');
  } finally {rmSync(root,{recursive:true,force:true});}
});
