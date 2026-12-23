import os,sys,ast,io,json,hashlib,re,tempfile,threading,contextlib,types,sqlite3,stat,runpy
from pathlib import Path
from types import SimpleNamespace as NS
web=Path(sys.argv[1]) if len(sys.argv)>1 else Path('web')
@contextlib.contextmanager
def opendir_for_local(path):
    fd=os.open(path,os.O_RDONLY|os.O_DIRECTORY)
    try:yield fd
    finally:os.close(fd)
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
        capacity=m.capacity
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
        # An ephemeral mount id and parent ctime must not invalidate file stamps.
        restart(None)
        sys.modules['mockhub.filecore.services.external_root_access']._descriptor_mount_id=lambda fd:444
        os.utime(Path(rows[a]['download_dir']),None)
        events.clear()
        tick()
        assert events==[('torrent_start',a)] and rows[a]['status']==6
        assert m._seed_baseline(a).startswith('v2:')
        restart(None)
        rows[a].update(status=2,homehub_verify_proof=10)
        events.clear()
        tick()
        assert not events
        rows[a].update(status=0,homehub_verify_proof=12)
        tick()
        assert events==[('torrent_start',a)]
        # 1.0 receipt must match exactly once before migration.
        ar=m.load_record(a)
        rows[a]['status']=0
        with m.authorized(rows[a],check_capacity=False) as fd:
            legacy=m._stamp(ar,m._reuse_snapshot(rows[a],ar,fd))
        service._write_json(reg/('seed-'+a+'.verified'),legacy)
        restart(None)
        tick()
        assert m._seed_baseline(a).startswith('v2:')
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

        # No clean receipt needed for ordinary downloads, including a new selection.
        for valid,left,size,unchecked in [(0,5,5,0),(1,2,3,0),(2,2,5,1),(5,0,5,0)]:
            rows[b].update(have_valid=valid,left_until_done=left,size_when_done=size,have_unchecked=unchecked,status=0,homehub_verify_proof=0)
            m._remember(b,m.load_record(b),True)
            m._clean_incoming[b]='a'*64
            m._queue_seeds([rows[b]])
            events.clear()
            tick()
            assert events==[('torrent_start',b)],events
        m.action(b,'pause')
        m._queue_seeds([rows[b]])
        assert not m._seed_jobs
        events.clear()
        m.action(b,'verify')
        assert events==[('torrent_verify',b)]
        print('OK retomada comum, seleção, pausa, conferência manual, migração e montagem')
        # Volume absent: no RPC start, even with a valid baseline.
        rows[b].update(status=0,homehub_verify_proof=12)
        m._remember(a,m.load_record(a),True)
        rows[a].update(status=0,homehub_verify_proof=0)
        m._queue_seeds([rows[a]])
        events.clear()
        def missing(*args):raise FileNotFoundError()
        m.root_directory=missing
        tick()
        assert a in m._restart_errors and not events
        m.root_directory=openroot
        # A partial seed must never follow the ordinary download branch.
        seed=m.load_record(a)
        assert not m._native_download_ready(dict(rows[a],have_valid=1,left_until_done=3),seed)
        print('OK volume ausente e isolamento de seed')
        # DEV02. Real temporary directories and markers, simulated daemon and mount.
        x=fixture(88,False,8)
        rid='torrents-external-HD'
        ext=Path(rows[x]['download_dir'])
        marker='f'*64
        rec=dict(m.load_record(x),root_id=rid,volume_identity='unit',directory_marker=marker)
        service._write_json(m.registry_path(x),rec)
        with opendir_for_local(ext) as fd:m.create_directory_marker(fd,marker)
        m.mount_token=lambda rid,fd:(111,os.fstat(fd).st_dev,os.fstat(fd).st_ino)
        started=[]
        class Worker:
            def __init__(self,**kw):self.kw=kw
            def start(self):started.append(self.kw['target'])
        m.threading=NS(Thread=Worker,Event=threading.Event)
        events.clear()
        before=(ext/'a').stat()
        assert m.action(x,'resume')['success']
        assert events==[('torrent_start',x)] and not started and m.preparation_status(x) is None
        assert m._armed(x,rec) and x in m._active_external
        assert before.st_mtime_ns==(ext/'a').stat().st_mtime_ns
        rows[x].update(status=0,homehub_verify_proof=0)
        m._queue_seeds([rows[x]])
        events.clear()
        tick()
        assert events==[('torrent_start',x)] and not started and not m._seed_jobs
        m.action(x,'pause')
        assert not m._armed(x,rec)
        print('OK DEV02 HD completo, retomada manual e automática sem preparação e sem gravação do conteúdo')
        original=rows[x].copy()
        def slow(patch):
            rows[x].update(original)
            rows[x].update(patch)
            events.clear();started.clear()
            assert m.action(x,'resume')['success']
            assert started==[m._run_preparation] and not events
            m._preparation=None
        slow(dict(have_valid=0,left_until_done=8))
        slow(dict(have_valid=5,left_until_done=3))
        slow(dict(have_valid=6,have_unchecked=2))
        slow(dict(homehub_verify_proof=13))
        rows[x].update(original)
        (ext/'a').rename(ext/'a.part')
        slow({})
        (ext/'a.part').rename(ext/'a')
        started.clear()
        print('OK DEV02 novos, incompletos, peças incertas, prova abortada e .part mantêm preparação')
        def blocked():
            events.clear();started.clear()
            try:m.action(x,'resume')
            except (PermissionError,OSError,ValueError):pass
            else:raise AssertionError('Retomada deveria ser bloqueada')
            assert not events and not started
        (ext/'a').write_bytes(b'aa')
        blocked()
        (ext/'a').write_bytes(b'a'*8)
        (ext/'a.part').write_bytes(b'a'*8)
        blocked()
        (ext/'a.part').unlink()
        (ext/m.DIRECTORY_MARKER).write_bytes(b'0'*64+b'\n')
        blocked()
        (ext/m.DIRECTORY_MARKER).write_bytes(m.marker_bytes(marker))
        real_mount=m.mount_token
        def swap(*args):
            m.mount_token=lambda *a:(999,0,0)
            return real_mount(*args)
        m.mount_token=swap
        blocked()
        m.mount_token=real_mount
        real_limits=service.enforce_torrent_limits
        service.enforce_torrent_limits=lambda h:rows[x].update(have_valid=7,left_until_done=1)
        blocked()
        service.enforce_torrent_limits=real_limits
        rows[x].update(original)
        real_os=m.os
        class Low:
            def __getattr__(self,k):return getattr(real_os,k)
            def fstatvfs(self,fd):return NS(f_bavail=1,f_frsize=1)
        m.os=Low()
        blocked()
        m.os=real_os
        def ambiguous(method,args,**kw):
            rpc(method,args)
            if method=='torrent_start':raise TimeoutError()
        service._rpc=ambiguous
        events.clear()
        try:m.action(x,'resume')
        except TimeoutError:pass
        else:raise AssertionError('RPC ambíguo')
        assert events==[('torrent_start',x),('torrent_stop',x)]
        assert x not in m._active_external and not m._armed(x,rec)
        service._rpc=rpc
        m.threading=threading
        print('OK DEV02 tamanho, duplicidade, marcador, troca do HD, estado, margem e falha RPC')
        MiB=1024**2
        def entry(i,total,valid,rid='torrents'):
            h='%040x'%i
            return (dict(hash=h,total=total,directory=h,files={'a':total},root_id=rid),
                    dict(hash_string=h,download_dir=h,total_size=total,metadata_percent_complete=1,
                         have_valid=valid,status=0,error=0))
        entries=[entry(71,50*1024*MiB,50*1024*MiB),entry(72,30*MiB,20*MiB),
                 entry(73,40*1024*MiB,0,'torrents-external-A'),entry(74,30*MiB,0)]
        entries[-1][0].update(import_folder='Importacao-'+'1'*20,seed_only=True,reuse_pending=True)
        m.inventory=lambda fields:[t for _,t in entries]
        m.load_record=lambda h:next(r for r,t in entries if r['hash']==h)
        m.os=NS(fstatvfs=lambda fd:NS(f_bavail=272*MiB,f_frsize=1))
        capacity(8,5160000)
        capacity(8,6*MiB)
        def denied(rid,amount):
            try:capacity(8,amount,rid)
            except ValueError as e:
                assert 'margem' in str(e)
                return
            raise AssertionError('Faltou bloquear reserva')
        denied('torrents',6*MiB+1)
        denied('torrents-external-A',1)
        r,t=entries[0]
        for patch in [dict(error=1),dict(status=2),dict(have_valid=-1),dict(have_valid=True),dict(have_valid=r['total']+1),dict(download_dir='outro')]:
            assert m._pending_allocation({**t,**patch},r)==r['total']
        t.pop('have_valid')
        denied('torrents',1)
        print('OK reserva interna, limite exato, 5.16 MB, volumes, dados inválidos e importações')
queue_and_delete_tests()
