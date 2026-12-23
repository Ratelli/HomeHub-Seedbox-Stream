const fs=require('fs'),vm=require('vm'),assert=require('assert');
const dir='android/app/src/main/python/homehub_web/static/js/';
const read=n=>fs.readFileSync(dir+n+'.js','utf8')
const j=read('torrents-beta'),f=read('files');
const el=()=>({textContent:'',children:[],append(...x){this.children.push(...x)},style:{},setAttribute(){},removeAttribute(){}})
const elements={},ctx={document:{createElement:el,createTextNode:x=>x},node:(tag,text)=>({...el(),tag,text}),seedEl:k=>elements[k]??=el(),nativeWatch:1,reportSeed:s=>ctx.msg=s,AbortSignal,bytesLabel:String};
vm.createContext(ctx);
vm.runInContext(j.slice(j.indexOf("function appendVerification"),j.indexOf("async function refreshRetained")),ctx);
for(const status of [1,2,6]){
const card=el();
ctx.appendVerification(card,{status,seed_only:true,reuse_pending:true,seed_confirmed:status===6,recheck_progress:0.1059571});
if(status===1)assert(card.children[0].text.includes('fila'));
if(status===2){assert.equal(card.children[0].children[0].text,' 10,6%');assert.equal(card.children[1].value,0.1059571)}
if(status===6)assert.equal(card.children.length,0);
}
assert(!j.includes('Torrent sem atividade'));
vm.runInContext(f.slice(f.indexOf('async function showNative'),f.indexOf('async function followCheck')),ctx)
ctx.showJob({state:'ready',files:2,total:100});
assert(ctx.msg.includes('Nomes e tamanhos')&&!ctx.msg.includes('íntegro'));
let row={status:2,seed_only:true,hash_string:'test',recheck_progress:.1059571}
ctx.fetch=async()=>({ok:true,json:async()=>({torrents:[row]})});
ctx.setTimeout=cb=>{assert.equal(elements.percent.textContent,'10,6%');row.status=0;row.reuse_challenge=true;cb()};
ctx.showNative('test',1).then(()=>{assert(ctx.msg.includes('100% confirmado'));console.log('OK fila, 10,6% nas duas telas, seed silencioso, confirmacao pausada')})
const card20=el();
ctx.appendVerification(card20,{status:2,restart_seed:'checking',restart_wanted:true,restart_reason:'metadata_changed',recheck_progress:.227});
assert(card20.children[0].children[2].includes("metadados"));
assert.equal(card20.children[1].value,.227);

(async()=>{
 const ui={}, c={AbortSignal,window:{location:{replace:x=>c.redirect=x}},document:{getElementById:id=>ui[id]??={}},
  busy:false,refreshing:false,status:{dataset:{}},rows:[],selected:new Set(),renderRows(){},
  refreshStats:async()=>{},refreshRetained:async()=>{},el:id=>ui[id]??={},bothLimits:()=>''};
 vm.createContext(c);
 vm.runInContext(j.slice(j.indexOf('async function call('),j.indexOf('function node('))+
                 j.slice(j.indexOf('function syncNotice('),j.indexOf('async function refreshRetained('))+
                 j.slice(j.indexOf('async function refresh(){'),j.indexOf('async function run(fn)')),c);
 let n=0;
 c.fetch=async()=>{n++;throw new TypeError('Failed to fetch')};
 await c.refresh();
 assert(!ui['torrent-sync-note'].hidden && ui['torrent-sync-note'].textContent.includes('Nova consulta'));
 await assert.rejects(c.call('action',{method:'POST'}),/sem confirmação/);
 assert.equal(n,2);
 c.fetch=async()=>({ok:true,status:200,json:async()=>({torrents:[],resource_limits:{}})});
 await c.refresh();
 assert(ui['torrent-sync-note'].hidden && c.status.dataset.state==='online');
 c.fetch=async()=>({status:401});
 await assert.rejects(c.call('torrents'),/expirada/);
 assert.equal(c.redirect,'/login');
 console.log('OK RC1 desconexao, comando sem repeticao, recuperacao e sessao expirada');
})().catch(e=>{console.error(e);process.exitCode=1});
const finalCtx={};
vm.createContext(finalCtx);
vm.runInContext(j.match(/function preparing\(t\)\{[^}]+\}/)[0]+j.slice(j.indexOf('function livePriority('),j.indexOf('async function showTab(')),finalCtx);
for(const status of [0,1,2,3,4,5,6]) assert.equal(finalCtx.livePriority({status}),status>=3);
for(const flag of ['reuse_pending','seed_only','restart_seed']) assert(!finalCtx.livePriority({status:4,[flag]:true}));
assert(!finalCtx.livePriority({status:4,preparation:{state:'preparing'}}));
(async()=>{
 const make=(tag,text)=>({tag,text,children:[],setAttribute(){},append(...xs){this.children.push(...xs)},prepend(x){this.children.unshift(x)},replaceChildren(){this.children=[]}});
 const row={hash_string:'abc',status:4};
 let sent;
 const t={activeDetail:'abc',detailGeneration:0,detailTab:'',document:{getElementById:()=>make('div')},button:make,node:make,line:make,
   content:make('div'),call:async()=>({data:[{index:7,name:'ep8',wanted:true,priority:0,bytes_completed:7,length:65}]}),
   rows:[row],editFile:(...x)=>{sent=x},formatBytes:String};
 vm.createContext(t);
 vm.runInContext(j.match(/function preparing\(t\)\{[^}]+\}/)[0]+j.slice(j.indexOf('function livePriority('),j.indexOf('async function editFile(')),t);
 for(const status of [4,2,0]){
   row.status=status;t.content=make('div');
   await t.showTab('files');
   const [check,priority]=t.content.children.at(-1).children;
   assert.equal(check.disabled,status!==0);
   assert.equal(priority.disabled,status===2);
   if(status===4){priority.value='high';priority.onchange();assert.deepStrictEqual(sent,['abc',7,'high']);}
 }
 console.log('OK 1.0 aba Arquivos durante download, verificacao e pausa');
})().catch(e=>{console.error(e);process.exitCode=1});
