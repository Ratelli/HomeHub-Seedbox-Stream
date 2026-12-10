"""Bounded, isolated v1 magnet metadata retrieval; never start production payload."""
import base64
import binascii
import fcntl
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import stat
import subprocess
import tempfile
import threading
import time
from urllib.parse import parse_qsl, urlencode, urlsplit

from . import native_transmission_service as service
from . import torrent_manager_beta as manager

RPC_PORT = 19092
PEER_PORT = 51414
MAX_METAINFO = 2 * 1024**2
MAX_SECONDS = 120
_job = None
_lock = threading.RLock()


def parse_magnet(value):
    if not isinstance(value, str) or not 0 < len(value) <= 16384 or any(ord(c)<32 or ord(c)==127 for c in value):
        raise ValueError('Magnet invalido ou muito longo')
    value = value.strip()
    try:
        url = urlsplit(value)
        pairs = parse_qsl(url.query, keep_blank_values=True, max_num_fields=80, errors='strict')
    except (ValueError, UnicodeError):
        raise ValueError('Magnet invalido') from None
    if url.scheme != 'magnet' or url.netloc or url.path or url.fragment:
        raise ValueError('Informe um magnet:?xt=urn:btih:... valido')
    xt = [v for k,v in pairs if k=='xt']
    if len(xt)!=1 or not xt[0].lower().startswith('urn:btih:'):
        raise ValueError('Somente magnets BitTorrent v1 (BTIH) neste checkpoint')
    token=xt[0][9:]
    if re.fullmatch('[0-9a-fA-F]{40}',token): h=token.lower()
    elif re.fullmatch('[A-Za-z2-7]{32}',token):
        try: h=base64.b32decode(token.upper()).hex()
        except binascii.Error: raise ValueError('Infohash invalido') from None
    else: raise ValueError('Infohash invalido')
    trackers=[]
    for k,v in pairs:
        if k!='tr':continue
        if not v or len(v)>2048 or any(ord(c)<33 or ord(c)==127 for c in v):raise ValueError('Tracker invalido')
        try:
            t=urlsplit(v)
            if t.scheme not in ('http','https','udp') or not t.hostname or t.username or t.password or t.fragment:
                raise ValueError('Tracker invalido')
            t.port
        except ValueError:raise ValueError('Tracker invalido') from None
        if v not in trackers:trackers.append(v)
    if len(trackers)>32:raise ValueError('Limite de 32 trackers')
    # Strip arbitrary URL sources (xs/as/ws), direct peers and unknown extensions.
    # Preserve the literal urn:btih: prefix for Transmission compatibility.
    return h,'magnet:?xt=urn:btih:'+h+''.join('&'+urlencode([('tr',v)]) for v in trackers)


def _check_cancel(job):
    if job['cancel'].is_set():raise InterruptedError('Busca cancelada')


def _update(job, **values):
    with _lock:job.update(values)


def _expire_ready():
    if _job is not None and _job['state']=='ready' and time.monotonic()>=_job['expires']:
        _job.pop('content',None);_job.pop('preview',None)
        _job.update(state='cancelled',message='Selecao expirou; busque novamente')


def _public(job):
    result={k:job[k] for k in ('token','hash','state','progress','message')}
    if job['state']=='ready':result['preview']=job['preview']
    return result


def running():
    with _lock:
        _expire_ready()
        return _job is not None and _job['state'] in ('searching','cancelling','registering','ready')


def cancel_for_stop():
    # Called while production lifecycle guard is held. Do not wait for worker here.
    with _lock:
        if running() and _job['state']=='ready':
            _job.pop('content',None);_job.pop('preview',None)
            _job.update(state='cancelled',message='Servidor encerrado; selecao descartada')
        elif running():
            _job['cancel'].set()
            _job.update(state='cancelling',message='Encerrando busca de metadados')


def status(token):
    with _lock:
        _expire_ready()
        if not isinstance(token,str) or _job is None or not secrets.compare_digest(token,_job['token']):raise LookupError('Busca nao encontrada')
        return {'success':True,'job':_public(_job)}


def cancel(token):
    # Same ordering as final registration, to avoid racing a successful add.
    with service._guard, _lock:
        status(token)
        if _job['state']=='ready':
            _job.pop('content',None);_job.pop('preview',None)
            _job.update(state='cancelled',message='Selecao cancelada')
        elif _job['state']=='searching':
            _job['cancel'].set()
            _job.update(state='cancelling',message='Cancelamento solicitado')
        return {'success':True,'job':_public(_job)}


def _check_destination(root, identity=None):
    if root!='torrents':
        from .filecore.services.volume_registry import get_registered_identity
        actual=get_registered_identity(manager.external_id(root))
        if identity is not None and actual!=identity:raise PermissionError('Identidade do cartao mudou durante a busca')
        identity=actual
    with manager.root_directory(root,identity):pass
    return identity


def _check_duplicate(h):
    manager.check_live()
    items=manager.inventory()
    if any(t['hash_string']==h for t in items) or manager.registry_path(h).exists():
        raise FileExistsError('Torrent ou vinculo anterior ja cadastrado')
    if len(items)>=manager.MAX_TORRENTS:raise ValueError('Limite de torrents deste checkpoint')


def begin(value, root):
    global _job
    h,magnet=parse_magnet(value)
    with service._guard, _lock:
        if running():raise ValueError('Ja existe uma busca de magnet em andamento')
        _check_duplicate(h)
        identity=_check_destination(root)
        context=manager._context
        private=Path(str(context.getFilesDir().getAbsolutePath()))/'homehub-beta'/'transmission'
        executable=Path(str(context.getApplicationInfo().nativeLibraryDir))/'libtransmission_daemon.so'
        job={'token':secrets.token_hex(16),'hash':h,'state':'searching','progress':0.0,
             'message':'Buscando metadados em area privada','cancel':threading.Event(),
             'production':service._process,'root':root,'identity':identity,
             'private':private,'executable':executable,'magnet':magnet}
        _job=job
        try:threading.Thread(target=_worker,args=(job,),name='homehub-magnet',daemon=True).start()
        except BaseException:
            _job=None
            raise
        return {'success':True,'job':_public(job)}


class RPC:
    def __init__(self,password):
        self.auth='Basic '+base64.b64encode(('homehub-magnet:'+password).encode()).decode()
        self.sid=None

    def call(self,method,params=None,*,authenticated=True,timeout=5):
        headers={'Content-Type':'application/json'}
        if authenticated:headers['Authorization']=self.auth
        data=json.dumps({'jsonrpc':'2.0','id':1,'method':method,'params':params or {}}).encode()
        for _ in range(3):
            if self.sid:headers['X-Transmission-Session-Id']=self.sid
            conn=http.client.HTTPConnection('127.0.0.1',RPC_PORT,timeout=timeout)
            try:
                conn.request('POST','/transmission/rpc',data,headers)
                response=conn.getresponse()
                if response.status==401:raise PermissionError('RPC auxiliar nao autorizado')
                if response.status==409:
                    self.sid=response.getheader('X-Transmission-Session-Id')
                    if not self.sid:raise RuntimeError('RPC auxiliar sem sessao')
                    continue
                if response.status!=200:raise RuntimeError('RPC auxiliar indisponivel')
                body=response.read(MAX_METAINFO+1)
                if len(body)>MAX_METAINFO:raise ValueError('Resposta RPC auxiliar muito grande')
                result=json.loads(body)
                # Log only a known RPC method and a numeric error code; never remote messages, URLs or credentials.
                if isinstance(result,dict) and result.get('id')==1 and 'error' in result:
                    err=result['error']
                    code=err.get('code') if isinstance(err,dict) else None
                    if type(code) is int and -2147483648<=code<=2147483647:
                        safe_method=method if method in ('session_get','torrent_get','torrent_add','torrent_start','torrent_stop') else 'unknown'
                        service.record_guard('magnet_rpc_'+safe_method+'_error_'+str(code))
                if not isinstance(result,dict) or result.get('id')!=1 or 'error' in result or not isinstance(result.get('result'),dict):
                    raise RuntimeError('Resposta RPC auxiliar invalida')
                return result['result']
            finally:conn.close()
        raise RuntimeError('Negociacao RPC auxiliar falhou')


def _ports():
    for port,kind,host in [(RPC_PORT,socket.SOCK_STREAM,'127.0.0.1'),(PEER_PORT,socket.SOCK_STREAM,'0.0.0.0'),(PEER_PORT,socket.SOCK_DGRAM,'0.0.0.0')]:
        with socket.socket(socket.AF_INET,kind) as sock:
            if kind==socket.SOCK_STREAM:sock.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
            try:sock.bind((host,port))
            except OSError:raise RuntimeError('Porta auxiliar ocupada: '+str(port)) from None


def _sample(rpc,h,target):
    fields=['id','hash_string','status','metadata_percent_complete','downloaded_ever','download_dir','error','files']
    items=rpc.call('torrent_get',{'fields':fields}).get('torrents')
    if not isinstance(items,list) or len(items)!=1:raise RuntimeError('Inventario auxiliar inesperado')
    v=items[0]
    if v['hash_string']!=h or v['download_dir']!=str(target):raise PermissionError('Destino ou hash auxiliar divergente')
    if type(v['downloaded_ever']) is not int or v['downloaded_ever']!=0:raise PermissionError('Conteudo recebido antes da validacao')
    progress=v['metadata_percent_complete']
    if type(progress) not in (float,int) or not 0<=progress<=1:raise ValueError('Progresso invalido')
    return v


def _readonly(target, ident):
    st=target.lstat()
    if not stat.S_ISDIR(st.st_mode) or (st.st_dev,st.st_ino)!=ident or stat.S_IMODE(st.st_mode)!=0o500 or os.access(target,os.W_OK) or any(target.iterdir()):
        raise PermissionError('Protecao do diretorio auxiliar divergente')


def _read_metainfo(path,h):
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,'rb') as f:
        st=os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_nlink!=1 or not 0<st.st_size<=MAX_METAINFO:raise ValueError('Metainfo auxiliar invalido')
        content=f.read(MAX_METAINFO+1)
    m=manager.inspect(content)
    if m['hash']!=h:raise PermissionError('Infohash recuperado divergente')
    return content,m


def _terminate(proc):
    if proc is None:return
    if proc.poll() is None:
        proc.terminate()
        try:proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill();proc.wait(timeout=5)
    if proc.poll()!=0:raise RuntimeError('Encerramento auxiliar nao confirmado como normal')


def resolve(job):
    """No production RPC or public file writes during metadata retrieval."""
    private=job['private'];executable=job['executable'];h=job['hash']
    with executable.open('rb') as f:
        if hashlib.file_digest(f,'sha256').hexdigest()!=service.EXPECTED_SHA256:raise PermissionError('Binario auxiliar divergente')
    if shutil.disk_usage(private).free<256*1024**2:raise ValueError('Espaco interno insuficiente para metadados')
    # Lock inherited by child so a leftover helper cannot race a new one.
    fd=os.open(private/'magnet.lock',os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
    work=None;target=None;ident=None;proc=None
    try:
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        _check_cancel(job);_ports()
        work=Path(tempfile.mkdtemp(prefix='magnet-',dir=private))
        config=work/'config';config.mkdir(mode=0o700)
        target=work/'payload';target.mkdir(mode=0o500)
        s=target.lstat();ident=(s.st_dev,s.st_ino)
        _readonly(target,ident)
        password=secrets.token_urlsafe(48)
        settings={
            'rpc_enabled':True,'rpc_bind_address':'127.0.0.1','rpc_port':RPC_PORT,'rpc_url':'/transmission/',
            'rpc_authentication_required':True,'rpc_username':'homehub-magnet','rpc_password':password,
            'rpc_whitelist_enabled':True,'rpc_whitelist':'127.0.0.1','rpc_host_whitelist_enabled':True,'rpc_host_whitelist':'localhost',
            'peer_port':PEER_PORT,'peer_port_random_on_start':False,'port_forwarding_enabled':False,
            'dht_enabled':True,'pex_enabled':True,'lpd_enabled':False,'utp_enabled':False,'tcp_enabled':True,'preferred_transports':['tcp'],
            'watch_dir_enabled':False,'start_paused':True,'start_added_torrents':False,'scrape_paused_torrents_enabled':False,
            'download_dir':str(target),'incomplete_dir_enabled':False,'preallocation':0,'rename_partial_files':True,
            'speed_limit_down':64,'speed_limit_down_enabled':True,'speed_limit_up':64,'speed_limit_up_enabled':True,
            'peer_limit_global':10,'peer_limit_per_torrent':10,'alt_speed_enabled':False,'alt_speed_time_enabled':False,
            'cache_size_mib':4,'script_torrent_added_enabled':False,'script_torrent_done_enabled':False,'script_torrent_done_seeding_enabled':False,
            'trash_original_torrent_files':False,'umask':'077','message_level':2}
        service._write_json(config/'settings.json',settings)
        bundle,_=service.prepare_bundle(work)
        env={'CURL_CA_BUNDLE':str(bundle),'SSL_CERT_FILE':str(bundle),'PATH':'/system/bin','HOME':str(work),'ANDROID_ROOT':'/system','ANDROID_DATA':'/data','TMPDIR':str(work),'TR_SAVE_VERSION_FORMAT':'5','SSL_CERT_DIR':'/system/etc/security/cacerts'}
        _check_cancel(job)
        proc=subprocess.Popen([str(executable),'--foreground','--paused','--config-dir',str(config),'--rpc-bind-address','127.0.0.1','--port',str(RPC_PORT),'--auth','--allowed','127.0.0.1','--peerport',str(PEER_PORT),'--no-portmap','--dht','--no-lpd','--no-watch-dir'],cwd=str(work),env=env,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,close_fds=True,pass_fds=(fd,))
        rpc=RPC(password)
        fields=['version','peer_port','download_dir','incomplete_dir_enabled','start_added_torrents','dht_enabled','pex_enabled','preferred_transports','speed_limit_down','speed_limit_down_enabled','peer_limit_global','peer_limit_per_torrent','port_forwarding_enabled']
        deadline=time.monotonic()+15
        while True:
            _check_cancel(job)
            if proc.poll() is not None:raise RuntimeError('Daemon auxiliar encerrou')
            try:info=rpc.call('session_get',{'fields':fields},timeout=2);break
            except (OSError,http.client.HTTPException):
                if time.monotonic()>=deadline:raise RuntimeError('RPC auxiliar indisponivel') from None
                job['cancel'].wait(.25)
        expected={k:settings[k] for k in fields if k!='version'};expected['version']=service.VERSION
        if any(info.get(k)!=v or type(info.get(k)) is not type(v) for k,v in expected.items()):raise RuntimeError('Configuracao auxiliar divergente')
        try:rpc.call('session_get',{'fields':['version']},authenticated=False)
        except PermissionError:pass
        else:raise PermissionError('RPC auxiliar sem autenticacao')
        if rpc.call('torrent_get',{'fields':['id']}).get('torrents')!=[]:raise RuntimeError('Inventario auxiliar nao vazio')
        _check_cancel(job);_readonly(target,ident)
        added=rpc.call('torrent_add',{'filename':job['magnet'],'download_dir':str(target),'paused':True,'peer_limit':10},timeout=10).get('torrent_added')
        if not isinstance(added,dict) or added.get('hash_string')!=h:raise PermissionError('Cadastro auxiliar divergente')
        v=_sample(rpc,h,target)
        if v['status']!=0:raise PermissionError('Magnet auxiliar nao pausado')
        _check_cancel(job)
        if v['metadata_percent_complete']!=1:
            rpc.call('torrent_start',{'ids':[h]})
            deadline=time.monotonic()+MAX_SECONDS
            while True:
                _check_cancel(job);_readonly(target,ident)
                v=_sample(rpc,h,target)
                _update(job,progress=v['metadata_percent_complete'])
                if v['metadata_percent_complete']==1:break
                if v['error']:raise ValueError('Erro do magnet durante busca de metadados')
                if time.monotonic()>=deadline:raise ValueError('Metadados indisponiveis; verifique trackers e peers e tente novamente')
                job['cancel'].wait(.5)
        rpc.call('torrent_stop',{'ids':[h]},timeout=5)
        deadline=time.monotonic()+10
        while True:
            _check_cancel(job);v=_sample(rpc,h,target)
            if v['status']==0:break
            if time.monotonic()>=deadline:raise RuntimeError('Pausa auxiliar nao confirmada')
            job['cancel'].wait(.25)
        if v['metadata_percent_complete']!=1:raise RuntimeError('Metadados incompletos')
        _readonly(target,ident)
        # Stop the helper before accepting its generated file into production.
        _terminate(proc);proc=None
        _readonly(target,ident)
        metainfo_dir=config/'torrents'
        if metainfo_dir.is_symlink() or not metainfo_dir.is_dir():raise RuntimeError('Metainfo auxiliar ausente')
        saved=list(metainfo_dir.glob('*.torrent'))
        if len(saved)!=1 or saved[0].name!=h+'.torrent':raise RuntimeError('Metainfo auxiliar inesperado')
        content,m=_read_metainfo(saved[0],h)
        files=v.get('files')
        if not isinstance(files,list) or len(files)!=len(m['files']) or {f['name']:f['length'] for f in files}!=m['files']:
            raise PermissionError('Arquivos dos metadados divergentes')
        return content
    finally:
        try:
            _terminate(proc)
        finally:
            # Only delete our own private temporary tree after the helper exits.
            # Never touch storage roots or existing production files.
            try:
                if work is not None and (proc is None or proc.poll() is not None):
                    if target is not None and ident is not None:
                        _readonly(target,ident)
                        target.chmod(0o700)
                    shutil.rmtree(work)
            finally:os.close(fd)


def _worker(job):
    outcome='failed';message='Busca nao confirmada; consulte o inventario antes de repetir'
    try:
        content=resolve(job)
        _check_cancel(job)
        with service._guard, _lock:
            _check_cancel(job);manager.check_live()
            if service._process is not job['production']:raise InterruptedError('Servidor reiniciado durante a busca')
            _check_duplicate(job['hash']);_check_destination(job['root'],job['identity'])
            preview=manager.preview(content, job['root'])
            if preview['hash']!=job['hash']:raise ValueError('Infohash divergente')
            job.pop('magnet',None)
            job.update(state='ready',progress=1.0,message='Metadados validados; selecione os arquivos',
                       content=content,preview=preview,expires=time.monotonic()+600)
            service.record_guard('magnet_selection_ready')
            return
    except Exception as exc:
        if isinstance(exc,InterruptedError) or job['cancel'].is_set():outcome='cancelled';message='Busca cancelada'
        elif isinstance(exc,(ValueError,PermissionError,FileExistsError)):message=str(exc)[:240]
        else:message+=' ('+type(exc).__name__+')'
        service.record_guard('magnet_'+outcome+'_'+type(exc).__name__)
        with _lock:
            job.pop('magnet',None);job.pop('content',None);job.pop('preview',None)
            job.update(state=outcome,message=message)


def confirm(token, selection):
    with service._guard, _lock:
        status(token)
        job=_job
        if job['state']!='ready':raise ValueError('Busca nao esta pronta; consulte o estado')
        manager.selected_indices(selection,len(job['preview']['files']))
        if selection is None:raise ValueError('Selecao obrigatoria')
        manager.check_live()
        if service._process is not job['production']:raise PermissionError('Servidor reiniciado; busque novamente')
        _check_duplicate(job['hash']);_check_destination(job['root'],job['identity'])
        content=job.pop('content');job.pop('preview',None)
        job.update(state='registering',message='Cadastrando torrent pausado')
        try:
            result=manager.add(content,job['root'],selection,job['hash'])
            if result.get('success') is not True or result.get('hash')!=job['hash']:raise RuntimeError('Cadastro nao confirmado')
        except Exception as exc:
            job.update(state='failed',message='Cadastro nao confirmado; consulte o inventario')
            service.record_guard('magnet_failed_'+type(exc).__name__)
            raise
        job.update(state='done',message='Magnet adicionado e pausado')
        service.record_guard('magnet_registered_paused')
        return result
