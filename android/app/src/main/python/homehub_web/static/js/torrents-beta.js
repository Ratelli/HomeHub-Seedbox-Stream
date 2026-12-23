(() => {
'use strict';
const list=document.getElementById('torrent-list'), msg=document.getElementById('torrent-action-message'), form=document.getElementById('torrent-add-form');
const csrf=document.querySelector('meta[name="csrf-token"]')?.content;
let busy=false, refreshing=false;
let rows=[], selected=new Set(), activeDetail=null, detailTab="general", detailGeneration=0;
let globalLimits=null;
const destination=document.getElementById('torrent-add-root');
async function loadDestinations(){
 try{const r=await call('destinations');const previous=destination.value;destination.replaceChildren();
 for(const d of r.destinations){const o=node('option',d.name+(d.test_only?' ('+d.id.replace('torrents-external-','')+')':'')+(d.available?'':' — indisponível'));o.value=d.id;o.disabled=!d.available;destination.append(o);}
 if([...destination.options].some(o=>o.value===previous&&!o.disabled))destination.value=previous;
 if(previous&&!([...destination.options].some(o=>o.value===previous&&!o.disabled)))destination.selectedIndex=-1;else if(destination.selectedIndex<0||destination.selectedOptions[0]?.disabled)destination.selectedIndex=-1;
 }catch(e){destination.replaceChildren(node('option','Destinos indisponíveis'));destination.options[0].value='';msg.textContent=e.message;}
}
const status=document.getElementById('torrent-server-status'), detail=document.getElementById('torrent-diagnostics');
const statuses=['Parado','Fila de verificação','Verificando','Fila de download','Baixando','Fila de envio','Enviando'];
async function call(path,options={}) {
 const readOnly=(options.method||'GET').toUpperCase()==='GET';
 let response;
 try {
   response=await fetch('/api/transmission/'+path,{
     credentials:'same-origin',...(readOnly?{cache:'no-store',signal:AbortSignal.timeout(20000)}:{}),...options
   });
 } catch(error) {
   if(error.name==='AbortError')throw error;
   throw new Error(readOnly?'Sem resposta do servidor.':'Operação sem confirmação. Confira o estado antes de repetir.');
 }
 if(response.status===401){window.location.replace('/login');throw new Error('Sessão expirada.');}
 const result=await response.json();
 if (!response.ok) throw new Error((result.message||'Erro HTTP '+response.status)+(result.diagnostic_type?' ['+result.diagnostic_type+']':''));
 return result;
}
function node(tag,text){const n=document.createElement(tag);n.textContent=text;return n;}
const retained=document.getElementById('torrent-retained');
async function deleteData(h,name){
 const headers={'Content-Type':'application/json','X-CSRF-Token':csrf};
 const p=await call('delete/prepare',{method:'POST',headers,body:JSON.stringify({hash:h})});
 const preview=p.files.slice(0,8).join('\n')+(p.files.length>8?'\n...':'');
 if(!confirm('EXCLUSÃO DEFINITIVA — sem quarentena\n'+name+'\n'+(p.root_id==='torrents'?'Interno':'MicroSD')+'\n'+p.file_count+' arquivo(s), '+(p.bytes/1048576).toFixed(2)+' MiB lógicos\n'+preview+'\nConfirma excluir somente estes dados?'))return;
 const r=await call('delete/execute',{method:'POST',headers,body:JSON.stringify({hash:h,token:p.token})});msg.textContent=r.message;
}
function deleteButton(h,name,disabled=false){const b=node('button','Excluir com dados');b.type='button';b.className='hh-torrent-button hh-torrent-danger';b.disabled=disabled;b.onclick=()=>run(()=>deleteData(h,name));return b;}
// Retained re-registration: exact original hash and root, with a fresh preview.
const reuseInput=node('input','');reuseInput.type='file';reuseInput.accept='.torrent,application/x-bittorrent';reuseInput.hidden=true;document.body.append(reuseInput);
let reuseTarget=null;
function chooseRetained(r){if(busy||adding)return;reuseTarget={hash:r.hash,root_id:r.root_id,name:r.name};reuseInput.value='';reuseInput.click();}
reuseInput.addEventListener('change',()=>{const target=reuseTarget,f=reuseInput.files[0];reuseTarget=null;reuseInput.value='';if(!target||!f||busy||adding)return;run(async()=>{
 if(f.size<1||f.size>2097152)throw new Error('Arquivo .torrent inválido ou maior que 2 MiB');
 const headers={'Content-Type':'application/octet-stream','X-CSRF-Token':csrf};const root=encodeURIComponent(target.root_id);
 const result=await call('reuse/preview?root='+root+'&mode=retained',{method:'POST',headers,body:f});const p=result.preview;
 if(result.success!==true||result.hash!==target.hash||result.root_id!==target.root_id||result.mode!=='retained'||!p||p.can_start!==false||p.read_only!==true||!Number.isInteger(p.present_files)||p.present_files<1||!Number.isFinite(p.logical_bytes_present)||!Number.isInteger(p.file_count))throw new Error('Metainfo ou vínculo não corresponde aos dados preservados');
 if(!confirm('Reaproveitar '+target.name+'?\n'+p.present_files+' de '+p.file_count+' arquivos presentes ('+formatBytes(p.logical_bytes_present)+').\nTamanho não comprova integridade. O Transmission verificará as peças e poderá ajustar o sufixo .part dentro da pasta gerenciada. Nenhum download será autorizado nesta etapa.'))return;
 const registered=await call('reuse/retained/register?root='+root+'&hash='+encodeURIComponent(target.hash)+'&confirm=yes',{method:'POST',headers,body:f});
 if(registered.success!==true||registered.hash!==target.hash||registered.reuse_pending!==true||registered.can_start!==false)throw new Error('Cadastro não confirmado; consulte o inventário antes de repetir.');
 msg.textContent=registered.message;
 });});
function appendVerification(card,t){
 if(t.status!==2){
   if(t.status===1&&!t.restart_seed){
     const p=node('p','Na fila de verificação do Transmission.');p.className='torrent-warning';card.append(p);return;
   }
   if(t.restart_seed || t.restart_blocked || (t.reuse_pending&&!t.seed_confirmed)){
     const p=node('p',reuseMessage(t));p.className='torrent-warning';card.append(p);
   }
   return;
 }
 const valid=n=>Number.isFinite(n)&&n>=0&&n<=1;
 const reported=t.reuse?.verification_progress;
 const fraction=valid(reported)?reported:t.recheck_progress;
 const p=node('p','Transmission verificando as peças…');
 p.className='torrent-warning';
 card.append(p);
 if(!valid(fraction))return;
 const percent=Math.min(99.9,Math.round(fraction*1000)/10).toLocaleString('pt-BR',{minimumFractionDigits:1,maximumFractionDigits:1})+'%';
 p.append(node('strong',' '+percent));
 if(t.restart_seed)p.append(document.createTextNode(t.restart_wanted?' · Retomada automática':' · Permanecerá pausado'));
 const reasons={
   no_receipt:'Sem registro de verificação reutilizável',
   unchecked:'O Transmission encontrou dados ainda não conferidos',
   native_state:'O Transmission não confirmou o estado anterior',
   metadata_changed:'Os metadados dos arquivos ou do armazenamento mudaram',
   snapshot_failed:'Não foi possível validar os metadados locais',
   state_changed:'A retomada direta não pôde ser confirmada'
 };
 if(t.restart_seed && Object.prototype.hasOwnProperty.call(reasons,t.restart_reason))p.append(document.createTextNode(' · '+reasons[t.restart_reason]));
 const meter=node('progress','');meter.max=1;meter.value=fraction;
 meter.style.cssText='display:block;width:100%;height:10px;margin-top:5px;accent-color:var(--blue)';
 meter.setAttribute('aria-label','Verificação do Transmission');
 meter.setAttribute('aria-valuetext',percent);
 card.append(meter);
}
function reuseMessage(t){
 if(t.restart_blocked)return 'Verificação automática não confirmada. Confira o disco e use Verificar integridade.';
 if(t.checking_receipt)return 'Na fila de retomada · Conferência de metadados pendente.';
 if(t.restart_seed){
   const stage=t.restart_seed==='waiting'?'Na fila de retomada · posição '+t.restart_position:'Conferindo integridade';
   return stage+(t.restart_wanted?' · Retomada automática após a conferência.':' · Permanecerá pausado.');
 }
 if(t.seed_only){
   if(t.reuse_challenge)return 'Transmission confirmou 100% dos dados. Clique em Retomar para iniciar o seed.';
   if(t.status===1)return 'Na fila de verificação do Transmission.';
   if(t.reuse?.native_verification==='completed'&&t.left_until_done>0)return 'Conteúdo divergente. Seed bloqueado. Confira os arquivos antes de verificar novamente.';
   if(t.reuse?.native_verification==='io_error')return 'Erro de leitura. Confira o disco e verifique novamente.';
   if(t.status===0)return 'Seed bloqueado. Clique em Verificar integridade e aguarde a confirmação de 100%.';
   return 'Estado de seed não confirmado. Pause e verifique os dados.';
 }
if(t.reuse_challenge)return 'Verificação concluída. Clique em Retomar para confirmar o uso dos dados e baixar eventuais partes restantes.';const r=t.reuse||{};if(r.state==='queued')return 'Reaproveitamento: aguardando verificação; início bloqueado.';if(r.state==='verifying')return 'Verificando peças: '+(100*r.verification_progress).toLocaleString('pt-BR',{maximumFractionDigits:1})+'%. Início bloqueado.';if(r.native_verification==='completed')return 'Última verificação nativa concluída: '+formatBytes(r.reported_valid_bytes)+' válidos; '+formatBytes(r.reported_remaining_bytes)+' restantes. Para retomar, clique em Verificar. É necessário ter peças válidas.';if(r.native_verification==='aborted')return 'Verificação interrompida. Início bloqueado.';if(r.native_verification==='io_error')return 'Erro de leitura durante a verificação. Início bloqueado.';if(r.native_verification==='finalizing')return 'Finalizando verificação nativa. Início bloqueado.';if(r.state==='error'||r.state==='unexpected_active'||r.state==='unavailable'||!r.state)return 'Reaproveitamento: estado não confirmado. Início bloqueado.';return 'Transmission informa '+formatBytes(r.reported_valid_bytes)+' válidos; '+formatBytes(r.reported_remaining_bytes)+' restantes. Conclusão ainda não comprovada. Início bloqueado.';}
function syncNotice(text=''){
 const note=document.getElementById('torrent-sync-note');
 note.textContent=text;
 note.hidden=!text;
}
async function refreshRetained(){try{const data=await call('retained');if(busy)return;retained.replaceChildren();document.getElementById('hh20-retained-card').hidden=!data.retained.length;for(const r of data.retained){const a=node('article','');a.className='inner-card';a.append(node('p',r.name+' — '+(r.root_id==='torrents'?'Interno':'Externo')),button('Reaproveitar dados',()=>chooseRetained(r)),deleteButton(r.hash,r.name));retained.append(a);}}catch(e){document.getElementById('hh20-retained-card').hidden=true;retained.replaceChildren();syncNotice('Dados preservados indisponíveis. A consulta será repetida.');}}
async function refresh(){
 if(busy||refreshing)return;
 refreshing=true;
 try{
  const data=await call('torrents');
  if(busy)return;
  syncNotice();
  status.textContent='Transmission online';status.dataset.state='online';
  document.getElementById('torrent-service-version').textContent='Versão '+data.version+' | Porta '+data.peer_port;
  rows=data.torrents;
  globalLimits=data.resource_limits;
  el("torrent-global-hint").textContent="Pause antes de verificar ou remover. Limites globais: "+bothLimits(globalLimits)+", "+globalLimits.peer_limit_global+" peers, "+globalLimits.peer_limit_per_torrent+" por torrent.";
  selected=new Set([...selected].filter(h=>rows.some(t=>t.hash_string===h)));
  renderRows();
  await refreshStats();
  await refreshRetained();
 }catch(e){status.textContent='Consulta indisponível';status.dataset.state='unavailable';globalLimits=null;el('torrent-global-hint').textContent='Limites globais: consulta indisponível.';syncNotice(e.message+' A lista pode estar desatualizada. Nova consulta automática.');renderRows();}finally{refreshing=false;}
}
async function run(fn){if(busy)return;busy=true;try{await fn();}catch(e){msg.textContent=e.message;}finally{busy=false;await refresh();}}
const el=id=>document.getElementById(id);
const addDialog=el('torrent-add-dialog'), addMsg=el('torrent-add-message'), addSubmit=el('torrent-add-submit');
let adding=false, addMode='file', magnetJob=null, cancelPending=false;
let preview=null, previewFile=null, previewRoot=null, wantedFiles=new Set();
const magnetInput=el('torrent-add-magnet');
const selectionPanel=el('torrent-add-selection');
function clearPreview(){preview=null;previewFile=null;previewRoot=null;wantedFiles.clear();magnetJob=null;selectionPanel.hidden=true;el('torrent-add-files').replaceChildren();}
function selectionSummary(){if(!preview)return;const all=el('torrent-add-select-all');all.checked=wantedFiles.size===preview.files.length;all.indeterminate=wantedFiles.size>0&&!all.checked;el('torrent-add-selected-summary').textContent=wantedFiles.size+' de '+preview.files.length+' arquivos — '+formatBytes(preview.files.filter(f=>wantedFiles.has(f.index)).reduce((sum,f)=>sum+f.length,0))+' selecionados';updateAdd();}
function renderPreview(data){if(!data||!Array.isArray(data.files)||!data.files.length)throw new Error('Lista de arquivos inválida');preview=data;wantedFiles=new Set(data.files.map(f=>f.index));selectionPanel.hidden=false;const list=el('torrent-add-files');list.replaceChildren();for(const f of data.files){const label=node('label','');label.className='hh-add-file-choice';const cb=node('input','');cb.type='checkbox';cb.checked=true;cb.dataset.index=String(f.index);const name=node('span',f.name);name.className='hh-add-file-name';const size=node('span',formatBytes(f.length));size.className='hh-add-file-size';cb.onchange=()=>{if(cb.checked)wantedFiles.add(f.index);else wantedFiles.delete(f.index);selectionSummary();};label.append(cb,name,size);list.append(label);}selectionSummary();}
el('torrent-add-select-all').onchange=()=>{if(!preview||adding)return;const checked=el('torrent-add-select-all').checked;wantedFiles=new Set(checked?preview.files.map(f=>f.index):[]);for(const c of el('torrent-add-files').querySelectorAll('input'))c.checked=checked;selectionSummary();};
function chooseAddMode(mode){if(adding||preview)return;addMode=mode;for(const m of ['file','magnet']){const tab=el('torrent-add-tab-'+m);tab.classList.toggle('active',mode===m);tab.setAttribute('aria-pressed',String(mode===m));el('torrent-add-'+m+'-panel').hidden=mode!==m;}updateAdd();}
function updateAdd(){const f=el('torrent-add-file').files[0];const inputOK=addMode==='file'?!!f&&f.size>0&&f.size<=2097152:/^magnet:\?/i.test(magnetInput.value.trim())&&magnetInput.value.length<=16384;addSubmit.disabled=adding||(!preview&&!!magnetJob)||!inputOK||!destination.value||!!destination.selectedOptions[0]?.disabled||(!!preview&&!wantedFiles.size);addSubmit.textContent=preview?'Adicionar selecionados':'Consultar arquivos';el('torrent-add-root-info').textContent=destination.value==='torrents'?'Armazenamento interno.':destination.value?'MicroSD: área de testes exclusiva do APK. Não use arquivos pessoais.':'Selecione um destino disponível.';for(const id of ['torrent-add-tab-file','torrent-add-tab-magnet','torrent-add-file','torrent-add-magnet'])el(id).disabled=adding||!!preview;destination.disabled=adding||!!preview;for(const c of selectionPanel.querySelectorAll('input'))c.disabled=adding;}
el('torrent-add-tab-file').onclick=()=>chooseAddMode('file');el('torrent-add-tab-magnet').onclick=()=>chooseAddMode('magnet');
el('torrent-add-open').onclick=async()=>{if(busy||adding)return;clearPreview();addMsg.textContent='';el('torrent-add-file').value='';magnetInput.value='';chooseAddMode('file');destination.disabled=true;addDialog.showModal();await loadDestinations();updateAdd();};
async function cancelAdd(){if(cancelPending)return;if(adding&&!magnetJob)return;cancelPending=true;try{if(magnetJob){const r=await post('magnet/cancel',{token:magnetJob});addMsg.textContent=r.job.message;}if(!adding){clearPreview();addDialog.close();}}catch(e){addMsg.textContent=e.message;}finally{cancelPending=false;updateAdd();}}
for(const id of ['torrent-add-close','torrent-add-cancel'])el(id).onclick=cancelAdd;
addDialog.addEventListener('cancel',e=>{e.preventDefault();cancelAdd();});
el('torrent-add-file').onchange=updateAdd;magnetInput.oninput=updateAdd;destination.onchange=updateAdd;
function encodeSelection(indices,count){const bits=new Uint8Array(Math.ceil(count/8));for(const i of indices){if(!Number.isInteger(i)||i<0||i>=count)throw new Error('Indice invalido');bits[i>>3]|=1<<(i&7);}return Array.from(bits,b=>b.toString(16).padStart(2,'0')).join('');}
form.addEventListener('submit',async e=>{e.preventDefault();if(adding||busy||addSubmit.disabled)return;adding=true;const fileMode=addMode==='file';const confirming=!!preview;if(confirming)busy=true;updateAdd();try{const root=destination.value;if(!root||destination.selectedOptions[0]?.disabled)throw new Error('Selecione um destino autorizado');if(confirming){if(root!==previewRoot)throw new Error('Destino alterado; consulte os arquivos novamente');const selected=[...wantedFiles].sort((a,b)=>a-b);let r;if(fileMode){if(!previewFile)throw new Error('Arquivo alterado');r=await call('add/file?root='+encodeURIComponent(root)+'&hash='+encodeURIComponent(preview.hash)+'&selected_bits='+encodeSelection(selected,preview.files.length),{method:'POST',headers:{'Content-Type':'application/octet-stream','X-CSRF-Token':csrf},body:previewFile});}else{r=await post('magnet/confirm',{token:magnetJob,selected});}msg.textContent=r.message;clearPreview();addDialog.close();}else if(fileMode){const f=el('torrent-add-file').files[0];const r=await call('add/preview?root='+encodeURIComponent(root),{method:'POST',headers:{'Content-Type':'application/octet-stream','X-CSRF-Token':csrf},body:f});previewFile=f;previewRoot=root;renderPreview(r.preview);addMsg.textContent='Selecione os arquivos antes de adicionar.';}else{const started=await post('add/magnet',{magnet:magnetInput.value.trim(),root});magnetJob=started.job.token;let j=started.job;let failures=0;while(['searching','cancelling','registering'].includes(j.state)){addMsg.textContent=j.message+' — '+Math.round(j.progress*100)+'%';await new Promise(resolve=>setTimeout(resolve,1000));try{j=(await call('magnet/'+encodeURIComponent(magnetJob))).job;failures=0;}catch(err){if(++failures>=5)throw new Error('Consulta da busca indisponível; cancele antes de repetir.');}}if(j.state==='ready'){previewRoot=root;renderPreview(j.preview);addMsg.textContent='Metadados validados. Selecione os arquivos.';}else{addMsg.textContent=j.message;clearPreview();}}}catch(e){addMsg.textContent=e.message;if(confirming){const pending=magnetJob;clearPreview();if(pending){try{await post('magnet/cancel',{token:pending});}catch(_){magnetJob=pending;}}addMsg.textContent+=' — consulte o inventário antes de repetir.';}}finally{adding=false;if(confirming)busy=false;updateAdd();await refresh();}});
document.getElementById('torrent-refresh').onclick=()=>{loadDestinations();refresh();};
document.getElementById('torrent-runtime').onclick=async()=>{document.getElementById('hh-service-panel').open=true;document.getElementById('hh-diagnostic-panel').open=true;detail.textContent='Consultando serviço...';try{detail.textContent=JSON.stringify(await call('runtime-diagnostics'),null,2);}catch(e){detail.textContent=e.message;}};
function formatBytes(n){if(!Number.isFinite(n)||n<0)return '—';if(n>=1e9)return (n/1e9).toFixed(2)+' GB';if(n>=1e6)return (n/1e6).toFixed(1)+' MB';return (n/1000).toFixed(1)+' kB';}
function speed(n){return Number.isFinite(n)?(n/1000000).toFixed(2)+' MB/s':'—';}
function duration(n){if(!Number.isFinite(n)||n<0)return '—';n=Math.floor(n);return Math.floor(n/86400)+'d '+Math.floor(n%86400/3600)+'h '+Math.floor(n%3600/60)+'m '+n%60+'s';}
function post(path,data){return call(path,{method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':csrf},body:JSON.stringify(data)});}
function button(label,fn,disabled=false){const b=node('button',label);b.type='button';b.className='hh-torrent-button';b.disabled=disabled;b.onclick=fn;return b;}
const individualTorrentIcons = {
    pause: '<path d="M8 5v14M16 5v14"/>',

    resume: '<path d="m8 5 12 7-12 7z"/>',

    verify: '<path d="m12 22 7-4V5l-7-3-7 3v13z"/>' +
            '<path d="m9 12 2 2 4-4"/>',

    remove: '<path d="M3 6h18M8 6V4h8v2"/>' +
            '<path d="m5 6 1 14h12l1-14"/>' +
            '<path d="M10 10v6m4-6v6"/>',

    details: '<circle cx="12" cy="12" r="10"/>' +
             '<path d="M12 11v6M12 7h.01"/>'
};


const individualTorrentLabels = {
    pause: "Pausar",
    resume: "Retomar",
    verify: "Verificar integridade",
    remove: "Remover",
    details: "Detalhes"
};


function numberRows(){return [...rows].sort((a,b)=>a.id-b.id).map((t,i)=>({...t,display_number:i+1}));}
function compare(a,b,desc){const ka=Number.isFinite(a)&&a>=0,kb=Number.isFinite(b)&&b>=0;if(ka!==kb)return ka?-1:1;if(!ka)return 0;return desc?b-a:a-b;}
function visibleRows(){const q=el('torrent-search').value.toLocaleLowerCase('pt-BR').trim(),type=el('torrent-search-type').value,f=el('torrent-filter').value,sort=el('torrent-sort').value;const state={stopped:[0],seeding:[6],downloading:[4],verifying:[2],queued:[1,3,5]};const out=numberRows().filter(t=>(!q||(type==='id'?String(t.display_number)===q:String(t.name).toLocaleLowerCase('pt-BR').includes(q)))&&(f==='all'||(f==='preparing'?preparing(t):f==='completed'?Number(t.percent_done)>=1:f==='active'?(preparing(t)||[1,2,3,4,5,6].includes(Number(t.status))):f==='error'?(Number(t.error)>0||t.preparation?.state==='failed'):(f==='stopped'?!preparing(t)&&Number(t.status)===0:state[f]?.includes(Number(t.status))))));return out.sort((a,b)=>{const [key,dir]=sort.split('-'),desc=dir==='desc';if(key==='name')return (desc?-1:1)*a.name.localeCompare(b.name,'pt-BR')||a.id-b.id;const field={id:'id',upload:'rate_upload',download:'rate_download',uploaded:'uploaded_ever',seeds:'seed_count',progress:'percent_done'}[key]||'id';return compare(a[field],b[field],desc)||a.id-b.id;});}
function preparing(t){return ['preparing','cancelling'].includes(t.preparation?.state);}
function paused(t){return !t.restart_seed&&t.status===0&&!preparing(t);}
function canResumeSelected(t){
 return paused(t)&&(!t.reuse_pending||(t.seed_only===true&&!!t.reuse_challenge));
}
function selectionStatus(){const v=visibleRows(),s=v.filter(t=>selected.has(t.hash_string)),all=el('torrent-select-all'),locked=busy||status.dataset.state!=='online';all.checked=v.length>0&&s.length===v.length;all.indeterminate=s.length>0&&!all.checked;all.disabled=locked||!v.length;el('torrent-selected-count').textContent=s.length+' selecionado(s)';el('torrent-pause').disabled=locked||!s.some(t=>!paused(t));el('torrent-resume').disabled=locked||!s.some(canResumeSelected);el('torrent-verify').disabled=locked||!s.some(t=>paused(t));el('torrent-remove-open').disabled=locked||s.length!==1||!paused(s[0]);el('torrent-clear-selection').disabled=locked||!selected.size;el('torrent-add-open').disabled=locked;el('tr-statistics-reset').disabled=locked;el('torrent-list-count').textContent=v.length+' de '+rows.length+' torrent(s)';}
function metric(label,value,color=''){const d=node('div','');d.className='torrent-metric';const val=node('strong',String(value??'--'));if(color)val.classList.add(color);d.append(node('span',label),val);return d;}
function speedAlpha(n){return Number.isFinite(n)?(n>=1e6?(n/1e6).toLocaleString('pt-BR',{maximumFractionDigits:2})+' MB/s':(n/1000).toLocaleString('pt-BR',{maximumFractionDigits:1})+' kB/s'):'--';}
function gb(n){
 if(!Number.isFinite(n)||n<0)return '--';
 const i=n>=1e9?3:n>=1e6?2:n>=1000?1:0;
 return (n/1000**i).toLocaleString('pt-BR',{maximumFractionDigits:2})+' '+['B','kB','MB','GB'][i];}
async function command(t,action){
 if(action==='resume'&&t.reuse_pending){
  if(!t.reuse_challenge||!confirm(t.seed_only?'Iniciar seed de '+t.name+' e retomar após reiniciar, se a verificação for aprovada?':'Retomar '+t.name+'? Partes ausentes ou inválidas poderão ser baixadas e o envio poderá começar.'))return;
  action='resume_verified_'+t.reuse_challenge;
 }
 const r=await post('action',{hash:t.hash_string,action});msg.textContent=r.message;}
function iconAction(action,t,fn,disabled){const b=node('button','');b.type='button';b.className='torrent-individual-button'+(action==='remove'?' torrent-individual-danger':'');b.title=individualTorrentLabels[action];b.setAttribute('aria-label',b.title+': '+t.name);b.dataset.torrentAction=action;b.innerHTML='<svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'+individualTorrentIcons[action]+'</svg>';b.disabled=disabled;b.onclick=fn;return b;}
function renderRows(){list.replaceChildren();const visible=visibleRows();const visibleHashes=new Set(visible.map(t=>t.hash_string));selected=new Set([...selected].filter(h=>visibleHashes.has(h)));const locked=busy||status.dataset.state!=='online';if(!visible.length){const p=node('p','Nenhum torrent encontrado.');p.className='torrent-empty';list.append(p);}for(const t of visible){const card=node('article','');card.className='torrent-item'+(selected.has(t.hash_string)?' torrent-item-selected':'');const header=node('div','');header.className='torrent-header';const selection=node('input','');selection.type='checkbox';selection.className='torrent-select-checkbox';selection.setAttribute('aria-label','Selecionar '+t.name);selection.checked=selected.has(t.hash_string);selection.disabled=locked;selection.onchange=()=>{if(selection.checked)selected.add(t.hash_string);else selected.delete(t.hash_string);card.classList.toggle('torrent-item-selected',selection.checked);selectionStatus();};const heading=node('div','');heading.className='torrent-heading';const name=node('div',t.name);name.className='torrent-name';heading.append(name,node('p','ID '+t.display_number+' | '+gb(t.total_size)+' | '+(t.root_id==='torrents'?'Armazenamento interno':'Armazenamento externo')));const controls=node('div','');controls.className='torrent-header-controls';const actions=node('div','');actions.className='torrent-individual-actions';const primary=paused(t)?'resume':'pause';actions.append(iconAction(primary,t,()=>run(()=>command(t,primary)),locked||(primary==='resume'&&!!t.reuse_pending&&!t.reuse_challenge)),iconAction('verify',t,()=>run(()=>command(t,'verify')),locked||!paused(t)),iconAction('remove',t,()=>openRemove(t),locked||!paused(t)),iconAction('details',t,()=>openDetails(t),locked));const label=node('span',t.restart_seed==='waiting'?'Na fila':preparing(t)?(t.preparation.state==='cancelling'?'Cancelando preparação':'Preparando armazenamento'):(statuses[t.status]||'Desconhecido'));label.className='torrent-status';const color=({1:'text-yellow',2:'text-yellow',3:'text-yellow',4:'text-blue',5:'text-yellow',6:'text-green'})[t.status];if(color)label.classList.add(color);controls.append(actions,label);header.append(selection,heading,controls);const pct=Math.max(0,Math.min(100,100*(Number(t.percent_done)||0)));const progressLabel=node('div','');progressLabel.className='torrent-progress-label';progressLabel.append(node('span','Progresso'),node('strong',pct.toLocaleString('pt-BR',{maximumFractionDigits:2})+' %'));const progress=node('div','');progress.className='progress';const fill=node('div','');fill.className='progress-fill'+(pct>=100?' green':'');fill.style.width=pct+'%';progress.append(fill);progress.setAttribute('role','progressbar');progress.setAttribute('aria-valuenow',pct);progress.setAttribute('aria-valuemin','0');progress.setAttribute('aria-valuemax','100');const metrics=node('div','');metrics.className='torrent-metrics';const seeds=metric('Seeds',t.seed_count);seeds.title='Maior quantidade informada pelos trackers; pode estar desatualizada.';metrics.append(metric('Upload',speedAlpha(t.rate_upload),'text-green'),metric('Download',speedAlpha(t.rate_download),'text-blue'),metric('Ratio',Number.isFinite(t.upload_ratio)&&t.upload_ratio>=0?t.upload_ratio.toLocaleString('pt-BR',{maximumFractionDigits:3}):'--'),metric('Total enviado',gb(t.uploaded_ever)),metric('Total recebido',gb(t.downloaded_ever)),seeds,metric('Peers conectados',t.peers_connected),metric('Peers recebendo',t.peers_getting_from_us),metric('Tempo de seeding',duration(t.seconds_seeding)));heading.append(controls);const top=node("div", "");top.className="hh20-torrent-row";const dataColumn=node("div", "");dataColumn.className="hh201-torrent-data";dataColumn.append(metrics,progressLabel,progress);top.append(header,dataColumn);card.append(top);appendVerification(card,t);if(preparing(t)){const p=node('p','Preparação: '+formatBytes(t.preparation.bytes)+' / '+formatBytes(t.preparation.total)+(Number.isInteger(t.preparation.skipped_count)&&t.preparation.skipped_count>0?' ('+t.preparation.skipped_count+' arquivo(s) dispensado(s))':'')+' — '+(t.preparation.state==='cancelling'?'aguardando encerramento':'download começa automaticamente'));p.className='torrent-warning';card.append(p);}else if(t.preparation?.state==='failed'){const p=node('p','Preparação interrompida; dados preservados. Consulte o diagnóstico e retome para tentar novamente.');p.className='torrent-warning';card.append(p);}if(t.error){const p=node('p','Erro no torrent; consulte Trackers em Detalhes.');p.className='torrent-warning';card.append(p);}list.append(card);}selectionStatus();}
const statIds={upload:'tr-upload-speed',download:'tr-download-speed',uploaded:'tr-uploaded',downloaded:'tr-downloaded',ratio:'tr-ratio',total:'tr-total',active:'tr-active',paused:'tr-paused',seconds:'tr-uptime',
 session_uploaded:'tr-session-uploaded',session_downloaded:'tr-session-downloaded'};
async function refreshStats(){try{const d=await call('statistics');for(const [k,id] of Object.entries(statIds))el(id).textContent=['upload','download'].includes(k)?speedAlpha(d[k]):['uploaded','downloaded','session_uploaded','session_downloaded'].includes(k)?gb(d[k]):k==='ratio'?(d[k]===null?'--':d[k].toLocaleString('pt-BR',{maximumFractionDigits:2})):k==='seconds'?duration(d[k]):String(d[k]);el('tr-statistics-reference').textContent=d.baseline?(Number.isFinite(d.reset_at)&&d.reset_at>0?'Contagem desde '+new Date(d.reset_at*1000).toLocaleString('pt-BR'):'Contagem desde a última redefinição (data não registrada)'):'Contagem acumulada desde o início';el('tr-last-update').textContent=new Date().toLocaleString('pt-BR');}catch(e){for(const id of Object.values(statIds))el(id).textContent='--';el('tr-statistics-reference').textContent='Estatísticas indisponíveis';}}
for(const id of ['torrent-search','torrent-filter','torrent-sort','torrent-search-type'])el(id).addEventListener(id==='torrent-search'?'input':'change',()=>{if(id==='torrent-search-type'){el('torrent-search').value='';el('torrent-search').inputMode=el(id).value==='id'?'numeric':'text';}el('torrent-search').placeholder=el('torrent-search-type').value==='id'?'Pesquisar pelo ID...':'Pesquisar pelo nome...';if(id==='torrent-sort'||id==='torrent-filter'){try{localStorage.setItem('homehub.beta.torrents.'+id,el(id).value);}catch{}}renderRows();});
el('torrent-select-all').onchange=e=>{for(const t of visibleRows()){if(e.target.checked)selected.add(t.hash_string);else selected.delete(t.hash_string);}renderRows();};el('torrent-clear-selection').onclick=()=>{selected.clear();renderRows();};
async function bulk(action){
 if(action==='resume'){
  const chosen=visibleRows().filter(t=>selected.has(t.hash_string));
  const eligible=chosen.filter(canResumeSelected);
  const seeds=eligible.filter(t=>t.reuse_pending).length;
  const normal=eligible.length-seeds;
  const ignored=chosen.length-eligible.length;
  if(!eligible.length)return;
  const summary=['Retomar '+eligible.length+' de '+chosen.length+' selecionado(s)?'];
  if(seeds)summary.push('Seeds verificados: '+seeds+'. Após reiniciar, os seeds ativos serão verificados e retomados se estiverem íntegros.');
  if(normal)summary.push('Torrents comuns: '+normal+'. Podem iniciar downloads.');
  if(ignored)summary.push('Ignorados por estarem ativos ou sem autorização: '+ignored+'.');
  if(!confirm(summary.join('\n')))return;
  await run(async()=>{
   let ok=0;
   for(const t of eligible){
    try{
     await command(t,t.reuse_pending?'resume_verified_'+t.reuse_challenge:'resume');
     ok++;
    }catch(e){
     msg.textContent=ok+'/'+eligible.length+' retomadas solicitadas. Interrompido em '+t.name+'. '+e.message;
     return;
    }
   }
   msg.textContent=ok+'/'+eligible.length+' retomadas solicitadas. Ignorados: '+ignored+'.';
  });
  return;
 }
const targets=visibleRows().filter(t=>selected.has(t.hash_string)&&(action==='pause'?!paused(t):paused(t)));if(!targets.length)return;if(!confirm('Executar '+action+' em '+targets.length+' torrent(s)?'))return;await run(async()=>{let ok=0;for(const t of targets){try{await command(t,action);ok++;}catch(e){msg.textContent=ok+'/'+targets.length+' concluídos. Operação interrompida: '+e.message;return;}}msg.textContent=ok+'/'+targets.length+' comandos enviados.';});}
el('torrent-pause').onclick=()=>bulk('pause');el('torrent-resume').onclick=()=>bulk('resume');el('torrent-verify').onclick=()=>bulk('verify');el('tr-statistics-reset').onclick=()=>{if(confirm('Zerar somente os totais acumulados e ratio desta página?'))run(async()=>{await post('statistics/reset',{confirm:true});msg.textContent='Referência redefinida.';});};
// Alpha removal dialog, using the existing two-stage, token-protected Beta deletion API.
const removeDialog=el('torrent-remove-dialog');let removeTarget=null,removePlan=null,removing=false;
function syncRemove(){
 const del=el('torrent-remove-delete').checked;
 const extra=del&&removePlan?.imported===true;
 el('import-confirm-box').hidden=!extra;
 el('import-confirm').disabled=removing||!extra;
 if(!extra)el('import-confirm').checked=false;
 el('torrent-remove-details').hidden=!del;el('torrent-remove-summary').hidden=!removePlan;el('torrent-remove-submit').disabled=removing||!el('torrent-remove-confirm').checked||(del&&!removePlan)||(extra&&!el('import-confirm').checked);el('torrent-remove-prepare').disabled=removing;for(const id of ['torrent-remove-keep','torrent-remove-delete','torrent-remove-confirm'])el(id).disabled=removing;}
function openRemove(t){if(busy||!paused(t))return;removeTarget=t;removePlan=null;el('torrent-remove-name').textContent=t.name;el('torrent-remove-info').textContent=t.root_id==='torrents'?'Armazenamento interno':'Armazenamento externo';el('torrent-remove-keep').checked=true;el('torrent-remove-confirm').checked=false;el('torrent-remove-message').textContent='';el('torrent-remove-state').textContent='';syncRemove();removeDialog.showModal();}
el('torrent-remove-open').onclick=()=>{const a=visibleRows().filter(t=>selected.has(t.hash_string));if(a.length===1)openRemove(a[0]);};
for(const id of ['torrent-remove-close','torrent-remove-cancel'])el(id).onclick=()=>{if(!removing)removeDialog.close();};removeDialog.addEventListener('cancel',e=>{if(removing)e.preventDefault();});
for(const id of ['torrent-remove-keep','torrent-remove-delete'])el(id).onchange=()=>{removePlan=null;el('torrent-remove-confirm').checked=false;el('torrent-remove-message').textContent=removeTarget?.imported&&el('torrent-remove-delete').checked?'Atenção: esta pasta contém os dados originais importados. Verifique a lista antes de excluir.':'';syncRemove();};el('torrent-remove-confirm').onchange=syncRemove;el('import-confirm').onchange=syncRemove;
el('torrent-remove-prepare').onclick=async()=>{if(removing||busy||!removeTarget||!el('torrent-remove-delete').checked)return;removing=true;busy=true;removePlan=null;el('torrent-remove-confirm').checked=false;el('torrent-remove-state').textContent='Conferindo arquivos…';syncRemove();try{const p=await post('delete/prepare',{hash:removeTarget.hash_string});removePlan=p;el('torrent-remove-count').textContent=String(p.file_count);el('torrent-remove-size').textContent=formatBytes(p.bytes);const ul=el('torrent-remove-files');ul.replaceChildren(...p.files.slice(0,100).map(x=>node('li',x)));el('torrent-remove-truncated').hidden=p.file_count<=p.files.length&&p.files.length<=100;el('torrent-remove-message').textContent=p.imported?'Importação original. Confira a lista e marque as duas confirmações.':'Confira os arquivos e confirme.';}catch(e){el('torrent-remove-message').textContent=e.message;}finally{el('torrent-remove-state').textContent='';removing=false;busy=false;syncRemove();}};
el('torrent-remove-form').onsubmit=async e=>{e.preventDefault();if(removing||busy||!removeTarget||el('torrent-remove-submit').disabled)return;const del=el('torrent-remove-delete').checked,plan=removePlan;removing=true;busy=true;syncRemove();try{if(del){if(!plan)throw new Error('Verifique os arquivos novamente');const r=await post('delete/execute',{hash:removeTarget.hash_string,token:plan.token,confirm_import:plan.imported===true&&el('import-confirm').checked});msg.textContent=r.message;}else await command(removeTarget,'remove_keep');selected.delete(removeTarget.hash_string);removeDialog.close();}catch(e){el('torrent-remove-message').textContent=e.message;removePlan=null;el('torrent-remove-confirm').checked=false;}finally{removing=false;busy=false;syncRemove();await refresh();}};
const panel=document.getElementById('torrent-details-dialog'), content=document.getElementById('torrent-details-content');
function openDetails(t){activeDetail=t.hash_string;document.getElementById('torrent-details-name').textContent=t.name;el('torrent-details-identity').textContent=t.root_id==='torrents'?'Armazenamento interno':'Armazenamento externo';panel.showModal();showTab('general');}
document.getElementById('torrent-details-close').onclick=()=>{panel.close();};
panel.addEventListener('close',()=>{activeDetail=null;detailGeneration++;});el('torrent-details-refresh').onclick=()=>showTab(detailTab);
function line(label,value){const d=node('div','');d.className='hh-detail-row';d.append(node('span',label),node('strong',String(value??'—')));return d;}
function livePriority(t){
 return !!t && [3,4,5,6].includes(t.status) && !preparing(t) && !t.reuse_pending && !t.seed_only && !t.restart_seed;
}
async function showTab(tab){if(!activeDetail)return;detailTab=tab;const h=activeDetail,gen=++detailGeneration;const tabs=document.getElementById('hh-tabs');tabs.replaceChildren();for(const [key,label] of [['general','Geral'],['files','Arquivos'],['peers','Peers'],['trackers','Trackers'],['limits','Limites']]){const b=button(label,()=>showTab(key));b.className='';b.setAttribute('aria-pressed',String(key===tab));tabs.append(b);}content.textContent='Consultando...';try{const {data:d}=await call('details/'+encodeURIComponent(h)+'/'+tab);if(gen!==detailGeneration||h!==activeDetail)return;content.replaceChildren();const paused=rows.some(t=>t.hash_string===h&&t.status===0&&!preparing(t)&&!t.reuse_pending);if(tab==='general'){for(const [k,l,v] of [['status','Estado',statuses[d.status]],['total_size','Tamanho',formatBytes(d.total_size)],['left_until_done','Restante',formatBytes(d.left_until_done)],['have_valid','Dados válidos',formatBytes(d.have_valid)],['downloaded_ever','Recebido',formatBytes(d.downloaded_ever)],['uploaded_ever','Enviado',formatBytes(d.uploaded_ever)],['eta','Tempo restante',duration(d.eta)],['peers_connected','Peers conectados',d.peers_connected],['is_private','Privado',d.is_private?'Sim':'Não']])content.append(line(l,v));const diagnosticButton=button('Diagnóstico de conexão',async()=>{try{const r=await call('diagnostics/'+encodeURIComponent(h));if(gen===detailGeneration){const p=node('pre',JSON.stringify(r.diagnostics,null,2));p.className='hh-diagnostic-pre';content.append(p);}}catch(e){if(gen===detailGeneration)content.append(node('p',e.message));}});diagnosticButton.hidden=true;content.append(diagnosticButton);}else if(tab==='files'){const live=livePriority(rows.find(t=>t.hash_string===h));if(!paused)content.append(node('p',live?'Para marcar ou desmarcar arquivos, pause o torrent.':'Seleção e prioridade indisponíveis neste estado.'));for(const f of d){const r=line(f.name,formatBytes(f.bytes_completed)+' / '+formatBytes(f.length));const wanted=node('input','');wanted.type='checkbox';wanted.className='hh-detail-file-checkbox';wanted.checked=f.wanted;wanted.disabled=!paused;wanted.setAttribute('aria-label','Baixar '+f.name);wanted.onchange=()=>{const op=wanted.checked?'want':'skip';wanted.disabled=true;editFile(h,f.index,op);};const p=node('select','');p.setAttribute('aria-label','Prioridade de '+f.name);for(const [v,l] of [['low','Baixa'],['normal','Normal'],['high','Alta']]){const o=node('option',l);o.value=v;p.append(o);}p.value=({'-1':'low','0':'normal','1':'high'})[f.priority]||'normal';p.disabled=!(paused||live);p.onchange=()=>editFile(h,f.index,p.value);r.prepend(wanted);r.append(p);content.append(r);}}else if(tab==='peers'){if(!d.length)content.append(node('p','Nenhum peer conectado.'));for(const p of d)content.append(line((p.address||'—')+' • '+(p.client_name||'—'),'↓ '+speed(p.rate_to_client)+' | ↑ '+speed(p.rate_to_peer)));}else if(tab==='trackers'){if(!d.length)content.append(node('p','Nenhum tracker informado.'));for(const t of d)content.append(line(t.host,(t.last_announce_result||'—')+' • Seeds: '+(t.seeder_count>=0?t.seeder_count:'—')));}else{content.append(line('Limite global de download',limitLabel(globalLimits)),line('Limite global de upload',limitLabel(globalLimits,'up')),line('Peers por torrent',d.peer_limit),line('Respeita limites globais',d.honors_session_limits?'Sim':'Não'));const inputs={};for(const [key,label,max] of [['download','Download (kB/s)',1000000],['upload','Upload (kB/s)',1000000]]){const r=line(label,'');const on=node('input','');on.type='checkbox';on.checked=!!d[key+'_limited'];on.disabled=!paused;on.setAttribute('aria-label','Ativar limite de '+key);const n=node('input','');n.type='number';n.min='1';n.max=String(max);n.value=String(Math.max(1,Math.min(max,d[key+'_limit']||1)));n.disabled=!paused;n.setAttribute('aria-label',label);inputs[key]=[on,n];r.append(on,n);content.append(r);}if(!paused)content.append(node('p','Pause o torrent para editar limites.'));content.append(button('Salvar limites',()=>run(async()=>{const values={};for(const k of ['download','upload']){values[k+'_limited']=inputs[k][0].checked;values[k+'_limit']=Number(inputs[k][1].value);}await post('limits',{hash:h,values});msg.textContent='Limites atualizados';await showTab('limits');}),!paused));}}catch(e){if(gen===detailGeneration)content.textContent=e.message;}}
async function editFile(h,index,operation){for(const c of content.querySelectorAll('input,select'))c.disabled=true;await run(async()=>{await post('file-option',{hash:h,index,operation});msg.textContent='Arquivo atualizado';});if(activeDetail===h&&detailTab==='files')await showTab('files');}

function limitLabel(p,key='down'){
  const field='speed_limit_'+key;
  if(!p || typeof p[field+'_enabled']!=='boolean')return '—';
  if(!p[field+'_enabled'])return 'sem limite';
  const value=p[field];
  if(!Number.isFinite(value))return '—';
  return value>=1000?(value/1000).toLocaleString('pt-BR')+' MB/s':value+' kB/s';
}
function bothLimits(p){return 'Download '+limitLabel(p)+' · Upload '+limitLabel(p,'up');}
const globalDialog=el('torrent-global-dialog'),globalForm=el('torrent-global-form'),globalMsg=el('torrent-global-message'),globalState=el('torrent-global-state');
const globalKeys=['peer_port','speed_limit_down','speed_limit_down_enabled','speed_limit_up','speed_limit_up_enabled','peer_limit_global','peer_limit_per_torrent','port_forwarding_enabled','dht_enabled','pex_enabled','utp_enabled'];
let globalInfo=null,globalBusy=false;
function setGlobalDisabled(disabled){for(const key of globalKeys)el('hh-'+key).disabled=disabled;for(const id of ['torrent-global-save','torrent-global-defaults','torrent-global-random'])el(id).disabled=disabled;}
function fillGlobal(p){for(const key of globalKeys){const input=el('hh-'+key);if(input.type==='checkbox')input.checked=p[key];else input.value=String(p[key]);}}
function showGlobalState(p){globalState.textContent=(p.active?'Ativo agora: porta '+p.active.peer_port+'; '+bothLimits(p.active)+'; '+p.active.peer_limit_global+' peers globais.':'Transmission indisponível.')+(p.restart_required?' Configuração salva diferente da ativa; confira antes de continuar.':' Configurações salvas e aplicadas.');}
el('torrent-settings-open').onclick=async()=>{if(globalBusy||adding||busy)return;globalInfo=null;globalBusy=true;globalMsg.textContent='';globalState.textContent='Consultando configurações...';setGlobalDisabled(true);globalDialog.showModal();try{globalInfo=await call('preferences');fillGlobal(globalInfo.saved);showGlobalState(globalInfo);}catch(e){globalMsg.textContent=e.message;}finally{globalBusy=false;setGlobalDisabled(!globalInfo);}};
el('torrent-global-close').onclick=()=>{if(!globalBusy)globalDialog.close();};
globalDialog.addEventListener('cancel',e=>{if(globalBusy)e.preventDefault();});
el('torrent-global-defaults').onclick=()=>{if(globalInfo&&!globalBusy){fillGlobal(globalInfo.defaults);globalMsg.textContent='Padrões preenchidos. Salve para confirmar.';}};
el('torrent-global-random').onclick=async()=>{if(globalBusy||!globalInfo)return;globalBusy=true;setGlobalDisabled(true);try{const p=await post('preferences/random-port',{});el('hh-peer_port').value=p.port;globalMsg.textContent='Porta sugerida; salve para manter.';}catch(e){globalMsg.textContent=e.message;}finally{globalBusy=false;setGlobalDisabled(false);}};
globalForm.addEventListener('submit',async e=>{e.preventDefault();if(globalBusy||!globalInfo||!globalForm.reportValidity())return;const values={};for(const key of globalKeys){const input=el('hh-'+key);values[key]=input.type==='checkbox'?input.checked:Number(input.value);}if(values.peer_limit_per_torrent>values.peer_limit_global){globalMsg.textContent='Peers por torrent não podem exceder o limite global.';return;}if(globalInfo.active&&(values.peer_port!==globalInfo.active.peer_port||values.utp_enabled!==globalInfo.active.utp_enabled)&&!confirm('Alterar porta ou protocolo pode reconectar peers. O servidor continua ativo. Aplicar agora?'))return;if(values.port_forwarding_enabled&&!globalInfo.saved.port_forwarding_enabled&&!confirm('Permitir que o roteador encaminhe a porta BitTorrent para conexões externas? O painel e o RPC permanecem privados.'))return;globalBusy=true;setGlobalDisabled(true);try{globalInfo=await post('preferences',{values});fillGlobal(globalInfo.saved);showGlobalState(globalInfo);globalMsg.textContent=globalInfo.restart_required?'Configuração não confirmada. Consulte o diagnóstico.':'Configurações aplicadas e salvas, sem reiniciar.';await refresh();}catch(e){globalMsg.textContent=e.message;}finally{globalBusy=false;setGlobalDisabled(false);}});

for(const id of ['torrent-sort']){try{const v=localStorage.getItem('homehub.beta.torrents.'+id);if([...el(id).options].some(o=>o.value===v))el(id).value=v;}catch{}}loadDestinations();refresh();setInterval(()=>{if(!document.hidden)refresh();},5000);
})();
