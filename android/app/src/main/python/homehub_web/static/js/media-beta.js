const MEDIA_REFRESH_INTERVAL = 5000;

const MEDIA_SERVICE_URL =
    "/api/media/service";

let mediaTimer = null;
async function mediaFetch(url, options) {
    const response = await mediaFetch(url, options);
    if (response.status === 401) {
        location.replace("/login");
        throw new Error("Sessão expirada. Entre novamente.");
    }
    return response;
}
let mediaRequestVersion = 0;
let mediaActionInProgress = false;
let mediaFolderActionInProgress = false;
let mediaServiceStatus = "unknown";


function formatMediaBoolean(value) {

    if (value == null) {
        return "--";
    }

    return value ? "Sim" : "Não";
}


function formatMediaType(type) {

    if (!type) {
        return "--";
    }

    if (type === "all") {
        return "Todos os tipos";
    }

    const names = {
        V: "Vídeos",
        A: "Músicas",
        P: "Imagens"
    };

    return [...type]
        .map(item => names[item] ?? item)
        .join(", ");
}


let downloadsShareKnown = false;
let downloadsShared = false;

function updateMediaButtons() {

    const running = mediaServiceStatus === "running";

    const stopped = mediaServiceStatus === "stopped";

    document.getElementById("media-start").disabled =
        mediaActionInProgress || mediaFolderActionInProgress || !stopped;

    document.getElementById("media-stop").disabled =
        mediaActionInProgress || mediaFolderActionInProgress || !running;

    document.getElementById("media-restart").disabled =
        mediaActionInProgress || mediaFolderActionInProgress || !running;

    document.getElementById("media-start").hidden = running;
    document.getElementById("media-stop").hidden = stopped;
    document.getElementById("media-restart").hidden = stopped;
    for (const id of ["media-rescan","media-rebuild"]) document.getElementById(id).disabled=mediaActionInProgress || mediaFolderActionInProgress || !running;

    document.getElementById("media-share-add").disabled=mediaActionInProgress||mediaFolderActionInProgress;
    document.getElementById("media-share-downloads").disabled = !downloadsShareKnown || downloadsShared || mediaActionInProgress || mediaFolderActionInProgress;
    document.dispatchEvent(
        new Event("ahs:media-controls")
    );
}


function updateMediaOverview(data) {

    const library = data.library ?? {};

    const service = data.service ?? {};

    const config = data.configuration ?? {};

    mediaServiceStatus = service.status ?? "unknown";

    setText("media-videos", library.videos);
    setText("media-audio", library.audio);
    setText("media-images", library.images);
    setText("media-total", library.total);

    setText("media-clients", data.known_clients);

    setText(
        "media-connections",
        data.connections_open
    );

    setColor("media-videos", "blue");

    setColor(
        "media-connections",
        data.connections_open > 0 ? "green" : null
    );

    setText("media-name", config.friendly_name);

    setText(
        "media-version",
        data.version ? `MiniDLNA ${data.version}` : "--"
    );

    setText("media-port", service.port);

    setText(
        "media-interface",
        config.network_interface
    );

    setText(
        "media-inotify",
        formatMediaBoolean(config.inotify_enabled)
    );

    setText(
        "media-transcoding",
        formatMediaBoolean(config.transcoding)
    );

    setText("media-pid", service.pid);

    setText("media-supervisor", service.supervisor);

    setText(
        "media-uptime",
        service.uptime_seconds == null
            ? "--"
            : formatDuration(service.uptime_seconds)
    );

    setText(
        "media-autostart",
        formatMediaBoolean(service.auto_start)
    );

    setText(
        "media-connection",
        service.port_available == null
            ? "Não testada"
            : service.port_available
                ? "Disponível"
                : "Indisponível"
    );

    setColor(
        "media-connection",
        service.port_available == null
            ? null
            : service.port_available
                ? "green"
                : "red"
    );

    if (data.available) {

        setText("media-status", "Online");

        setColor("media-status", "green");

    } else if (data.status === "stopped") {

        setText("media-status", "Parado");

        setColor("media-status", "red");

    } else {

        setText("media-status", "Indisponível");

        setColor("media-status", "yellow");
    }

    const downloadRecord = (config.folders ?? []).find(row => row.root === "downloads");
    downloadsShareKnown = Array.isArray(config.folders);
    downloadsShared = !!downloadRecord;
    setText("media-downloads-status", !downloadsShareKnown ? "Estado indisponível" : downloadRecord ? (downloadRecord.active ? "Compartilhado e ativo" : "Compartilhamento configurado, não ativo") : "Não compartilhado");
    const roots = document.getElementById("media-roots");
    if (!roots.contains(document.activeElement)) {
    roots.replaceChildren();
    const table=document.createElement('table');table.className='hh20-table';
    const head=table.createTHead().insertRow();for(const title of ['Pasta','Armazenamento','Tipo','Estado','Ações']){const th=document.createElement('th');th.textContent=title;head.append(th);}
    const body=table.createTBody();
    for (const folder of config.folders ?? []) {
        const row=body.insertRow();const cell=row.insertCell();const name=document.createElement('strong');name.textContent=folder.name;cell.append(name);if(folder.path) name.title=folder.path;
        row.insertCell().textContent=folder.external===true||folder.name==='Torrents-Externo'?'microSD':'Interno';
        row.insertCell().textContent=folder.type==='all'?'Todos':formatMediaType(folder.type);
        const state=row.insertCell();state.textContent=folder.native?(folder.active?'Nativo / ativo':'Nativo / indisponível'):(folder.active?'Ativo':folder.available?'Serviço parado':'Indisponível');state.className=folder.active?'text-green':'text-yellow';
        const action=row.insertCell();
        if(folder.native){action.textContent='Permanente';continue;}
        const select=document.createElement('select');select.setAttribute('aria-label','Tipo de mídia de '+folder.name);
        for(const [v,label] of [['all','Todos'],['V','Vídeos'],['A','Músicas'],['P','Imagens']]){const o=document.createElement('option');o.value=v;o.textContent=label;select.append(o);}select.value=folder.type;
        const edit=document.createElement('button');edit.type='button';edit.className='settings-button';edit.textContent='Salvar tipo';
        const remove=document.createElement('button');remove.type='button';remove.className='settings-button files-danger-button';remove.textContent='Remover';
        edit.disabled=remove.disabled=mediaFolderActionInProgress||mediaActionInProgress;
        edit.onclick=()=>changeShare({action:'edit',id:folder.id,type:select.value});remove.onclick=()=>changeShare({action:'remove',id:folder.id});
        const controls=document.createElement('div');controls.className='settings-actions media-share-controls';controls.append(select,edit,remove);action.append(controls);
    }
    const scroll=document.createElement('div');scroll.className='hh20-table-scroll';scroll.append(table);roots.append(scroll);
    }
    setText("media-diagnostics", JSON.stringify(data.diagnostics, null, 2));
    updateMediaButtons();
}


function createMediaDetail(label, value) {

    const detail = document.createElement("div");

    detail.className = "detail-item";

    const title = document.createElement("span");

    title.textContent = label;

    const content = document.createElement("strong");

    content.textContent = value ?? "--";

    detail.append(title, content);

    return detail;
}


function renderMediaClients(clients) {

    const container = document.getElementById(
        "media-client-list"
    );

    container.replaceChildren();

    if (!Array.isArray(clients)) {

        container.textContent =
            "Informações dos clientes indisponíveis.";

        return;
    }

    if (clients.length === 0) {

        container.textContent =
            "Nenhum cliente identificado.";

        return;
    }

    const sorted = [...clients].sort(
        (a, b) => b.connections - a.connections
    );

    const table=document.createElement('table');table.className='hh20-table';const head=table.createTHead().insertRow();
    for(const label of ['Dispositivo','Endereço IP','Endereço MAC','Conexões abertas']){const th=document.createElement('th');th.textContent=label;head.append(th);}
    const body=table.createTBody();for(const client of sorted){const row=body.insertRow();for(const value of [client.is_loopback?'Loopback — consulta local':client.type==='Unknown'?'Dispositivo desconhecido':client.type,client.ip_address,client.mac_address??'Indisponível',client.connections])row.insertCell().textContent=value??'--';}
    const scroll=document.createElement('div');scroll.className='hh20-table-scroll';scroll.append(table);container.append(scroll);
}


async function refreshMedia() {

    cancelVisibleRefresh(mediaTimer);

    const version = ++mediaRequestVersion;

    try {

        const data = await fetchJSON("/api/media");

        if (version !== mediaRequestVersion) {
            return;
        }

        updateMediaOverview(data);
        if (!mediaFolderActionInProgress) await refreshShareRoots();

        renderMediaClients(data.clients);

        document.dispatchEvent(
            new Event("ahs:media-refresh")
        );

        setText(
            "media-last-update",
            new Date().toLocaleString("pt-BR")
        );

    } catch (error) {

        if (version !== mediaRequestVersion) {
            return;
        }

        mediaServiceStatus = "unknown";

        setText(
            "media-status",
            "Erro de atualização"
        );

        setColor("media-status", "red");

        updateMediaButtons();

        console.error(
            "Erro ao atualizar servidor de mídia:",
            error
        );

    } finally {

        if (
            version === mediaRequestVersion &&
            !mediaActionInProgress
        ) {

            mediaTimer = scheduleVisibleRefresh(
                refreshMedia,
                MEDIA_REFRESH_INTERVAL
            );
        }
    }
}


async function executeMediaAction(action) {

    if (mediaActionInProgress || mediaFolderActionInProgress) {
        return;
    }

    const labels = {
        start: "iniciar o",
        stop: "parar o",
        restart: "reiniciar o",
        rescan: "atualizar a biblioteca do",
        rebuild: "reconstruir o índice do"
    };

    if (!labels[action]) {
        return;
    }

    let message =
        `Deseja ${labels[action]} servidor de mídia?`;

    if (action !== "start") {

        message +=
            "\n\nReproduções em andamento serão interrompidas.";
    }

    if (action === "rebuild") message += "\n\nO servidor apagará o índice e os marcadores de reprodução. Os arquivos serão preservados.";
    if (!window.confirm(message)) {
        return;
    }

    mediaActionInProgress = true;

    cancelVisibleRefresh(mediaTimer);

    mediaRequestVersion++;

    updateMediaButtons();

    setText(
        "media-feedback",
        "Executando operação..."
    );

    setColor("media-feedback", null);

    try {

        const response = await mediaFetch(
            `${MEDIA_SERVICE_URL}/${action}`,
            {
                method: "POST",

                headers: {
                    "Content-Type": "application/json",
                    "X-Home-Server-Action": "1",
                    "X-CSRF-Token": getCsrfToken()
                },

                body: JSON.stringify({
                    confirm: true
                }),

                signal: AbortSignal.timeout(120000)
            }
        );

        const result = await response.json();

        if (!response.ok || !result.success) {

            throw new Error(
                result.message ?? "Falha na operação"
            );
        }

        setText(
            "media-feedback",
            "Operação realizada com sucesso."
        );

        setColor("media-feedback", "green");

    } catch (error) {

        setText(
            "media-feedback",
            error.message
        );

        setColor("media-feedback", "red");

    } finally {

        mediaServiceStatus = "unknown";

        mediaActionInProgress = false;

        updateMediaButtons();

        await refreshMedia();
    }
}


document.addEventListener(
    "DOMContentLoaded",
    function() {

        document.getElementById("media-start")
            .addEventListener(
                "click",
                () => executeMediaAction("start")
            );

        document.getElementById("media-stop")
            .addEventListener(
                "click",
                () => executeMediaAction("stop")
            );

        document.getElementById("media-restart")
            .addEventListener(
                "click",
                () => executeMediaAction("restart")
            );

        for (const [id,action] of [["media-rescan","rescan"],["media-rebuild","rebuild"]]) {
            document.getElementById(id).addEventListener("click",()=>executeMediaAction(action));
        }
        document.getElementById("media-share-downloads").addEventListener("click",()=>changeShare({action:"add",root:"downloads",relative:"",type:"all"}));
        document.getElementById("media-share-form").addEventListener("submit",e=>{
            e.preventDefault();changeShare({action:"add",root:document.getElementById("media-share-root").value,relative:document.getElementById("media-share-path").value,type:document.getElementById("media-share-type").value});
        });
        refreshMedia();
    }
);

async function shareState(){
    const response=await mediaFetch("/api/media/folders/manage",{cache:"no-store",signal:AbortSignal.timeout(20000)});
    const state=await response.json();if(!response.ok||!state.success)throw new Error(state.message||"Compartilhamentos indisponíveis");return state;
}
async function refreshShareRoots(){
    try {const state=await shareState(), select=document.getElementById("media-share-root");
        const value=select.value;select.replaceChildren();for(const row of state.general_roots){const option=document.createElement("option");option.value=row.id;option.textContent=row.name;select.append(option);}if(value && !state.general_roots.some(r=>r.id===value)){const unavailable=document.createElement("option");unavailable.value=value;unavailable.textContent="Armazenamento indisponível";unavailable.disabled=true;select.prepend(unavailable);}if(value)select.value=value;
    }catch(error){console.warn(error);}
}
async function changeShare(action){
    if(mediaActionInProgress||mediaFolderActionInProgress)return;
    if(!window.confirm(action.action==="remove"?"Remover somente o compartilhamento? Os arquivos serão preservados. A reprodução pode ser interrompida.":action.root==="downloads"?"Compartilhar todos os vídeos, músicas e imagens de Downloads na rede local, inclusive arquivos pessoais baixados por outros aplicativos? O DLNA pode reiniciar.":"Aplicar compartilhamento na rede local? O DLNA pode reiniciar."))return;
    mediaFolderActionInProgress=true;cancelVisibleRefresh(mediaTimer);mediaRequestVersion++;updateMediaButtons();
    setText("media-share-feedback","Aplicando...");
    try{const state=await shareState();const response=await mediaFetch("/api/media/folders/manage",{method:"POST",headers:{"Content-Type":"application/json","X-CSRF-Token":getCsrfToken(),"X-Home-Server-Action":"1"},body:JSON.stringify({...action,expected_revision:state.revision,confirm:true}),signal:AbortSignal.timeout(60000)});
        const result=await response.json();if(!response.ok||!result.success)throw new Error(result.message||"Alteração não confirmada");
        if(action.action==="add")document.getElementById("media-share-path").value="";
        setText("media-share-feedback",action.action==="remove"?"Compartilhamento removido. Os arquivos foram preservados.":"Configuração salva. Aguarde a indexação.");
    }catch(error){setText("media-share-feedback",error.message);}
    finally{mediaFolderActionInProgress=false;document.activeElement?.blur();updateMediaButtons();await refreshMedia();}
}
