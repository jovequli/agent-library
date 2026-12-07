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
let libraries=[],calls=[],notes={goal:'Read the sample',constraints:'Keep source references',decisions:'',completed:'',pending:'Review',files:'examples/source.json'};
const session={id:'s1',provider:'claude_code',title:'Synthetic field notebook',project:'/example/research',kind:'main',created_at:'2026-01-01T09:00:00Z',updated_at:'2026-01-02T09:00:00Z'};
const sampleMessages=[{id:'m40',ordinal:40,role:'user',kind:'text',text:'Please explain **the result**.',created_at:'2026-01-01T09:00:00Z',source_path:'projects/sample.jsonl',source_line:1,media:[]},{id:'m41',ordinal:41,role:'assistant',kind:'text',text:'# A result\n\nThe value is $x^2$.\n\n| A | B |\n|---|---|\n| 1 | 2 |\n\n```python\nprint(42)\n```\n\n<script>window.executed=true</script>',created_at:'2026-01-01T09:01:00Z',source_path:'projects/sample.jsonl',source_line:2,media:[]}];
Object.assign(session,{task_paths:['/example/research','/example/references'],execution_cwd:'/sandbox/runtime/work',attachments:[{id:'task-image',url:'/api/media/task-image?library_id=lib1',mime:'image/png',name:'fictional-figure.png',alt:'A fictional task figure'},{id:'external-image',url:'https://example.invalid/unpreserved.png',mime:'image/png',name:'untrusted remote reference'}],missing_media:[{reason:'missing_bytes',message_id:'m43'}],artifact_links:{transcript:'/api/artifact?library_id=lib1&kind=transcript',requirements:'/api/artifact?library_id=lib1&kind=requirements',handoff:'javascript:alert(1)'}});
sampleMessages.push({id:'m42',ordinal:42,role:'user',kind:'attachment',text:'{"type":"image","source":{"data":"[preserved binary]"}}',media:[{id:'bound-image',url:'/api/media/bound-image?library_id=lib1',mime:'image/png',name:'fictional-input.png',alt:'Fictional input image'}],metadata:{}},{id:'m43',ordinal:43,role:'user',kind:'attachment',text:'{"type":"image","source":{"url":"historical-reference"}}',media:[],metadata:{missing_media:[{reason:'original_bytes_not_present'}]}});
function reply(data,status=200){return {ok:status>=200&&status<300,status,json:async()=>data};}
w.fetch=async(raw,options={})=>{
  const u=new URL(raw,w.location.origin),body=options.body?JSON.parse(options.body):null;
  calls.push({path:u.pathname,params:u.searchParams,method:options.method||'GET',body,headers:options.headers});
  if(u.pathname==='/api/state')return reply({version:'0.1.0',csrf_token:'synthetic-token',libraries});
  if(u.pathname==='/api/demo'){libraries=[{id:'lib1',name:'Invented conversations'}];return reply({id:'lib1'});}
  if(u.pathname==='/api/libraries'){libraries.push({id:'lib2',name:body.name});return reply(libraries.at(-1));}
  if(u.pathname==='/api/sessions')return reply({items:u.searchParams.get('q')==='absent'?[]:[u.searchParams.get('provider')==='research_agent'?{...session,id:'s2',provider:'research_agent',title:'Imported neutral notebook'}:session],total:u.searchParams.get('q')==='absent'?0:1,projects:['/example/research'],providers:[{id:'claude_code',name:'Claude Code'},{id:'research_agent',name:'Research Agent'}]});
  if(u.pathname==='/api/messages'){
    if(u.searchParams.has('before'))return reply({session,items:[{id:'m1',ordinal:1,role:'user',kind:'text',text:'An earlier question.',media:[]}],has_more:false,next_before:null});
    if(u.searchParams.has('around'))return reply({session,items:[{id:'m20',ordinal:20,role:'assistant',kind:'text',text:'A middle reply.',media:[]}],has_more:true,next_before:20});
    return reply({session,items:sampleMessages,has_more:true,next_before:40});
  }
  if(u.pathname==='/api/preview')return reply({items:[{id:'m20',ordinal:20,role:'assistant',text:'A middle reply.',created_at:'2026-01-01T09:00:00Z'}]});
  if(u.pathname==='/api/handoff'){
    if(options.method==='PUT')notes=body.notes;
    return reply({notes,prompt:'Continue this synthetic task: '+notes.goal});
  }
  if(u.pathname==='/api/import')return reply({job_id:'import1'});
  if(u.pathname==='/api/backup')return reply({job_id:'backup1'});
  if(u.pathname==='/api/restore')return reply({job_id:'restore1'});
  if(u.pathname==='/api/jobs/import1')return reply({status:'complete',phase:'complete',progress:100,result:{sessions:1,messages:2,warnings:[{file:'source.jsonl',line:3,error:'Invalid JSON line skipped'}]}});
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
// Runs theme.js alone in a fresh page, as the browser does in <head> before first paint.
function bootTheme(saved,systemDark){const boot=new JSDOM('<!doctype html><html><head></head><body></body></html>',{url:'http://127.0.0.1:8770/',runScripts:'outside-only'});if(saved!==null)boot.window.localStorage.setItem('agent-library.theme',saved);boot.window.matchMedia=()=>systemAppearance(boot.window,systemDark);boot.window.eval(fs.readFileSync(path.join(web,'theme.js'),'utf8'));const result={theme:boot.window.document.documentElement.dataset.theme,preference:boot.window.LibraryTheme.preference()};boot.window.close();return result;}
let passed=0;
async function test(name,fn){await fn();passed++;console.log('PASS',name);}
(async()=>{
  await test('empty library explains local import and invented demo',async()=>{await waitFor(()=>$('library-select').disabled);assert.equal($('library-select').disabled,true);assert.equal($('welcome').hidden,false);assert.match($('welcome').textContent,/invented conversations/);});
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
  await test('reader displays roles, historical workspace, Markdown and safe mathematics',async()=>{doc.querySelector('.session-item').click();await waitFor(()=>doc.querySelector('.message.assistant .katex'));assert.match($('conversation-project').textContent,/\/example\/research/);assert.equal(doc.querySelector('.message.user .message-role').textContent,'You');assert.equal(doc.querySelector('.message.assistant .message-role').textContent,'AI');assert.ok(doc.querySelector('.message.assistant h1'));assert.ok(doc.querySelector('.message.assistant table'));assert.ok(doc.querySelector('.message.assistant .md-code-toolbar'));assert.equal(w.executed,undefined);assert.equal(doc.querySelector('.message.assistant script'),null);});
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
  await test('task attachments stay separate, closed and unloaded until expanded',async()=>{assert.equal($('session-attachments').open,false);assert.equal($('session-attachments-label').textContent,'Task attachments (1)');assert.equal($('session-attachment-gallery').querySelectorAll('img').length,0);assert.equal($('session-evidence').hidden,true);assert.equal($('conversation-project').title,'/example/research\n/example/references');assert.match($('session-missing-media').textContent,/no preserved bytes/);assert.equal($('messages').children.length,4);});
  await test('task image expansion and loading preserve the message position and turn count',async()=>{await new Promise(resolve=>w.requestAnimationFrame(resolve));const count=calls.filter(c=>c.path==='/api/messages').length;$('message-scroll').scrollTop=237;$('session-attachments').open=true;$('session-attachments').dispatchEvent(new w.Event('toggle'));await waitFor(()=>$('session-attachment-gallery').querySelector('img'));const image=$('session-attachment-gallery').querySelector('img');assert.equal(image.loading,'lazy');assert.equal(image.getAttribute('src'),'/api/media/task-image?library_id=lib1');image.dispatchEvent(new w.Event('load'));await new Promise(resolve=>w.requestAnimationFrame(resolve));assert.equal($('message-scroll').scrollTop,237);assert.equal(calls.filter(c=>c.path==='/api/messages').length,count);assert.equal($('messages').children.length,4);assert.equal($('session-attachment-gallery').querySelectorAll('img').length,1);$('session-attachment-gallery').querySelector('button').click();assert.equal($('image-dialog').open,true);assert.equal($('full-image').alt,'A fictional task figure');$('image-dialog').close();});
  await test('bound and missing image rows display without raw machine placeholders',async()=>{assert.ok(doc.querySelector('[data-message-id=m42] .message-gallery img'));assert.doesNotMatch(doc.querySelector('[data-message-id=m42]').textContent,/preserved binary|"type"|technical/i);assert.match(doc.querySelector('[data-message-id=m43] .message-media-missing').textContent,/Original image not preserved/);assert.doesNotMatch(doc.querySelector('[data-message-id=m43]').textContent,/historical-reference|"source"/);assert.equal($('messages').children.length,4);});
  await test('technical mode exposes original evidence with task paths distinct from runtime paths',async()=>{$('show-details').checked=true;$('show-details').dispatchEvent(new w.Event('change',{bubbles:true}));await waitFor(()=>doc.querySelector('[data-message-id=m42]')?.textContent.includes('preserved binary'));assert.equal($('session-evidence').hidden,false);assert.match($('session-evidence-content').textContent,/Task folders recorded at the time/);assert.match($('session-evidence-content').textContent,/may be a runtime sandbox/);assert.equal($('session-evidence-content').querySelectorAll('a').length,2);assert.equal($('session-evidence-content').querySelector('a').getAttribute('href'),'/api/artifact?library_id=lib1&kind=transcript');const image=$('session-attachment-gallery').firstElementChild;change('language-select','zh-CN');assert.equal($('session-attachments-label').textContent,'任务附件 (1)');assert.match($('session-evidence-content').textContent,/可能是运行环境沙盒/);assert.equal($('session-attachment-gallery').firstElementChild,image);assert.match(image.getAttribute('aria-label'),/^查看图片/);change('language-select','en');$('show-details').checked=false;$('show-details').dispatchEvent(new w.Event('change',{bubbles:true}));await waitFor(()=>{const message=doc.querySelector('[data-message-id=m42]');return message&&!message.textContent.includes('preserved binary');});assert.equal($('session-evidence').hidden,true);});
  await test('loading history prepends without replacing an existing message',async()=>{const current=doc.querySelector('[data-message-id=m41]');$('older-messages').click();await waitFor(()=>doc.querySelector('[data-message-id=m1]'));assert.equal(doc.querySelector('[data-message-id=m41]'),current);assert.equal($('messages').firstElementChild.dataset.messageId,'m1');assert.equal($('conversation-start').hidden,false);});
  await test('preview does not navigate before explicit locate',async()=>{const count=calls.filter(c=>c.path==='/api/messages').length;doc.querySelector('.preview-mark').focus();assert.equal($('preview-card').hidden,false);assert.equal($('preview-text').textContent,'A middle reply.');assert.equal(calls.filter(c=>c.path==='/api/messages').length,count);$('preview-locate').click();await waitFor(()=>doc.querySelector('[data-message-id=m20]'));await waitFor(()=>doc.querySelector('[data-message-id=m20]')._located);assert.ok(calls.find(c=>c.path==='/api/messages'&&c.params.get('around')==='20'));});
  await test('language switch translates controls while preserving archived text',async()=>{change('language-select','zh-CN');assert.equal(doc.documentElement.lang,'zh-CN');assert.equal($('import-open').textContent,'导入历史');assert.equal(doc.querySelector('.message.assistant .message-role').textContent,'AI');assert.match($('messages').textContent,/A middle reply/);assert.equal(w.localStorage.getItem('agent-library.language'),'zh-CN');change('language-select','en');});
  await test('loaded project menus and message preview labels translate without losing selection',async()=>{change('project-filter','/example/research');await waitFor(()=>calls.some(c=>c.path==='/api/sessions'&&c.params.get('project')==='/example/research'));change('language-select','zh-CN');assert.equal($('project-filter').options[0].textContent,'所有项目');assert.equal($('preview-rail').getAttribute('aria-label'),'消息预览');change('language-select','en');assert.equal($('project-filter').options[0].textContent,'All projects');assert.equal($('project-filter').value,'/example/research');assert.equal($('project-filter').selectedOptions[0].textContent,'research');assert.equal($('preview-rail').getAttribute('aria-label'),'Message previews');});
  await test('handoff edits are saved before copy and clipboard fallback remains available',async()=>{$('handoff-open').click();await waitFor(()=>$('note-goal').value==='Read the sample');input('note-goal','Review the revised sample');$('copy-handoff').click();await waitFor(()=>$('copy-dialog').open);assert.equal(notes.goal,'Review the revised sample');assert.match($('copy-text').value,/Review the revised sample/);const mutation=calls.find(c=>c.path==='/api/handoff'&&c.method==='PUT');assert.equal(mutation.headers['X-Agent-Library-Token'],'synthetic-token');$('copy-dialog').close();$('handoff-dialog').close();});
  await test('search is scoped to the selected library and empty results are explicit',async()=>{input('search','absent');await waitFor(()=>calls.some(c=>c.path==='/api/sessions'&&c.params.get('q')==='absent'));await waitFor(()=>$('session-list').textContent.includes('No matching'));assert.ok(calls.find(c=>c.path==='/api/sessions'&&c.params.get('q')==='absent'&&c.params.get('library_id')==='lib1'));input('search','');await waitFor(()=>doc.querySelector('.session-item'));});
  await test('additional library providers appear by label and can be filtered without losing language selection',async()=>{assert.equal([...$('provider-filter').options].find(option=>option.value==='research_agent').textContent,'Research Agent');assert.ok([...$('provider-filter').options].some(option=>option.value==='cowork'));change('provider-filter','research_agent');await waitFor(()=>calls.some(call=>call.path==='/api/sessions'&&call.params.get('provider')==='research_agent'));await waitFor(()=>doc.querySelector('.session-item')?.textContent.includes('Imported neutral notebook'));assert.match(doc.querySelector('.session-item').textContent,/Research Agent/);change('language-select','zh-CN');assert.equal($('provider-filter').options[0].textContent,'所有 Agent');assert.equal($('provider-filter').value,'research_agent');change('language-select','en');assert.equal($('provider-filter').options[0].textContent,'All agents');assert.equal($('provider-filter').selectedOptions[0].textContent,'Research Agent');change('provider-filter','');await waitFor(()=>doc.querySelector('.session-item')?.textContent.includes('Synthetic field notebook'));});
  await test('quoted import paths are normalized and completion notes remain visible',async()=>{$('import-open').click();$('import-path').value='"/example/claude-export.zip"';submit('import-form');await waitFor(()=>calls.some(c=>c.path==='/api/import'));await waitFor(()=>$('job-result').textContent.includes('Invalid JSON line skipped'));assert.equal(calls.find(c=>c.path==='/api/import').body.path,'/example/claude-export.zip');assert.equal($('job-panel').hidden,false);});
  await test('completed import status and result controls translate dynamically',async()=>{change('language-select','zh-CN');assert.equal($('job-title').textContent,'已完成');assert.equal($('job-phase').textContent,'历史已整理好，可以开始阅读。');assert.match($('job-result').textContent,/导入说明/);assert.match($('job-result').textContent,/Invalid JSON line skipped/);change('language-select','en');assert.equal($('job-title').textContent,'Complete');assert.match($('job-result').textContent,/Import notes/);});
  await test('backup exposes only a same-origin download and records its saved path',async()=>{$('backup-open').click();submit('backup-form');await waitFor(()=>doc.querySelector('#job-result a'));assert.equal(doc.querySelector('#job-result a').getAttribute('href'),'/api/backup/download?job_id=backup1');assert.match($('job-result').textContent,/\/example\/backups\/library.zip/);});
  await test('new independent libraries switch the reader cleanly',async()=>{$('new-library').click();$('new-name').value='Second synthetic collection';submit('new-form');await waitFor(()=>$('library-select').value==='lib2');assert.equal($('conversation').hidden,true);assert.equal($('welcome').hidden,false);assert.equal($('library-select').selectedOptions[0].textContent,'Second synthetic collection');});
  console.log(`${passed} interface checks passed`);dom.window.close();
})().catch(error=>{console.error(error);dom.window.close();process.exitCode=1;});
