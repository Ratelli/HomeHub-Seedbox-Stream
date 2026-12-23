(() => {

    let roots = [],nativeWatch=0;
    const seedEl=id=>document.getElementById('seed-'+id);
    let seedLast=null, seedBusy=false,seedReady=null;
    function seedReset(){
        nativeWatch++;
        seedEl('check').hidden=true;seedReady=null;seedEl('register').hidden=true;seedEl('register').style.display='none';
    }
    let seedSelectionKey='';
    function seedSync(){
        if(seedBusy||pending)return;
        const selected=selectedEntries.size===1?visibleEntries.find(e=>selectedEntries.has(e.path)):null;
        const key=JSON.stringify([current?.root,current?.path,selectedEntries.size,selected?.path]);
        if(seedSelectionKey===key)return;
        seedSelectionKey=key;
        if(!selectedEntries.size && !seedLast?.fromList)return;
        seedReset();seedLast=null;seedEl('details').hidden=true;
        seedLog.dataset.state='';
        const folder=selected?.path.split('/')[0];
        if(selected && current && retainedRoot(current.root) && !current.path &&
           /^Importacao-[0-9a-f]{20}$/.test(folder) && selected.path.includes('/')){
            if(seedEl('root').value!==current.root){pending=null;source=null;setFolders([])}
            seedEl('root').value=current.root;
            seedLast={root:current.root,folder,msg:selected.name,fromList:true};
            seedLog.textContent='Importação selecionada · '+selected.name+' · Clique em Conferir arquivos.';
        }else{
            seedLog.textContent='Marque uma única importação em Torrents para conferir os arquivos.';
        }
        seedLock(seedBusy);
    }
    function seedRoots(items){
        if(seedBusy)return;
        const select=seedEl('root'), prior=select.value;
        select.replaceChildren(new Option('Escolha o destino',''));
        for(const r of items)if(r.available && (r.id==='torrents'||r.id.startsWith('torrents-external-')))
            select.add(new Option(r.id==='torrents'?'Interno · Torrents':'Externo · '+r.id.slice(18)+' · Torrents',r.id));
        select.value=prior;
    }
    function seedLock(flag){
        seedBusy=flag;controls();
        if(current&&importedFile())element("files-delete").disabled=flag||loading||creatingFolder||retainedBusy;
        for(const k of ['one','tree','root'])seedEl(k).disabled=flag;
        seedEl('preview').disabled=flag||!seedLast;
    }
    async function seedPost(url,body){
        const res=await fetch(url,{method:'POST',body,signal:AbortSignal.timeout(20000),headers:{'Content-Type':'application/octet-stream','X-CSRF-Token':getCsrfToken(),'X-Home-Server-Action':'1'}});
        if(res.status===401||res.status===403)throw Error('Entre novamente e abra Arquivos.');
        const data=await res.json();
        if(!res.ok||!data.success)throw Error(data.message||'Envio recusado');
        return data;
    }
    const seedLog=seedEl('log');
    const blockSize=4194304;
    let pending=null, source=null, pauseRequested=false, sending=false, cancelRequested=false;
    const bytesLabel=n=>n>=1e9?(n/1e9).toFixed(2).replace('.',',')+' GB':n>=1e6?(n/1e6).toFixed(2).replace('.',',')+' MB':n>=1000?(n/1000).toFixed(1).replace('.',',')+' kB':n+' B';
    function reportSeed(text,state=''){
        seedLog.dataset.state=state;
        seedLog.textContent=text;
    }
    function controls(){
        const root=seedEl('root').value;
        const active=!!pending||sending;
        const external=root.startsWith('torrents-external-');
        seedEl('open').hidden=!root||active;
        seedEl('open').disabled=seedBusy;
        seedEl('prepare').hidden=!external;
        seedEl('pause').hidden=!sending;
        seedEl('continue').hidden=!pending||sending||!source;
        seedEl('cancel').hidden=!pending;
        for(const id of ['one','tree'])seedEl(id).hidden=sending||!!(source&&pending);
        seedEl('preview').hidden=active&&!seedLast;
        seedEl('register').disabled=seedBusy;
        seedEl('pause').disabled=!sending||pauseRequested;
        seedEl('continue').disabled=seedBusy||!pending;
        seedEl('cancel').disabled=!pending||(seedBusy&&!sending)||cancelRequested;
        seedEl('prepare').disabled=seedBusy||!seedEl('root').value.startsWith('torrents-external-');
        seedEl('disk').disabled=seedBusy||!seedEl('root').value;
        seedEl('folders').disabled=seedBusy;
        seedEl('progress').hidden=!pending;
        if(pending)seedEl('progress').value=pending.total?pending.done/pending.total:pending.idx/pending.count;
    }
    async function api(op,params={},body=new Blob([])){
        const root=seedEl('root').value;
        const res=await fetch('/api/files/seed-transfer/'+op+'?'+new URLSearchParams({root,...params}),{
            method:'POST',body,signal:AbortSignal.timeout(op==='chunk'?180000:600000),
            headers:{'Content-Type':'application/octet-stream','X-CSRF-Token':getCsrfToken(),'X-Home-Server-Action':'1'}});
        if(res.status===401||res.status===403)throw Error('Entre novamente e selecione o mesmo destino e a mesma origem.');
        if(res.status===423||res.status>=500)throw new TypeError('Servidor ocupado ou indisponível.');
        const d=await res.json();
        if(!d.success)throw Error(d.message||'Operação recusada.');
        return d;
    }
    function progress(rate){
        const p=pending;
        controls();
        const percent=(seedEl('progress').value*100).toLocaleString('pt-BR',{maximumFractionDigits:1});
        let msg=percent+'% · '+bytesLabel(p.done)+' de '+bytesLabel(p.total)+(p.count>1?' · '+p.idx+'/'+p.count+' arquivos':'');
        if(rate>0){
            const left=Math.ceil((p.total-p.done)/rate);
            msg+=' · '+bytesLabel(rate)+'/s · cerca de '+Math.floor(left/3600)+'h '+Math.floor(left%3600/60)+'min '+left%60+'s restantes';
        }
        return msg;
    }
    function chooseFolder(folder){
        seedReset();
        seedLast={root:seedEl('root').value,folder,msg:folder};
        seedEl('details').hidden=false;
        seedEl('info').textContent='Torrents / '+folder;
        reportSeed('Pasta selecionada. Clique em Conferir arquivos e escolha o .torrent.','ok');
    }
    function setFolders(folders){
        const select=seedEl('folders');
        select.replaceChildren(new Option('Selecionar pasta já no disco',''));
        for(const name of folders)select.add(new Option(name,name));
    }
    async function refreshDisk(){
        if(seedBusy)return;
        const root=seedEl('root').value;
        seedReset();seedLast=null;source=null;pending=null;setFolders([]);
        seedEl('details').hidden=true;
        seedLock(true);
        try{
            if(!root){reportSeed('Escolha um destino.');return}
            reportSeed('Consultando o volume…');
            const d=await api('status');
            pending=d.job;
            setFolders(d.folders);
            reportSeed(pending?progress()+' · Para retomar, selecione os mesmos arquivos ou a mesma pasta.':
                'Cada envio cria uma pasta nova. Mantenha o Transmission ligado.');
        }catch(e){reportSeed(e.message,'error')}
        finally{seedLock(false)}
    }
    seedEl('root').onchange=()=>{if(seedLast?.fromList)clearSelection();refreshDisk()};
    const modal=seedEl('modal');
    function diskHint(){
        const empty=seedEl('folders').options.length<=1;
        seedEl('folders').hidden=empty;
        seedEl('hint').textContent=empty?'Nenhuma pasta de importação encontrada.':'Escolha a pasta que contém os arquivos do torrent.';
        if(!seedEl('prepare').hidden)seedEl('hint').textContent+=' Para copiar pelo computador, crie uma pasta no disco.';
    }
    seedEl('open').onclick=()=>{
        seedEl('destination').textContent=seedEl('root').selectedOptions[0].text;
        seedEl('folders').value='';
        diskHint();
        modal.showModal();
    };
    seedEl('close').onclick=()=>modal.close();
    seedEl('disk').onclick=async()=>{
        seedLock(true);
        try{
            const d=await api('status');
            setFolders(d.folders);
            pending=d.job;
            diskHint();
            if(pending){modal.close();reportSeed(progress()+' · Selecione a mesma origem para retomar.')}
        }catch(e){modal.close();reportSeed(e.message,'error')}
        finally{seedLock(false)}
    };
    seedEl('folders').onchange=e=>{
        if(e.target.value){chooseFolder(e.target.value);modal.close()}
        else {seedLast=null;seedReset();reportSeed('Escolha a pasta de importação.')}
        seedLock(false);
    };
    seedEl('prepare').onclick=async()=>{
        if(seedBusy||!confirm('Criar uma pasta vazia em Torrents no disco externo?'))return;
        modal.close();
        seedLock(true);
        try{
            const {folder}=await api('prepare');
            seedReset();seedLast=null;
            seedEl('folders').add(new Option(folder,folder));
            seedEl('details').hidden=true;
            reportSeed('Pasta criada em Torrents / '+folder+'\nPare o servidor e ejete o HD antes de conectá-lo ao PC. Coloque dentro dela a pasta original completa ou o arquivo único. Deixe o .torrent fora. Reconecte o HD, inicie o servidor e selecione essa pasta.','ok');
        }catch(e){reportSeed(e.message,'error')}
        finally{seedLock(false)}
    };
    async function discard(){
        if(!pending)return;
        seedLock(true);
        try{
            await api('cancel',{token:pending.token});
            pending=null;source=null;
            reportSeed('Envio cancelado. Originais preservados.');
        }catch(e){reportSeed(e.message+' Atualize o destino para conferir.','error')}
        finally{seedLock(false)}
    }
    seedEl('cancel').onclick=()=>{
        if(!pending||!confirm('Cancelar este envio e excluir somente os dados parciais criados por ele?'))return;
        if(sending){pauseRequested=true;cancelRequested=true;controls();reportSeed('Cancelando após o bloco atual…')}
        else discard();
    };
    seedEl('pause').onclick=()=>{pauseRequested=true;controls();reportSeed('Pausando após a confirmação do bloco…')};
    seedEl('continue').onclick=()=>{
        if(source)sendBlocks();
        else reportSeed('Clique em Enviar pasta ou Enviar arquivos e selecione a mesma origem para continuar.');
    };
    async function beginWithRetry(head){
        for(let i=1;;i++){
            try{return await api('begin',{},head)}
            catch(e){
                if(!(e instanceof TypeError)&&e.name!=='TimeoutError')throw e;
                reportSeed('Aguardando conexão para iniciar ou retomar…');
                for(let n=0;n<Math.min(30,i*2)*4&&!pauseRequested;n++)await new Promise(r=>setTimeout(r,250));
                if(pauseRequested)throw Error('Envio interrompido antes da confirmação.');
            }
        }
    }
    async function sendBlocks(){
        if(seedBusy||!source)return;
        seedLast=null;seedReset();seedEl('details').hidden=true;seedEl('folders').value='';
        pauseRequested=false;cancelRequested=false;sending=true;seedLock(true);
        const files=source;
        let started=performance.now(),initial=0,failures=0;
        try{
            reportSeed('Conferindo a lista, o espaço e o progresso no disco…');
            const head=new TextEncoder().encode(JSON.stringify(files.map(f=>[f.webkitRelativePath||f.name,f.size,f.lastModified])));
            if(head.length>blockSize)throw Error('A lista de arquivos excede 4 MiB.');
            const start=await beginWithRetry(head);
            if(start.folder){pending=null;source=null;chooseFolder(start.folder);return}
            pending=start;initial=pending.done;started=performance.now();
            let reconcile=false, rechecks=0;
            while(!pauseRequested&&pending.idx<files.length){
                try{
                    if(reconcile){
                        const {job}=await api('status');
                        if(!job||job.token!==pending.token)throw Error('O envio mudou. Atualize o destino.');
                        pending=job;reconcile=false;
                        continue;
                    }
                    const {token,idx,pos}=pending;
                    if(Number.isInteger(pending.compare)){
                        const cursor=pending.compare;
                        if(cursor===0&&++rechecks>3)throw Error('A data do arquivo continua mudando. Envio pausado.');
                        reportSeed('Data do parcial alterada. Conferindo com a origem · '+bytesLabel(cursor)+' de '+bytesLabel(pos)+'…');
                        pending=await api('compare',{token,idx,cursor},files[idx].slice(cursor,Math.min(cursor+blockSize,pos)));
                        if(pending.rechecked){
                            pending=await api('begin',{},head);
                            started=performance.now();initial=pending.done;
                        }
                        continue;
                    }
                    reportSeed(progress((pending.done-initial)*1000/Math.max(1,performance.now()-started)));
                    pending=await api('chunk',{token,idx,pos},files[idx].slice(pos,pos+blockSize));
                    if(pending.done>initial && !Number.isInteger(pending.compare))rechecks=0;
                    failures=0;
                }catch(e){
                    if(!(e instanceof TypeError)&&e.name!=='TimeoutError'&&e.name!=='AbortError')throw e;
                    reconcile=true;
                    const delay=Math.min(30,2**Math.min(++failures,5));
                    reportSeed('Conexão indisponível. Nova tentativa em '+delay+' s. Progresso confirmado preservado.');
                    for(let i=0;i<delay*4&&!pauseRequested;i++)await new Promise(r=>setTimeout(r,250));
                }
            }
            if(pauseRequested){reportSeed(progress()+' · Pausado.');return}
            sending=false;controls();
            reportSeed('Conferindo a gravação no volume…');
            const d=await api('finish',{token:pending.token});
            pending=null;source=null;
            seedEl('folders').add(new Option(d.folder,d.folder));
            chooseFolder(d.folder);
        }catch(e){
            source=null;
            reportSeed(e.message+' Progresso preservado. Confira o destino antes de retomar.','error');
        }finally{
            sending=false;seedLock(false);
            if(cancelRequested){cancelRequested=false;await discard();controls()}
        }
    }
    for(const [btn,key] of [['one','files'],['tree','dir']]){
        const input=seedEl(key);
        seedEl(btn).onclick=()=>{
            if(!seedEl('root').value){reportSeed('Escolha primeiro o destino.');return}
            input.value='';input.click();
        };
        input.onchange=()=>{
            const path=f=>f.webkitRelativePath||f.name;
            const files=Array.from(input.files).sort((a,b)=>path(a)<path(b)?-1:path(a)>path(b)?1:0);
            if(seedBusy||!files.length||!seedEl('root').value)return;
            const size=files.reduce((n,f)=>n+f.size,0);
            if(files.length>5000||size>214748364800){reportSeed('Limite de 5.000 arquivos e 200 GiB por envio.','error');return}
            if(!confirm((pending?'Retomar':'Enviar')+' '+files.length+' arquivo(s) · '+bytesLabel(size)+' · '+seedEl('root').selectedOptions[0].text+'?'))return;
            source=files;sendBlocks();
        };
    }
    seedEl('preview').onclick=()=>{seedReset();seedEl('meta').value='';seedEl('meta').click()};
    let checkedOnLoad=false;

    async function showNative(hash,watch){
        const meter=seedEl('meter');
        while(nativeWatch===watch){
            try{
                const res=await fetch('/api/transmission/torrents',{cache:'no-store',credentials:'same-origin',signal:AbortSignal.timeout(15000)});
                if(!res.ok)throw Error();
                const t=(await res.json()).torrents.find(x=>x.hash_string===hash);
                if(nativeWatch!==watch)return;
                if(!t||!t.seed_only){seedEl('check').hidden=true;reportSeed('Consulte o cadastro em Torrents.');return}
                const phase=seedEl('phase'),pct=seedEl('percent');
                if(t.status===2||t.status===1){
                    phase.textContent=t.status===1?'Na fila de verificação do Transmission':'Transmission verificando as peças…';
                    const f=t.recheck_progress;
                    if(t.status===2&&Number.isFinite(f)&&f>=0&&f<=1){
                        meter.value=f;pct.textContent=Math.min(99.9,Math.round(f*1000)/10).toLocaleString('pt-BR',{minimumFractionDigits:1,maximumFractionDigits:1})+'%';
                    }else{meter.removeAttribute('value');pct.textContent=''}
                    reportSeed('A verificação continua com o navegador fechado. Acompanhe também em Torrents.');
                }else{
                    seedEl('check').hidden=true;
                    if(t.reuse_challenge&&t.status===0)reportSeed('100% confirmado pelo Transmission. Em Torrents, clique em Retomar para iniciar o seed.','ok');
                    else if(t.seed_confirmed)reportSeed('Importação concluída.','ok');
                    else if(t.reuse?.native_verification==='completed'&&t.left_until_done>0)
                        reportSeed('Conteúdo divergente. Seed bloqueado. Confira os arquivos em Torrents.','error');
                    else reportSeed('Cadastro realizado. Confira o estado da verificação em Torrents.');
                    return;
                }
            }catch(e){
                if(nativeWatch===watch){seedEl('check').hidden=true;reportSeed('Não foi possível consultar o progresso. Confira Torrents.')}
                return;
            }
            await new Promise(resolve=>setTimeout(resolve,3000));
        }
    }
    function showJob(j){
        const run=j.state==='running';
        seedEl('check').hidden=!run;
        seedEl('phase').textContent=j.operation==='register'?'Preparando cadastro pausado…':'Conferindo nomes e tamanhos…';
        seedEl('meter').removeAttribute('value');
        seedEl('percent').textContent='';
        seedEl('stats').textContent='';
        if(run)reportSeed('Mantenha o disco conectado. A tarefa continua em segundo plano.');
        else if(j.state==='ready'){
            seedReady=j;
            seedEl('register').hidden=false;
            seedEl('register').style.display='inline-flex';
            reportSeed(j.files.toLocaleString('pt-BR')+' arquivo(s) · '+bytesLabel(j.total)+' · Nomes e tamanhos conferidos. Clique em Preparar seed para verificar as peças no Transmission.','ok');
        }else if(j.state==='registered'){
            seedEl('check').hidden=false;
            seedEl('phase').textContent='Consultando o Transmission…';
            void showNative(j.torrent_hash,++nativeWatch);
        }else reportSeed(j.message||'Operação não confirmada.','error');
    }
    async function followCheck(op,params={},body=new Blob([])){
        if(seedBusy)return;
        seedLock(true);
        let accepted=false;
        try{
            if(op!=='status'){
                seedReset();
                reportSeed('Aguardando confirmação do servidor…');
            }
            let job;
            try{
                job=(await seedPost('/api/files/seed-monitor/'+op+'?'+new URLSearchParams(params),body)).job;
            }catch(e){
                if(!(e instanceof TypeError)&&e.name!=='TimeoutError')throw e;
                reportSeed('Conexão interrompida. Consultando a tarefa sem reenviar…');
                job=(await seedPost('/api/files/seed-monitor/status',new Blob([]))).job;
                if(!job)throw Error('Tarefa não confirmada. Reabra Arquivos antes de repetir.');
            }
            if(!job)return;
            accepted=true;
            seedReset();
            seedEl('root').value=job.root;
            seedLast={root:job.root,folder:job.folder,msg:job.folder};
            seedEl('details').hidden=false;
            seedEl('info').textContent=job.root+' / '+job.folder;
            if(job.state!=='running' && op==='status' && !seedEl('root').value){
                reportSeed('Última tarefa em volume indisponível. Reconecte o disco e atualize Arquivos.','error');
                seedLast=null;return;
            }
            for(;;){
                showJob(job);
                if(job.state!=='running')break;
                await new Promise(r=>setTimeout(r,1800));
                try{
                    const next=(await seedPost('/api/files/seed-monitor/status',new Blob([]))).job;
                    if(!next||next.id!==job.id)throw Error('A tarefa mudou ou o servidor reiniciou. Reabra Arquivos.');
                    job=next;
                }catch(e){
                    if(!(e instanceof TypeError)&&e.name!=='TimeoutError')throw e;
                    reportSeed('Sem conexão. Reconectando ao servidor…');
                    await new Promise(r=>setTimeout(r,3000));
                }
            }
            if(!seedEl('root').value){seedReset();seedLast=null;reportSeed('Volume indisponível. Reabra Arquivos.','error')}
            else {
                try{const d=await api('status');setFolders(d.folders);pending=d.job;if(pending){seedReset();seedLast=null;reportSeed(progress()+' · Envio pendente. Selecione a mesma origem para retomar.')}}catch(e){/* detalhes já exibidos */}
            }
        }catch(e){
            reportSeed(e.message+(accepted?' Consulte Arquivos novamente.':''),'error');
        }finally{seedLock(false)}
    }
    seedEl('meta').onchange=()=>{
        const f=seedEl('meta').files[0];if(!f||!seedLast||seedBusy)return;
        const {root,folder}=seedLast;
        void followCheck('scan',{root,folder},f);
    };
    seedEl('register').onclick=()=>{
        if(!seedReady||seedBusy)return;
        if(!confirm('Cadastrar o torrent pausado e verificar as peças no Transmission? O seed só poderá ser iniciado após a confirmação de 100%.'))return;
        void followCheck('register',{id:seedReady.id,confirm:'inplace'});
    };
    function importedFile(){
        if(!current||!retainedRoot(current.root)||current.path||selectedEntries.size!==1)return null;
        return visibleEntries.find(e=>selectedEntries.has(e.path)&&e.type==='file'&&
           /^Importacao-[a-f0-9]{20}\/[^/]+$/.test(e.path)&&e.import_delete===true && !e.torrent_ids?.length);
    }
    async function removeImport(){
        const e=importedFile();if(!e||loading||seedBusy||retainedBusy)return;
        const root=current.root,path=e.path;
        async function post(step,token){
            const res=await fetch('/api/files/import-delete/'+step,{method:'POST',credentials:'same-origin',
                headers:{'Content-Type':'application/json','X-CSRF-Token':getCsrfToken(),'X-Home-Server-Action':'1'},
                body:JSON.stringify({root,path,token})});
            const data=await res.json();
            if(!res.ok||!data.success)throw Error(data.message||'Confira a lista antes de repetir.');
            return data;
        }
        retainedBusy=true;seedLock(true);updateSelectionControls();
        try{
            const plan=await post('prepare');
            if(current?.root!==root||importedFile()?.path!==path)return;
            const label=root==='torrents'?'Interno':root.slice(18);
            if(!confirm(['Excluir definitivamente este arquivo, sem quarentena?',e.name,
                'Volume '+label+' · Importação '+path.slice(11,19),
                formatFileDate(e.modified_at)+' · '+formatFileSize(plan.bytes),'SHA-256 '+plan.sha256].join('\n')))return;
            const result=await post('execute',plan.token);
            window.alert(result.message);
        }catch(err){window.alert(err.message)}
        finally{
            seedReset();seedLast=null;retainedBusy=false;seedLock(false);
            if(current?.root===root)await loadDirectory(root,'',1);
            else updateSelectionControls();
        }
    }

    let storageVolumes = [];
    let discoveryFailed = false;
    let current = null;
    let requestVersion = 0;
    let loading = false;
    let creatingFolder = false;
    let folderTarget = null;
    let shareBusy = false;
    let downloadsShare = null;
    let downloadsShareVersion = 0;
    let downloadsShareMessage = "";
    let retainedBusy = false;

    const selectedEntries = new Set();

    let visibleEntries = [];

    const element = id =>
        document.getElementById(id);


    function makeElement(tag, className, text) {

        const node = document.createElement(tag);

        if (className) {
            node.className = className;
        }

        if (text !== undefined) {
            node.textContent = text;
        }

        return node;
    }


    function makeIcon(type) {

        const template = element(
            type === "directory"
                ? "files-folder-icon"
                : "files-file-icon"
        );

        return template.content.cloneNode(true);
    }


    function status(message, color = null) {

        setText("files-status", message);
        setColor("files-status", color);
    }


    function formatFileSize(bytes) {

        if (bytes === null) {
            return "Pasta";
        }

        const units = ["B", "KiB", "MiB", "GiB", "TiB"];

        let value = bytes;
        let index = 0;

        while (
            value >= 1024 &&
            index < units.length - 1
        ) {

            value /= 1024;
            index++;
        }

        return formatNumber(value, 2) + " " + units[index];
    }


    function formatFileDate(timestamp) {

        return new Date(
            timestamp * 1000
        ).toLocaleString("pt-BR");
    }


    function updateStorage(storage) {
        const ext = document.getElementById('hh20-file-external');
        if (ext) {
            ext.replaceChildren();
            const volumes = storageVolumes.filter(v => v.type === 'external');
            if (!volumes.length) ext.append(makeElement('p','section-note', discoveryFailed ? 'Consulta indisponível' : 'Não conectado'));
            for (const [i,v] of volumes.entries()) {
                if (volumes.length > 1) ext.append(makeElement('h3','','Volume '+(i+1)));
                if (!v.available) { ext.append(makeElement('p','section-note','Não disponível')); continue; }
                const grid=makeElement('div','metrics-grid');
                for (const [label,value,color] of [['Capacidade total',formatUnit(v.total_gib,'GiB'),''],['Espaço utilizado',formatUnit(v.used_gib,'GiB'),''],['Espaço disponível',formatUnit(v.free_gib,'GiB'),'text-green'],['Ocupação',formatUnit(v.used_percent,'%',1),'']]) {
                    const d=makeElement('div','card');
                    d.append(makeElement('span','metric-label',label),makeElement('div','metric-value '+color,value));
                    if (label === 'Ocupação') {
                        const progress=makeElement('div','files-storage-progress');
                        const fill=makeElement('div','files-volume-fill');
                        fill.style.width=Math.max(0,Math.min(100,Number(v.used_percent)||0))+'%';
                        fill.style.background='var(--green)'; progress.append(fill); d.append(progress);
                    }
                    grid.append(d);
                }
                ext.append(grid);
            }
        }

        if (!storage || !storage.available) {

            for (const id of [
                "total", "used", "free", "percent"
            ]) {

                setText(`files-storage-${id}`, "--");
            }

            setProgress("files-storage-fill", 0);

            return;
        }

        setText(
            "files-storage-total",
            formatUnit(storage.total_gib, "GiB")
        );

        setText(
            "files-storage-used",
            formatUnit(storage.used_gib, "GiB")
        );

        setText(
            "files-storage-free",
            formatUnit(storage.free_gib, "GiB")
        );

        setText(
            "files-storage-percent",
            formatUnit(storage.used_percent, "%", 1)
        );

        setProgress(
            "files-storage-fill",
            storage.used_percent
        );
    }


    function legacyRoot(rootId) {

        return rootId === "files" ||
            rootId === "torrents";
    }


    function canFileOperation(rootId, operation) {

        if (![
            "copy",
            "move",
            "rename",
            "delete"
        ].includes(operation)) {

            return false;
        }

        const root = roots.find(
            item => item.id === rootId
        );

        if (!root || root.available !== true) {

            return false;
        }

        if (rootId === "files") {

            return root[`can_${operation}`] === true;
        }

        if (rootId === "torrents") {

            return false;
        }

        return (
            root.external === true &&
            root.kind === "files" &&
            root[`can_${operation}`] === true
        );
    }


    function canUpload(rootId) {

        const root = roots.find(
            item => item.id === rootId
        );

        if (!root || !root.available) {
            return false;
        }

        return (rootId === "files" && root.can_upload === true) ||
            (
                root.external === true &&
                root.kind === "files" &&
                root.can_upload === true
            );
    }


    function canCreateDirectory(rootId) {

        const root = roots.find(
            item => item.id === rootId
        );

        if (!root || !root.available) {
            return false;
        }

        return (rootId === "files" && root.can_create_directory === true) ||
            (
                root.external === true &&
                root.kind === "files" &&
                root.can_create_directory === true
            );
    }


    function renderRoots() {

        const internalContainer = element("hh201-internal-roots");
        const externalContainer = element("hh201-external-roots");
        internalContainer.replaceChildren();
        externalContainer.replaceChildren();

        const groups = new Map();

        for (const root of roots) {

            const volumeId =
                root.volume_id || "internal";

            if (!groups.has(volumeId)) {
                groups.set(volumeId, []);
            }

            groups.get(volumeId).push(root);
        }

        for (const [volumeId, groupRoots] of groups) {

            const volume = storageVolumes.find(
                item => item.id === volumeId
            );

            const external = volumeId !== "internal";

            const group = makeElement('div', 'hh201-root-group');
            if (external && volume?.volume_id) group.append(makeElement('p','section-note',`Volume: ${volume.volume_id}`));
            const grid = makeElement(
                "div",
                "files-roots"
            );

            for (const root of groupRoots) {

                const button = makeElement(
                    "button",
                    "files-root"
                );

                button.type = "button";

                button.disabled =
                    loading || !root.available;

                button.classList.toggle(
                    "selected",
                    current?.root === root.id
                );

                button.append(
                    makeIcon("directory")
                );

                const info = makeElement(
                    "div",
                    "files-root-info"
                );

                const label = external
                    ? root.kind === "torrents"
                        ? "Torrents"
                        : "Arquivos gerais"
                    : root.name;

                const fullManagement = [
                    "copy",
                    "move",
                    "rename",
                    "delete"
                ].every(operation =>
                    canFileOperation(
                        root.id,
                        operation
                    )
                );

                const readOnly =
                    !fullManagement &&
                    !canUpload(root.id) &&
                    !canCreateDirectory(root.id);

                info.append(
                    makeElement(
                        "strong",
                        "",
                        label
                    ),
                    makeElement(
                        "small",
                        root.available && !readOnly
                            ? "text-green"
                            : "text-yellow",
                        !root.available
                            ? "Indisponível"
                            : external && fullManagement
                                ? "Gerenciamento disponível"
                            : external && canUpload(root.id)
                                ? "Pastas e upload disponíveis"
                            : external && canCreateDirectory(root.id)
                                ? "Criação de pastas disponível"
                                : readOnly
                                    ? "Somente leitura"
                                : "Disponível"
                    )
                );

                button.append(info);

                button.addEventListener("click", () => {
                    loadDirectory(root.id, "", 1);
                });

                grid.append(button);
            }

            group.append(grid);
            (external ? externalContainer : internalContainer).append(group);
        }

        if (discoveryFailed) {

            externalContainer.append(
                makeElement(
                    "p",
                    "section-note text-yellow files-volume-group",
                    "Não foi possível consultar os armazenamentos externos."
                )
            );
        }
    }


    function renderBreadcrumb() {

        const container = element("files-breadcrumb");

        container.replaceChildren();

        if (!current) {
            return;
        }

        const root = roots.find(
            item => item.id === current.root
        );

        const parts = current.display_parts ?? (current.path ? current.path.split("/") : []);
        const prefix = current.hidden_container ? current.hidden_container + "/" : "";

        const segments = [
            {
                name: root?.name || current.root,
                path: ""
            },

            ...parts.map((name, index) => ({
                name,
                path: prefix + parts.slice(0, index + 1).join("/")
            }))
        ];

        segments.forEach((segment, index) => {

            if (index > 0) {

                container.append(
                    makeElement("span", "", "/")
                );
            }

            const button = makeElement(
                "button",
                "files-crumb",
                segment.name
            );

            button.type = "button";

            button.disabled =
                loading || index === segments.length - 1;

            button.addEventListener("click", () => {

                loadDirectory(
                    current.root,
                    segment.path,
                    1
                );
            });

            container.append(button);
        });
    }


    function downloadSelection(entries) {
        if (!current || !entries.length) return;
        if (entries.length === 1 && entries[0].type === "file") {
            const p = new URLSearchParams({root:current.root,path:entries[0].path});
            window.open(`/api/files/download?${p}`,"_blank","noopener");
            return;
        }
        if (entries.length > 200) { window.alert("Selecione até 200 itens por download."); return; }
        const form = document.createElement("form");
        form.method="POST"; form.action="/api/files/download-zip"; form.target="_blank";
        function field(name,value){const input=document.createElement("input");input.type="hidden";input.name=name;input.value=value;form.append(input);}
        field("root",current.root);field("csrf_token",getCsrfToken());
        for(const entry of entries)field("path",entry.path);
        document.body.append(form);form.submit();form.remove();
    }

    function createDownloadLink(entry) {

        const link = makeElement(
            "a",
            "files-download-button"
        );

        const params = new URLSearchParams({
            root: current.root,
            path: entry.path
        });

        link.href = entry.type === "directory" ? "#" : `/api/files/download?${params}`;
        if (entry.type === "directory") link.addEventListener("click",event=>{event.preventDefault();downloadSelection([entry]);});

        link.target = "_blank";
        link.rel = "noopener";

        link.title = `Baixar ${entry.name}`;

        link.setAttribute(
            "aria-label",
            `Baixar ${entry.name}`
        );

        link.append(
            element("files-download-icon")
                .content.cloneNode(true),

            makeElement("span", "", "Baixar")
        );

        return link;
    }


    function compareEntries(a, b) {

        if (a.type !== b.type) {

            return a.type === "directory" ? -1 : 1;
        }

        const name = a.name.localeCompare(
            b.name,
            "pt-BR",
            {numeric: true, sensitivity: "base"}
        );

        const sort = element("files-sort").value;

        switch (sort) {

            case "name-desc":
                return -name;

            case "size":
                return (b.size_bytes ?? 0) -
                    (a.size_bytes ?? 0) || name;

            case "size-asc":
                return (a.size_bytes ?? 0) -
                    (b.size_bytes ?? 0) || name;

            case "date":
                return b.modified_at - a.modified_at || name;

            case "date-asc":
                return a.modified_at - b.modified_at || name;

            default:
                return name;
        }
    }


    function retainedRoot(root) {
        return root === "torrents" || (typeof root === "string" && root.startsWith("torrents-external-"));
    }

    function retainedSelection() {
        const entries = visibleEntries.filter(e => selectedEntries.has(e.path));
        if (!current || !retainedRoot(current.root) || !entries.length || entries.length !== selectedEntries.size || entries.length > 200) return [];
        if (!entries.every(e => e.retained_delete === true && e.path.split("/")[0] === entries[0].path.split("/")[0])) return [];
        return entries;
    }

    async function deleteRetainedSelection() {
        const entries = retainedSelection();
        if (retainedBusy || loading || !entries.length) return;
        const target = {root:current.root, path:current.path, page:current.page};
        const paths = entries.map(e=>e.path);
        retainedBusy = true;
        updateSelectionControls();
        const post = async (action, body) => {
            const response = await fetch("/api/files/retained-delete/"+action, {
                method:"POST", credentials:"same-origin", headers:{"Content-Type":"application/json","X-CSRF-Token":getCsrfToken(),"X-Home-Server-Action":"1"},
                body:JSON.stringify(body), cache:"no-store"
            });
            if (response.status===401) { window.location.replace("/login"); throw new Error("Sessão expirada."); }
            const data=await response.json().catch(()=>null);
            if(!response.ok || !data?.success) throw new Error(data?.message || "Operação não confirmada; atualize o explorador.");
            return data;
        };
        let reload = false;
        try {
            const plan = await post("prepare",{root:target.root,paths});
            if (!current || current.root!==target.root || current.path!==target.path || current.page!==target.page || paths.some(p=>!selectedEntries.has(p)) || selectedEntries.size!==paths.length) return;
            const preview = plan.preview.join("\n") + (plan.entry_count>plan.preview.length ? "\n..." : "");
            if (!window.confirm("EXCLUSÃO DEFINITIVA — sem quarentena\n\n"+plan.file_count+" arquivo(s), "+plan.directory_count+" pasta(s)\n"+formatFileSize(plan.bytes)+"\n\n"+preview+"\n\nExcluir somente os dados selecionados?")) return;
            reload=true;
            const result = await post("execute",{token:plan.token});
            window.alert(result.message);
        } catch (error) {
            reload=true;
            window.alert(error.message || "Operação não confirmada. Atualize o explorador antes de repetir.");
        } finally {
            retainedBusy=false;
            if(reload && current && current.root===target.root && current.path===target.path){
                // The current folder may have been removed with the last retained data.
                await loadDirectory(target.root,"",1);
            } else updateSelectionControls();
        }
    }

    function updateSelectionControls() {
        seedSync();

        const all = element("files-select-all");

        const count = selectedEntries.size;

        all.disabled =
            loading ||
            !current ||
            visibleEntries.length === 0;

        all.checked =
            visibleEntries.length > 0 &&
            visibleEntries.every(entry =>
                selectedEntries.has(entry.path)
            );

        all.indeterminate =
            !all.checked && count > 0;

        element("files-clear-selection").disabled =
            loading || count === 0;
        element("files-download-selection").disabled = loading || !current || count===0 || count>200 || !roots.find(r=>r.id===current.root)?.can_download;

        const managementAllowed =
            !loading &&
            !creatingFolder &&
            current !== null;

        for (const operation of [
            "copy",
            "move",
            "rename",
            "delete"
        ]) {

            const validSelection =
                operation === "rename"
                    ? count === 1
                    : count > 0;

            element(`files-${operation}`).disabled =
                !managementAllowed ||
                !validSelection ||
                !canFileOperation(
                    current?.root,
                    operation
                );
        }

        if (current && retainedRoot(current.root)) {
            const remove = element("files-delete");
            remove.disabled = !managementAllowed || retainedBusy || seedBusy || (!importedFile() && retainedSelection().length===0);
            remove.title = importedFile() ? "Excluir arquivo importado sem vínculo" : "Somente dados de um torrent removido e verificado por vez; exclusão definitiva.";
        } else element("files-delete").title = "";

        const chosen = visibleEntries.find(e=>e.type==="directory" && selectedEntries.has(e.path));
        const canManageShare = managementAllowed && count===1 && canCreateDirectory(current?.root) && !shareBusy;
        const isDownloads = current?.root === "downloads";
        const shareButton = element("files-share-existing");
        const unshareButton = element("files-unshare-existing");
        const feedback = element("files-downloads-share-status");
        shareButton.textContent = isDownloads ? "Compartilhar Downloads no DLNA" : "Compartilhar no DLNA";
        unshareButton.textContent = isDownloads ? "Parar de compartilhar Downloads" : "Parar de compartilhar";
        feedback.hidden = !isDownloads;
        if (isDownloads) {
            const ready = managementAllowed && !shareBusy && downloadsShare !== null;
            shareButton.disabled = !ready || !!downloadsShare?.folder;
            unshareButton.disabled = !ready || !downloadsShare?.folder;
            feedback.textContent = downloadsShareMessage || (downloadsShare === null ? "Consultando compartilhamento de Downloads..." : downloadsShare.folder ? "Downloads: compartilhamento configurado." : "Downloads: não compartilhado.");
        } else {
            shareButton.disabled = !canManageShare || chosen?.media_share!=="none";
            unshareButton.disabled = !canManageShare || chosen?.media_share!=="direct";
        }
        setText(
            "files-selected-count",
            `${count} itens selecionados`
        );
    }


    function clearSelection() {

        selectedEntries.clear();

        updateSelectionControls();
    }


    function renderProtection(entry, info) {

        if(entry.import_delete===true){
            info.append(makeElement('small','files-protection-label unknown','Importação sem vínculo · Exclusão disponível'));
        }else if(entry.import_bound){
            info.append(makeElement('small','files-protection-label protected','Importação vinculada · Use Remover na aba Torrents'));
        }else if(entry.path.startsWith('Importacao-') && entry.type==='file' && !entry.torrent_ids?.length){
            info.append(makeElement('small','files-protection-label unknown','Confira o Transmission e clique em Atualizar'));
        }else if (entry.retained_delete === true) {
            info.append(makeElement("small","files-protection-label unknown","Dados preservados — exclusão disponível após verificação"));
        } else if (entry.torrent_protection === "protected") {

            const ids = entry.torrent_ids.join(", ");

            info.append(
                makeElement(
                    "small",
                    "files-protection-label protected",
                    ids ? "Vinculado ao Transmission | ID: " + ids : "Raiz Torrents reservada"
                )
            );

        } else if (
            entry.torrent_protection !== "unlinked"
        ) {

            info.append(
                makeElement(
                    "small",
                    "files-protection-label unknown",
                    "Proteção não verificada"
                )
            );
        }
    }


    function renderEntries() {

        if (!current || loading) {
            return;
        }

        const container = element("files-entries");

        const search = element("files-search")
            .value.trim().toLocaleLowerCase("pt-BR");

        const entries = current.entries
            .filter(entry =>
                entry.name
                    .toLocaleLowerCase("pt-BR")
                    .includes(search)
            )
            .sort(compareEntries);

        visibleEntries = entries;

        setText(
            "files-protection-message",

            current.torrent_protection_available
                ? ""
                : "Transmission indisponível ou proteção não verificada. " +
                  "As operações de gerenciamento exigirão nova verificação."
        );

        container.replaceChildren();

        for (const entry of entries) {

            const directory = entry.type === "directory";

            const row = makeElement(
                "div",
                "files-entry"
            );

            row.classList.toggle(
                "selected",
                selectedEntries.has(entry.path)
            );

            const checkbox = makeElement(
                "input",
                "files-entry-checkbox"
            );

            checkbox.type = "checkbox";

            checkbox.checked =
                selectedEntries.has(entry.path);

            checkbox.setAttribute(
                "aria-label",
                `Selecionar ${entry.name}`
            );

            checkbox.addEventListener("change", () => {

                if (checkbox.checked) {

                    selectedEntries.add(entry.path);

                } else {

                    selectedEntries.delete(entry.path);
                }

                row.classList.toggle(
                    "selected",
                    checkbox.checked
                );

                updateSelectionControls();
            });

            const icon = makeElement(
                "div",
                directory
                    ? "files-entry-icon folder"
                    : "files-entry-icon"
            );

            icon.append(makeIcon(entry.type));

            const info = makeElement(
                directory ? "button" : "div",
                directory
                    ? "files-entry-info files-folder-open"
                    : "files-entry-info"
            );

            if (directory) {

                info.type = "button";

                info.addEventListener("click", () => {

                    loadDirectory(
                        current.root,
                        entry.path,
                        1
                    );
                });
            }

            info.append(
                makeElement(
                    "strong",
                    "files-entry-name",
                    entry.name
                ),

                makeElement(
                    "small",
                    "files-entry-date",
                    formatFileDate(entry.modified_at)
                )
            );

            const size = makeElement(
                "span",
                "files-entry-size",
                formatFileSize(entry.size_bytes)
            );

            renderProtection(entry, info);
            const labels={direct:"Compartilhamento DLNA configurado", inherited:"Compartilhamento DLNA herdado", contains:"Contém compartilhamento DLNA"};
            if(labels[entry.media_share]) info.append(makeElement("small","files-media-label",labels[entry.media_share]));

            row.append(
                checkbox,
                icon,
                info,
                size
            );

            if (roots.find(r=>r.id===current.root)?.can_download) {
                const download=createDownloadLink(entry);
                const batch=entry.path.split('/')[0];
                if((current.root==='torrents'||current.root.startsWith('torrents-external-')) &&
                   !current.path && /^Importacao-[0-9a-f]{20}$/.test(batch) && entry.path.includes('/')){
                    const box=document.createElement('div');
                    box.style.cssText='display:flex;gap:6px;align-items:center;flex-wrap:wrap';
                    const btn=document.createElement('button');
                    btn.type='button';btn.className='upload-secondary-button';btn.textContent='Conferir arquivos';
                    const rid=current.root;
                    btn.onclick=()=>{
                        if(seedBusy)return;
                        if(current?.root!==rid)return;
                        selectedEntries.clear();selectedEntries.add(entry.path);
                        seedSelectionKey='';renderEntries();
                        if(!seedLast||seedLast.folder!==batch)return;
                        seedEl('panel').scrollIntoView({block:'center'});
                        seedEl('preview').click();
                    };
                    box.append(btn,download);row.append(box);
                }else row.append(download);
            }

            container.append(row);
        }

        if (entries.length === 0) {

            const empty = makeElement(
                "div",
                "files-empty"
            );

            empty.append(makeIcon("directory"));

            empty.append(
                makeElement(
                    "p",
                    "",
                    search
                        ? "Nenhum resultado nesta página."
                        : "Esta pasta está vazia."
                )
            );

            container.append(empty);
        }

        updateSelectionControls();

        setText(
            "files-summary",
            `${entries.length} de ${current.entries.length} ` +
            `itens nesta página | ` +
            `${current.total_items} itens no diretório`
        );
    }


    function updateControls() {

        element("files-parent").disabled =
            loading || !current || current.parent === null;

        element("files-previous").disabled =
            loading || !current || current.page <= 1;

        element("files-next").disabled =
            loading || !current ||
            current.page >= current.total_pages;

        element("files-refresh").disabled =
            loading || creatingFolder;

        element("files-new-folder").disabled =
            loading ||
            creatingFolder ||
            !current ||
            !canCreateDirectory(current.root);

        element("files-search").disabled =
            loading || !current;

        element("files-sort").disabled =
            loading || !current;

        setText(
            "files-page",
            current
                ? `Página ${current.page} de ${current.total_pages}`
                : "Página --"
        );

        renderRoots();
        renderBreadcrumb();
        updateSelectionControls();

        document.dispatchEvent(
            new CustomEvent(
                "ahs:directory-changed",
                {
                    detail: (
                        current &&
                        !loading &&
                        !creatingFolder &&
                        canUpload(current.root)
                    ) ? {
                        root: current.root,
                        path: current.path,
                        can_upload: true,
                        max_file_size_bytes: (
                            roots.find(
                                item => item.id === current.root
                            )?.max_file_size_bytes ?? null
                        )
                    } : null
                }
            )
        );
    }


    async function loadDirectory(root, path = "", page = 1) {

        const version = ++requestVersion;
        downloadsShareVersion++;
        downloadsShare = null;
        downloadsShareMessage = "";

        loading = true;

        visibleEntries = [];

        clearSelection();

        setText(
            "files-protection-message",
            ""
        );

        updateControls();

        setText("files-entries", "Carregando arquivos...");

        setText("files-summary", "");

        status("Carregando", "blue");

        const params = new URLSearchParams({
            root,
            path,
            page: String(page)
        });

        try {

            const data = await fetchJSON(
                `/api/files/list?${params}`
            );

            if (version !== requestVersion) {
                return;
            }

            if (!data.available) {

                throw new Error("Diretório indisponível");
            }

            current = data;

            element("files-search").value = "";

            status("Conectado", "green");

        } catch (error) {

            if (version !== requestVersion) {
                return;
            }

            current = null;

            status("Falha na consulta", "red");

            setText(
                "files-entries",
                "Não foi possível acessar o diretório."
            );

            console.error(error);

        } finally {

            if (version === requestVersion) {

                loading = false;

                updateControls();

                renderEntries();
                if (current?.root === "downloads" && !shareBusy) void refreshDownloadsShare();
            }
        }
    }


    async function loadRoots() {

        if (loading || creatingFolder) {
            return;
        }

        const previous = current;

        loading = true;

        visibleEntries = [];

        clearSelection();

        setText(
            "files-protection-message",
            ""
        );

        updateControls();

        status("Carregando", "blue");

        try {

            const data = await fetchJSON("/api/files/roots");

            roots = data.roots;seedRoots(roots);
            if(!checkedOnLoad&&!seedBusy){checkedOnLoad=true;void followCheck('status')}

            storageVolumes = Array.isArray(
                data.storage_volumes?.volumes
            )
                ? data.storage_volumes.volumes
                : [];

            discoveryFailed =
                data.storage_volumes?.discovery_available
                    === false;

            updateStorage(data.storage);

            const root = roots.find(item =>
                item.available && item.id === previous?.root
            ) || roots.find(item => item.available);

            loading = false;

            if (root) {

                await loadDirectory(
                    root.id,
                    root.id === previous?.root
                        ? previous.path
                        : "",
                    1
                );

            } else {

                current = null;

                status("Armazenamento indisponível", "yellow");

                setText(
                    "files-entries",
                    "Nenhum diretório disponível."
                );
            }

        } catch (error) {

            roots = [];
            storageVolumes = [];
            discoveryFailed = true;
            current = null;
            visibleEntries = [];
            selectedEntries.clear();

            updateStorage(null);

            setText(
                "files-entries",
                "Armazenamentos indisponíveis. Atualize o explorador."
            );

            status("Falha na conexão", "red");

            setText(
                "files-summary",
                "Não foi possível atualizar o armazenamento."
            );

            console.error(error);

        } finally {

            loading = false;

            updateControls();

            renderEntries();
        }
    }


    function openFolderDialog() {

        if (
            loading ||
            creatingFolder ||
            !current ||
            !canCreateDirectory(current.root)
        ) {

            return;
        }

        folderTarget = {
            root: current.root,
            path: current.path
        };

        const selectedRoot = roots.find(
            item => item.id === current.root
        );

        const location = (
            selectedRoot?.name || "Arquivos gerais"
        ) + (
            current.path
                ? " / " + current.path
                : ""
        );

        setText(
            "files-folder-location",
            location
        );

        setText(
            "files-folder-message",
            ""
        );

        element("files-folder-name").value = "";

        element("files-folder-share-media").checked = false;
        element("files-folder-media-type").value = "all";
        element("files-folder-media-type").disabled = true;

        const dialog = element("files-folder-dialog");

        dialog.showModal();

        element("files-folder-name").focus();
    }


    function closeFolderDialog() {

        if (creatingFolder) {
            return;
        }

        element("files-folder-dialog").close();

        folderTarget = null;
    }


    function setFolderBusy(busy) {

        creatingFolder = busy;

        element("files-folder-submit").disabled = busy;

        element("files-folder-cancel").disabled = busy;

        element("files-folder-name").disabled = busy;

        element("files-folder-share-media").disabled = busy;
        element("files-folder-media-type").disabled = busy || !element("files-folder-share-media").checked;

        setText(
            "files-folder-submit",
            busy ? "Criando..." : "Criar pasta"
        );

        updateControls();
    }


    // Downloads remains read-only. This API only manages the existing DLNA registration.
    const downloadsShareUrl = "/api/media/folders/manage";
    async function readDownloadsShare() {
        const response = await fetch(downloadsShareUrl, {cache:"no-store", signal:AbortSignal.timeout(20000)});
        const state = await response.json().catch(()=>null);
        if (!response.ok || state?.success !== true || !Array.isArray(state.folders) || typeof state.revision !== "string" || !state.revision) {
            throw new Error(state?.message || "Não foi possível consultar o compartilhamento de Downloads.");
        }
        const matches = state.folders.filter(f=>f.root === "downloads");
        if (matches.length > 1 || matches.some(f=>f.relative !== "" || f.native !== false || f.removable !== true || typeof f.id !== "string" || !/^share-[a-f0-9]{32}$/.test(f.id))) {
            throw new Error("Registro de Downloads inesperado. Consulte o Servidor de mídia.");
        }
        return {revision:state.revision, folder:matches[0] || null};
    }

    async function refreshDownloadsShare(message = "") {
        if (current?.root !== "downloads" || loading || shareBusy) return;
        const version = ++downloadsShareVersion;
        downloadsShare = null;
        downloadsShareMessage = "";
        updateSelectionControls();
        try {
            const state = await readDownloadsShare();
            if (version !== downloadsShareVersion || current?.root !== "downloads" || loading || shareBusy) return;
            downloadsShare = state;
            downloadsShareMessage = message;
        } catch (error) {
            if (version !== downloadsShareVersion || current?.root !== "downloads" || loading || shareBusy) return;
            downloadsShareMessage = error.message + " Atualize o explorador para tentar novamente.";
        } finally {
            if (version === downloadsShareVersion && current?.root === "downloads" && !loading && !shareBusy) updateSelectionControls();
        }
    }

    async function changeDownloadsShare(action) {
        if (current?.root !== "downloads" || loading || creatingFolder || shareBusy || !downloadsShare || !["add","remove"].includes(action)) return;
        const previous = downloadsShare;
        if ((action === "add") === !!previous.folder) return;
        const version = requestVersion;
        shareBusy = true;
        downloadsShareVersion++;
        downloadsShareMessage = "Verificando compartilhamento...";
        updateSelectionControls();
        let message = "";
        try {
            const state = await readDownloadsShare();
            if (current?.root !== "downloads" || loading || version !== requestVersion) return;
            if (state.revision !== previous.revision || state.folder?.id !== previous.folder?.id) {
                message = "Configuração alterada em outra tela. Confira o estado e tente novamente.";
                return;
            }
            const prompt = action === "add"
                ? "Compartilhar todos os vídeos, músicas e imagens da pasta Downloads do Android, inclusive arquivos pessoais, na rede local sem autenticação? O DLNA pode reiniciar e interromper reproduções."
                : "Parar de compartilhar toda a pasta Downloads do Android? Os arquivos serão preservados. O DLNA pode reiniciar e interromper reproduções.";
            if (!window.confirm(prompt)) return;
            const payload = action === "add" ? {action:"add",root:"downloads",relative:"",type:"all"} : {action:"remove",id:state.folder.id};
            downloadsShareMessage = "Aplicando configuração...";
            updateSelectionControls();
            const response = await fetch(downloadsShareUrl,{method:"POST",headers:{"Content-Type":"application/json","X-CSRF-Token":getCsrfToken(),"X-Home-Server-Action":"1"},body:JSON.stringify({...payload,expected_revision:state.revision,confirm:true}),signal:AbortSignal.timeout(60000)});
            const result = await response.json().catch(()=>null);
            if (!response.ok || result?.success !== true) throw new Error(result?.message || "Alteração não confirmada. Confira o estado antes de repetir.");
            message = action === "add" ? "Downloads: compartilhamento salvo. Aguarde a indexação do DLNA." : "Downloads: compartilhamento removido; arquivos preservados.";
        } catch (error) {
            message = error.message || "Alteração não confirmada. Confira o estado antes de repetir.";
        } finally {
            shareBusy = false;
            downloadsShare = null;
            downloadsShareMessage = "";
            updateSelectionControls();
            if (current?.root === "downloads" && !loading) await refreshDownloadsShare(message);
        }
    }

    async function shareFolder(root, relative, type) {
        const url = "/api/media/folders/manage";
        const response = await fetch(url, {cache:"no-store", signal:AbortSignal.timeout(20000)});
        const state = await response.json().catch(()=>null);
        if (!response.ok || !state?.success) throw new Error(state?.message || "Servidor de mídia indisponível.");
        if (!state.general_roots.some(item=>item.id===root)) throw new Error("Armazenamento indisponível.");
        const inherited=state.folders.some(f=>f.root===root && (f.relative===relative || relative.startsWith(f.relative+"/")));
        if (inherited) return "A pasta já pertence a um compartilhamento.";
        const saved=await fetch(url,{method:"POST",headers:{"Content-Type":"application/json","X-CSRF-Token":getCsrfToken(),"X-Home-Server-Action":"1"},
            body:JSON.stringify({action:"add",root,relative,type,expected_revision:state.revision,confirm:true}),signal:AbortSignal.timeout(60000)});
        const result=await saved.json().catch(()=>null);
        if (!saved.ok || !result?.success) throw new Error(result?.message || "Compartilhamento não confirmado. Atualize o servidor de mídia.");
        return "Pasta compartilhada. A indexação pode levar alguns instantes.";
    }

    async function shareCreatedFolder(target, created, type) {
        const relative=target.path ? target.path+"/"+target.name : target.name;
        if (created.path!==relative || created.root!==target.root) throw new Error("Caminho da pasta criada não confirmado.");
        return shareFolder(target.root,relative,type);
    }

    async function createFolder(event) {

        event.preventDefault();

        if (
            creatingFolder ||
            !folderTarget ||
            loading
        ) {

            return;
        }

        if (!canCreateDirectory(folderTarget.root)) {

            setText(
                "files-folder-message",
                "Armazenamento indisponível. Atualize o explorador."
            );

            return;
        }

        const name = element(
            "files-folder-name"
        ).value;

        if (!name.trim()) {

            setText(
                "files-folder-message",
                "Informe o nome da pasta."
            );

            return;
        }

        const target = {
            ...folderTarget,
            name
        };

        const shareMedia = element(
            "files-folder-share-media"
        ).checked;

        let success = false;
        let expired = false;

        setFolderBusy(true);

        setText(
            "files-folder-message",
            "Criando pasta..."
        );

        try {

            const response = await fetch(
                "/api/files/mkdir",
                {
                    method: "POST",

                    headers: {
                        "Content-Type": "application/json",
                        "X-CSRF-Token": getCsrfToken(),
                        "X-Home-Server-Action": "1"
                    },

                    body: JSON.stringify(target),

                    signal: AbortSignal.timeout(20000)
                }
            );

            if (response.status === 401) {

                expired = true;

                return;
            }

            const data = await response.json()
                .catch(() => null);

            if (
                response.status !== 201 ||
                data?.success !== true
            ) {

                setText(
                    "files-folder-message",

                    data?.message ||
                    `Resultado nao confirmado (HTTP ${response.status}). ` +
                    "Atualize o explorador antes de tentar novamente."
                );

                return;
            }

            success = true;

            if (shareMedia) {

                setText(
                    "files-folder-message",
                    "Configurando compartilhamento..."
                );

                try {

                    await shareCreatedFolder(target, data, element("files-folder-media-type").value);

                } catch (error) {

                    window.alert(
                        "A pasta foi criada, mas o compartilhamento " +
                        "não foi confirmado.\\n\\n" +
                        error.message +
                        "\\n\\nConfira a página Servidor de mídia."
                    );
                }
            }

        } catch (error) {

            setText(
                "files-folder-message",

                "Nao foi possivel confirmar a criacao. " +
                "Atualize o explorador antes de tentar novamente."
            );

            console.error(error);

        } finally {

            setFolderBusy(false);

            if (expired) {

                closeFolderDialog();

                window.location.replace("/login");

            } else if (success) {

                closeFolderDialog();

                await loadDirectory(
                    target.root,
                    target.path,
                    1
                );

            } else {

                element("files-folder-name").focus();
            }
        }
    }


    document.addEventListener("DOMContentLoaded", () => {

        persistSelectPreferences("files", ["files-sort"]);


        element("files-new-folder").addEventListener(
            "click",
            openFolderDialog
        );

        element("files-folder-cancel").addEventListener(
            "click",
            closeFolderDialog
        );

        element("files-folder-form").addEventListener(
            "submit",
            createFolder
        );

        element("files-folder-dialog").addEventListener(
            "cancel",
            event => {

                if (creatingFolder) {

                    event.preventDefault();
                }
            }
        );

        element("files-folder-dialog").addEventListener(
            "close",
            () => {

                folderTarget = null;
            }
        );


        element("files-search").addEventListener(
            "input",
            () => {

                clearSelection();

                renderEntries();
            }
        );

        element("files-download-selection").addEventListener("click",()=>{
            if (loading || !current || element("files-download-selection").disabled) return;
            const entries=visibleEntries.filter(e=>selectedEntries.has(e.path));
            if(entries.length!==selectedEntries.size){window.alert("Atualize a seleção antes de baixar.");return;}
            downloadSelection(entries);
        });
        element("files-select-all").addEventListener(
            "change",
            event => {

                if (loading || !current) {

                    return;
                }

                selectedEntries.clear();

                if (event.target.checked) {

                    for (const entry of visibleEntries) {

                        selectedEntries.add(entry.path);
                    }
                }

                renderEntries();
            }
        );

        function requestOperation(operation) {

            if (
                loading ||
                creatingFolder ||
                !current ||
                selectedEntries.size === 0
            ) {

                return;
            }

            if (!canFileOperation(
                current.root,
                operation
            )) {

                return;
            }

            if (
                operation === "rename" &&
                selectedEntries.size !== 1
            ) {

                return;
            }

            document.dispatchEvent(
                new CustomEvent(
                    "ahs:copy-selection",
                    {
                        detail: {
                            operation,
                            source_root: current.root,
                            source_paths: [
                                ...selectedEntries
                            ]
                        }
                    }
                )
            );
        }

        element("files-copy").addEventListener(
            "click",
            () => requestOperation("copy")
        );

        element("files-move").addEventListener(
            "click",
            () => requestOperation("move")
        );

        element("files-rename").addEventListener(
            "click",
            () => requestOperation("rename")
        );

        element("files-delete").addEventListener(
            "click",
            () => {
                if (importedFile()) removeImport(); else if (retainedRoot(current?.root)) deleteRetainedSelection();
                else requestOperation("delete");
            }
        );

        element("files-clear-selection").addEventListener(
            "click",
            () => {

                clearSelection();

                renderEntries();
            }
        );

        element("files-sort").addEventListener(
            "change", renderEntries
        );

        element("files-refresh").addEventListener(
            "click", loadRoots
        );

        element("files-parent").addEventListener("click", () => {

            if (current && current.parent !== null) {

                loadDirectory(
                    current.root,
                    current.parent,
                    1
                );
            }
        });

        element("files-previous").addEventListener("click", () => {

            if (current && current.page > 1) {

                loadDirectory(
                    current.root,
                    current.path,
                    current.page - 1
                );
            }
        });

        element("files-next").addEventListener("click", () => {

            if (current && current.page < current.total_pages) {

                loadDirectory(
                    current.root,
                    current.path,
                    current.page + 1
                );
            }
        });

        element("files-folder-share-media").addEventListener("change",()=>{
            element("files-folder-media-type").disabled=!element("files-folder-share-media").checked;
        });
        let shareTarget=null;
        element("files-share-existing").addEventListener("click",()=>{
            if (current?.root === "downloads") { void changeDownloadsShare("add"); return; }
            const entry=visibleEntries.find(e=>e.type==="directory" && selectedEntries.has(e.path));
            if (!entry || !current || !canCreateDirectory(current.root) || selectedEntries.size!==1 || entry.media_share!=="none" || shareBusy) return;
            shareTarget={root:current.root,relative:entry.path};
            setText("files-share-location",entry.path);
            setText("files-share-message","");
            element("files-share-type").value="all";
            element("files-share-dialog").showModal();
        });
        element("files-unshare-existing").addEventListener("click", async()=>{
            if (current?.root === "downloads") { await changeDownloadsShare("remove"); return; }
            const entry=visibleEntries.find(e=>e.type==="directory" && selectedEntries.has(e.path));
            if(!current || selectedEntries.size!==1 || entry?.media_share!=="direct" || shareBusy || !canCreateDirectory(current.root))return;
            const target={root:current.root,relative:entry.path}, view={root:current.root,path:current.path,page:current.page};
            if(!window.confirm("Parar de compartilhar esta pasta? Os arquivos serão preservados. Reproduções podem ser interrompidas."))return;
            shareBusy=true; updateSelectionControls();
            try{
                const url="/api/media/folders/manage";
                const state=await fetchJSON(url);
                const folder=state.folders.find(f=>!f.native && f.removable && f.root===target.root && f.relative===target.relative);
                if(!folder)throw new Error("Compartilhamento não encontrado. Atualize a página.");
                const response=await fetch(url,{method:"POST",headers:{"Content-Type":"application/json","X-CSRF-Token":getCsrfToken(),"X-Home-Server-Action":"1"},body:JSON.stringify({action:"remove",id:folder.id,expected_revision:state.revision,confirm:true}),signal:AbortSignal.timeout(60000)});
                const result=await response.json().catch(()=>null);
                if(!response.ok || !result?.success)throw new Error(result?.message || "Alteração não confirmada.");
                if(current?.root===view.root && current.path===view.path && current.page===view.page && !loading)await loadDirectory(view.root,view.path,view.page);
                status("Compartilhamento removido; arquivos preservados", "green");
            }catch(error){status(error.message,"red");}finally{shareBusy=false;updateSelectionControls();}
        });
        element("files-share-cancel").addEventListener("click",()=>element("files-share-dialog").close());
        element("files-share-dialog").addEventListener("cancel",e=>{if(element("files-share-confirm").disabled)e.preventDefault();});
        element("files-share-form").addEventListener("submit",async e=>{
            e.preventDefault(); if(!shareTarget || element("files-share-confirm").disabled)return;
            for(const id of ["files-share-confirm","files-share-cancel","files-share-type"])element(id).disabled=true;
            try {setText("files-share-message",await shareFolder(shareTarget.root,shareTarget.relative,element("files-share-type").value)); if(current?.root===shareTarget.root && !loading)await loadDirectory(current.root,current.path,current.page);}
            catch(error){setText("files-share-message",error.message);}
            finally{for(const id of ["files-share-confirm","files-share-cancel","files-share-type"])element(id).disabled=false;}
        });
        window.addEventListener("focus",()=>{ if (current?.root === "downloads" && !loading && !shareBusy) void refreshDownloadsShare(); });
        loadRoots();
    });

})();
