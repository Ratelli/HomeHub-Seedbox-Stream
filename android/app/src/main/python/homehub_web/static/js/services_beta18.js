(()=>{
"use strict";
const el=id=>document.getElementById(id);
const descriptors=[
 ["web","Servidor web","Interface web e API","/health"],
 ["transmission","Transmission","Seedbox e torrents","/api/services/transmission"],
 ["media","Servidor de mídia (DLNA)","Biblioteca de mídia local","/api/media"],
 ["history","Coletor de histórico","Monitoramento e histórico","/api/history/status"]
];
let busy=false; const cards=new Map();
for(const [id,name,description] of descriptors){
 const card=el("service-template").content.firstElementChild.cloneNode(true);
 const tech=el("hh20-service-tech-template").content.firstElementChild.cloneNode(true);el("hh20-service-tech").append(tech);
 const field=(k,v)=>{for(const item of [card,tech]){const e=item.querySelector(`[data-field="${k}"]`);if(e)e.textContent=v??"--";}};
 field("name",name);field("description",description);field("supervisor","HomeHub APK");
 const notes={web:"Gerenciado pelo aplicativo Android. Parar o servidor web impediria o acesso remoto.",media:"Os controles afetam apenas o DLNA. Reproduções podem ser interrompidas.",transmission:"Parar interrompe transferências; ao iniciar ou reiniciar, os torrents elegíveis são retomados após validação. A proteção dos arquivos permanece.",history:"Pausa apenas a gravação de novos registros. A proteção do microSD e a manutenção da quarentena permanecem ativas."};
 field("note",notes[id]);
 if(id==="web") {card.querySelector(".service-actions").hidden=true;card.querySelector(".hh20-web-note").hidden=false;}
 if(id==="history") {
  card.querySelector('[data-action="start"]').textContent="▶ Retomar coleta";
  card.querySelector('[data-action="stop"]').textContent="■ Pausar coleta";
  card.querySelector('[data-action="restart"]').hidden=true;
 }
 el("services-list").append(card);cards.set(id,{card,field,state:"unknown",data:null});
 if(id!=="web") for(const b of card.querySelectorAll("[data-action]"))b.onclick=()=>action(id,b.dataset.action);
}
function controls(){el("services-refresh").disabled=busy;for(const id of ["media","transmission","history"]){const c=cards.get(id);for(const b of c.card.querySelectorAll("[data-action]")) {b.disabled=busy||!c.data||c.state==="unknown"||(id==="history"&&!c.data.worker_running)||(b.dataset.action==="start"?c.state!=="stopped":c.state!=="running");b.hidden=(id==="history"&&b.dataset.action==="restart")||(c.state==="running"&&b.dataset.action==="start")||(c.state==="stopped"&&b.dataset.action!=="start");}}}
function update(id,d){const c=cards.get(id);c.data=d;let state="unknown",port=null,pid=null,uptime=null,connection=null,auto="Gerenciado pelo APK";
 if(d){switch(id){case "web":state=d.status==="ok"?"running":"unknown";port=18080;connection=state==="running"?"HTTP confirmado":null;break;
 case "transmission":state=["running","stopped"].includes(d.state)?d.state:"unknown";port=d.peer_port;pid=d.pid;connection=state==="running"?"RPC confirmado":null;auto="Sim (com o servidor)";break;
 case "history":state=d.worker_running===true?(d.sampling_paused===true?"stopped":d.collector_running===true?"running":"unknown"):"unknown";connection=d.sampling_paused?"Coleta pausada":d.collection_recent?"Coleta recente":"Sem coleta recente confirmada";auto="Sim (com o servidor)";break;
 case "media":{const s=d.service||{};state=s.status==="running"?"running":s.status==="stopped"?"stopped":"unknown";port=s.port;pid=s.pid;uptime=s.uptime_seconds;connection=s.port_available===true?"Disponível":s.port_available===false?"Sem resposta":null;auto=s.auto_start===true?"Sim (com o servidor)":"--";break;}}}
 c.state=state;const labels={running:"Em execução",stopped:"Parado",unknown:"Desconhecido"};c.field("status",id==="history"&&state==="stopped"?"Coleta pausada":labels[state]);const badge=c.card.querySelector('[data-field="status"]');badge.className="service-state "+({running:"text-green",stopped:"text-red",unknown:"text-yellow"}[state]);
 c.field("pid",pid);c.field("port",port);c.field("uptime",uptime==null?null:formatDuration(uptime));c.field("connection",connection);c.field("auto-start",auto);
}
async function refresh(){if(busy)return;busy=true;controls();try{await Promise.all(descriptors.map(async ([id,,,url])=>{try{update(id,await fetchJSON(url));}catch(e){update(id,null);}}));const counts={running:0,stopped:0,unknown:0};for(const c of cards.values())counts[c.state]++;el("services-total").textContent=cards.size;for(const k of Object.keys(counts))el("services-"+k).textContent=counts[k];el("services-status").textContent=counts.unknown?"Consulta parcial":"Conectado";el("services-last-update").textContent=new Date().toLocaleString("pt-BR");}finally{busy=false;controls();}}
async function action(id,a){
 if(busy)return;
 const messages={media:"Confirmar operação do DLNA? Reproduções podem ser interrompidas.",transmission:"Confirmar operação do Transmission? As transferências serão interrompidas ao parar ou reiniciar. Os torrents elegíveis serão retomados após validação.",history:a==="stop"?"Pausar a gravação do histórico? A manutenção continuará funcionando.":"Retomar a gravação do histórico?"};
 if(!confirm(messages[id]))return;
 busy=true;controls();try{const url=id==="media"?"/api/media/service/"+a:"/api/services/"+id+"/"+a;const r=await fetch(url,{method:"POST",headers:{"Content-Type":"application/json","X-CSRF-Token":getCsrfToken(),"X-Home-Server-Action":"1"},body:JSON.stringify({confirm:true}),signal:AbortSignal.timeout(120000)});if(r.status===401){location.replace("/login");return;}const d=await r.json();if(!r.ok||!d.success)throw Error(d.message||"Operação não confirmada");el("service-feedback").textContent="Operação confirmada.";}catch(e){el("service-feedback").textContent=e.message+". Atualize o status antes de repetir.";}finally{busy=false;await refresh();}}

el("services-refresh").onclick=refresh;refresh();setInterval(()=>{if(!document.hidden)refresh();},15000);
})();
