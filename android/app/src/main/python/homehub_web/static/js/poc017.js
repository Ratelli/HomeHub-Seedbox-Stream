(()=>{
"use strict";
const el=id=>document.getElementById(id);
const text=(id,value)=>{el(id).textContent=value;};
async function post(url,body){
    const r=await fetch(url,{method:"POST",headers:{"Content-Type":"application/json","X-CSRF-Token":getCsrfToken(),"X-Home-Server-Action":"1"},body:JSON.stringify(body),signal:AbortSignal.timeout(60000)});
    if(r.status===401){location.replace("/login");throw new Error("Sessão expirada");}
    const d=await r.json().catch(()=>null);if(!r.ok||!d?.success)throw new Error(d?.message||"Operação não confirmada");return d;
}
if(el("services-refresh")){
    let busy=false, media=null;
    function buttons(){for(const a of ["start","stop","restart"])el("services-"+a).disabled=busy||!media||(a==="start"?media.service?.status==="running":media.service?.status!=="running");el("services-refresh").disabled=busy;}
    async function status(id,url,read){try{const d=await fetchJSON(url);const [label,detail]=read(d);text("services-"+id,label);text("services-"+id+"-detail",detail);}catch(e){text("services-"+id,"Indisponível");text("services-"+id+"-detail","Consulta não confirmada");if(id==="media")media=null;}}
    async function refresh(){if(busy)return;busy=true;buttons();try{await Promise.all([
        status("web","/health",d=>[d.status==="ok"?"Online":"Indisponível","Flask / HomeHub APK"]),
        status("transmission","/api/transmission/status",d=>[d.available?"Online":"Indisponível",d.available?`${d.torrent_count} torrents | porta ${d.peer_port}`:"RPC não confirmado"]),
        status("media","/api/media",d=>{media=d;return [d.available?"Online":d.service?.status==="running"?"Sem resposta":d.status==="stopped"?"Parado":"Indisponível",`MiniDLNA | porta ${d.service?.port??"--"}`];}),
        status("history","/api/history/status",d=>[d.collector_running?(d.collection_recent?"Online":"Atenção"):"Parado",d.collection_recent?"Coleta recente":"Coleta recente não confirmada"])
    ]);}finally{busy=false;buttons();}}
    el("services-refresh").onclick=refresh;
    for(const action of ["start","stop","restart"])el("services-"+action).onclick=async()=>{if(busy||!confirm("Confirmar operação do DLNA? Reproduções podem ser interrompidas."))return;busy=true;buttons();try{await post("/api/media/service/"+action,{confirm:true});text("services-feedback","Operação confirmada.");}catch(e){text("services-feedback",e.message);}finally{busy=false;await refresh();}};
    refresh();
}
if(el("settings-boot")){
    async function boot(){el("settings-boot-refresh").disabled=true;try{const d=await fetchJSON("/api/settings/android");if(el("boot18-indicator"))el("boot18-indicator").checked=d.boot_enabled===true;text("settings-boot",d.boot_enabled?"Inicialização automática habilitada":"Inicialização automática desabilitada");}catch(e){text("settings-boot","Não foi possível consultar a configuração.");}finally{el("settings-boot-refresh").disabled=false;}}
    el("settings-boot-refresh").onclick=boot;boot();
    let policy=null,busy=false;
    function controls(){el("settings-retention").disabled=busy||!policy;el("settings-retention-save").disabled=busy||!policy||Number(el("settings-retention").value)===policy.retention_days;el("settings-retention-reload").disabled=busy;if(el("quarantine-policy-default"))el("quarantine-policy-default").disabled=busy||!policy;if(el("quarantine-policy-warning"))el("quarantine-policy-warning").hidden=!policy||Number(el("settings-retention").value)>=policy.retention_days;}
    async function load(){busy=true;policy=null;controls();try{policy=await fetchJSON("/api/settings/quarantine");el("settings-retention").replaceChildren(...policy.allowed_retention_days.map(d=>new Option(d+" dia(s)"+(d===policy.default_retention_days?" (padrão)":""),d)));el("settings-retention").value=policy.retention_days;text("settings-retention-info",`Verificação a cada ${policy.cleanup_interval_seconds/60} minutos.`);}catch(e){text("settings-retention-feedback","Política indisponível.");}finally{busy=false;controls();}}
    if(el("quarantine-policy-default"))el("quarantine-policy-default").onclick=()=>{if(policy){el("settings-retention").value=policy.default_retention_days;controls();}};el("settings-retention").onchange=controls;el("settings-retention-reload").onclick=load;load();
    el("settings-retention-form").onsubmit=async e=>{e.preventDefault();if(busy||!policy)return;const days=Number(el("settings-retention").value),expected=policy.retention_days,reduction=days<expected;if(reduction&&!confirm("Reduzir retenção pode liberar arquivos da quarentena na próxima manutenção. Confirmar?"))return;busy=true;controls();try{await post("/api/settings/quarantine",{retention_days:days,expected,confirm_reduction:reduction});text("settings-retention-feedback","Preferência salva.");}catch(e){text("settings-retention-feedback",e.message);}finally{busy=false;await load();}};
    el("settings-password-form").onsubmit=async e=>{e.preventDefault();const button=el("settings-password-save");if(button.disabled)return;const current_password=el("settings-current-password").value,new_password=el("settings-new-password").value,confirmation=el("settings-confirm-password").value;if(new_password!==confirmation){text("settings-password-feedback","As senhas não coincidem.");return;}if(!confirm("Alterar senha e encerrar a sessão?"))return;button.disabled=true;try{await post("/api/auth/password",{current_password,new_password,confirmation});e.target.reset();location.replace("/login");}catch(err){text("settings-password-feedback",err.message);}finally{button.disabled=false;}};
}
})();
