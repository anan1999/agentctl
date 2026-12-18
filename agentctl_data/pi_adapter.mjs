// Pi SDK 1.5, subscription-only, one text turn. No tool or project discovery.
import {createHash} from 'node:crypto';
import {lstatSync, readFileSync, readdirSync, writeFileSync, mkdtempSync, rmSync} from 'node:fs';
import {homedir, tmpdir} from 'node:os';
import {isAbsolute, join, resolve} from 'node:path';
import {fileURLToPath, pathToFileURL} from 'node:url';
import {parseArgs} from 'node:util';

const provider = 'openai-codex';
const sha = data => createHash('sha256').update(data).digest('hex');
const self = fileURLToPath(import.meta.url);
const validName = name => typeof name === 'string' && /^[a-z0-9][a-z0-9_-]{0,79}$/.test(name);
function requireValue(ok, reason) {
  if (!ok) throw new Error(reason);
}

export function validate(job) {
  requireValue(job?.schema === 'agentctl.job.v1' && job.harness === 'pi' && job.synthetic === false &&
    ['benchmark','execute'].includes(job.kind) && typeof job.job_id === 'string' && /^[a-f0-9]{32}$/.test(job.job_id) &&
    typeof job.task === 'string' && job.task.trim() && typeof job.model === 'string' &&
    /^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,79}$/.test(job.model) &&
    ['low','medium','high','xhigh'].includes(job.effort) &&
    Number.isFinite(job.timeout_seconds) && job.timeout_seconds >= 5 && job.timeout_seconds <= 3600 &&
    Array.isArray(job.skills) && job.skills.length <= 32 &&
    job.skills.every(s => validName(s?.name) && typeof s.sha256 === 'string' && /^[a-f0-9]{64}$/.test(s.sha256)) &&
    new Set(job.skills.map(s=>s.name)).size === job.skills.length, 'job');
}

// Mirror skillctl.catalog.v1 file ordering and Python's ensure_ascii serialization.
function readSkill(dir, skill) {
  const files = [];
  let body, remaining = 16 * 1024 * 1024;
  function visit(path, key) {
    const stat = lstatSync(path);
    requireValue(!stat.isSymbolicLink(), 'link');
    if (stat.isDirectory()) {
      for (const name of readdirSync(path)) {
        if (name !== '__pycache__' && !/\.py[co]$/.test(name))
          visit(join(path, name), key ? key+'/'+name : name);
      }
    } else {
      requireValue(stat.isFile() && stat.size <= remaining && files.length < 4096, 'size');
      const bytes = readFileSync(path);
      remaining -= bytes.length;
      files.push([key, sha(bytes)]);
      if (key === 'SKILL.md') body = new TextDecoder('utf-8',{fatal:true}).decode(bytes);
    }
  }
  visit(join(dir, skill.name), '');
  files.sort(([a],[b])=>Buffer.compare(Buffer.from(a),Buffer.from(b)));
  const manifest = ('{'+files.map(([k,v])=>JSON.stringify(k)+':'+JSON.stringify(v)).join(',')+'}')
    .replace(/[\u007f-\uffff]/g,c=>'\\u'+c.charCodeAt(0).toString(16).padStart(4,'0'));
  requireValue(body && sha(manifest) === skill.sha256, 'hash');
  return 'Skill '+skill.name+'\n'+body;
}

export function prepare(job, skills) {
  validate(job);
  if (job.kind === 'benchmark') return {text:job.task};
  requireValue(!job.skills.length || (skills && !lstatSync(skills).isSymbolicLink()), 'skills');
  const bodies = job.skills.map(s=>readSkill(skills,s));
  const text = ['Role: '+job.role, job.responsibility, ...bodies, job.task].filter(Boolean).join('\n\n');
  requireValue(Buffer.byteLength(text) <= 512*1024, 'size');
  return {text, reads:job.skills.map(s=>s.name)};
}

export function receipt(job, messages, reads) {
  const turns = messages.filter(m=>m.role === 'assistant');
  const [answer] = turns;
  requireValue(turns.length === 1 && answer.stopReason === 'stop' && answer.provider === provider &&
    answer.model === job.model && answer.api === 'openai-codex-responses' &&
    answer.content.every(c=>['text','thinking'].includes(c.type)), 'turn');
  const text = answer.content.filter(c=>c.type==='text').map(c=>c.text).join('');
  requireValue(text.trim() && Buffer.byteLength(text) <= 32768, 'answer');
  const {input,cacheRead,cacheWrite,output,totalTokens} = answer.usage;
  const inclusive = input + cacheRead + cacheWrite;
  requireValue([input,cacheRead,cacheWrite,output,totalTokens].every(n=>Number.isSafeInteger(n)&&n>=0)
    && inclusive>0 && output>0 && inclusive+output === totalTokens, 'usage');
  const result = {schema:'agentctl.result.v1', job_id:job.job_id, harness:'pi', status:'completed',
    actual_model:answer.model, actual_effort:job.effort, input_tokens:inclusive, output_tokens:output};
  if (job.kind==='benchmark') result.final=text;
  else result.skills_read=reads;
  return {result,text};
}

function packagePath(explicit) {
  if (explicit) return resolve(explicit);
  const install = join(homedir(),'.pi','agent','install');
  const version = readFileSync(join(install,'current-version'),'utf8').trim();
  requireValue(/^[0-9][a-zA-Z0-9_.-]*$/.test(version),'version');
  return join(install,'releases',version,'node_modules','@earendil-works','pi-coding-agent');
}

export async function openSession(pi, dir, modelId, thinkingLevel) {
  const modelRuntime = await pi.ModelRuntime.create({
    authPath:join(homedir(),'.pi','agent','auth.json'), modelsPath:null, allowModelNetwork:false
  });
  const model = modelRuntime.getModel(provider,modelId);
  requireValue(modelRuntime.isUsingOAuth(provider) && model?.provider === provider && model.id === modelId &&
    model.api === 'openai-codex-responses' && model.baseUrl === 'https://chatgpt.com/backend-api','auth');
  const settingsManager = pi.SettingsManager.inMemory({
    retry:{enabled:false,maxRetries:0}, compaction:{enabled:false}, transport:'sse'
  });
  const opts = {cwd:dir, agentDir:dir, settingsManager};
  const resourceLoader = new pi.DefaultResourceLoader({...opts,noExtensions:true,noSkills:true,
    noPromptTemplates:true,noThemes:true,noContextFiles:true});
  await resourceLoader.reload();
  const {session, modelFallbackMessage} = await pi.createAgentSession({...opts,model,modelRuntime,resourceLoader,
    thinkingLevel, sessionManager:pi.SessionManager.inMemory(dir),tools:[],noTools:'all'});
  session.setAutoRetryEnabled(false);
  if (modelFallbackMessage || session.model?.provider !== provider || session.model.id !== modelId ||
      session.thinkingLevel !== thinkingLevel || session.getActiveToolNames().length) {
    session.dispose();
    throw new Error('fallback');
  }
  return session;
}

async function main() {
  const {values:opt} = parseArgs({options:{sdk:{type:'string'}, skills:{type:'string'},
    answers:{type:'string'}, profile:{type:'boolean'}, probe:{type:'string'}, effort:{type:'string'}}});
  const pkg = packagePath(opt.sdk);
  const info = JSON.parse(readFileSync(join(pkg,'package.json'),'utf8'));
  requireValue(info.name==='@earendil-works/pi-coding-agent' && /^1\.5\./.test(info.version),'version');
  if (opt.profile) {
    const argv = [process.execPath,self,'--sdk',pkg];
    for (const key of ['skills','answers']) if (opt[key]) argv.push('--'+key,resolve(opt[key]));
    console.log(JSON.stringify({schema:'harness.adapter.v1',id:'pi',synthetic:false,argv,
      capabilities:opt.answers?['execute','benchmark','tokens','skill_reads']:['benchmark','tokens']}));
    return;
  }
  for (const key of ['OPENAI_API_KEY','CODEX_API_KEY','OPENAI_BASE_URL','OPENAI_API_BASE','OPENAI_CODEX_BASE_URL'])
    requireValue(!process.env[key],'override');
  let job, prepared, output, timer;
  if (!opt.probe) {
    const bytes = readFileSync(0);
    requireValue(bytes.length<=1024*1024,'size');
    job = JSON.parse(bytes.toString('utf8'));
    prepared = prepare(job,opt.skills);
    output = process.env.AGENTCTL_RESULT_FILE;
    requireValue(output && isAbsolute(output) && (job.kind!=='execute' ||
      (opt.answers && lstatSync(opt.answers).isDirectory())), 'output');
    timer = setTimeout(()=>process.exit(124), job.timeout_seconds*1000-1000);
  }
  const dir = mkdtempSync(join(tmpdir(),'pi-role-'));
  let session;
  try {
    const pi = await import(pathToFileURL(join(pkg,'dist/index.js')).href);
    session = await openSession(pi,dir,opt.probe??job.model,opt.probe?(opt.effort??'low'):job.effort);
    if (opt.probe) {
      console.log(JSON.stringify({version:info.version,provider,model:session.model.id,
        effort:session.thinkingLevel,tools:session.getActiveToolNames(),model_calls:0}));
      return;
    }
    await session.prompt(prepared.text,{expandPromptTemplates:false});
    requireValue(session.thinkingLevel===job.effort && session.model.id===job.model,'fallback');
    const {result,text} = receipt(job,session.messages,prepared.reads);
    const data = JSON.stringify(result);
    requireValue(Buffer.byteLength(data)<=65536,'size');
    const options = {flag:'wx',mode:0o600};
    if (job.kind==='execute') writeFileSync(join(opt.answers,job.job_id+'.txt'),text,options);
    writeFileSync(output,data,options);
  } finally {
    clearTimeout(timer);
    session?.dispose();
    rmSync(dir,{recursive:true,force:true});
  }
}

if (process.argv[1] && resolve(process.argv[1])===self) {
  main().catch(error=>{
    const allowed=['auth','job','output','turn','usage','answer','size','hash','link','skills','version','override','fallback'];
    console.error('Pi adapter stopped ('+(allowed.includes(error.message)?error.message:'setup or execution')+').');
    process.exitCode=1;
  });
}
