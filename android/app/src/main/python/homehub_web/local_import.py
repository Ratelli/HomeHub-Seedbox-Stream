"""Local Android document picker only. No HTTP entry point."""
import os, stat, hashlib, secrets, re, threading
from contextlib import ExitStack
from pathlib import Path
_lock=threading.Lock()
MAX=200*1024**3
RESERVE=256*1024**2
FLAGS=os.O_CLOEXEC|os.O_NOFOLLOW

def require(ok):
    if not ok: raise ValueError('Importação local recusada')

def stamp(s):
    return s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns,s.st_nlink

def transfer(src,root,name,limit,guard,progress):
    require(isinstance(name,str) and 0<len(name.encode())<=240 and
            not name.startswith('.') and not name.casefold().startswith('hh-') and
            not name.endswith(('.', ' ')) and name.strip() and
            not any(ord(c)<32 or ord(c)==127 or c in '/\\:*?"<>|' for c in name))
    guard(root)
    before=os.fstat(src)
    size=before.st_size
    require(stat.S_ISREG(before.st_mode) and before.st_nlink in (1,2) and
            0<size<=min(MAX,limit if limit is not None else MAX))
    require(os.lseek(src,0,os.SEEK_SET)==0)
    space=os.fstatvfs(root)
    if space.f_bavail*space.f_frsize<size+RESERVE:raise BufferError()
    token=secrets.token_hex(10)
    stage='.hh-local-'+token
    final='Importacao-'+token
    def meta(fd,key):return os.stat(key,dir_fd=fd,follow_symlinks=False)
    def vacant():
        try:meta(root,final)
        except FileNotFoundError:return
        raise FileExistsError()
    vacant()
    os.mkdir(stage,0o700,dir_fd=root)
    with ExitStack() as stack:
        folder=os.open(stage,FLAGS|os.O_RDONLY|os.O_DIRECTORY,dir_fd=root)
        stack.callback(os.close,folder)
        def check():
            guard(root);guard(folder)
            require(os.path.samestat(meta(root,stage),os.fstat(folder)))
            require(stamp(before)==stamp(os.fstat(src)))
        check()
        dst=os.open(name,FLAGS|os.O_WRONLY|os.O_EXCL|os.O_CREAT,0o600,dir_fd=folder)
        try:
            guard(dst)
            created=os.fstat(dst)
            require(stat.S_ISREG(created.st_mode) and created.st_nlink==1 and
                    not os.path.samestat(created,before) and os.path.samestat(created,meta(folder,name)))
            h=hashlib.sha256()
            done=0
            while done<size:
                data=os.read(src,min(size-done,1024**2))
                require(data)
                h.update(data)
                view=memoryview(data)
                while view:
                    n=os.write(dst,view);require(n>0);view=view[n:]
                done+=len(data)
                if done%(16*1024**2)==0:check()
                progress(done*50//size)
            require(not os.read(src,1))
            os.fsync(dst)
            require(os.fstat(dst).st_nlink==1)
        finally:os.close(dst)
        check()
        fd=os.open(name,FLAGS|os.O_RDONLY|os.O_NONBLOCK,dir_fd=folder)
        stack.callback(os.close,fd)
        guard(fd)
        saved=os.fstat(fd)
        require(os.path.samestat(saved,created) and saved.st_size==size and saved.st_nlink==1)
        done=0
        actual=hashlib.sha256()
        while done<size:
            data=os.read(fd,min(size-done,1024**2))
            require(data)
            actual.update(data)
            done+=len(data)
            progress(50+done*49//size)
        require(not os.read(fd,1) and h.digest()==actual.digest())
        check()
        require(stamp(saved)==stamp(os.fstat(fd))==stamp(meta(folder,name)) and os.listdir(folder)==[name])
        vacant()
        os.rename(stage,final,src_dir_fd=root,dst_dir_fd=root)
        guard(root)
        require(os.path.samestat(meta(root,final),os.fstat(folder)))
        return final

def import_document(ctx,fd,volume,name,callback):
    from . import storage_access as storage
    from .filecore.services.external_root_access import _descriptor_mount_id,verify_external_file
    if not _lock.acquire(False):return 'Já existe uma cópia local em andamento.'
    try:
        require(re.fullmatch('[A-Za-z0-9-]{1,64}',volume))
        targets=[x for x in storage.discover(ctx) if x['type']=='external' and x['volume_id']==volume and x['writable']]
        if len(targets)!=1:return 'Volume externo indisponível. Confira o HD e as permissões.'
        rec=targets[0]
        base=rec['path']
        target=base/storage.BASE_NAME/'Torrents'
        require(target.resolve(strict=True)==target)
        with storage.open_directory(base,[storage.BASE_NAME,'Torrents']) as root:
            mount=_descriptor_mount_id(root)
            def guard(child):
                require(_descriptor_mount_id(child)==mount and os.path.samestat(target.lstat(),os.fstat(root)))
                verify_external_file('torrents-'+rec['id'],root,child)
            last=-1
            def progress(p):
                nonlocal last
                if p!=last:
                    callback.updateProgress(p)
                    last=p
            folder=transfer(fd,root,name,rec['max_file_size_bytes'],guard,progress)
            return 'Cópia conferida no HD. Inicie o servidor e selecione '+folder+' em Usar pasta do disco. Verifique as peças com o .torrent original.'
    except BufferError:return 'Espaço insuficiente para a cópia e 256 MiB de reserva.'
    except Exception as exc:
        return 'Cópia não confirmada ('+type(exc).__name__+'). Confira o volume, nome e tamanho. Não use pastas .hh-local-.'
    finally:_lock.release()

# The Android picker grants read access to one tree. No path comes from HTTP.
import json,time,unicodedata
from contextlib import contextmanager

class Refused(ValueError):pass
class Cancelled(Exception):pass

def check_name(name):
    if (not isinstance(name,str) or not name.strip() or len(name.encode())>240
        or name.startswith('.') or name.casefold().startswith('hh-') or name.endswith('.')
        or name.rstrip()!=name or any(ord(c)<32 or ord(c)==127 or c in '/\\:*?"<>|' for c in name)):
        raise Refused('Há um nome oculto, reservado ou incompatível. Confira a pasta selecionada.')

def tree_plan(source,doc,limit,cancel):
    volume,sep,path=doc.partition(':')
    require(sep and path and volume.lower()!='primary' and re.fullmatch('[a-zA-Z0-9-]{1,64}',volume))
    for component in path.split('/'):
        check_name(component)
        require(component.casefold() not in ('android','homehub-beta'))
    root=path.rsplit('/',1)[-1]
    files={};dirs={root};total=0
    def visit(parent,prefix):
        nonlocal total
        cancel()
        entries=json.loads(str(source.childrenJson(parent,12000-len(files)-len(dirs))))
        if not entries:raise Refused('A árvore contém uma pasta vazia ou sem acesso.')
        seen=set()
        for row in entries:
            cancel()
            key,leaf,isdir,size=row
            check_name(leaf)
            require(type(isdir)==bool and key==parent+'/'+leaf)
            norm=unicodedata.normalize('NFC',leaf).casefold()
            if norm in seen or norm+'.part' in seen or (norm.endswith('.part') and norm[:-5] in seen):
                raise Refused('Nomes repetidos ou ambíguos no HD.')
            seen.add(norm)
            rel=prefix+'/'+leaf
            if len(rel.encode())>768 or rel.count('/')>=12:raise Refused('Caminho acima de 12 níveis ou 768 bytes.')
            if len(files)+len(dirs)>=12000:raise Refused('Limite de 12.000 itens.')
            if isdir:
                dirs.add(rel);visit(key,rel)
            else:
                if leaf.lower().endswith('.torrent'):raise Refused('Deixe o .torrent fora da pasta de conteúdo.')
                if type(size)!=int or size<0 or (limit is not None and size>limit):
                    raise Refused('Tamanho desconhecido ou incompatível com o volume.')
                total+=size
                if total>MAX or len(files)>=5000:raise Refused('Limite de 200 GiB ou 5.000 arquivos.')
                files[rel]=(key,size)
    visit(doc,root)
    if not total:raise Refused('Pasta sem conteúdo.')
    return files,dirs,total

@contextmanager
def source_file(source,key,size):
    fd=int(source.openReadFd(key))
    try:
        st=os.fstat(fd)
        require(stat.S_ISREG(st.st_mode) and st.st_nlink in (1,2) and st.st_size==size)
        require(os.lseek(fd,0,os.SEEK_SET)==0)
        yield fd,stamp(st)
    finally:os.close(fd)

def copy_tree(source,doc,root,limit,guard,notify,cancel):
    files,dirs,total=tree_plan(source,doc,limit,cancel)
    guard(root)
    space=os.fstatvfs(root)
    if space.f_bavail*space.f_frsize<total+RESERVE+max(4096,space.f_frsize)*(len(files)+len(dirs)+1):
        raise BufferError()
    originals={}
    for rel,(key,size) in files.items():
        cancel()
        with source_file(source,key,size) as (_,snapshot):originals[rel]=snapshot
    token=secrets.token_hex(10)
    stage='.hh-local-'+token
    final='Importacao-'+token
    def meta(d,name):return os.stat(name,dir_fd=d,follow_symlinks=False)
    def vacant():
        try:meta(root,final)
        except FileNotFoundError:return
        raise FileExistsError()
    vacant();guard(root);cancel()
    os.mkdir(stage,0o700,dir_fd=root)
    flags=FLAGS|os.O_DIRECTORY|os.O_RDONLY
    ids={'':meta(root,stage)}
    saved={}
    @contextmanager
    def directory(path):
        with ExitStack() as stack:
            parent=root
            current=''
            for item in [stage]+(path.split('/') if path else []):
                if parent!=root:current=(current+'/'+item).lstrip('/')
                d=os.open(item,flags,dir_fd=parent)
                stack.callback(os.close,d)
                guard(d)
                require(os.path.samestat(os.fstat(d),ids[current]))
                parent=d
            yield parent
    def cleanup():
        # Only unlink entries created by this operation with matching identities.
        for path in reversed(list(ids)):
            if not path:continue
            parent,_,name=path.rpartition('/')
            try:
                with directory(parent) as d:
                    now=meta(d,name)
                    if not os.path.samestat(now,ids[path]):continue
                    if stat.S_ISDIR(now.st_mode):os.rmdir(name,dir_fd=d)
                    elif stat.S_ISREG(now.st_mode) and now.st_nlink==1:os.unlink(name,dir_fd=d)
            except Exception:pass
        guard(root)
        if os.path.samestat(ids[''],meta(root,stage)):os.rmdir(stage,dir_fd=root)
    def validate_tree():
        members={d:set() for d in dirs|{''}}
        for path in [*dirs,*files]:
            parent,_,name=path.rpartition('/')
            members[parent].add(name)
        for path,names in members.items():
            cancel()
            with directory(path) as d:
                require(set(os.listdir(d))==names)
                for name in names:
                    k=(path+'/'+name).lstrip('/')
                    if k in saved:require(stamp(meta(d,name))==saved[k])
    start=time.monotonic()
    last=-1
    def progress(work,i,force=False):
        nonlocal last
        now=time.monotonic()
        if not force and now-last<.35:return
        last=now
        speed=int(work/max(.1,now-start)) if now-start>1 else 0
        eta=(2*total-work)//speed if speed else -1
        pct=min(99,work*100//(total*2))
        phase='Copiando' if work<total else 'Conferindo cópia'
        detail=f'{phase} · {pct}% · arquivo {i}/{len(files)} · {min(work,total)/1e6:.2f} de {total/1e6:.2f} MB copiados'
        if speed:detail+=f' · {speed/1e6:.2f} MB/s · ≈ {eta//3600}h {eta//60%60}min {eta%60}s'
        notify(pct,detail.replace('.',','))
    hashes={}
    def stream(fd,size,offset,i,dst=None):
        h=hashlib.sha256()
        n=0
        while n<size:
            cancel()
            data=os.read(fd,min(size-n,1024**2))
            require(data);h.update(data)
            if dst is not None:
                view=memoryview(data)
                while view:
                    count=os.write(dst,view);require(count>0);view=view[count:]
            n+=len(data)
            if n%(16*1024**2)==0:
                guard(root);guard(dst if dst is not None else fd)
                require(os.path.samestat(ids[''],meta(root,stage)))
            progress(offset+n,i)
        require(not os.read(fd,1))
        return h.digest()
    try:
        for path in sorted(dirs):
            cancel()
            parent,_,name=path.rpartition('/')
            with directory(parent) as d:
                os.mkdir(name,0o700,dir_fd=d)
                ids[path]=meta(d,name)
        offset=0
        progress(0,1,True)
        for i,(rel,(key,size)) in enumerate(files.items(),1):
            cancel()
            parent,_,name=rel.rpartition('/')
            with directory(parent) as d,source_file(source,key,size) as (src,snapshot):
                require(snapshot==originals[rel])
                dst=os.open(name,FLAGS|os.O_WRONLY|os.O_EXCL|os.O_CREAT,0o600,dir_fd=d)
                try:
                    st=ids[rel]=os.fstat(dst);guard(dst)
                    require(stat.S_ISREG(st.st_mode) and st.st_nlink==1 and not os.path.samestat(st,os.fstat(src)))
                    hashes[rel]=stream(src,size,offset,i,dst)
                    os.fsync(dst)
                    require(stamp(os.fstat(src))==snapshot)
                finally:os.close(dst)
                st=meta(d,name)
                require(os.path.samestat(st,ids[rel]) and st.st_size==size and st.st_nlink==1)
                saved[rel]=stamp(st)
            offset+=size
        progress(total,1,True)
        for i,(rel,(key,size)) in enumerate(files.items(),1):
            cancel()
            parent,_,name=rel.rpartition('/')
            with directory(parent) as d:
                fd=os.open(name,FLAGS|os.O_RDONLY|os.O_NONBLOCK,dir_fd=d)
                try:
                    guard(fd);require(stamp(os.fstat(fd))==saved[rel])
                    require(stream(fd,size,offset,i)==hashes[rel])
                    require(stamp(os.fstat(fd))==saved[rel])
                finally:os.close(fd)
            offset+=size
        require(tree_plan(source,doc,limit,cancel)==(files,dirs,total))
        for rel,(key,size) in files.items():
            cancel()
            with source_file(source,key,size) as (_,snapshot):require(snapshot==originals[rel])
        validate_tree()
        cancel();guard(root);vacant()
        require(os.path.samestat(ids[''],meta(root,stage)))
        os.rename(stage,final,src_dir_fd=root,dst_dir_fd=root)
    except BaseException:
        try:cleanup()
        except Exception:pass
        raise
    guard(root);require(os.path.samestat(ids[''],meta(root,final)))
    return final,len(files),total

def import_tree(ctx,volume,doc,source):
    from . import storage_access as storage
    from .filecore.services.external_root_access import _descriptor_mount_id,verify_external_file
    if not _lock.acquire(False):return 'Outra cópia em andamento.'
    try:
        volume,doc=str(volume),str(doc)
        require(doc.startswith(volume+':'))
        records=[x for x in storage.discover(ctx) if x['type']=='external' and x['volume_id'].casefold()==volume.casefold() and x['writable']]
        if len(records)!=1:return 'HD indisponível. Confira as permissões e o destino.'
        rec=records[0]
        base=rec['path']
        target=base/storage.BASE_NAME/'Torrents'
        require(target.resolve(strict=True)==target)
        with storage.open_directory(base,[storage.BASE_NAME,'Torrents']) as root:
            mount=_descriptor_mount_id(root)
            def guard(child):
                require(_descriptor_mount_id(child)==mount and os.path.samestat(target.lstat(),os.fstat(root)))
                verify_external_file('torrents-'+rec['id'],root,child)
            def cancel():
                if source.stopRequested():raise Cancelled()
            folder,count,total=copy_tree(source,doc,root,rec['max_file_size_bytes'],guard,source.reportCopy,cancel)
            return f'100% · {count} arquivo(s) conferidos. Originais preservados. Inicie o servidor e selecione {folder} em Arquivos → Usar pasta do disco. Clique em Conferir arquivos e escolha o .torrent.'
    except Refused as e:return str(e)
    except BufferError:return 'Sem espaço para uma cópia independente e a reserva de 256 MiB.'
    except Cancelled:return 'Cópia cancelada. Originais preservados.'
    except Exception as e:
        if source.stopRequested():return 'Cópia interrompida. Originais preservados.'
        return 'Cópia não confirmada ('+type(e).__name__+'). Confira nomes, acesso ao HD e espaço. Não use pastas .hh-local-.'
    finally:_lock.release()
