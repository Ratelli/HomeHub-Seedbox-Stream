import os,sys,ast,io,json,hashlib,re,tempfile,threading,contextlib,types,sqlite3,stat,runpy
from pathlib import Path
from types import SimpleNamespace as NS
web=Path(sys.argv[1]) if len(sys.argv)>1 else Path('web')
temp=tempfile.TemporaryDirectory()
base=Path(temp.name)
root=base/'Torrents'
root.mkdir()
@contextlib.contextmanager
def opendir(rid,volume=None):
    fd=os.open(root,os.O_DIRECTORY|os.O_RDONLY)
    try:yield root,fd
    finally:os.close(fd)
def extract(file,keys,ns):
    t=ast.parse((web/file).read_text())
    t.body=[x for x in t.body if getattr(x,'name',None) in keys or (isinstance(x,ast.Assign) and getattr(x.targets[0],'id',None) in keys)]
    exec(compile(t,file,'exec'),ns)
env={'re':re}
extract('files_routes.py',{'_seed_write','SEED_FILES','SEED_BYTES','SEED_NODES','SEED_MANIFEST'},env)
extract('torrent_manager_beta.py',{'component','_reuse_parts','external_id'},env)
tm=NS(**{k:v for k,v in env.items() if k!='__builtins__'},root_directory=opendir,_registry_dir=base/'managed',service=NS(_guard=threading.Lock()),check_live=lambda:None,capacity=lambda *a:None,preparation_running=lambda:False,destination_file_limit=lambda rid:None)
vr=NS(get_registered_identity=lambda uid:'unit01')
ns=dict(tm=tm,volume_registry=vr,verify_external_file=lambda *a:None,_descriptor_mount_id=lambda fd:os.fstat(fd).st_dev,upload_slot=threading.Lock())
tree=ast.parse((web/'seed_transfer.py').read_text())
tree.body=[n for n in tree.body if not isinstance(n,ast.ImportFrom) or (not n.level and n.module!='flask')]
exec(compile(tree,'seed_transfer.py','exec'),ns)
rid='torrents-external-ABC'
def call(op,data=b'',owner='tester',**kw):
    with contextlib.closing(sqlite3.connect(base/'test.db')) as db,db:
        ns['connect'](db)
        return ns['process'](db,rid,owner,op,kw,data,env['_seed_write'])
def reject(fn):
    try:fn()
    except (OSError,ValueError,ns['Conflict']):return
    raise AssertionError('not rejected')
if __name__=='__main__':
    block=ns['BLOCK']
    meta=json.dumps([['teste/á',block+7,101],['teste/zero',0,102]]).encode()
    reject(lambda:call('begin',b'[["../test",1,1]]'))
    reject(lambda:call('begin',b'[["test",214748364801,1]]'))
    name=call('prepare')['folder']
    assert name in call('status')['folders']
    (root/name/'original').write_bytes(b'keep')
    job=call('begin',meta)
    token=job['token']
    reject(lambda:call('begin',meta.replace(b'101',b'103')))
    reject(lambda:call('begin',meta,owner='outro'))
    vr.get_registered_identity=lambda uid:'wrong'
    reject(lambda:call('status'))
    vr.get_registered_identity=lambda uid:'unit01'
    def push(idx,pos,data):
        return call('chunk',data,token=token,idx=str(idx),pos=str(pos))
    reject(lambda:push(0,0,b'short'))
    assert push(0,0,b'x'*block)['done']==block
    reject(lambda:push(0,0,b'x'*block))
    reject(lambda:call('finish',token=token))
    assert call('begin',meta)['pos']==block
    assert push(0,block,b'1234567')['idx']==1
    push(1,0,b'')
    final=root/call('finish',token=token)['folder']
    assert (final/'teste/á').read_bytes()==b'x'*block+b'1234567'
    assert (final/'teste/zero').stat().st_size==0
    assert call('status')['job']==None
    token=call('begin',meta)['token']
    push(0,0,b'x'*block)
    call('cancel',token=token)
    assert not (root/('.hh-upload-'+token)).exists()
    assert (root/name/'original').read_bytes()==b'keep'
    token=call('begin',meta)['token']
    (root/('.hh-upload-'+token)/'teste').symlink_to(root/name)
    reject(lambda:push(0,0,b'b'*block))
    assert list((root/name).iterdir())==[root/name/'original']
    print('OK limites, pasta no HD, origem divergente, volume trocado, dono, repeticao, retomada, arquivo vazio, integridade, cancelamento, link')

if __name__=='__main__':
    import stat
    test=dict(stat=stat,os=os)
    extract('torrent_manager_beta.py',{'_reuse_scan','ImportEntryError','_check_import_entry'},test)
    scan=test['_reuse_scan']
    sample=root/'sample.bin'
    sample.write_bytes(b'ok')
    with opendir(rid) as (_,fd):
        def read():
            return scan(fd,{'sample.bin':2},lambda f:None)
        def denied(*expected):
            try:read()
            except test['ImportEntryError'] as e:
                assert all(k in str(e) for k in expected) and 'sample.bin' not in str(e)
                return
            raise AssertionError('Acesso deveria ser recusado')
        assert read()=={'sample.bin':2}
        alias=root/'alias'
        os.link(sample,alias)
        denied('original','links=2','arquivo regular')
        alias.unlink()
        part=root/'sample.bin.part'
        part.mkdir()
        denied('(.part)','pasta')
        part.rmdir()
        part.symlink_to(sample)
        denied('link simbólico','(.part)')
        part.unlink()
        assert read()=={'sample.bin':2}
        try:test['_check_import_entry'](NS(st_mode=stat.S_IFREG,st_nlink=0,st_size=33554432),1,False)
        except test['ImportEntryError'] as e:assert 'links=0' in str(e)
        else:raise AssertionError()
    print('OK regular, links 0 e 2, pasta, link simbolico e .part')
    rid='torrents-external-RECHECK'
    size=2*block+7
    meta=json.dumps([['long-name.bin',size,102]]).encode()
    token=call('begin',meta)['token']
    stage=root/('.hh-upload-'+token)/'long-name.bin'
    push(0,0,b'a'*block)
    push(0,block,b'b'*block)
    def change_time():
        s=stage.stat()
        os.utime(stage,ns=(s.st_atime_ns,s.st_mtime_ns-10000000000))
    change_time()
    assert call('begin',meta)['compare']==0
    def compare(n,c):
        return call('compare',c*block,idx='0',cursor=str(n),token=token)
    reject(lambda:compare(block,b'b'))
    reject(lambda:compare(0,b'z'))
    assert compare(0,b'a')['compare']==block
    change_time()
    reject(lambda:compare(block,b'b'))
    assert push(0,2*block,b'1234567')['compare']==0
    assert compare(0,b'a')['compare']==block
    assert compare(block,b'b')['rechecked']
    assert call('begin',meta)['done']==2*block
    assert push(0,2*block,b'1234567')['idx']==1
    final=root/call('finish',token=token)['folder']
    assert (final/'long-name.bin').read_bytes()==b'a'*block+b'b'*block+b'1234567'
    print('OK 8 MiB retomados, divergencia de bytes, ordem, alteracao durante leitura, integridade final')

# DEV13: local picker grants access only to a selected descriptor.
def local_test():
    import importlib.util
    from unittest.mock import patch
    spec=importlib.util.spec_from_file_location('local_import',web/'local_import.py')
    local=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(local)
    with tempfile.TemporaryDirectory() as t:
        work=Path(t)
        dest=work/'out'
        dest.mkdir()
        source=work/'original'
        payload=os.urandom(2300001)
        source.write_bytes(payload)
        os.link(source,work/'hardlink')
        name='Amostra com espaços e acentuação.bin'
        with opendir_for_local(dest) as folder,source.open('rb') as stream:
            def run(label=name,limit=None,progress=lambda v:None,guard=lambda fd:None):
                return local.transfer(stream.fileno(),folder,label,limit,guard,progress)
            checkpoints=[]
            output=dest/run(progress=checkpoints.append)
            copied=output/name
            assert copied.read_bytes()==payload and copied.stat().st_nlink==1 and not copied.samefile(source)
            assert source.read_bytes()==payload and source.stat().st_nlink==2
            assert checkpoints==sorted(checkpoints) and checkpoints[-1]==99
            def blocked(fn):
                try:fn()
                except (ValueError,OSError,BufferError):pass
                else:raise AssertionError('Operacao indevida')
                assert list(dest.glob('Importacao-*'))==[output]
            for key in ('../fora','/absoluto','abc:stream','pasta/a','pasta\\a','.oculto','HH-config','a.','x'*241):
                blocked(lambda:run(key))
            blocked(lambda:run(limit=1024))
            with patch.object(local.os,'fstatvfs',return_value=NS(f_bavail=0,f_frsize=1)):
                blocked(run)
            with patch.object(local.os,'read',return_value=b''):
                blocked(run)
            original_write=os.write
            with patch.object(local.os,'write',side_effect=lambda fd,data:original_write(fd,b'x'*len(data))):
                blocked(run)
            with patch.object(local.secrets,'token_hex',return_value=output.name.split('-')[1]):
                blocked(run)
            def changed(p):
                if p<50:
                    with source.open('ab') as f:f.write(b'x')
            blocked(lambda:run(progress=changed))
            assert copied.read_bytes()==payload
            print('OK DEV13 copia independente, original preservado, nomes, espaco, limite, truncamento, corrupcao, colisao e troca de origem')
@contextlib.contextmanager
def opendir_for_local(path):
    fd=os.open(path,os.O_RDONLY|os.O_DIRECTORY)
    try:yield fd
    finally:os.close(fd)
local_test()

def monitor_test():
    import time
    module=NS(**runpy.run_path(str(web/'seed_monitor.py')))
    funcs={}
    extract('files_routes.py',{'_seed_pieces'},funcs)
    extract('torrent_manager_beta.py',{'_check_window'},funcs)
    window=funcs['_check_window']
    assert window({'seed_only':True,'total':88431232465})>12*3600
    assert window({'total':88431232465})>12*3600
    pieces=funcs['_seed_pieces']
    raw=b'abcdefghijk'
    hashes=b''.join(hashlib.sha1(raw[n:n+4]).digest() for n in range(0,len(raw),4))
    m=module.Monitor()
    owner=('test','generation')
    slot=threading.Lock()
    hold=threading.Event()
    ready=threading.Event()
    def worker(root,folder,data,register,report):
        assert data==((b'meta','identity') if register else b'meta') and folder=='abc'
        def update(n,i,k):
            if n==4:time.sleep(.4)
            report('read',len(raw),n,3,i,k)
            if n==4:
                ready.set()
                assert hold.wait(5)
        result=pieces([(io.BytesIO(raw[:2]),2),(io.BytesIO(raw[2:]),9)],4,hashes,update)
        assert result['complete'] and result['matched']==3
        return {'state':'registered'} if register else {'state':'ready','_identity':'identity'}
    def wait(state):
        for i in range(500):
            j=m.status(owner)
            if j['state']!='running':break
            time.sleep(.01)
        assert j['state']==state and not slot.locked(),j
        return j
    def fail(exc,**kw):
        try:m.start(owner,slot,worker,**kw)
        except exc:return
        raise AssertionError()
    first=m.start(owner,slot,worker,'disk','abc',b'meta')
    assert ready.wait(5) and slot.locked()
    assert m.status(owner)['done']==4 and not m.status(('test','new'))
    fail(module.Busy)
    hold.set()
    verified=wait('ready')
    assert '_identity' not in verified
    assert verified['checked']==verified['matched']==3 and verified['done']==11 and verified['id']==first['id']
    fail(module.Expired,ticket='bad')
    m.start(owner,slot,worker,ticket=verified['id'])
    wait('registered')
    assert not m.meta
    fail(module.Expired,ticket=verified['id'])
    assert not pieces([(io.BytesIO(b'z'+raw[1:]),11)],4,hashes)['complete']
    m.start(owner,slot,lambda *args:(_ for _ in ()).throw(OSError()))
    wait('error')
    m.end-=28801
    assert m.status(owner) is None
    print('OK DEV14 progresso, retomada de consulta, concorrencia, permissao, cadastro, divergencia, expiração e janela de 88 GB')
monitor_test()

def integration_check():
    # Exercise the actual stream/snapshot path using a local volume and stub daemon.
    tmpdir=tempfile.TemporaryDirectory()
    disk=Path(tmpdir.name)
    folder='Importacao-'+'f'*20
    (disk/folder).mkdir()
    source=disk/folder/'sample'
    source.write_bytes(b'abcdefg')
    entries={'sample':7}
    @contextlib.contextmanager
    def openroot(rid):
        with opendir_for_local(disk) as fd:yield disk,fd
    def scan(fd,files,guard,stamps):
        guard(fd)
        s=os.stat('sample',dir_fd=fd,follow_symlinks=False)
        stamps['sample']=(s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns)
        return {'sample':s.st_size}
    commits=[]
    def register(*args,**kw):
        with opendir_for_local(disk/folder) as fd:kw['seed_binding'][1](fd)
        commits.append(True)
        return dict(verifying=True,started=False)
    info={b'piece length':4,b'pieces':hashlib.sha1(b'abcd').digest()+hashlib.sha1(b'efg').digest()}
    manager=NS(inspect=lambda data:dict(files=entries,total=7,hash='mock'),
        BencodeReader=lambda data:NS(parse=lambda:{b'info':info}),_reuse_parts=lambda s:[s],
        reuse_preview=lambda *a:dict(preview=dict(same_size_files=1,file_count=1,part_files=0)),
        root_directory=openroot,storage=NS(DIR_FLAGS=os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW),
        _reuse_scan=scan,add=register)
    parts=ast.parse((web/'files_routes.py').read_text())
    parts.body=[f for f in parts.body if getattr(f,'name',None) in ('_seed_pieces','_seed_verify')]
    for f in parts.body:f.body=[v for v in f.body if not isinstance(v,ast.ImportFrom) or not v.level]
    methods=dict(SEED_BYTES=2**30,SEED_FILES=5000,_descriptor_mount_id=lambda fd:os.fstat(fd).st_dev)
    exec(compile(parts,'check','exec'),methods)
    updates=[]
    def check(reg):
        return methods['_seed_verify'](manager,'torrents',folder,b'x',reg,lambda *a:updates.append(a),lambda:None)
    assert check(False)['complete'] and not commits
    source.write_bytes(b'abcdefx')
    assert not check(False)['complete']
    methods['_seed_pieces']=lambda *a:(_ for _ in ()).throw(AssertionError('Leitura duplicada'))
    def scan(reg=False,expected=None):
        return methods['_seed_verify'](manager,'torrents',folder,b'x',reg,structure=True,expected=expected)
    ready=scan()
    assert ready['files']==1 and 'complete' not in ready and not commits
    source.write_bytes(b'abcdefg')
    os.utime(source,(1000000000,1000000000))
    try:scan(True,ready['identity'])
    except ValueError:pass
    else:raise AssertionError()
    assert not commits
    assert scan(True,scan()['identity'])['started'] is False and len(commits)==1
    source.write_bytes(b'short')
    try:scan()
    except ValueError:pass
    else:raise AssertionError()
    tmpdir.cleanup()
    print('OK DEV16 previa sem leitura de pecas, alteracao, tamanho, cadastro pausado')
integration_check()

def queue_and_delete_tests():
    def module(name,**kw):
        mod=types.ModuleType(name)
        mod.__dict__.update(kw)
        tree=ast.parse((web/(name+'.py')).read_text())
        tree.body=[x for x in tree.body if not (isinstance(x,ast.ImportFrom) and x.level)]
        exec(compile(tree,name,'exec'),mod.__dict__)
        return mod
    with tempfile.TemporaryDirectory() as folder:
        base=Path(folder)
        reg=base/'managed'
        reg.mkdir()
        disk=base/'disk'
        disk.mkdir()
        events=[]
        rows={}
        @contextlib.contextmanager
        def openroot(*a,**kw):
            with opendir_for_local(disk) as fd:yield disk,fd
        @contextlib.contextmanager
        def openchild(rid,root,fd,name,vi):
            with opendir_for_local(root/name) as f:yield f
        def rpc(method,args):
            h=args['ids'][0]
            row=rows[h]
            if method=='torrent_verify':
                assert not any(x['status'] in (1,2) for x in rows.values())
                row['status']=2
                row['homehub_verify_proof']=((row['homehub_verify_proof']>>3)+1)*8+2
            if method=='torrent_start':row['status']=6 if row['have_valid']==row['total_size'] else 4
            if method=='torrent_stop':row['status']=0
            if method=='torrent_remove':
                assert args['delete_local_data'] is False
                del rows[h]
            events.append((method,h))
        def noop(*a,**kw):pass
        service=NS(_guard=threading.RLock(),_process=NS(poll=lambda:None),_rpc=rpc,
                   _write_json=lambda p,v:p.write_text(json.dumps(v)),record_guard=noop,
                   read_resource_limits=noop,enforce_torrent_limits=noop)
        m=module('torrent_manager_beta',service=service,storage=NS(FAT_LIMIT=2**32-1,DIR_FLAGS=os.O_DIRECTORY|os.O_NOFOLLOW|os.O_RDONLY))
        deletion=module('torrent_delete_beta',m=m)
        m.expected_root=lambda rid:disk
        m._registry_dir=reg
        m.inventory=lambda *a:list(rows.values())
        m.find=lambda h,*a:rows[h].copy()
        m.root_directory=openroot
        m.open_child=openchild
        m.destination_file_limit=lambda rid:None
        m.capacity=m.check_live=noop
        m.__package__='mockhub'
        sys.modules['mockhub.filecore.services.external_root_access']=NS(
            _descriptor_mount_id=lambda fd:os.fstat(fd).st_dev,verify_external_file=noop)
        def fixture(i,seed,size):
            h='%040x'%i
            name=('Importacao-'+('%020x'%i)) if seed else 'hh-'+h
            path=disk/name
            path.mkdir()
            (path/'a').write_bytes(b'a'*size)
            st=path.stat()
            r=dict(hash=h,files={'a':size},total=size,directory=str(path),directory_identity=[st.st_dev,st.st_ino])
            if seed:r.update(seed_only=True,import_folder=name,reuse_pending=True)
            service._write_json(m.registry_path(h),r)
            rows[h]=dict(id=i,hash_string=h,status=0,metadata_percent_complete=1,download_dir=str(path),total_size=size,
                homehub_verify_proof=0,downloaded_ever=0,error=0,have_valid=size,have_unchecked=0,left_until_done=0,
                size_when_done=size,recheck_progress=0.0,piece_size=16,piece_count=1,file_stats=[dict(wanted=True)],files=[dict(name='a',length=size)])
            return h
        a,b,c,e=(fixture(1,True,4),fixture(2,False,5),fixture(3,True,3),fixture(4,True,6))
        for h in (a,c):m._remember(h,m.load_record(h),True)
        rows[b].update(have_valid=2,left_until_done=3)
        m.action(b,'resume')
        assert m._armed(b,m.load_record(b))
        rows[b]['status']=0
        def tick():m.resume_startup_pending()
        def finish(h):
            assert rows[h]['status']==2
            rows[h]['status']=0
            rows[h]['homehub_verify_proof']+=2
            tick()
        m._queue_seeds(m.inventory())
        assert list(m._seed_jobs)==[c,a,b]
        tick();tick()
        assert rows[c]['status']==2 and rows[a]['status']==0
        rows[c].update(have_valid=1,left_until_done=2)
        finish(c)
        assert c in m._restart_errors and rows[c]['status']==0
        tick();finish(a)
        assert rows[a]['status']==6
        tick()
        assert not any(k=='torrent_verify' and h==b for k,h in events)
        assert rows[b]['status']==4
        assert not any(k=='torrent_verify' and h==e for k,h in events)
        assert set(m._clean_candidates())=={a}
        def restart(saved):
            if saved:m._save_clean(saved)
            m._consume_clean(base)
            assert not (base/'verified-v1.state').exists()
            for row in rows.values():row.update(status=0,homehub_verify_proof=0)
            service._process=NS(poll=lambda:None)
            m._reuse_checks.clear()
            m._queue_seeds(m.inventory())
        m.action(c,'pause')
        for _ in range(2):
            saved=m._clean_candidates()
            assert set(saved)=={a}
            restart(saved)
            events.clear()
            tick()
            assert next(x for x in m.listing() if x['hash_string']==a)['clean_resume']
            assert rows[a]['status']==6 and events==[('torrent_start',a)],events
        restart(None)
        tick();assert rows[a]['status']==6
        assert m._seed_baseline(a)
        (reg/('seed-'+a+'.verified')).unlink()
        restart(None)
        tick();assert rows[a]['status']==2
        assert next(x for x in m.listing() if x['hash_string']==a)['restart_reason']=='no_receipt'
        finish(a)
        saved=m._clean_candidates()
        restart(saved)
        changed=Path(rows[a]['download_dir'])/'a'
        changed.write_bytes(b'bbbb')
        os.utime(changed,(1000000000,1000000000))
        tick();assert rows[a]['status']==2
        assert next(x for x in m.listing() if x['hash_string']==a)['restart_reason']=='metadata_changed'
        finish(a)
        restart(m._clean_candidates())
        rows[a].update(have_unchecked=1,have_valid=3)
        tick();assert rows[a]['status']==2
        assert next(x for x in m.listing() if x['hash_string']==a)['restart_reason']=='unchecked'
        rows[a].update(have_unchecked=0,have_valid=4)
        finish(a)
        rows[b]['have_unchecked']=1
        tick();assert rows[b]['status']==2
        rows[b].update(have_valid=5,left_until_done=0,have_unchecked=0)
        finish(b)
        restart(None)
        tick();tick()
        saved=m._clean_candidates()
        assert set(saved)=={a}
        restart(saved)
        tick();tick()
        assert rows[a]['status']==rows[b]['status']==6

        print('OK R1 reinicios limpos, queda, metadados alterados, bytes incertos, pausa e retomada sem navegador')
        assert rows[e]['status']==0 and not m._seed_jobs
        m.action(a,'pause')
        assert not m._armed(a,m.load_record(a))
        rows[b]['status']=0
        m._queue_seeds(m.inventory())
        m.action(c,'pause')
        assert c not in m._seed_jobs
        rows[b]['have_unchecked']=1
        tick();assert rows[b]['status']==2
        m.action(b,'pause')
        assert not m._armed(b,m.load_record(b)) and b not in m._seed_jobs
        m._seed_jobs.clear()
        from pathlib import Path as P
        row=rows[e]
        row.update(status=2,homehub_verify_proof=10,have_valid=0,left_until_done=6,recheck_progress=.32)
        r=m.load_record(e)
        events.clear()
        assert m._adopt_add_check(e,P(r['directory']),r,[0],noop)
        assert not events and not m._reuse_ticket(row,r,m._reuse_checks[e])
        assert m._reuse_observation(row,r)['verification_progress']==.32
        row.update(status=0,homehub_verify_proof=12)
        assert not m._reuse_ticket(row,r,m._reuse_checks[e])
        row.update(have_valid=6,left_until_done=0,downloaded_ever=1)
        assert not m._reuse_ticket(row,r,m._reuse_checks[e])
        row.update(downloaded_ever=0)
        assert m._reuse_ticket(row,r,m._reuse_checks[e])
        assert not events
        print('OK DEV16 retomada nativa, verificacao nativa em curso, bloqueio por divergencia e 0 B')
        for i,auto in [(51,True),(52,False)]:
            h=fixture(i,True,8)
            added=rows.pop(h)
            m.registry_path(h).unlink()
            m.inspect=lambda content:dict(hash=h,total=8,files={'a':8})
            def add_rpc(method,params):
                if method!='torrent_add':return rpc(method,params)
                assert params['paused'] is True and params['download_dir']==added['download_dir']
                rows[h]=added
                if auto:added.update(status=2,homehub_verify_proof=10)
                events.append((method,h))
                return {}
            events.clear()
            service._rpc=add_rpc
            result=m.add(b'mock',expected_hash=h,seed_binding=(P(added['download_dir']).name,noop))
            assert not result['started'] and result['verifying']
            assert events==[('torrent_add',h)]+([] if auto else [('torrent_verify',h)]),events
            assert not m._armed(h,m.load_record(h)) and not m._reuse_ticket(added,m.load_record(h),m._reuse_checks[h])
            added.update(status=0,homehub_verify_proof=12)
            assert m._reuse_ticket(added,m.load_record(h),m._reuse_checks[h])
            service._rpc=rpc
        print('OK DEV16 cadastro pausado, uma verificacao por cadastro, nenhuma partida automatica')
        path=Path(rows[a]['download_dir'])
        def deny(fn):
            try:fn()
            except PermissionError:return
            raise AssertionError('Operacao deveria ter sido recusada')
        token=deletion.prepare(a)['token']
        deny(lambda:deletion.execute(a,token))
        token=deletion.prepare(a)['token']
        (path/'extra').write_text('stay')
        deny(lambda:deletion.execute(a,token,confirm_import=True))
        assert (path/'a').exists() and a in rows
        (path/'extra').unlink()
        os.link(path/'a',base/'link')
        deny(lambda:deletion.prepare(a))
        (base/'link').unlink()
        token=deletion.prepare(a)['token']
        result=deletion.execute(a,token,confirm_import=True)
        assert result['files_deleted']==1 and not path.exists() and a not in rows
        deny(lambda:deletion.execute(a,token,confirm_import=True))
        partial=fixture(89,True,32)
        folder=Path(rows[partial]['download_dir'])
        rows[partial].update(have_valid=31,left_until_done=1,percent_done=31/32)
        full=folder/'a'
        part=folder/'a.part'
        part.write_bytes(b'x'*32)
        deny(lambda:deletion.prepare(partial))
        full.unlink()
        part.write_bytes(b'x'*31)
        deny(lambda:deletion.prepare(partial))
        part.write_bytes(b'x'*32)
        plan=deletion.prepare(partial)
        assert plan['files']==['a.part'] and plan['bytes']==32 and plan['imported']
        deny(lambda:deletion.execute(partial,plan['token']))
        plan=deletion.prepare(partial)
        part.rename(full)
        deny(lambda:deletion.execute(partial,plan['token'],confirm_import=True))
        assert full.is_file() and partial in rows
        full.rename(part)
        plan=deletion.prepare(partial)
        assert deletion.execute(partial,plan['token'],confirm_import=True)['files_deleted']==1
        assert not folder.exists() and partial not in rows
        print('OK DEV17 .part integral, 31/32, nomes simultaneos, tamanho, troca e dupla confirmacao')
        other=Path(rows[e]['download_dir'])
        m.action(e,'remove_keep')
        assert (other/'a').is_file() and e not in rows
        print('OK DEV15 fila, seed, download parcial, divergencia, pausa, original, confirmacao, links, alteracao, token e manter arquivos')
queue_and_delete_tests()

def qa_process_launch():
    # Exercise the production start/stop functions with real Popen and real log fds.
    import time
    from unittest.mock import patch
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp)
        exe=root/'libtransmission_daemon.so'
        exe.write_text('#!/bin/sh\necho launched\necho stderr-ok >&2\nexec /bin/sleep 30\n')
        exe.chmod(0o700)
        context=NS(getFilesDir=lambda:NS(getAbsolutePath=lambda:tmp),
                   getApplicationInfo=lambda:NS(nativeLibraryDir=tmp))
        pkg='test_r2'
        mods={}
        def add(key,**attrs):
            mod=types.ModuleType(key)
            mod.__dict__.update(attrs)
            mods[key]=mod
            return mod
        parent=add(pkg,__path__=[])
        s=add(pkg+'.native_transmission_service',__package__=pkg)
        add(pkg+'.native_transmission_probe',EXPECTED_SHA256=hashlib.sha256(exe.read_bytes()).hexdigest())
        add(pkg+'.android_ca_bundle',prepare_bundle=lambda d:(d/'bundle',1))
        consumed=[]
        parent.torrent_manager_beta=add(pkg+'.torrent_manager_beta',preparation_running=lambda:False,
            _consume_clean=consumed.append,init=lambda *a:0,cancel_preparation=lambda:None,_clean_candidates=lambda:{})
        parent.magnet_beta=add(pkg+'.magnet_beta',running=lambda:False,cancel_for_stop=lambda:None)
        add(pkg+'.filecore',__path__=[])
        add(pkg+'.filecore.services',storage=NS(configure=lambda ctx:None))
        with patch.dict(sys.modules,mods):
            file=web/'native_transmission_service.py'
            exec(compile(file.read_bytes(),str(file),'exec'),s.__dict__)
            folder=root/'homehub-beta'/'transmission'
            def rpc(method,args,authenticated=True):
                if not authenticated:raise PermissionError()
                return dict(version=s.VERSION,peer_port=s.PEER_PORT,
                    download_dir=str(folder/'checkpoint-downloads'),start_added_torrents=False)
            s._rpc=rpc
            s._port_free=lambda *a:None
            s.read_resource_limits=lambda:{}
            s._verify_network=lambda p:{}
            for i in range(2):
                try:
                    result=s.start(context)
                    assert result['daemon_started'],result
                    assert consumed==[folder]*(i+1)
                    for _ in range(100):
                        if (folder/'daemon.log').read_text()=='launched\nstderr-ok\n':break
                        time.sleep(.02)
                    else:raise AssertionError('Falha no redirecionamento de log')
                finally:
                    s.stop(planned=True)
                assert s._lock_fd is None and s._process is None
        print('OK R2 abertura do log, processo de teste, parada e reinicio')
qa_process_launch()

def tree_test():
    import importlib.util
    from unittest.mock import patch
    spec=importlib.util.spec_from_file_location('local_import',web/'local_import.py')
    L=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(L)
    with tempfile.TemporaryDirectory() as tmp:
        base=Path(tmp)
        src=base/'Álbum 17'
        dst=base/'Torrents'
        dst.mkdir()
        sub=src/'Nível 2'
        sub.mkdir(parents=True)
        file=sub/'Amostra com nome longo.bin'
        data=os.urandom(2200001)
        file.write_bytes(data)
        os.link(file,base/'ALBUM~1')
        (src/'zero').touch()
        (src/'a.txt').write_text('Olá')
        doc='HD-17:'+src.name
        class Input:
            def path(self,key):
                assert key==doc or key.startswith(doc+'/')
                return base/key.split(':')[1]
            def childrenJson(self,key,n):
                return json.dumps([[key+'/'+p.name,p.name,p.is_dir(),p.stat().st_size]
                    for p in self.path(key).iterdir()])
            def openReadFd(self,key):
                return os.open(self.path(key),os.O_RDONLY|os.O_NOFOLLOW)
        device=Input()
        with opendir_for_local(dst) as root:
            updates=[]
            def run(notify=lambda p,x:updates.append(p),guard=lambda d:None,limit=None):
                return L.copy_tree(device,doc,root,limit,guard,notify,lambda:None)
            result,count,size=run()
            output=dst/result
            copy=output/file.relative_to(base)
            assert copy.read_bytes()==data and not copy.samefile(file) and copy.stat().st_nlink==1
            assert (output/src.name/'zero').is_file() and count==3 and size==len(data)+4
            assert updates==sorted(updates) and 50 in updates
            def reject(**kw):
                try:run(**kw)
                except (L.Cancelled,OSError,ValueError,BufferError):pass
                else:raise AssertionError('copia indevida')
                assert list(dst.iterdir())==[output] and copy.read_bytes()==data
            def cancel(p,x):
                if p>=50:raise L.Cancelled()
            reject(notify=cancel)
            reject(limit=2048)
            with patch.object(os,'fstatvfs',return_value=NS(f_bavail=0,f_frsize=4096)):
                reject()
            with patch.object(L.secrets,'token_hex',return_value=result.split('-')[1]):
                reject()
            with patch.object(device,'childrenJson',return_value=json.dumps([[doc+'/../x','../x',False,1]])):
                reject()
            (src/'A.txt').write_bytes(b'x')
            reject()
            (src/'A.txt').unlink()
            def modify(p,x):
                if p==50:os.utime(file,(1000000000,1000000000))
            reject(notify=modify)
            write=os.write
            with patch.object(os,'write',side_effect=lambda fd,data:write(fd,b'x'*len(data))):
                reject()
            assert file.read_bytes()==data and file.stat().st_nlink==2
            class Many:
                def childrenJson(self,k,n):
                    return json.dumps([[k+'/'+str(i),str(i),False,1] for i in range(self.count)])
            many=Many()
            many.count=5000
            assert L.tree_plan(many,doc,None,lambda:None)[2]==5000
            many.count=5001
            try:L.tree_plan(many,doc,None,lambda:None)
            except L.Refused:pass
            else:raise AssertionError()
            print('OK DEV17 pasta, acentos, origem com 2 vinculos, vazio, copia, cancelamento, espaco, troca, corrupcao, colisao, 5000/5001')
tree_test()

def qa_quarantine17():
    n={'os':os,'stat':stat}
    extract('filecore/services/quarantine.py',{'calculate_expiration','DEFAULT_RETENTION_DAYS','ALLOWED_RETENTION_DAYS'},n)
    extract('filecore/services/quarantine_manifest.py',{'capture_manifest','ManifestConflict','fingerprint','MAX_MANIFEST_ENTRIES','MAX_MANIFEST_DEPTH'},n)
    for days in (1,3,7,15,30):
        assert n['calculate_expiration'](dict(state='moved',quarantined_at=100),days)==100+days*86400
    assert n['calculate_expiration'](dict(state='pending',quarantined_at=100)) is None
    with tempfile.TemporaryDirectory() as tmp,opendir_for_local(tmp) as d:
        f=Path(tmp)/'arquivo'
        f.write_bytes(b'abc')
        old=n['capture_manifest'](d,f.name)
        f.write_bytes(b'abcd')
        assert old!=n['capture_manifest'](d,f.name)
        os.link(f,Path(tmp)/'link')
        try:n['capture_manifest'](d,f.name)
        except n['ManifestConflict']:pass
        else:raise AssertionError()
    print('OK DEV17 quarentena: prazos, pendencia, arquivo alterado e link')
qa_quarantine17()

def qa_sample17():
    from amostra import gerar
    n={'hashlib':hashlib,'BencodeReader':runpy.run_path(str(web/'torrent_metainfo_beta.py'))['BencodeReader']}
    extract('torrent_manager_beta.py',{'inspect','component','MAX_FILES','METADATA_LIMIT','DIRECTORY_MARKER'},n)
    with tempfile.TemporaryDirectory() as tmp:
        dest=Path(tmp)/'Amostra'
        gerar(dest)
        data=(dest/'HomeHub-DEV17.torrent').read_bytes()
        info=n['BencodeReader'](data).parse()[b'info']
        files=n['inspect'](data)['files']
        assert len(files)==130
        raw=b''.join((dest/k).read_bytes() for k in files)
        step=info[b'piece length']
        assert b''.join(hashlib.sha1(raw[i:i+step]).digest() for i in range(0,len(raw),step))==info[b'pieces']
        print('OK DEV17 amostra 130 arquivos, 33 pecas')
qa_sample17()

def dev20():
    import secrets
    from unittest.mock import patch
    h=NS(**runpy.run_path(str(web/'history_store.py')))
    with tempfile.TemporaryDirectory() as tmp, patch("time.time",return_value=2000000000):
        db=Path(tmp)/'history.db'
        h.initialize_database(db)
        for age in (0,86400,86401,172801):
            h.save_metrics(dict(recorded_at=2000000000-age,battery_temperature=31.2),db)
        old=h.load_settings(db)
        reject(lambda:h.save_settings(db,5,24,old,False))
        assert h.load_settings(db)==old
        reject(lambda:h.cleanup_old_metrics(0,db))
        assert h.cleanup_old_metrics(db_path=db)==1
        h.save_settings(db,10,24,old,True)
        assert h.cleanup_old_metrics(db_path=db)==1
        status=h.get_history_status(db)
        assert status['total_records']==2 and status['first_record']==2000000000-86400
        assert '24h' in status['allowed_periods'] and '48h' not in status['allowed_periods']
        h.get_history('24h',db)
        h.get_history('5m',db)
    sess=dict(authenticated=True,expires_at=101,auth_generation='g',csrf_token='abc')
    req=NS(headers={},form={},endpoint='media_beta.service_action',method='POST',path='/api/media/service/start')
    a=dict(request=req,session=sess,time=lambda:100,secrets=secrets,get_auth_generation=lambda:'g',
           auth_bp=NS(before_app_request=lambda f:f),jsonify=lambda x:x)
    extract("auth_routes.py",{"require_authentication","is_valid_session","validate_csrf"},a)
    check=a["require_authentication"]
    assert check()[1]==403
    req.headers['X-CSRF-Token']='abc'
    assert check() is None
    saved=sess.copy()
    sess['expires_at']=100
    assert check()[1]==401 and not sess
    sess.update(saved);sess['auth_generation']='old'
    assert check()[1]==401 and not sess
    req.method='GET';req.path='/api/history/status'
    assert check()[1]==401
    events=[]
    def start(force_rebuild=False):events.append(('start',force_rebuild))
    media=dict(_guard=threading.RLock(),_accepting=True,_stop_locked=lambda:events.append('stop'),
               _start_locked=start,_overview_locked=lambda:{'service':{'status':'running'}})
    extract('native_media_service.py',{'command'},media)
    req.method='POST';req.host_url='http://test/';req.args={};req.is_json=True;req.content_length=16
    payload=dict(confirm=True)
    req.get_json=lambda silent:payload
    routes=dict(request=req,bp=NS(post=lambda _:lambda f:f),jsonify=lambda **kw:kw,media=NS(command=media['command']))
    extract('media_routes_beta.py',{'service_action'},routes)
    action=routes['service_action']
    req.headers['Origin']='http://test'
    assert action("restart")[1]==403
    req.headers['X-Home-Server-Action']='1'
    req.headers['Origin']='http://other'
    assert action("restart")[1]==403
    req.headers['Origin']='http://test'
    payload['confirm']=1
    assert action('restart')[1]==400 and not events
    payload['confirm']=True
    for op,rebuild in [('restart',False),('rescan',False),('rebuild',True)]:
        events.clear()
        assert action(op)['success'] and events==['stop',('start',rebuild)]
    print('OK DEV20 SQLite retencao e consultas, sessao, CSRF, origem, confirmacao, comandos DLNA simulados')
dev20()

def rc1_report_test():
    import platform
    now = [90000]
    context = dict(threading=threading, time=NS(time=lambda:1700000000+now[0]),
                   _elapsed=lambda:now[0], platform=platform)
    extract("history_collector.py", {"SessionReport"}, context)
    report = context["SessionReport"]()
    procs = dict(transmission=NS(pid=321,poll=lambda:None),dlna=NS(pid=654,poll=lambda:None))
    assert report.report()['samples']==0
    for i in range(8640):
        now[0]+=5
        report.record(dict(transmission_available=True,memory_used_percent=40+i%3,
                           battery_temperature=30.5),5,procs)
    result=report.report()
    assert result['session_seconds']==43200 and result['samples']==8640 and result['max_gap_seconds']==5
    assert result['ranges_min_max']['memory_used_percent']==(40,42)
    assert result['processes']['transmission']['pid_changes']==0
    assert result['transmission_rpc_missing']==0
    now[0]+=90
    procs['transmission'].pid=444
    procs['dlna']=None
    report.record({},10,procs)
    now[0]+=15
    collector=NS(is_alive=lambda:True,stop_event=threading.Event(),stability=report,sampling_paused=False)
    context.update(current_app=NS(extensions={"homehub_history":collector},config={"APP_VERSION":"1.0-rc1","APP_VERSION_CODE":101}),
                   history_bp=NS(get=lambda _:lambda f:f),jsonify=lambda data:NS(headers={},data=data))
    extract("history_routes.py", {"session_report"},context)
    response=context["session_report"]()
    result=response.data
    assert 'attachment' in response.headers['Content-Disposition']
    assert result['interval_changes']==1 and result['max_gap_seconds']==90 and result['seconds_since_last_sample']==15
    assert result['processes']['transmission']['pid_changes']==1 and result['processes']['dlna']['samples_without_process']==1
    assert result['transmission_rpc_missing']==1 and 'pid' not in result['processes']['transmission']
    assert context['SessionReport']().report()['session_seconds']==0
    json.dumps(result)
    print('OK RC1 12 h simuladas, 8640 coletas, lacuna, troca de processo, DLNA ausente, exportacao e nova sessao')
rc1_report_test()

def qa_browse_final():
    from dlna import QUERY, ORIGINAL
    for abi in ORIGINAL:
        raw=(web.parents[1]/'jniLibs'/abi/'libminidlna_daemon.so').read_bytes()
        assert hashlib.sha256(raw).hexdigest() in (web/'native_media_service.py').read_text().split('EXPECTED_SHA256 = ')[1].splitlines()[0]
        assert raw.count(QUERY.encode())==7 and b'WITH hh_hidden' not in raw
        prefix=raw[raw.index(QUERY.encode()):].split(b'\0',1)[0][:len(QUERY)].decode()
        for suffix in ('HomeHub-Beta/Torrents','HomeHub-Beta/Torrents-Externo','HomeHub-Beta/AHS-Files'):
            with contextlib.closing(sqlite3.connect(':memory:')) as db:
                db.executescript('CREATE TABLE OBJECTS(ID INTEGER PRIMARY KEY,OBJECT_ID TEXT,PARENT_ID TEXT,REF_ID TEXT,DETAIL_ID INT,CLASS TEXT,NAME TEXT); CREATE TABLE DETAILS(ID INTEGER PRIMARY KEY,PATH TEXT);')
                path='/storage/USB/Android/data/com.homehub.seedboxstream/files/'+suffix
                def add(i,parent,name,path,kind='container.storageFolder'):
                    db.execute('INSERT INTO OBJECTS VALUES(?,?,?,NULL,?,?,?)',(i,str(i),str(parent),i,kind,name))
                    db.execute('INSERT INTO DETAILS VALUES(?,?)',(i,path))
                add(1,64,'Torrents',path)
                for i,name in enumerate(['hh-'+'1'*40,'Importacao-'+'a'*20,'Importacao-'+'0'*20,'Importacao-'+('z'*20),'hh-pessoal','Filmes'],2):
                    add(i,1,name,path+'/'+name)
                add(8,2,'Serie',path+'/hh-'+'1'*40+'/Serie')
                add(9,3,'Video',path+'/Importacao-'+'a'*20+'/Video','item.videoItem')
                add(10,8,'Episodio',path+'/Serie/Episodio','item.videoItem')
                add(11,7,'hh-'+'b'*40,path+'/Filmes/hh-'+'b'*40)
                add(12,1,'hh-'+'c'*40,'/outro/local')
                rows=dict(db.execute(prefix+'SELECT ID,PARENT_ID FROM hh_visible'))
                if suffix.endswith('AHS-Files'):
                    assert len(rows)==12 and rows[8]=='2'
                else:
                    assert set(rows)=={1,5,6,7,8,9,10,11,12} and rows[8]==rows[9]=='1' and rows[10]=='8' and rows[11]=='7'
                    assert db.execute(prefix+"SELECT count(*) FROM hh_visible WHERE PARENT_ID='1'").fetchone()[0]==6
                assert db.execute('SELECT count(*) FROM OBJECTS').fetchone()==(12,)
    print("OK 1.0 DLNA ARM32 e ARM64, 14 consultas, pastas vazias, niveis reais e nomes parecidos")

def qa_priority_final():
    h='a'*40
    rec=dict(files={'ep1':12,'ep2':15},root_id='torrents-external-test')
    row=dict(hash_string=h,id=4,status=4,download_dir='/test',metadata_percent_complete=1,
        files=[dict(name=k,length=v,bytes_completed=2) for k,v in rec['files'].items()],
        file_stats=[dict(priority=0,wanted=True),dict(priority=0,wanted=True)])
    noop=lambda *a,**kw:None
    writes=[]
    valid=dict(re=re,TORRENT_LIMITS={'peer_limit':10})
    extract('native_transmission_service.py',{'validate_torrent_set'},valid)
    def rpc(method,params):
        if method=='torrent_get':return {'torrents':[row]}
        assert method=='torrent_set'
        valid['validate_torrent_set'](params)
        writes.append(params)
        for field,value in [('priority_low',-1),('priority_high',1),('priority_normal',0)]:
            if field in params:row['file_stats'][params[field][0]]['priority']=value
        if 'files_unwanted' in params:row['file_stats'][params['files_unwanted'][0]]['wanted']=False
    def bound(t,live_priority,check_capacity):
        assert live_priority==(row['status']!=0) and check_capacity!=live_priority
        return contextlib.nullcontext()
    def mount(h,token,r):
        if token!=1:raise PermissionError()
    m=NS(_seed_jobs={},valid_hash=noop,load_record=lambda _:rec,check_live=noop,ensure_not_preparing=noop,
         find=lambda _:row,authorized=bound,validate_active_external_mount=mount,_active_external={h:1})
    n=dict(manager=m,service=NS(_guard=threading.RLock(),_rpc=rpc))
    extract('torrent_controls_beta.py',{'file_rows','one','set_file'},n)
    setf=n['set_file']
    for status in (3,4,5,6):
        row['status']=status
        for op in ('high','low','normal'):
            setf(h,1,op)
            assert writes[-1]=={'ids':[h],'priority_'+op:[1]} and row['status']==status
        reject(lambda:setf(h,1,'skip'))
        reject(lambda:setf(h,1,'want'))
    for status in (1,2):
        row['status']=status
        reject(lambda:setf(h,1,'high'))
    row['status']=4
    m._active_external.clear()
    reject(lambda:setf(h,1,'normal'))
    m._active_external[h]=1
    rec['reuse_pending']=True
    reject(lambda:setf(h,1,'normal'))
    rec.clear();rec.update(files={'ep1':12,'ep2':15})
    reject(lambda:setf(h,2,'high'))
    assert len(writes)==12 and all(f['wanted'] for f in row['file_stats'])
    setf(h,0,'high')
    row['status']=0
    setf(h,1,'skip')
    reject(lambda:setf(h,0,'skip'))
    print('OK 1.0 prioridade ativa, pausa para selecao, verificacao, indice, volume e importacao')
qa_browse_final()
qa_priority_final()

def qa_active_guard():
    h='b'*40
    with tempfile.TemporaryDirectory() as tempdir:
        root=Path(tempdir)
        child=root/('hh-'+h)
        child.mkdir()
        row=dict(hash_string=h,id=8,status=4,metadata_percent_complete=1,download_dir=str(child),files=[dict(name='ep',length=5)])
        rec=dict(root_id='torrents-external-test',directory=str(child),files={'ep':5})
        @contextlib.contextmanager
        def opened(path):
            fd=os.open(path,os.O_RDONLY|os.O_DIRECTORY)
            try:yield fd
            finally:os.close(fd)
        with opened(root) as fd:
            g=dict(contextmanager=contextlib.contextmanager,os=os,load_record=lambda _:rec,
                   root_directory=lambda *_:contextlib.nullcontext((root,fd)),bound_folder=lambda *_:child.name,
                   validate_file_sizes=lambda *_:None,destination_file_limit=lambda _:None,
                   find=lambda *_:row,open_child=lambda *_:opened(child),
                   _active_external={h:'ok'},mount_token=lambda *_:'ok',
                   refresh_directory_identity=lambda *a,**kw:None)
            extract('torrent_manager_beta.py',{'authorized'},g)
            def attempt(live=True,**kw):
                with g['authorized'](row.copy(),live_priority=live,check_capacity=False,**kw):pass
            attempt()
            reject(lambda:attempt(False))
            reject(lambda:attempt(adding_seed=True))
            g['_active_external'][h]='other'
            reject(attempt)
            rec['root_id']='torrents'
            attempt()
            rec['files']['ep']=6
            reject(attempt)
    print("OK 1.0 autorizacao de pasta interna, externa, troca de montagem e metadados")
qa_active_guard()
