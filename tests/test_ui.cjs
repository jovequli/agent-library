/* Synthetic interface regression checks. No private archive or browser network. */
'use strict';
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const {JSDOM}=require('jsdom');
const web=path.resolve(__dirname,'../src/agent_library/web');
const html=fs.readFileSync(path.join(web,'index.html'),'utf8');
const dom=new JSDOM(html,{url:'http://127.0.0.1:8769/',runScripts:'outside-only',pretendToBeVisual:true});
const w=dom.window,doc=w.document,$=id=>doc.getElementById(id);
w.HTMLElement.prototype.scrollIntoView=function(){this._located=true;};
w.HTMLDialogElement.prototype.showModal=function(){this.setAttribute('open','');};
w.HTMLDialogElement.prototype.close=function(){this.removeAttribute('open');this.dispatchEvent(new w.Event('close'));};
w.localStorage.setItem('agent-library.language','en');
w.localStorage.setItem('agent-library.theme','dark');
const quick={ok:true,manifest:'present',missing:0,changed:0,extra:0,full:false};
let settingsView={ui:{language:'en'},backup:{enabled:false,locations:[],keep:5},endpoint:{enabled:false,base_url:'',model:'',max_context_tokens:32768,allow_remote:false,timeout_seconds:900,api_key_set:false},warnings:[],endpoint_remote:false};
let refinePolls=0,refineHold=null,refineFail=false,backupsById={};
// The clients the server lists for the open library (query.py: its DISTINCT providers), and the job an import starts.
const defaultProviders=[{id:'claude_code',name:'Claude Code',icon:'claudecode'},{id:'research_agent',name:'Research Agent',icon:null}];
let sessionProviders=defaultProviders,importJob='import1',providerOverride=null,extraMessages=[];  // null: the session's own provider
let libraries=[],calls=[],savedBrief=null,notes={goal:'Read the sample',constraints:'Keep source references',decisions:'',completed:'',pending:'Review',files:'examples/source.json'};
function curSession(id){if(id==='s2')return {...session,id:'s2',provider:'research_agent',title:'Imported neutral notebook'};return providerOverride===null?session:{...session,provider:providerOverride||undefined};}
const session={id:'s1',provider:'claude_code',title:'Synthetic field notebook',project:'/example/research',kind:'main',created_at:'2026-01-01T09:00:00Z',updated_at:'2026-01-02T09:00:00Z'};
const sampleMessages=[{id:'m40',ordinal:40,role:'user',kind:'text',text:'Please explain **the result**.',created_at:'2026-01-01T09:00:00Z',source_path:'projects/sample.jsonl',source_line:1,media:[]},{id:'m41',ordinal:41,role:'assistant',kind:'text',text:'# A result\n\nThe value is $x^2$.\n\n| A | B |\n|---|---|\n| 1 | 2 |\n\n```python\nprint(42)\n```\n\n<script>window.executed=true</script>',created_at:'2026-01-01T09:01:00Z',source_path:'projects/sample.jsonl',source_line:2,media:[]}];
Object.assign(session,{task_paths:['/example/research','/example/references'],execution_cwd:'/sandbox/runtime/work',attachments:[{id:'task-image',url:'/api/media/task-image?library_id=lib1',mime:'image/png',name:'fictional-figure.png',alt:'A fictional task figure'},{id:'external-image',url:'https://example.invalid/unpreserved.png',mime:'image/png',name:'untrusted remote reference'}],missing_media:[{reason:'missing_bytes',message_id:'m43'}],artifact_links:{transcript:'/api/artifact?library_id=lib1&kind=transcript',requirements:'/api/artifact?library_id=lib1&kind=requirements',handoff:'javascript:alert(1)'}});
sampleMessages.push({id:'m42',ordinal:42,role:'user',kind:'attachment',text:'{"type":"image","source":{"data":"[preserved binary]"}}',media:[{id:'bound-image',url:'/api/media/bound-image?library_id=lib1',mime:'image/png',name:'fictional-input.png',alt:'Fictional input image'}],metadata:{}},{id:'m43',ordinal:43,role:'user',kind:'attachment',text:'{"type":"image","source":{"url":"historical-reference"}}',media:[],metadata:{missing_media:[{reason:'original_bytes_not_present'}]}});
function reply(data,status=200){return {ok:status>=200&&status<300,status,json:async()=>data};}
w.fetch=async(raw,options={})=>{
  const u=new URL(raw,w.location.origin),body=options.body?JSON.parse(options.body):null;
  calls.push({path:u.pathname,params:u.searchParams,method:options.method||'GET',body,headers:options.headers});
  if(u.pathname==='/api/state')return reply({version:'0.1.0',csrf_token:'synthetic-token',libraries,settings:settingsView});
  if(u.pathname==='/api/demo'){libraries=[{id:'lib1',name:'Invented conversations',icon:'claude',integrity:{...quick}}];return reply({id:'lib1'});}
  if(u.pathname==='/api/libraries'){libraries.push({id:'lib2',name:body.name,icon:null,integrity:{...quick}});return reply(libraries.at(-1));}
  if(u.pathname==='/api/settings'){
    if(options.method==='PUT'){
      if(body.backup?.keep===0)return reply({error:'Setting backup.keep must be a whole number from 1 to 100.',code:'invalid_request'},400);
      const endpoint={...settingsView.endpoint,...body.endpoint};delete endpoint.api_key;
      if(body.endpoint?.api_key)endpoint.api_key_set=true;if(body.clear_api_key)endpoint.api_key_set=false;
      settingsView={...settingsView,ui:{...settingsView.ui,...body.ui},backup:{...settingsView.backup,...body.backup},endpoint,endpoint_remote:Boolean(endpoint.base_url)&&!/^https?:\/\/(127\.|localhost)/.test(endpoint.base_url)};
    }
    return reply({...settingsView,backups:backupsById});
  }
  if(u.pathname==='/api/integrity')return reply({job_id:'verify1'},202);
  if(u.pathname==='/api/protect')return reply({job_id:'protect1'},202);
  if(u.pathname==='/api/brief/endpoint/plan'){const detail=u.searchParams.get('detail'),parts={fast:1,balanced:3,full:8}[detail];return parts?reply({parts,chars:parts*20000,detail}):reply({error:'The detail must be fast, balanced or full.',code:'invalid_request'},400);}
  if(u.pathname==='/api/brief/endpoint')return reply({job_id:'refine1'},202);
  if(u.pathname==='/api/jobs/verify1'){libraries=libraries.map(item=>item.id==='lib1'?{...item,integrity:{...quick,full:true}}:item);return reply({status:'complete',phase:'complete',progress:100,result:{ok:true,library_id:'lib1'}});}
  if(u.pathname==='/api/jobs/protect1'){libraries=libraries.map(item=>item.id==='lib4'?{...item,integrity:{...quick}}:item);return reply({status:'complete',phase:'complete',progress:100,result:{id:'lib4',locked:true,baselined:['g1']}});}
  if(u.pathname==='/api/jobs/refine1'){
    if(refineFail)return reply({status:'failed',phase:'failed',progress:30,error:'The model’s answer was cut off at its 1,000-token limit while reading part 1 of 1; nothing was produced. The fast detail limits each part’s answer to 1,000 tokens; try again with more detail (balanced or full).'});
    if(refineHold)return reply({status:'running',phase:'map',progress:refineHold.progress});
    if(++refinePolls===1)return reply({status:'running',phase:'map',progress:40});
    const text='## Current task\n- Re-sign <img src=x onerror=alert(1)> demo.ipa (#21)';
    return reply({status:'complete',phase:'complete',progress:100,result:{text,diff:'--- skeleton\n+++ refined\n@@ -1 +1 @@\n-## Old skeleton line\n+'+text,missing_refs:[],bad_refs:[],over_budget:false,chars:text.length,budget:12000,unmasked_secrets:false,possibly_paraphrased:[],incomplete_blocks:[]}});
  }
  if(u.pathname==='/api/sessions')return reply({items:u.searchParams.get('q')==='absent'?[]:[u.searchParams.get('provider')==='research_agent'?{...session,id:'s2',provider:'research_agent',title:'Imported neutral notebook'}:curSession()],total:u.searchParams.get('q')==='absent'?0:1,projects:['/example/research'],providers:sessionProviders});
  if(u.pathname==='/api/messages'){
    if(u.searchParams.has('before'))return reply({session:curSession(u.searchParams.get('session_id')),items:[{id:'m1',ordinal:1,role:'user',kind:'text',text:'An earlier question.',media:[]}],has_more:false,next_before:null});
    if(u.searchParams.has('around'))return reply({session:curSession(u.searchParams.get('session_id')),items:[{id:'m20',ordinal:20,role:'assistant',kind:'text',text:'A middle reply.',media:[]}],has_more:true,next_before:20});
    return reply({session:curSession(u.searchParams.get('session_id')),items:[...sampleMessages,...extraMessages],has_more:true,next_before:40});
  }
  if(u.pathname==='/api/preview')return reply({items:[{id:'m20',ordinal:20,role:'assistant',text:'A middle reply.',created_at:'2026-01-01T09:00:00Z'}]});
  if(u.pathname==='/api/handoff/copy')return reply({notes,mode:'a',request:body.request,copy:'/example/handoffs/s1/copy',brief_text:'Synthetic brief (a) for '+(body.request||'no request'),prompt:'Local agent prompt · copy /example/handoffs/s1/copy · request '+body.request});
  if(u.pathname==='/api/brief/prompt')return reply({prompt:'Agent prompt <b>for</b> '+(body.request||'no request')+' · mode '+body.mode+' · lang '+body.lang,copy:'/example/handoffs/s1/copy2',inbox:'/example/handoffs/s1/copy2-inbox',brief_file:'/example/handoffs/s1/copy2-inbox/brief.md',mode:body.mode,request:body.request,lang:body.lang,budget:12000});
  if(u.pathname==='/api/brief/check')return reply({text:body.text,diff:'--- skeleton\n+++ refined\n@@ -1 +1 @@\n-## Old skeleton line\n+'+body.text,missing_refs:['- An uncited line'],bad_refs:[999],over_budget:body.text.length>40,chars:body.text.length,budget:40,unmasked_secrets:true,possibly_paraphrased:body.text.includes('<img')?['python3 sign.py --fast']:[],incomplete_blocks:body.text.includes('<img')?['import os\nimport sys']:[],stale_values:body.text.includes('<img')?[{line:'- Use VIC 5.1.0 (#3)',value:'VIC 5.1.0',at:5}]:[]});
  if(u.pathname==='/api/brief/save'){savedBrief=body;return reply({notes:{...notes,brief:body.text,brief_producer:body.producer,request:body.request,mode:body.mode},saved:true});}
  if(u.pathname==='/api/handoff'){
    if(options.method==='PUT')notes=body.notes;
    const mode=u.searchParams.get('mode')||'b',request=u.searchParams.get('request')||'';
    const saved=savedBrief&&savedBrief.request===request&&savedBrief.mode===mode;
    return reply({notes,mode,request,brief_text:saved?savedBrief.text:'Synthetic brief ('+mode+') for '+(request||'no request'),prompt:'Continue this synthetic task: '+notes.goal+' · mode '+mode+(request?' · request '+request:'')});
  }
  if(u.pathname==='/api/import')return reply({job_id:importJob});
  if(u.pathname==='/api/jobs/import2')return reply({status:'complete',phase:'complete',progress:100,result:{sessions:0,messages:0,unchanged:true,warnings:[{code:'zstd_unsupported',count:3,message:'Compressed DeepSeek Harness sessions need Python 3.14 or newer.'}]}});
  if(u.pathname==='/api/jobs/import3')return reply({status:'complete',phase:'complete',progress:100,result:{sessions:0,messages:0,warnings:[],unchanged:true}});
  if(u.pathname==='/api/backup')return reply({job_id:'backup1'});
  if(u.pathname==='/api/restore')return reply({job_id:'restore1'});
  if(u.pathname==='/api/jobs/import1')return reply({status:'complete',phase:'complete',progress:100,result:{sessions:1,messages:2,warnings:[{file:'source.jsonl',line:3,error:'Invalid JSON line skipped'},{code:'backup_skipped',location:'/example/unplugged',reason:'missing',message:'The backup location does not exist (is the drive connected?)'}],backups:{written:['/example/drive/Invented-lib1/20260102-090000.zip'],skipped:[{location:'/example/unplugged',reason:'missing'}],removed:[]}}});
  if(u.pathname==='/api/jobs/backup1')return reply({status:'complete',progress:100,result:{path:'/example/backups/library.zip',download_url:'/api/backup/download?job_id=backup1'}});
  if(u.pathname==='/api/jobs/restore1')return reply({status:'complete',progress:100,result:{id:'lib2',name:'Restored sample'}});
  throw new Error('Unexpected API request '+u.pathname);
};
// jsdom has no matchMedia; this stands in for the OS appearance query (MediaQueryList shape).
function systemAppearance(window,dark){const listeners=new Set();return {media:'(prefers-color-scheme: dark)',matches:dark,onchange:null,addEventListener(type,fn){if(type==='change')listeners.add(fn);},removeEventListener(type,fn){listeners.delete(fn);},set(value){this.matches=value;for(const fn of listeners)fn(new window.Event('change'));}};}
const systemTheme=systemAppearance(w,false);
w.matchMedia=query=>{assert.equal(query,'(prefers-color-scheme: dark)');return systemTheme;};
for(const file of ['theme.js','vendor/markdown-it.min.js','vendor/purify.min.js','vendor/highlight.min.js','vendor/katex.min.js','i18n.js','markdown.js','app.js'])w.eval(fs.readFileSync(path.join(web,file),'utf8'));
function waitFor(predicate,description='interface update'){return new Promise((resolve,reject)=>{let attempts=0;function check(){if(predicate())return resolve();if(++attempts>180)return reject(new Error('Timed out: '+description));setTimeout(check,10);}check();});}
function change(id,value){$(id).value=value;$(id).dispatchEvent(new w.Event('change',{bubbles:true}));}
function input(id,value){$(id).value=value;$(id).dispatchEvent(new w.Event('input',{bubbles:true}));}
function submit(id){const form=$(id),button=form.querySelector('button[type=submit]');form.dispatchEvent(new w.SubmitEvent('submit',{bubbles:true,cancelable:true,submitter:button}));}
function press(target,key){target.dispatchEvent(new w.KeyboardEvent('keydown',{key,bubbles:true,cancelable:true}));}
// The icon an element shows: its vendored icon key, 'text:<letters>' for a lettermark tile, 'generic', or '' when it has no icon tile.
function iconOf(element){const tile=element?.querySelector('.agent-icon');if(!tile)return '';const src=tile.querySelector('img')?.getAttribute('src');if(src)return /^vendor\/icons\/([a-z0-9]+)\.svg$/.exec(src)?.[1]||'bad:'+src;if(tile.classList.contains('lettermark'))return tile.childNodes.length||tile.classList.contains('generic')?'bad:lettermark':'text:'+tile.dataset.letters;return tile.classList.contains('generic')?'generic':'';}
// Anthropic and Google products: the panel draws these neutral lettermarks; no logo file is shipped for them.
const lettermarks={claude:'Cl',claudecode:'CC',anthropic:'A',gemini:'Ge',geminicli:'GC',antigravity:'AG'};
// [library id, name, icon, aria-selected] for each option of the library menu.
function libraryOptions(){return [...$('library-listbox').querySelectorAll('[role=option]')].map(option=>[option.dataset.libraryId,option.textContent,iconOf(option),option.getAttribute('aria-selected')]);}
// Runs theme.js alone in a fresh page, as the browser does in <head> before first paint.
function bootTheme(saved,systemDark){const boot=new JSDOM('<!doctype html><html><head></head><body></body></html>',{url:'http://127.0.0.1:8770/',runScripts:'outside-only'});if(saved!==null)boot.window.localStorage.setItem('agent-library.theme',saved);boot.window.matchMedia=()=>systemAppearance(boot.window,systemDark);boot.window.eval(fs.readFileSync(path.join(web,'theme.js'),'utf8'));const result={theme:boot.window.document.documentElement.dataset.theme,preference:boot.window.LibraryTheme.preference()};boot.window.close();return result;}
let passed=0;
async function test(name,fn){await fn();passed++;console.log('PASS',name);}
(async()=>{
  await test('empty library explains local import and invented demo',async()=>{await waitFor(()=>$('library-select').disabled);assert.equal($('library-select').disabled,true);assert.equal($('welcome').hidden,false);assert.match($('welcome').textContent,/invented conversations/);});
  await test('with no library the library menu button is disabled and says so with the generic icon; the native select is hidden (en/zh)',async()=>{
    const button=$('library-button'),select=$('library-select'),list=$('library-listbox');
    assert.equal(button.disabled,true);assert.equal(button.getAttribute('aria-haspopup'),'listbox');assert.equal(button.getAttribute('aria-expanded'),'false');
    assert.equal(button.textContent,'No library yet');assert.equal(iconOf(button),'generic');
    assert.equal(select.hidden,true);assert.equal(select.getAttribute('aria-hidden'),'true');assert.equal(select.getAttribute('tabindex'),'-1');assert.equal(select.value,'');
    button.click();press(button,'ArrowDown');press(button,'Enter');assert.equal(list.hidden,true);assert.equal(button.getAttribute('aria-expanded'),'false');
    assert.equal(list.getAttribute('role'),'listbox');assert.equal(list.getAttribute('aria-labelledby'),'library-label');
    const name=()=>button.getAttribute('aria-labelledby').split(' ').map(id=>$(id).textContent).join(' ');
    assert.equal(name(),'Library No library yet');
    change('language-select','zh-CN');assert.equal(name(),'资料库 还没有资料库');assert.equal($('library-label').textContent,'资料库');
    change('language-select','en');assert.equal(name(),'Library No library yet');
  });
  await test('appearance follows the system until a manual light or dark choice is saved',async()=>{
    const root=doc.documentElement;
    assert.equal(root.dataset.theme,'dark');
    assert.equal($('theme-select').value,'dark');
    change('theme-select','auto');
    assert.equal(root.dataset.theme,'light');
    assert.equal(w.localStorage.getItem('agent-library.theme'),null);
    systemTheme.set(true);
    assert.equal(root.dataset.theme,'dark');
    change('theme-select','light');
    assert.equal(root.dataset.theme,'light');
    assert.equal(w.localStorage.getItem('agent-library.theme'),'light');
    systemTheme.set(false);systemTheme.set(true);
    assert.equal(root.dataset.theme,'light');
    change('theme-select','dark');
    assert.equal(root.dataset.theme,'dark');
    change('language-select','zh-CN');
    assert.equal($('theme-select').selectedOptions[0].textContent,'深色');
    assert.equal($('theme-select').getAttribute('aria-label'),'外观');
    change('language-select','en');
    assert.equal($('theme-select').selectedOptions[0].textContent,'Dark');
    change('theme-select','auto');
    assert.equal(root.dataset.theme,'dark');
    assert.equal(w.localStorage.getItem('agent-library.theme'),null);
    systemTheme.set(false);
    assert.equal(root.dataset.theme,'light');
  });
  await test('saved appearance applies as soon as the theme script runs and unknown values fall back to the system',async()=>{
    assert.deepEqual(bootTheme('dark',false),{theme:'dark',preference:'dark'});
    assert.deepEqual(bootTheme('light',true),{theme:'light',preference:'light'});
    assert.deepEqual(bootTheme('sepia',true),{theme:'dark',preference:'auto'});
    assert.deepEqual(bootTheme(null,false),{theme:'light',preference:'auto'});
  });
  await test('demo creates a library with a token-protected mutation',async()=>{$('demo-open').click();await waitFor(()=>doc.querySelector('.session-item'));assert.equal($('library-select').value,'lib1');assert.equal(calls.find(c=>c.path==='/api/demo').headers['X-Agent-Library-Token'],'synthetic-token');});
  await test('the library menu button shows the current library\'s icon and name',async()=>{
    const button=$('library-button'),tile=button.querySelector('.agent-icon');
    assert.equal(button.disabled,false);assert.equal(button.textContent,'Invented conversations');assert.equal(iconOf(button),'text:Cl');
    assert.equal(tile.getAttribute('aria-hidden'),'true');assert.equal(tile.querySelector('img'),null);assert.equal(button.firstElementChild,tile);
    assert.equal($('library-select').value,'lib1');assert.equal($('library-listbox').hidden,true);
  });
  await test('reader displays roles, historical workspace, Markdown and safe mathematics',async()=>{doc.querySelector('.session-item').click();await waitFor(()=>doc.querySelector('.message.assistant .katex'));assert.match($('conversation-project').textContent,/\/example\/research/);assert.equal(doc.querySelector('.message.user .message-role').textContent,'You');assert.equal(doc.querySelector('.message.assistant .message-role').textContent,'Claude Code');assert.ok(doc.querySelector('.message.assistant h1'));assert.ok(doc.querySelector('.message.assistant table'));assert.ok(doc.querySelector('.message.assistant .md-code-toolbar'));assert.equal(w.executed,undefined);assert.equal(doc.querySelector('.message.assistant script'),null);});
  await test('switching compact views preserves the selected row, rendered conversation and reading position',async()=>{
    assert.equal($('pane-switch').hidden,false);
    assert.equal(doc.body.dataset.pane,'reader');
    const message=$('messages').firstElementChild;
    const selected=doc.querySelector('.session-item[aria-current="true"]');
    const requestCount=calls.length;
    $('message-scroll').scrollTop=125;
    $('list-view').click();
    assert.equal(doc.body.dataset.pane,'list');
    assert.equal($('list-view').getAttribute('aria-pressed'),'true');
    assert.equal(doc.querySelector('.session-item.active'),selected);
    $('reader-view').click();
    assert.equal($('reader-view').getAttribute('aria-pressed'),'true');
    assert.equal($('messages').firstElementChild,message);
    assert.equal($('message-scroll').scrollTop,125);
    assert.equal(calls.length,requestCount);
  });
  await test('search shortcut reveals the list and respects open dialogs',async()=>{
    function shortcut(){doc.dispatchEvent(new w.KeyboardEvent('keydown',{key:'k',metaKey:true,bubbles:true,cancelable:true}));}
    shortcut();
    assert.equal(doc.body.dataset.pane,'list');
    assert.equal(doc.activeElement,$('search'));
    $('reader-view').click();
    $('import-open').click();
    shortcut();
    assert.equal(doc.body.dataset.pane,'reader');
    assert.equal($('import-dialog').open,true);
    $('import-dialog').close();
  });
  await test('typing in the search box loads the list once, after a pause',async()=>{
    const loads=()=>calls.filter(c=>c.path==='/api/sessions').length,before=loads();
    input('search','n');input('search','no');input('search','note');
    assert.equal(loads(),before);
    await waitFor(()=>loads()>before);await new Promise(resolve=>setTimeout(resolve,500));
    assert.equal(loads(),before+1);assert.equal(calls.filter(c=>c.path==='/api/sessions').at(-1).params.get('q'),'note');
    input('search','');await waitFor(()=>loads()>before+1);await new Promise(resolve=>setTimeout(resolve,500));assert.equal(loads(),before+2);
  });
  await test('task attachments stay separate, closed and unloaded until expanded',async()=>{assert.equal($('session-attachments').open,false);assert.equal($('session-attachments-label').textContent,'Task attachments (1)');assert.equal($('session-attachment-gallery').querySelectorAll('img').length,0);assert.equal($('session-evidence').hidden,true);assert.equal($('conversation-project').title,'/example/research\n/example/references');assert.match($('session-missing-media').textContent,/no preserved bytes/);assert.equal($('messages').children.length,4);});
  await test('task image expansion and loading preserve the message position and turn count',async()=>{await new Promise(resolve=>w.requestAnimationFrame(resolve));const count=calls.filter(c=>c.path==='/api/messages').length;$('message-scroll').scrollTop=237;$('session-attachments').open=true;$('session-attachments').dispatchEvent(new w.Event('toggle'));await waitFor(()=>$('session-attachment-gallery').querySelector('img'));const image=$('session-attachment-gallery').querySelector('img');assert.equal(image.loading,'lazy');assert.equal(image.getAttribute('src'),'/api/media/task-image?library_id=lib1');image.dispatchEvent(new w.Event('load'));await new Promise(resolve=>w.requestAnimationFrame(resolve));assert.equal($('message-scroll').scrollTop,237);assert.equal(calls.filter(c=>c.path==='/api/messages').length,count);assert.equal($('messages').children.length,4);assert.equal($('session-attachment-gallery').querySelectorAll('img').length,1);$('session-attachment-gallery').querySelector('button').click();assert.equal($('image-dialog').open,true);assert.equal($('full-image').alt,'A fictional task figure');$('image-dialog').close();});
  await test('bound and missing image rows display without raw machine placeholders',async()=>{assert.ok(doc.querySelector('[data-message-id=m42] .message-gallery img'));assert.doesNotMatch(doc.querySelector('[data-message-id=m42]').textContent,/preserved binary|"type"|technical/i);assert.match(doc.querySelector('[data-message-id=m43] .message-media-missing').textContent,/Original image not preserved/);assert.doesNotMatch(doc.querySelector('[data-message-id=m43]').textContent,/historical-reference|"source"/);assert.equal($('messages').children.length,4);});
  await test('technical mode exposes original evidence with task paths distinct from runtime paths',async()=>{$('show-details').checked=true;$('show-details').dispatchEvent(new w.Event('change',{bubbles:true}));await waitFor(()=>doc.querySelector('[data-message-id=m42]')?.textContent.includes('preserved binary'));assert.equal($('session-evidence').hidden,false);assert.match($('session-evidence-content').textContent,/Task folders recorded at the time/);assert.match($('session-evidence-content').textContent,/may be a runtime sandbox/);assert.equal($('session-evidence-content').querySelectorAll('a').length,2);assert.equal($('session-evidence-content').querySelector('a').getAttribute('href'),'/api/artifact?library_id=lib1&kind=transcript');const image=$('session-attachment-gallery').firstElementChild;change('language-select','zh-CN');assert.equal($('session-attachments-label').textContent,'任务附件 (1)');assert.match($('session-evidence-content').textContent,/可能是运行环境沙盒/);assert.equal($('session-attachment-gallery').firstElementChild,image);assert.match(image.getAttribute('aria-label'),/^查看图片/);change('language-select','en');$('show-details').checked=false;$('show-details').dispatchEvent(new w.Event('change',{bubbles:true}));await waitFor(()=>{const message=doc.querySelector('[data-message-id=m42]');return message&&!message.textContent.includes('preserved binary');});assert.equal($('session-evidence').hidden,true);});
  await test('loading history prepends without replacing an existing message',async()=>{const current=doc.querySelector('[data-message-id=m41]');$('older-messages').click();await waitFor(()=>doc.querySelector('[data-message-id=m1]'));assert.equal(doc.querySelector('[data-message-id=m41]'),current);assert.equal($('messages').firstElementChild.dataset.messageId,'m1');assert.equal($('conversation-start').hidden,false);});
  await test('preview does not navigate before explicit locate',async()=>{const count=calls.filter(c=>c.path==='/api/messages').length;doc.querySelector('.preview-mark').focus();assert.equal($('preview-card').hidden,false);assert.equal($('preview-text').textContent,'A middle reply.');assert.equal(calls.filter(c=>c.path==='/api/messages').length,count);$('preview-locate').click();await waitFor(()=>doc.querySelector('[data-message-id=m20]'));await waitFor(()=>doc.querySelector('[data-message-id=m20]')._located);assert.ok(calls.find(c=>c.path==='/api/messages'&&c.params.get('around')==='20'));});
  await test('language switch translates controls while preserving archived text',async()=>{change('language-select','zh-CN');assert.equal(doc.documentElement.lang,'zh-CN');assert.equal($('import-open').textContent,'导入历史');assert.equal(doc.querySelector('.message.assistant .message-role').textContent,'Claude Code');assert.match($('messages').textContent,/A middle reply/);assert.equal(w.localStorage.getItem('agent-library.language'),'zh-CN');change('language-select','en');});
  await test('loaded project menus and message preview labels translate without losing selection',async()=>{change('project-filter','/example/research');await waitFor(()=>calls.some(c=>c.path==='/api/sessions'&&c.params.get('project')==='/example/research'));change('language-select','zh-CN');assert.equal($('project-filter').options[0].textContent,'所有项目');assert.equal($('preview-rail').getAttribute('aria-label'),'消息预览');change('language-select','en');assert.equal($('project-filter').options[0].textContent,'All projects');assert.equal($('project-filter').value,'/example/research');assert.equal($('project-filter').selectedOptions[0].textContent,'research');assert.equal($('preview-rail').getAttribute('aria-label'),'Message previews');});
  await test('handoff edits are saved before copy and clipboard fallback remains available',async()=>{$('handoff-open').click();await waitFor(()=>$('note-goal').value==='Read the sample');input('note-goal','Review the revised sample');$('copy-handoff').click();await waitFor(()=>$('copy-dialog').open);assert.equal(notes.goal,'Review the revised sample');assert.match($('copy-text').value,/Review the revised sample/);const mutation=calls.find(c=>c.path==='/api/handoff'&&c.method==='PUT');assert.equal(mutation.headers['X-Agent-Library-Token'],'synthetic-token');$('copy-dialog').close();$('handoff-dialog').close();});
  await test('handoff request and mode reach the API and preview updates',async()=>{
    $('handoff-open').click();await waitFor(()=>$('handoff-brief').textContent==='Synthetic brief (b) for no request');
    assert.equal($('handoff-mode-b').checked,true);assert.match($('handoff-mode-help').textContent,/web chat/i);
    const start=calls.length;
    input('handoff-request','Update the demo app');
    await waitFor(()=>$('handoff-brief').textContent==='Synthetic brief (b) for Update the demo app');
    const preview=calls.slice(start).find(c=>c.path==='/api/handoff'&&c.params.get('request')==='Update the demo app');
    assert.equal(preview.params.get('mode'),'b');assert.equal(preview.params.get('session_id'),'s1');
    assert.match($('handoff-prompt').textContent,/request Update the demo app/);
    $('handoff-mode-a').click();
    await waitFor(()=>$('handoff-brief').textContent==='Synthetic brief (a) for Update the demo app');
    assert.match($('handoff-mode-help').textContent,/read-only/);
    assert.equal(w.localStorage.getItem('agent-library.handoff-mode'),'a');
    // Previews never ask for a copy; only the explicit copy action does.
    assert.ok(calls.filter(c=>c.path==='/api/handoff'&&c.method==='GET').every(c=>!c.params.has('export')));
    assert.equal(calls.some(c=>c.path==='/api/handoff/copy'),false);
    $('copy-handoff').click();await waitFor(()=>$('copy-dialog').open);
    const copy=calls.find(c=>c.path==='/api/handoff/copy');
    assert.equal(copy.method,'POST');assert.equal(copy.headers['X-Agent-Library-Token'],'synthetic-token');
    assert.deepEqual([copy.body.library_id,copy.body.session_id,copy.body.request,copy.body.lang],['lib1','s1','Update the demo app','en']);
    assert.match($('copy-text').value,/\/example\/handoffs\/s1\/copy/);
    assert.match($('handoff-prompt').textContent,/\/example\/handoffs\/s1\/copy/);
    $('copy-dialog').close();
    change('language-select','zh-CN');
    assert.equal($('handoff-mode-a').parentElement.textContent.trim(),'本机 Agent（A）');
    assert.equal($('handoff-mode-b').parentElement.textContent.trim(),'网页对话（B）');
    assert.match($('handoff-request').closest('label').textContent,/我接下来想做什么（可选）/);
    assert.match($('handoff-mode-help').textContent,/只读/);
    change('language-select','en');
    assert.match($('handoff-request').closest('label').textContent,/What I want next \(optional\)/);
    $('handoff-mode-b').click();await waitFor(()=>$('handoff-brief').textContent==='Synthetic brief (b) for Update the demo app');
    const copies=calls.filter(c=>c.path==='/api/handoff/copy').length;
    $('copy-handoff').click();await waitFor(()=>$('copy-dialog').open);
    assert.match($('copy-text').value,/mode b · request Update the demo app/);
    assert.equal(calls.filter(c=>c.path==='/api/handoff/copy').length,copies);
    $('copy-dialog').close();$('handoff-dialog').close();
  });
  await test('download shows unmasked content warning (en/zh)',async()=>{
    $('handoff-open').click();await waitFor(()=>$('handoff-brief').textContent.startsWith('Synthetic brief (b)'));
    const warning=$('download-warning');
    assert.equal(warning.hidden,false);assert.ok($('download-handoff').parentElement.contains(warning));
    assert.match(warning.textContent,/unmasked/i);
    change('language-select','zh-CN');assert.match(warning.textContent,/未遮盖/);change('language-select','en');
    assert.match(warning.textContent,/unmasked/i);
    input('handoff-request','Pack for the demo app');
    const clicked=[],original=w.HTMLAnchorElement.prototype.click;
    w.HTMLAnchorElement.prototype.click=function(){clicked.push(this.getAttribute('href'));};
    try{$('download-handoff').click();await waitFor(()=>clicked.length);}finally{w.HTMLAnchorElement.prototype.click=original;}
    const link=new URL(clicked[0],w.location.origin);
    assert.equal(link.pathname,'/api/handoff/download');assert.equal(link.searchParams.get('request'),'Pack for the demo app');
    input('handoff-request','');await waitFor(()=>$('handoff-brief').textContent==='Synthetic brief (b) for no request');
    $('handoff-dialog').close();
  });
  await test('refine with my agent: prompt, paste, check, then save only on the owner\'s confirmation (en/zh)',async()=>{
    $('handoff-open').click();await waitFor(()=>$('handoff-brief').textContent==='Synthetic brief (b) for no request');
    input('handoff-request','Update the demo app');await waitFor(()=>$('handoff-brief').textContent==='Synthetic brief (b) for Update the demo app');
    assert.equal($('refine-open').textContent,'Refine with my agent');
    const start=calls.length;
    $('refine-open').click();await waitFor(()=>$('refine-dialog').open);
    const prompt=calls.slice(start).find(c=>c.path==='/api/brief/prompt');
    assert.equal(prompt.method,'POST');assert.equal(prompt.headers['X-Agent-Library-Token'],'synthetic-token');
    assert.deepEqual([prompt.body.library_id,prompt.body.session_id,prompt.body.request,prompt.body.mode,prompt.body.lang],['lib1','s1','Update the demo app','b','en']);
    assert.equal($('refine-prompt').textContent,'Agent prompt <b>for</b> Update the demo app · mode b · lang en');
    assert.equal($('refine-prompt').querySelector('b'),null);
    assert.equal($('refine-file').textContent,'/example/handoffs/s1/copy2-inbox/brief.md');
    assert.match($('refine-for').textContent,/Web chat \(B\)/);assert.match($('refine-for').textContent,/Update the demo app/);
    assert.equal($('refine-save').disabled,true);assert.equal($('refine-result').hidden,true);
    // The prompt can be copied (here through the manual-copy fallback).
    $('refine-copy').click();await waitFor(()=>$('copy-dialog').open);assert.equal($('copy-text').value,$('refine-prompt').textContent);$('copy-dialog').close();
    // Paste and check: the diff and the checks show, nothing is saved.
    const pasted='Refined <img src=x onerror=alert(1)> brief (#21)';
    input('refine-text',pasted);$('refine-check').click();await waitFor(()=>!$('refine-result').hidden);
    const check=calls.find(c=>c.path==='/api/brief/check');
    assert.equal(check.method,'POST');assert.equal(check.headers['X-Agent-Library-Token'],'synthetic-token');
    assert.deepEqual([check.body.library_id,check.body.session_id,check.body.text,check.body.request,check.body.mode,check.body.lang],['lib1','s1',pasted,'Update the demo app','b','en']);
    assert.equal(calls.some(c=>c.path==='/api/brief/save'),false);
    assert.equal($('refine-dialog').querySelector('img'),null);
    assert.equal($('refine-diff').querySelector('.diff-add').textContent.trim(),'+'+pasted);
    assert.equal($('refine-diff').querySelector('.diff-del').textContent.trim(),'-## Old skeleton line');
    const checks=$('refine-checks').textContent;
    assert.match(checks,new RegExp('Too long: '+pasted.length+' characters.*allows 40'));
    assert.match(checks,/Lines without a record number \(#N\): 1/);assert.match(checks,/An uncited line/);
    assert.match(checks,/#999/);assert.match(checks,/\*\*\*\*/);assert.match(checks,/python3 sign\.py --fast/);
    assert.match(checks,/Code blocks that copy only part of a script or command the rules recovered \(lines may be missing\): 1/);assert.match(checks,/import os\nimport sys/);
    assert.doesNotMatch(checks,/Every quoted command appears/);
    // Lines that use an older or corrected value: a warning with one item per line and value, shown only when found.
    assert.match(checks,/Lines that use an older or corrected value \(check them\): 1/);assert.match(checks,/- Use VIC 5\.1\.0 \(#3\) — VIC 5\.1\.0: newer at #5/);
    assert.equal([...$('refine-checks').children].find(item=>item.textContent.startsWith('Lines that use')).className,'check-warn');
    change('language-select','zh-CN');assert.match($('refine-checks').textContent,/只抄了规则找到的脚本或命令中一部分的代码块（可能漏了几行）：1/);
    assert.match($('refine-checks').textContent,/用了较早或已被更正的值的行（请核对）：1/);assert.match($('refine-checks').textContent,/- Use VIC 5\.1\.0 \(#3\) — VIC 5\.1\.0：#5 有更新的值/);assert.equal($('refine-save').disabled,false);change('language-select','en');
    assert.equal($('refine-save').disabled,false);
    // An edited brief needs a new check before it can be saved.
    input('refine-text',pasted+' ');assert.equal($('refine-save').disabled,true);assert.equal($('refine-result').hidden,true);
    input('refine-text','Refined brief (#21)');$('refine-check').click();await waitFor(()=>!$('refine-save').disabled);
    assert.match($('refine-checks').textContent,/Length: 19 of 40 characters/);
    assert.match($('refine-checks').textContent,/Every quoted command appears word for word in the records/);assert.doesNotMatch($('refine-checks').textContent,/lines may be missing|possibly paraphrased|older or corrected value/);
    assert.equal($('refine-checks').querySelectorAll('.check-warn').length,3);
    change('language-select','zh-CN');
    assert.equal($('refine-dialog-title').textContent,'让我的 Agent 精写');assert.equal($('refine-open').textContent,'让我的 Agent 精写');
    assert.match($('refine-checks').textContent,/没有标注记录号（#N）的行：1/);assert.match($('refine-checks').textContent,/长度：19 \/ 40 个字符/);
    assert.match($('refine-for').textContent,/网页对话（B）/);assert.equal($('refine-save').textContent,'保存为交接简报');
    assert.match($('refine-checks').textContent,/引用的命令都能在记录中找到原文/);assert.doesNotMatch($('refine-checks').textContent,/较早或已被更正/);
    change('language-select','en');
    assert.match($('refine-checks').textContent,/Lines without a record number/);
    // Save is the owner's confirmation; the handoff then shows the saved brief.
    $('refine-save').click();await waitFor(()=>!$('refine-dialog').open);
    const save=calls.find(c=>c.path==='/api/brief/save');
    assert.equal(save.method,'POST');assert.equal(save.headers['X-Agent-Library-Token'],'synthetic-token');
    assert.deepEqual([save.body.library_id,save.body.session_id,save.body.text,save.body.producer,save.body.request,save.body.mode],['lib1','s1','Refined brief (#21)','agent','Update the demo app','b']);
    await waitFor(()=>$('handoff-brief').textContent==='Refined brief (#21)');
    assert.equal($('toast').textContent,'Brief saved');
    input('handoff-request','');await waitFor(()=>$('handoff-brief').textContent==='Synthetic brief (b) for no request');
    $('handoff-dialog').close();
  });
  await test('interface language: the stored choice, else the saved setting, else English (no browser detection)',async()=>{
    function bootLanguage(saved,browser){const boot=new JSDOM('<!doctype html><html><head></head><body></body></html>',{url:'http://127.0.0.1:8771/',runScripts:'outside-only'});if(saved)boot.window.localStorage.setItem('agent-library.language',saved);Object.defineProperty(boot.window.navigator,'language',{value:browser,configurable:true});boot.window.eval(fs.readFileSync(path.join(web,'i18n.js'),'utf8'));const I=boot.window.LibraryI18n,result={language:I.language,chosen:I.chosen};I.setLanguage('zh-CN',false);result.unsaved=boot.window.localStorage.getItem('agent-library.language');boot.window.close();return result;}
    assert.deepEqual(bootLanguage(null,'zh-CN'),{language:'en',chosen:'',unsaved:null});
    assert.deepEqual(bootLanguage('zh-CN','en-US'),{language:'zh-CN',chosen:'zh-CN',unsaved:'zh-CN'});
    // Without a choice in this browser, the saved setting applies (and is not stored as a choice).
    w.localStorage.removeItem('agent-library.language');settingsView={...settingsView,ui:{language:'zh-CN'}};
    $('settings-open').click();await waitFor(()=>doc.documentElement.lang==='zh-CN');
    assert.equal($('import-open').textContent,'导入历史');assert.equal(w.localStorage.getItem('agent-library.language'),null);
    $('settings-dialog').close();settingsView={...settingsView,ui:{language:'en'}};change('language-select','en');
    assert.equal(w.localStorage.getItem('agent-library.language'),'en');
  });
  await test('control panel: settings save round-trip, kept and cleared key, panel language (en/zh)',async()=>{
    const start=calls.length;
    $('settings-open').click();assert.equal($('settings-save').disabled,true);await waitFor(()=>!$('settings-save').disabled);
    assert.ok(calls.slice(start).some(c=>c.path==='/api/settings'&&c.method==='GET'));
    assert.equal($('settings-dialog-title').textContent,'Control panel');
    assert.deepEqual([...$('settings-dialog').querySelectorAll('h3')].map(h=>h.textContent),['Backups','Model endpoint','Library integrity']);
    assert.equal($('backup-enabled').checked,false);assert.equal($('endpoint-enabled').checked,false);assert.equal($('backup-keep').value,'5');assert.equal($('endpoint-context').value,'32768');
    assert.equal($('endpoint-key-status').textContent,'No key is saved.');assert.equal($('endpoint-remote-warning').hidden,true);
    const contextHelp=()=>$('endpoint-context').parentElement.querySelector('small').textContent;
    assert.equal(contextHelp(),"Enter your model's context. The conversation is read in parts of at most 65,536 tokens (faster, and more facts kept); a larger context is used when the facts are merged and the brief is written.");
    change('language-select','zh-CN');assert.equal(contextHelp(),'填模型实际的上下文。会话按每段最多 65,536 token 分段阅读（更快，保留的事实更多）；合并事实和写简报时会用到更大的上下文。');change('language-select','en');
    $('backup-enabled').checked=true;$('backup-locations').value='/example/drive one\n\n  "/example/drive two"  ';$('backup-keep').value='3';
    $('endpoint-enabled').checked=true;$('endpoint-url').value='http://127.0.0.1:18080';$('endpoint-model').value='fictional-model';$('endpoint-key').value='fictional-key';$('endpoint-context').value='65536';
    submit('settings-form');await waitFor(()=>$('settings-status').textContent==='Settings saved.');
    let put=calls.filter(c=>c.path==='/api/settings'&&c.method==='PUT').at(-1);
    assert.equal(put.headers['X-Agent-Library-Token'],'synthetic-token');
    assert.deepEqual(put.body,{ui:{language:'en'},backup:{enabled:true,locations:['/example/drive one','/example/drive two'],keep:3},endpoint:{enabled:true,base_url:'http://127.0.0.1:18080',model:'fictional-model',max_context_tokens:65536,allow_remote:false,api_key:'fictional-key'}});
    assert.equal($('endpoint-key').value,'');assert.equal($('endpoint-key-status').textContent,'A key is saved. Leave this empty to keep it.');
    assert.equal($('backup-locations').value,'/example/drive one\n/example/drive two');
    // An empty key field keeps the saved key; the explicit choice removes it.
    submit('settings-form');await waitFor(()=>calls.filter(c=>c.path==='/api/settings'&&c.method==='PUT').length===2);
    put=calls.filter(c=>c.path==='/api/settings'&&c.method==='PUT').at(-1);assert.equal('api_key' in put.body.endpoint,false);assert.equal('clear_api_key' in put.body,false);
    $('endpoint-key-clear').checked=true;submit('settings-form');await waitFor(()=>$('endpoint-key-status').textContent==='No key is saved.');
    put=calls.filter(c=>c.path==='/api/settings'&&c.method==='PUT').at(-1);assert.equal(put.body.clear_api_key,true);assert.equal($('endpoint-key-clear').checked,false);
    // A rejected value shows the server's reason and nothing changes.
    $('backup-keep').value='0';submit('settings-form');await waitFor(()=>$('settings-error').textContent.includes('backup.keep'));
    assert.equal(settingsView.backup.keep,3);$('backup-keep').value='3';
    // The panel's language is saved as the setting and as this browser's choice.
    change('settings-language','zh-CN');submit('settings-form');await waitFor(()=>doc.documentElement.lang==='zh-CN');
    assert.equal(calls.filter(c=>c.path==='/api/settings'&&c.method==='PUT').at(-1).body.ui.language,'zh-CN');
    assert.equal(w.localStorage.getItem('agent-library.language'),'zh-CN');assert.equal($('language-select').value,'zh-CN');
    assert.equal($('settings-dialog-title').textContent,'控制面板');
    assert.deepEqual([...$('settings-dialog').querySelectorAll('h3')].map(h=>h.textContent),['备份','模型接口','资料库完整性']);
    assert.equal($('settings-status').textContent,'设置已保存。');assert.equal($('endpoint-key-status').textContent,'未保存密钥。');
    change('settings-language','en');submit('settings-form');await waitFor(()=>doc.documentElement.lang==='en');
    assert.equal(w.localStorage.getItem('agent-library.language'),'en');
    $('settings-dialog').close();
  });
  await test('control panel: saving other settings keeps this browser\'s language; changing the panel language updates both',async()=>{
    const puts=()=>calls.filter(c=>c.path==='/api/settings'&&c.method==='PUT');
    change('language-select','zh-CN');  // this browser's own choice, while the saved setting stays English
    assert.equal(w.localStorage.getItem('agent-library.language'),'zh-CN');assert.equal(settingsView.ui.language,'en');
    $('settings-open').click();await waitFor(()=>!$('settings-save').disabled);
    assert.equal($('settings-language').value,'en');
    $('backup-keep').value='4';submit('settings-form');await waitFor(()=>settingsView.backup.keep===4&&!$('settings-save').disabled);
    assert.equal(puts().at(-1).body.ui.language,'en');
    assert.equal(doc.documentElement.lang,'zh-CN');assert.equal(w.localStorage.getItem('agent-library.language'),'zh-CN');assert.equal($('language-select').value,'zh-CN');
    // Changing the panel's language control saves the setting and this browser's choice.
    change('settings-language','zh-CN');submit('settings-form');await waitFor(()=>settingsView.ui.language==='zh-CN'&&!$('settings-save').disabled);
    assert.equal(doc.documentElement.lang,'zh-CN');assert.equal(w.localStorage.getItem('agent-library.language'),'zh-CN');
    change('settings-language','en');submit('settings-form');await waitFor(()=>doc.documentElement.lang==='en'&&!$('settings-save').disabled);
    assert.equal(settingsView.ui.language,'en');assert.equal(w.localStorage.getItem('agent-library.language'),'en');assert.equal($('language-select').value,'en');
    $('backup-keep').value='3';submit('settings-form');await waitFor(()=>settingsView.backup.keep===3&&!$('settings-save').disabled);
    $('settings-dialog').close();
  });
  await test('control panel: allowing a remote endpoint shows a visible warning (en/zh)',async()=>{
    $('settings-open').click();await waitFor(()=>!$('settings-save').disabled);assert.equal($('endpoint-url').value,'http://127.0.0.1:18080');
    assert.equal($('endpoint-remote-warning').hidden,true);
    $('endpoint-remote').checked=true;$('endpoint-remote').dispatchEvent(new w.Event('change',{bubbles:true}));
    assert.equal($('endpoint-remote-warning').hidden,false);assert.match($('endpoint-remote-warning').textContent,/leaves this computer/);
    $('endpoint-url').value='https://models.example.invalid';submit('settings-form');await waitFor(()=>settingsView.endpoint_remote);
    await waitFor(()=>$('settings-status').textContent==='Settings saved.');
    $('endpoint-remote').checked=false;$('endpoint-remote').dispatchEvent(new w.Event('change',{bubbles:true}));
    assert.equal($('endpoint-remote-warning').hidden,false);  // the saved address is not on this computer
    change('language-select','zh-CN');assert.match($('endpoint-remote-warning').textContent,/离开这台电脑/);change('language-select','en');
    $('endpoint-remote').checked=true;$('endpoint-remote').dispatchEvent(new w.Event('change',{bubbles:true}));
    $('settings-dialog').close();
  });
  await test('control panel: integrity status, verify now, protect now and the no-backup hint (en/zh)',async()=>{
    libraries.push({id:'lib3',name:'Changed notes',integrity:{ok:false,manifest:'present',missing:1,changed:2,extra:0,full:false}},
                   {id:'lib4',name:'Older notes',integrity:{...quick,manifest:'missing'}});
    backupsById={lib1:false,lib3:true,lib4:true};  // from the control panel's settings request, not /api/state
    $('settings-open').click();await waitFor(()=>!$('settings-save').disabled);assert.equal($('integrity-list').querySelectorAll('li').length,3);
    const row=id=>$('integrity-list').querySelector('[data-library-id="'+id+'"]');
    assert.match(row('lib1').textContent,/Invented conversations/);
    assert.equal(row('lib1').querySelector('.integrity-status').textContent,'Files match the integrity record (quick check).');
    assert.match(row('lib1').querySelector('.backup-hint').textContent,/^This library has no backup yet/);
    assert.equal(row('lib3').querySelector('.backup-hint'),null);assert.ok(row('lib3').querySelector('.integrity-status').classList.contains('problem'));
    assert.match(row('lib3').querySelector('.integrity-status').textContent,/1 missing, 2 changed, 0 extra/);
    assert.match(row('lib4').querySelector('.integrity-status').textContent,/^Not yet protected/);assert.equal(row('lib4').querySelector('.integrity-status').classList.contains('problem'),false);
    assert.equal(row('lib1').querySelector('[data-action=protect]'),null);assert.ok(row('lib4').querySelector('[data-action=protect]'));
    assert.equal($('settings-alert').hidden,false);
    change('language-select','zh-CN');
    assert.equal(row('lib1').querySelector('.backup-hint strong').textContent,'这个资料库还没有备份');
    assert.equal(row('lib1').querySelector('[data-action=verify]').textContent,'立即校验');assert.equal(row('lib4').querySelector('[data-action=protect]').textContent,'立即保护');
    assert.match(row('lib4').querySelector('.integrity-status').textContent,/^尚未保护/);
    change('language-select','en');
    const selected=state=>[$('library-select').value,$('conversation').hidden];const before=selected();
    row('lib1').querySelector('[data-action=verify]').click();
    await waitFor(()=>row('lib1')?.querySelector('.integrity-status').textContent==='Files match the integrity record (full check).');
    const verify=calls.filter(c=>c.path==='/api/integrity').at(-1);assert.equal(verify.params.get('library_id'),'lib1');assert.equal(verify.params.get('full'),'1');
    assert.deepEqual(selected(),before);
    row('lib4').querySelector('[data-action=protect]').click();
    await waitFor(()=>row('lib4')&&!row('lib4').querySelector('[data-action=protect]'));
    const protect=calls.filter(c=>c.path==='/api/protect').at(-1);
    assert.equal(protect.method,'POST');assert.equal(protect.headers['X-Agent-Library-Token'],'synthetic-token');assert.deepEqual(protect.body,{library_id:'lib4'});
    assert.equal(row('lib4').querySelector('.integrity-status').textContent,'Files match the integrity record (quick check).');
    assert.deepEqual(selected(),before);
    libraries=libraries.filter(item=>!['lib3','lib4'].includes(item.id));
    $('settings-dialog').close();
  });
  await test('refine with model: offered only when the endpoint is on; job, checks, and save only on confirmation (en/zh)',async()=>{
    settingsView={...settingsView,endpoint:{...settingsView.endpoint,enabled:false}};
    $('settings-open').click();await waitFor(()=>!$('settings-save').disabled);assert.equal($('endpoint-enabled').checked,false);$('settings-dialog').close();
    $('handoff-open').click();await waitFor(()=>$('handoff-brief').textContent==='Synthetic brief (b) for no request');
    assert.equal($('model-refine-open').hidden,true);$('handoff-dialog').close();
    $('settings-open').click();await waitFor(()=>!$('settings-save').disabled);$('endpoint-enabled').checked=true;submit('settings-form');
    await waitFor(()=>settingsView.endpoint.enabled&&$('settings-status').textContent==='Settings saved.');$('settings-dialog').close();
    $('handoff-open').click();await waitFor(()=>$('handoff-brief').textContent==='Synthetic brief (b) for no request');
    assert.equal($('model-refine-open').hidden,false);assert.equal($('model-refine-open').textContent,'Refine with model');
    assert.equal($('model-remote-warning').hidden,false);  // the saved address is remote
    input('handoff-request','Install the demo build');await waitFor(()=>$('handoff-brief').textContent==='Synthetic brief (b) for Install the demo build');
    const start=calls.length;
    $('model-refine-open').click();await waitFor(()=>$('refine-dialog').open&&$('refine-parts').textContent==='about 3 parts');
    assert.equal(calls.slice(start).some(c=>c.path==='/api/brief/endpoint'),false);  // nothing starts before the owner clicks Start
    const plan=calls.slice(start).find(c=>c.path==='/api/brief/endpoint/plan');
    assert.equal(plan.method,'GET');
    assert.deepEqual(Object.fromEntries(plan.params),{library_id:'lib1',session_id:'s1',request:'Install the demo build',mode:'b',lang:'en',detail:'balanced'});
    $('refine-start').click();await waitFor(()=>calls.slice(start).some(c=>c.path==='/api/brief/endpoint'));
    const job=calls.slice(start).find(c=>c.path==='/api/brief/endpoint');
    assert.equal(job.method,'POST');assert.equal(job.headers['X-Agent-Library-Token'],'synthetic-token');
    assert.deepEqual(job.body,{library_id:'lib1',session_id:'s1',request:'Install the demo build',mode:'b',lang:'en',detail:'balanced'});
    assert.equal($('refine-dialog-title').textContent,'Refine with model');assert.equal($('refine-agent').hidden,true);assert.equal($('refine-model').hidden,false);
    assert.equal($('refine-remote-warning').hidden,false);
    await waitFor(()=>$('refine-phase').textContent==='Reading the conversation…');
    await waitFor(()=>!$('refine-result').hidden);
    assert.equal($('refine-eta').hidden,true);  // done: no estimate
    assert.equal($('refine-phase').textContent,'The model’s brief is ready. Review the checks, then save.');
    assert.equal($('refine-text').value,'## Current task\n- Re-sign <img src=x onerror=alert(1)> demo.ipa (#21)');
    assert.equal($('refine-dialog').querySelector('img'),null);
    assert.match($('refine-checks').textContent,/Length: 6\d of 12,000 characters/);
    assert.equal($('refine-save').disabled,false);assert.equal(calls.slice(start).some(c=>c.path==='/api/brief/save'),false);
    change('language-select','zh-CN');
    assert.equal($('refine-dialog-title').textContent,'用模型精写');assert.equal($('model-refine-open').textContent,'用模型精写');
    assert.equal($('refine-phase').textContent,'模型的简报已写好。请查看检查结果，再保存。');assert.match($('refine-checks').textContent,/长度/);
    change('language-select','en');
    $('refine-save').click();await waitFor(()=>!$('refine-dialog').open);
    const save=calls.slice(start).find(c=>c.path==='/api/brief/save');
    assert.deepEqual([save.body.text,save.body.producer,save.body.request,save.body.mode],[$('refine-text').value,'endpoint','Install the demo build','b']);
    assert.equal($('toast').textContent,'Brief saved');
    // The agent flow still shows its prompt and saves as the agent.
    $('refine-open').click();await waitFor(()=>$('refine-dialog').open&&$('refine-agent').hidden===false);
    assert.equal($('refine-dialog-title').textContent,'Refine with my agent');assert.equal($('refine-model').hidden,true);$('refine-dialog').close();
    input('handoff-request','');await waitFor(()=>$('handoff-brief').textContent==='Synthetic brief (b) for no request');
    $('handoff-dialog').close();
  });
  await test('refine with model: fast / balanced / full with one-line hints and a parts estimate before starting; the choice goes with the job (en/zh)',async()=>{
    settingsView={...settingsView,endpoint:{...settingsView.endpoint,detail:'full'}};  // the saved setting is the first choice
    $('settings-open').click();await waitFor(()=>!$('settings-save').disabled);$('settings-dialog').close();
    $('handoff-open').click();await waitFor(()=>!$('model-refine-open').hidden&&$('handoff-brief').textContent.startsWith('Synthetic brief'));
    let start=calls.length;
    $('model-refine-open').click();await waitFor(()=>$('refine-dialog').open&&$('refine-parts').textContent==='about 8 parts');
    assert.equal($('refine-detail-full').checked,true);assert.equal($('refine-detail-help').textContent,'Full: reads every record; slowest');
    $('refine-dialog').close();
    settingsView={...settingsView,endpoint:{...settingsView.endpoint,detail:'balanced'}};
    $('settings-open').click();await waitFor(()=>!$('settings-save').disabled);$('settings-dialog').close();
    start=calls.length;
    $('model-refine-open').click();await waitFor(()=>$('refine-dialog').open&&$('refine-parts').textContent==='about 3 parts');
    assert.equal($('refine-detail').hidden,false);assert.equal($('refine-detail').querySelector('legend').textContent,'Speed and detail');
    assert.deepEqual([...$('refine-detail').querySelectorAll('label')].map(label=>label.textContent),['Fast','Balanced','Full']);
    assert.equal($('refine-detail-balanced').checked,true);
    assert.equal($('refine-detail-help').textContent,'Balanced (recommended): with a request, reads the related task, the records the rules brief cites and the latest 300 records; skips read-only command output');
    assert.equal($('refine-phase').textContent,'');assert.equal($('refine-progress').hidden,true);assert.equal($('refine-eta').hidden,true);
    assert.equal($('refine-start').hidden,false);assert.equal($('refine-start').textContent,'Start');
    const choose=detail=>{$('refine-detail-'+detail).checked=true;$('refine-detail-'+detail).dispatchEvent(new w.Event('change',{bubbles:true}));};
    choose('fast');await waitFor(()=>$('refine-parts').textContent==='about 1 part');
    assert.equal($('refine-detail-help').textContent,'Fast: with a request, reads the related task and the latest 100 records; without one, only messages and commands; least detail');
    assert.equal(calls.slice(start).filter(c=>c.path==='/api/brief/endpoint/plan').at(-1).params.get('detail'),'fast');
    change('language-select','zh-CN');
    assert.equal($('refine-detail').querySelector('legend').textContent,'速度与细节');assert.equal($('refine-start').textContent,'开始');
    assert.deepEqual([...$('refine-detail').querySelectorAll('label')].map(label=>label.textContent),['快','均衡','完整']);
    assert.equal($('refine-detail-help').textContent,'快：有请求时只读相关任务和最近 100 条记录；没有请求时只读对话和命令；细节最少');assert.equal($('refine-parts').textContent,'约 1 段');
    choose('full');await waitFor(()=>$('refine-parts').textContent==='约 8 段');assert.equal($('refine-detail-help').textContent,'完整：读全部记录，最慢');
    choose('balanced');  // estimated before: shown at once, not asked again
    assert.equal($('refine-detail-help').textContent,'均衡（推荐）：有请求时读相关任务、规则简报引用的记录和最近 300 条记录；去掉只读命令的输出');assert.equal($('refine-parts').textContent,'约 3 段');
    change('language-select','en');
    choose('fast');assert.equal($('refine-parts').textContent,'about 1 part');
    assert.deepEqual(calls.slice(start).filter(c=>c.path==='/api/brief/endpoint/plan').map(c=>c.params.get('detail')),['balanced','fast','full']);
    assert.equal(calls.slice(start).some(c=>c.path==='/api/brief/endpoint'),false);
    $('refine-start').click();await waitFor(()=>calls.slice(start).some(c=>c.path==='/api/brief/endpoint'));
    assert.equal(calls.slice(start).find(c=>c.path==='/api/brief/endpoint').body.detail,'fast');
    await waitFor(()=>$('refine-start').hidden);
    assert.ok(['fast','balanced','full'].every(detail=>$('refine-detail-'+detail).disabled));  // fixed once it runs
    await waitFor(()=>!$('refine-result').hidden);assert.equal($('refine-detail-help').textContent,'Fast: with a request, reads the related task and the latest 100 records; without one, only messages and commands; least detail');
    $('refine-dialog').close();$('handoff-dialog').close();
  });
  await test('refine with model: after a failed job the choice and Start come back, so the owner can retry with more detail (en/zh)',async()=>{
    refineFail=true;
    const choose=detail=>{$('refine-detail-'+detail).checked=true;$('refine-detail-'+detail).dispatchEvent(new w.Event('change',{bubbles:true}));};
    const locked=()=>['fast','balanced','full'].map(detail=>$('refine-detail-'+detail).disabled);
    try{
      $('handoff-open').click();await waitFor(()=>!$('model-refine-open').hidden&&$('handoff-brief').textContent.startsWith('Synthetic brief'));
      const start=calls.length,jobs=()=>calls.slice(start).filter(c=>c.path==='/api/brief/endpoint');
      $('model-refine-open').click();await waitFor(()=>$('refine-dialog').open&&$('refine-parts').textContent==='about 3 parts');
      choose('fast');await waitFor(()=>$('refine-parts').textContent==='about 1 part');
      $('refine-start').click();await waitFor(()=>$('refine-error').textContent.includes('try again with more detail'));
      assert.equal($('refine-phase').textContent,'Could not complete this task');assert.equal($('refine-progress').hidden,true);assert.equal($('refine-eta').hidden,true);
      assert.equal($('refine-start').hidden,false);assert.deepEqual(locked(),[false,false,false]);
      assert.equal($('refine-detail-fast').checked,true);assert.equal($('refine-parts').textContent,'about 1 part');
      change('language-select','zh-CN');assert.equal($('refine-start').hidden,false);assert.equal($('refine-start').textContent,'开始');change('language-select','en');
      refineFail=false;
      choose('balanced');assert.equal($('refine-error').textContent,'');assert.equal($('refine-parts').textContent,'about 3 parts');
      $('refine-start').click();await waitFor(()=>jobs().length===2);
      assert.deepEqual(jobs().map(c=>c.body.detail),['fast','balanced']);
      await waitFor(()=>!$('refine-result').hidden);
      assert.equal($('refine-start').hidden,true);assert.deepEqual(locked(),[true,true,true]);  // a finished brief keeps its choice
      assert.equal($('refine-error').textContent,'');
    }finally{refineFail=false;}
    $('refine-dialog').close();$('handoff-dialog').close();
  });
  await test('search is scoped to the selected library and empty results are explicit',async()=>{input('search','absent');await waitFor(()=>calls.some(c=>c.path==='/api/sessions'&&c.params.get('q')==='absent'));await waitFor(()=>$('session-list').textContent.includes('No matching'));assert.ok(calls.find(c=>c.path==='/api/sessions'&&c.params.get('q')==='absent'&&c.params.get('library_id')==='lib1'));input('search','');await waitFor(()=>doc.querySelector('.session-item'));});
  const providerEntries=()=>[...$('provider-filter').options].map(option=>[option.value,option.textContent]);
  const sessionLoads=()=>calls.filter(c=>c.path==='/api/sessions').length;
  async function reloadSessions(value=''){const before=sessionLoads();change('provider-filter',value);await waitFor(()=>sessionLoads()>before&&$('session-list').getAttribute('aria-busy')==='false');}
  await test('the provider filter lists only the open library\'s clients, in both languages',async()=>{
    sessionProviders=[{id:'kimi_desktop',name:'Kimi Desktop'},{id:'kimi',name:'Kimi CLI'}];  // in another order: the filter keeps providerNames order
    try{
      await reloadSessions();
      assert.deepEqual(providerEntries(),[['','All agents'],['kimi','Kimi CLI'],['kimi_desktop','Kimi Desktop']]);
      change('language-select','zh-CN');assert.deepEqual(providerEntries(),[['','所有 Agent'],['kimi','Kimi CLI'],['kimi_desktop','Kimi Desktop']]);
      change('language-select','en');
    }finally{sessionProviders=defaultProviders;await reloadSessions();}
  });
  await test('a selected client that is no longer listed stays selected under its name (en/zh)',async()=>{
    sessionProviders=[{id:'kimi',name:'Kimi CLI'},{id:'kimi_desktop',name:'Kimi Desktop'}];
    try{
      await reloadSessions();
      sessionProviders=[{id:'kimi',name:'Kimi CLI'}];  // the library no longer holds a Kimi Desktop session
      await reloadSessions('kimi_desktop');
      assert.equal(calls.filter(c=>c.path==='/api/sessions').at(-1).params.get('provider'),'kimi_desktop');
      assert.equal($('provider-filter').value,'kimi_desktop');assert.equal($('provider-filter').selectedOptions[0].textContent,'Kimi Desktop');
      assert.deepEqual(providerEntries(),[['','All agents'],['kimi','Kimi CLI'],['kimi_desktop','Kimi Desktop']]);
      change('language-select','zh-CN');assert.equal($('provider-filter').value,'kimi_desktop');assert.equal($('provider-filter').selectedOptions[0].textContent,'Kimi Desktop');
      change('language-select','en');
    }finally{sessionProviders=defaultProviders;await reloadSessions();}
  });
  await test('import menu offers Codex as a source',async()=>{const option=[...$('import-provider').options].find(o=>o.value==='codex');assert.ok(option);assert.equal(option.textContent,'Codex');});
  await test('import menu lists DeepSeek, Kimi, Gemini and Qwen by name in both languages',async()=>{
    const agents={deepseek:'DeepSeek TUI',dsh:'DeepSeek Harness',kimi:'Kimi CLI',kimi_desktop:'Kimi Desktop',gemini:'Gemini CLI',qwen:'Qwen Code'};
    const labels=()=>Object.fromEntries([...$('import-provider').options].map(option=>[option.value,option.textContent]));
    for(const [value,label] of Object.entries(agents))assert.equal(labels()[value],label);
    change('language-select','zh-CN');assert.equal(labels().auto,'自动识别');for(const [value,label] of Object.entries(agents))assert.equal(labels()[value],label);
    change('language-select','en');assert.equal(labels().auto,'Detect automatically');
  });
  await test('additional library providers appear by label and can be filtered without losing language selection',async()=>{assert.equal([...$('provider-filter').options].find(option=>option.value==='research_agent').textContent,'Research Agent');assert.ok(![...$('provider-filter').options].some(option=>option.value==='cowork'));assert.deepEqual(providerEntries().map(([id])=>id),['','claude_code','research_agent']);change('provider-filter','research_agent');await waitFor(()=>calls.some(call=>call.path==='/api/sessions'&&call.params.get('provider')==='research_agent'));await waitFor(()=>doc.querySelector('.session-item')?.textContent.includes('Imported neutral notebook'));assert.match(doc.querySelector('.session-item').textContent,/Research Agent/);change('language-select','zh-CN');assert.equal($('provider-filter').options[0].textContent,'所有 Agent');assert.equal($('provider-filter').value,'research_agent');change('language-select','en');assert.equal($('provider-filter').options[0].textContent,'All agents');assert.equal($('provider-filter').selectedOptions[0].textContent,'Research Agent');change('provider-filter','');await waitFor(()=>doc.querySelector('.session-item')?.textContent.includes('Synthetic field notebook'));});
  await test('session rows and the conversation header show the client icon the server sends, else the generic icon',async()=>{
    const row=()=>doc.querySelector('.session-item .session-provider'),header=$('conversation-provider'),reopen=async()=>{doc.querySelector('.session-item').click();await waitFor(()=>doc.querySelector('[data-message-id=m40]'));};
    await reopen();
    assert.equal(row().textContent,'Claude Code');assert.equal(iconOf(row()),'text:CC');assert.equal(row().firstChild,row().querySelector('.agent-icon'));
    assert.equal(header.textContent,'Claude Code');assert.equal(iconOf(header),'text:CC');assert.equal(header.firstChild,header.querySelector('.agent-icon'));
    try{
      await reloadSessions('research_agent');await waitFor(()=>row()?.textContent==='Research Agent');assert.equal(iconOf(row()),'generic');  // no icon from the server
      for(const icon of ['not-a-key','../../api/state','constructor']){  // unknown keys never become a file name or a lettermark
        sessionProviders=[{...defaultProviders[0],icon},defaultProviders[1]];
        await reloadSessions('');assert.equal(row().textContent,'Claude Code');assert.equal(iconOf(row()),'generic');
        await reopen();assert.equal(header.textContent,'Claude Code');assert.equal(iconOf(header),'generic');
      }
    }finally{sessionProviders=defaultProviders;await reloadSessions('');await reopen();}
    assert.equal(iconOf(header),'text:CC');
  });
  await test('assistant messages show the open client icon and name; user, tool and system messages are unchanged',async()=>{
    const reopen=async()=>{await reloadSessions('');doc.querySelector('.session-item').click();await waitFor(()=>doc.querySelector('[data-message-id=m41]'));};
    const head=()=>doc.querySelector('[data-message-id=m41] .message-head'),role=()=>head().querySelector('.message-role').textContent;
    await reopen();
    assert.equal(iconOf(head()),'text:CC');assert.equal(role(),'Claude Code');assert.equal(head().querySelector('.role-symbol'),null);
    assert.equal(head().querySelector('.agent-icon').getAttribute('aria-hidden'),'true');assert.equal(head().querySelector('.agent-icon').classList.contains('small'),true);
    const user=doc.querySelector('[data-message-id=m40] .message-head');assert.equal(user.querySelector('.message-role').textContent,'You');assert.equal(user.querySelector('.agent-icon'),null);assert.equal(user.querySelector('.role-symbol').textContent,'●');
    change('language-select','zh-CN');assert.equal(doc.querySelector('[data-message-id=m40] .message-role').textContent,'我');assert.equal(role(),'Claude Code');assert.equal(iconOf(head()),'text:CC');change('language-select','en');
    extraMessages=[{id:'m60',ordinal:60,role:'tool',kind:'text',text:'tool output line',media:[]},{id:'m61',ordinal:61,role:'system',kind:'text',text:'system note line',media:[]}];
    try{
      await reopen();
      for(const [id,symbol,label] of [['m60','⌁','Tool'],['m61','·','System']]){const h=doc.querySelector(`[data-message-id=${id}] .message-head`);assert.equal(h.querySelector('.role-symbol').textContent,symbol);assert.equal(h.querySelector('.message-role').textContent,label);assert.equal(h.querySelector('.agent-icon'),null);}
      // another session (s2, research_agent) changes the icon and name; going back restores them
      sessionProviders=[defaultProviders[0],{id:'research_agent',name:'Research Agent',icon:'openai'}];
      await reloadSessions('research_agent');await waitFor(()=>doc.querySelector('.session-item')?.textContent.includes('Imported neutral notebook'));
      doc.querySelector('.session-item').click();await waitFor(()=>$('conversation-title').textContent==='Imported neutral notebook'&&doc.querySelector('[data-message-id=m41]'));
      assert.equal(iconOf(head()),'openai');assert.equal(role(),'Research Agent');
      const mark=doc.querySelector('.preview-mark.assistant');assert.match(mark.getAttribute('aria-label'),/^Research Agent: /);mark.click();assert.equal($('preview-role').textContent,'Research Agent');
      await reloadSessions('');await reopen();assert.equal(iconOf(head()),'text:CC');assert.equal(role(),'Claude Code');doc.querySelector('.preview-mark.assistant').click();assert.equal($('preview-role').textContent,'Claude Code');
      sessionProviders=[...defaultProviders,{id:'dsh',name:'DeepSeek Harness',icon:'deepseek'},{id:'kimi_desktop',name:'Kimi Desktop',icon:'kimi'},{id:'mystery',name:'Mystery Agent',icon:'not-a-key'}];
      for(const [provider,icon,name] of [['dsh','deepseek','DeepSeek Harness'],['kimi_desktop','kimi','Kimi Desktop']]){providerOverride=provider;await reopen();assert.equal(iconOf(head()),icon);assert.equal(role(),name);}
      providerOverride='mystery';await reopen();assert.equal(iconOf(head()),'');assert.equal(head().querySelector('.role-symbol').textContent,'✳');assert.equal(role(),'Mystery Agent');
      providerOverride='';await reopen();assert.equal(iconOf(head()),'');assert.equal(head().querySelector('.role-symbol').textContent,'✳');assert.equal(role(),'AI');
      change('language-select','zh-CN');assert.equal(role(),'AI');change('language-select','en');
    }finally{providerOverride=null;extraMessages=[];sessionProviders=defaultProviders;await reopen();}
    assert.equal(iconOf(head()),'text:CC');
  });
  await test('Anthropic and Google clients show our neutral lettermark, not an image, in session rows, the header and assistant messages; other keys keep their image',async()=>{
    const row=()=>doc.querySelector('.session-item .session-provider'),header=$('conversation-provider'),head=()=>doc.querySelector('[data-message-id=m41] .message-head');
    const reopen=async()=>{await reloadSessions('');doc.querySelector('.session-item').click();await waitFor(()=>doc.querySelector('[data-message-id=m41]'));};
    assert.match(fs.readFileSync(path.join(web,'style.css'),'utf8'),/\.agent-icon\.lettermark::before\s*\{[^}]*content:\s*attr\(data-letters\)/);  // the letters are drawn by CSS
    try{
      for(const [icon,letters] of Object.entries(lettermarks)){
        sessionProviders=[{...defaultProviders[0],icon},defaultProviders[1]];await reopen();
        for(const place of [row(),header,head()]){
          assert.equal(iconOf(place),'text:'+letters,icon);
          const tile=place.querySelector('.agent-icon');assert.equal(tile.getAttribute('aria-hidden'),'true');assert.equal(tile.classList.contains('small'),true);
        }
        assert.equal(row().textContent,'Claude Code');assert.equal(header.textContent,'Claude Code');assert.equal(head().querySelector('.message-role').textContent,'Claude Code');
        assert.equal(head().querySelector('.role-symbol'),null);
      }
      sessionProviders=[{...defaultProviders[0],icon:'deepseek'},defaultProviders[1]];await reopen();
      for(const place of [row(),header,head()])assert.equal(iconOf(place),'deepseek');
      assert.equal(doc.querySelector('img[src*="vendor/icons/"]:is([src$="/claude.svg"],[src$="/claudecode.svg"],[src$="/anthropic.svg"],[src$="/gemini.svg"],[src$="/geminicli.svg"],[src$="/antigravity.svg"])'),null);
    }finally{sessionProviders=defaultProviders;await reopen();}
    assert.equal(iconOf(head()),'text:CC');
  });
  await test('refine with model: the time left is estimated from elapsed time and percent once progress passes 5 % (en/zh)',async()=>{
    const realNow=w.Date.now;let clock=1000000;w.Date.now=()=>clock;refineHold={progress:5};
    try{
      $('handoff-open').click();await waitFor(()=>!$('model-refine-open').hidden&&$('handoff-brief').textContent.startsWith('Synthetic brief'));
      $('model-refine-open').click();await waitFor(()=>$('refine-dialog').open&&$('refine-parts').textContent==='about 3 parts');
      $('refine-start').click();await waitFor(()=>$('refine-phase').textContent==='Reading the conversation…');
      assert.equal($('refine-eta').hidden,true);assert.equal($('refine-eta').textContent,'');  // 5 % is not enough
      clock+=10*60000;refineHold.progress=40;  // 10 min for 40 %: 15 more
      await waitFor(()=>$('refine-eta').textContent==='About 15 min left');assert.equal($('refine-eta').hidden,false);
      change('language-select','zh-CN');assert.equal($('refine-eta').textContent,'预计还要约 15 分钟');change('language-select','en');
      clock+=60000;refineHold.progress=99;  // 11 min for 99 %: about 0.1 min, shown as 1
      await waitFor(()=>$('refine-eta').textContent==='About 1 min left');
    }finally{w.Date.now=realNow;refineHold=null;}
    await waitFor(()=>!$('refine-result').hidden);assert.equal($('refine-eta').hidden,true);$('refine-dialog').close();$('handoff-dialog').close();
  });
  await test('quoted import paths are normalized and completion notes remain visible',async()=>{$('import-open').click();$('import-path').value='"/example/claude-export.zip"';submit('import-form');await waitFor(()=>calls.some(c=>c.path==='/api/import'));await waitFor(()=>$('job-result').textContent.includes('Invalid JSON line skipped'));assert.equal(calls.find(c=>c.path==='/api/import').body.path,'/example/claude-export.zip');assert.equal($('job-panel').hidden,false);});
  await test('import results list automatic backups and skipped backup folders (en/zh)',async()=>{
    assert.match($('job-result').textContent,/Automatic backup: \/example\/drive\/Invented-lib1\/20260102-090000\.zip/);
    assert.match($('job-result').textContent,/Backup skipped: \/example\/unplugged — the folder does not exist \(is the drive connected\?\)/);
    change('language-select','zh-CN');
    assert.match($('job-result').textContent,/自动备份：\/example\/drive/);assert.match($('job-result').textContent,/已跳过备份：\/example\/unplugged — 文件夹不存在/);
    change('language-select','en');
  });
  await test('completed import status and result controls translate dynamically',async()=>{change('language-select','zh-CN');assert.equal($('job-title').textContent,'已完成');assert.equal($('job-phase').textContent,'历史已整理好，可以开始阅读。');assert.match($('job-result').textContent,/导入说明/);assert.match($('job-result').textContent,/Invalid JSON line skipped/);change('language-select','en');assert.equal($('job-title').textContent,'Complete');assert.match($('job-result').textContent,/Import notes/);});
  await test('the import form sends the chosen agent to the server',async()=>{
    const imports=()=>calls.filter(c=>c.path==='/api/import'),polls=()=>calls.filter(c=>c.path==='/api/jobs/import1').length;
    const before=imports().length,polled=polls();
    $('import-open').click();$('import-path').value='/example/.gemini';change('import-provider','gemini');submit('import-form');
    await waitFor(()=>imports().length===before+1);assert.equal(imports().at(-1).body.provider,'gemini');assert.equal(imports().at(-1).body.path,'/example/.gemini');
    await waitFor(()=>polls()>polled&&$('job-result').textContent.includes('Invalid JSON line skipped'));
    change('import-provider','auto');
  });
  await test('after an import the library menu shows the library\'s new icon',async()=>{
    const lib=libraries.find(item=>item.id==='lib1'),saved=lib.icon,polls=()=>calls.filter(c=>c.path==='/api/jobs/import1').length,polled=polls();
    assert.equal(iconOf($('library-button')),'text:Cl');
    try{
      lib.icon='geminicli';  // what /api/state reports once the import is done
      $('import-open').click();$('import-path').value='/example/.gemini';submit('import-form');
      await waitFor(()=>polls()>polled&&iconOf($('library-button'))==='text:GC');
      $('library-button').click();assert.deepEqual(libraryOptions().find(([id])=>id==='lib1'),['lib1','Invented conversations','text:GC','true']);
      press($('library-listbox'),'Escape');assert.equal($('library-listbox').hidden,true);
    }finally{lib.icon=saved;}
  });
  await test('a client imported into the open library appears in the provider filter at once',async()=>{
    sessionProviders=[...defaultProviders,{id:'gemini',name:'Gemini CLI'}];  // what the server lists once the import is done
    const start=calls.length;
    try{
      $('import-open').click();$('import-path').value='/example/.gemini';change('import-provider','gemini');submit('import-form');
      await waitFor(()=>providerEntries().some(([id])=>id==='gemini'));
      assert.deepEqual(providerEntries().find(([id])=>id==='gemini'),['gemini','Gemini CLI']);
      const later=calls.slice(start).map(c=>c.path);
      assert.ok(later.indexOf('/api/jobs/import1')>=0&&later.indexOf('/api/jobs/import1')<later.indexOf('/api/sessions'));  // reloaded after the import
    }finally{sessionProviders=defaultProviders;change('import-provider','auto');await reloadSessions();}
  });
  await test('an import that found only compressed sessions on an older Python says so, not "duplicate" (en/zh)',async()=>{
    try{
      importJob='import2';
      $('import-open').click();$('import-path').value='/example/.dsh';change('import-provider','dsh');submit('import-form');
      await waitFor(()=>$('job-result').textContent.includes('Compressed sessions need Python 3.14 or newer; nothing was imported.'));
      assert.doesNotMatch($('job-result').textContent,/Duplicate source skipped/);
      change('language-select','zh-CN');
      assert.match($('job-result').textContent,/压缩的会话需要 Python 3\.14 或更新版本；本次未导入任何内容。/);assert.doesNotMatch($('job-result').textContent,/已跳过重复来源/);
      change('language-select','en');
      importJob='import3';  // an unchanged source without that warning is still a duplicate
      $('import-open').click();$('import-path').value='/example/.dsh';submit('import-form');
      await waitFor(()=>$('job-result').textContent.includes('Duplicate source skipped'));
      assert.doesNotMatch($('job-result').textContent,/Python 3\.14/);
    }finally{importJob='import1';change('import-provider','auto');}
  });
  await test('a backup that sets the integrity flag refreshes the integrity view without a reload',async()=>{
    const lib=libraries.find(item=>item.id==='lib1'),saved=lib.integrity;assert.equal($('settings-alert').hidden,true);
    lib.integrity={ok:false,manifest:'present',missing:0,changed:1,extra:0,full:false};
    $('backup-open').click();submit('backup-form');await waitFor(()=>$('settings-alert').hidden===false);
    lib.integrity=saved;
  });
  await test('backup exposes only a same-origin download and records its saved path',async()=>{$('backup-open').click();submit('backup-form');await waitFor(()=>doc.querySelector('#job-result a'));assert.equal(doc.querySelector('#job-result a').getAttribute('href'),'/api/backup/download?job_id=backup1');assert.match($('job-result').textContent,/\/example\/backups\/library.zip/);});
  await test('new independent libraries switch the reader cleanly',async()=>{$('new-library').click();$('new-name').value='Second synthetic collection';submit('new-form');await waitFor(()=>$('library-select').value==='lib2');assert.equal($('conversation').hidden,true);assert.equal($('welcome').hidden,false);assert.equal($('library-select').selectedOptions[0].textContent,'Second synthetic collection');});
  await test('after creating a library the menu lists every library with its icon, the current one selected; Escape closes it and returns focus (en/zh)',async()=>{
    const button=$('library-button'),list=$('library-listbox');
    assert.equal(button.textContent,'Second synthetic collection');assert.equal(iconOf(button),'generic');  // no sessions and no name keyword yet
    button.focus();button.click();
    assert.equal(list.hidden,false);assert.equal(button.getAttribute('aria-expanded'),'true');assert.equal(doc.activeElement,list);
    assert.deepEqual(libraryOptions(),[['lib1','Invented conversations','text:Cl','false'],['lib2','Second synthetic collection','generic','true']]);
    for(const option of list.children)assert.equal(option.getAttribute('role'),'option');
    assert.equal(list.getAttribute('aria-activedescendant'),list.querySelector('[aria-selected=true]').id);
    change('language-select','zh-CN');assert.equal(list.hidden,false);assert.equal($('library-label').textContent,'资料库');assert.equal(libraryOptions().length,2);
    assert.equal(list.getAttribute('aria-activedescendant'),list.querySelector('[aria-selected=true]').id);
    change('language-select','en');
    press(list,'Escape');
    assert.equal(list.hidden,true);assert.equal(button.getAttribute('aria-expanded'),'false');assert.equal(doc.activeElement,button);assert.equal(list.hasAttribute('aria-activedescendant'),false);
    assert.equal($('library-select').value,'lib2');
  });
  await test('choosing a library with the keyboard updates the hidden select, fires change and loads that library',async()=>{
    const button=$('library-button'),list=$('library-listbox'),select=$('library-select'),active=()=>list.querySelector('.active')?.dataset.libraryId;
    let changes=0;const count=()=>changes++;select.addEventListener('change',count);
    try{
      const loads=sessionLoads();
      press(button,'ArrowDown');assert.equal(list.hidden,false);assert.equal(doc.activeElement,list);assert.equal(active(),'lib2');  // opens on the current library
      press(list,'ArrowDown');assert.equal(active(),'lib2');
      press(list,'Home');assert.equal(active(),'lib1');press(list,'End');assert.equal(active(),'lib2');press(list,'ArrowUp');assert.equal(active(),'lib1');
      assert.equal(list.getAttribute('aria-activedescendant'),list.querySelector('.active').id);assert.equal(changes,0);
      press(list,'Enter');
      assert.equal(list.hidden,true);assert.equal(doc.activeElement,button);assert.equal(select.value,'lib1');assert.equal(changes,1);
      await waitFor(()=>sessionLoads()>loads&&$('session-list').getAttribute('aria-busy')==='false');
      assert.equal(calls.filter(c=>c.path==='/api/sessions').at(-1).params.get('library_id'),'lib1');
      assert.equal(button.textContent,'Invented conversations');assert.equal(iconOf(button),'text:Cl');
      for(const key of ['Enter',' ','ArrowUp']){press(button,key);assert.equal(list.hidden,false,key);assert.equal(active(),'lib1');press(list,'Escape');assert.equal(doc.activeElement,button);}
      press(button,'ArrowDown');press(list,'s');assert.equal(active(),'lib2');press(list,'e');assert.equal(active(),'lib2');  // typing jumps to a name that starts with the letters
      await new Promise(resolve=>setTimeout(resolve,600));press(list,'I');assert.equal(active(),'lib1');
      press(list,'Escape');assert.equal(select.value,'lib1');assert.equal(changes,1);
    }finally{select.removeEventListener('change',count);}
  });
  await test('choosing a library with the mouse; a click outside, leaving focus or the current library changes nothing',async()=>{
    const button=$('library-button'),list=$('library-listbox'),select=$('library-select');
    let changes=0;const count=()=>changes++;select.addEventListener('change',count);
    try{
      button.click();assert.equal(list.hidden,false);
      doc.body.dispatchEvent(new w.MouseEvent('mousedown',{bubbles:true}));assert.equal(list.hidden,true);assert.equal(button.getAttribute('aria-expanded'),'false');
      button.click();$('import-open').focus();assert.equal(list.hidden,true);  // Tab or any focus move away closes it
      button.click();button.click();assert.equal(list.hidden,true);assert.equal(doc.activeElement,button);  // the button toggles
      button.click();list.querySelector('[data-library-id=lib1]').click();assert.equal(list.hidden,true);assert.equal(doc.activeElement,button);assert.equal(changes,0);  // already open
      const loads=sessionLoads();
      button.click();list.querySelector('[data-library-id=lib2]').click();
      assert.equal(list.hidden,true);assert.equal(doc.activeElement,button);assert.equal(select.value,'lib2');assert.equal(changes,1);
      await waitFor(()=>sessionLoads()>loads&&$('session-list').getAttribute('aria-busy')==='false');
      assert.equal(calls.filter(c=>c.path==='/api/sessions').at(-1).params.get('library_id'),'lib2');
      assert.equal(button.textContent,'Second synthetic collection');assert.equal(iconOf(button),'generic');
    }finally{select.removeEventListener('change',count);}
  });
  await test('focus leaving the open list for the button (Shift+Tab) closes it; Escape on the button closes it; Space selects unless typing',async()=>{
    const button=$('library-button'),list=$('library-listbox'),select=$('library-select'),active=()=>list.querySelector('.active')?.dataset.libraryId;
    let changes=0;const count=()=>changes++;select.addEventListener('change',count);
    try{
      press(button,'ArrowDown');assert.equal(doc.activeElement,list);
      button.focus();  // what Shift+Tab does from the list
      assert.equal(list.hidden,true);assert.equal(button.getAttribute('aria-expanded'),'false');assert.equal(doc.activeElement,button);
      press(button,'Enter');assert.equal(list.hidden,false);assert.equal(doc.activeElement,list);press(list,'Escape');
      button.click();assert.equal(list.hidden,false);button.click();assert.equal(list.hidden,true);  // the click still toggles
      button.click();press(button,'Escape');assert.equal(list.hidden,true);assert.equal(button.getAttribute('aria-expanded'),'false');assert.equal(doc.activeElement,button);
      press(button,'ArrowDown');for(const letter of 'second ')press(list,letter);  // a space while typing a name is part of the name
      assert.equal(list.hidden,false);assert.equal(active(),'lib2');assert.equal(changes,0);
      await new Promise(resolve=>setTimeout(resolve,600));
      const loads=sessionLoads();
      press(list,'Home');press(list,' ');
      assert.equal(list.hidden,true);assert.equal(doc.activeElement,button);assert.equal(select.value,'lib1');assert.equal(changes,1);
      await waitFor(()=>sessionLoads()>loads&&$('session-list').getAttribute('aria-busy')==='false');
      assert.equal(button.textContent,'Invented conversations');
    }finally{select.removeEventListener('change',count);}
  });
  await test('each vendored icon key shows its own image, each lettermark key its letters; unknown, unsafe or missing keys show the generic icon',async()=>{
    const keys=fs.readdirSync(path.join(web,'vendor','icons')).filter(name=>name.endsWith('.svg')).map(name=>name.slice(0,-4)).sort();
    assert.equal(keys.length,29);for(const icon of Object.keys(lettermarks))assert.equal(keys.includes(icon),false,icon);
    const extra=[...[...keys,...Object.keys(lettermarks)].map(icon=>({id:'icon-'+icon,name:'Icon '+icon,icon})),{id:'icon-unknown',name:'Unknown icon',icon:'not-a-key'},{id:'icon-path',name:'Path icon',icon:'../app'},{id:'icon-none',name:'No icon',icon:null},{id:'icon-missing',name:'Missing icon'}];
    const saved=libraries,refresh=async()=>{$('settings-open').click();await waitFor(()=>!$('settings-save').disabled&&$('integrity-list').children.length===libraries.length);$('settings-dialog').close();};
    libraries=[...saved,...extra.map(item=>({...item,integrity:{...quick}}))];
    try{
      await refresh();$('library-button').click();
      const shown=Object.fromEntries(libraryOptions().map(([id,,icon])=>[id,icon]));
      for(const icon of keys){assert.equal(shown['icon-'+icon],icon);assert.equal($('library-listbox').querySelector(`[data-library-id=icon-${icon}] img`).getAttribute('alt'),'');}
      for(const [icon,letters] of Object.entries(lettermarks))assert.equal(shown['icon-'+icon],'text:'+letters,icon);
      for(const id of ['icon-unknown','icon-path','icon-none','icon-missing'])assert.equal(shown[id],'generic',id);
      press($('library-listbox'),'Escape');
    }finally{libraries=saved;await refresh();}
    assert.equal(libraryOptions().length,2);
  });
  console.log(`${passed} interface checks passed`);dom.window.close();
})().catch(error=>{console.error(error);dom.window.close();process.exitCode=1;});
