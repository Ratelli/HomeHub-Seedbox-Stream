"""Authenticated, resumable uploads. One pending upload per registered volume."""
from contextlib import closing, contextmanager, ExitStack
import errno, hashlib, io, json, os, re, secrets, sqlite3, stat
from flask import request, jsonify, session
from . import torrent_manager_beta as tm
from .filecore.services import volume_registry
from .filecore.services.external_root_access import verify_external_file, _descriptor_mount_id
from .filecore.services.uploads import upload_slot, reopen_created_external
from .auth_routes import is_valid_session, validate_csrf

BLOCK = 4 * 1024**2
FLAGS = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY
PATTERN = re.compile(r'Importacao-[0-9a-f]{20}')

class Conflict(Exception):
    pass

def require(ok, message='A conferência do destino falhou.'):
    if not ok:
        raise Conflict(message)

def lookup(fd, name):
    try:
        return os.stat(name, dir_fd=fd, follow_symlinks=False)
    except FileNotFoundError:
        return None

def connect(db):
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE IF NOT EXISTS replay(
          token TEXT PRIMARY KEY, idx INTEGER, stamp TEXT, ctime TEXT, pos INTEGER, cursor INTEGER);
        CREATE TABLE IF NOT EXISTS jobs(
          rid TEXT PRIMARY KEY, owner TEXT, volume TEXT, token TEXT, inode TEXT,
          manifest TEXT, total INTEGER, count INTEGER, idx INTEGER, pos INTEGER, done INTEGER);
        CREATE TABLE IF NOT EXISTS parts(
          token TEXT, idx INTEGER, name TEXT, size INTEGER, inode TEXT, stamp TEXT,
          PRIMARY KEY(token,idx));
        CREATE TABLE IF NOT EXISTS dirs(token TEXT, path TEXT, inode TEXT, PRIMARY KEY(token,path));
    """)

def response(job):
    return {key:job[key] for key in ('token','total','count','idx','pos','done')}

def folder_list(root):
    with os.scandir(root) as items:
        return sorted(x.name for x in items if PATTERN.fullmatch(x.name)
                      and x.is_dir(follow_symlinks=False))

def clear(db, token):
    for table in ('parts','dirs','replay','jobs'):
        db.execute('DELETE FROM '+table+' WHERE token=?',(token,))

def create(db,rid,owner,volume,root,guard,body,validate):
    rows = json.loads(body)
    require(isinstance(rows,list) and 1<=len(rows)<=5000,'Escolha de 1 a 5.000 arquivos.')
    require(all(isinstance(row,list) and len(row)==3 and isinstance(row[0],str)
                and type(row[1]) is int and type(row[2]) is int for row in rows),'Lista inválida.')
    raw = json.dumps([row[:2] for row in rows],ensure_ascii=False,separators=(',',':')).encode()
    header = len(raw).to_bytes(4,'big')+raw
    def reserve(size):
        with tm.service._guard:
            tm.check_live()
            require(not tm.preparation_running(),'Aguarde o Transmission.')
            tm.capacity(root,size,rid)
    result = validate(io.BytesIO(header),len(header),root,guard,reserve,tm._reuse_parts,
                      ceiling=tm.destination_file_limit(rid),preflight=True)
    token=secrets.token_hex(10)
    name='.hh-upload-'+token
    os.mkdir(name,0o700,dir_fd=root)
    inode=str(lookup(root,name).st_ino)
    db.execute('INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?,0,0,0)',
               (rid,owner,volume,token,inode,hashlib.sha256(body).hexdigest(),result['bytes'],len(rows)))
    db.executemany('INSERT INTO parts VALUES(?,?,?,?,NULL,NULL)',
                   ((token,i,row[0],row[1]) for i,row in enumerate(rows)))

@contextmanager
def parent(db,job,batch,name,guard,create_dirs=False):
    parts=tm._reuse_parts(name)
    with ExitStack() as stack:
        fd=batch
        for i,item in enumerate(parts[:-1]):
            key=(job['token'],'/'.join(parts[:i+1]))
            old=db.execute('SELECT inode FROM dirs WHERE token=? AND path=?',key).fetchone()
            if not old:
                require(create_dirs)
                os.mkdir(item,0o700,dir_fd=fd)
            child=os.open(item,FLAGS,dir_fd=fd)
            stack.callback(os.close,child)
            guard(child)
            inode=str(os.fstat(child).st_ino)
            if old:
                require(inode==old[0],'Identidade de uma subpasta divergente.')
            else:
                db.execute('INSERT INTO dirs VALUES(?,?,?)',(*key,inode))
                db.commit()
            fd=child
        yield fd,parts[-1]

def identity(s,part):
    label="Arquivo "+str(part['idx']+1)
    require(s is not None,label+': parcial ausente.')
    require(stat.S_ISREG(s.st_mode),label+': tipo inesperado.')
    require(s.st_nlink==1,f'{label}: parcial com links={s.st_nlink}.')
    require(str(s.st_ino)==part['inode'],label+': identidade do parcial mudou.')

def verify(s,part):
    identity(s,part)
    if part['stamp'] is not None:
        require(str(s.st_mtime_ns)==part['stamp'],'Data de modificação divergente no arquivo '+str(part['idx']+1)+'.')

def compare_prefix(db,job,batch,guard,op,args,data):
    # A timestamp change is never accepted without checking the complete committed prefix.
    i,pos,token=job['idx'],job['pos'],job['token']
    row=db.execute('SELECT * FROM parts WHERE token=? AND idx=?',(token,i)).fetchone()
    if not row or row['inode'] is None or not pos:
        require(op!='compare','Sem trecho pendente de conferência.')
        return None
    with parent(db,job,batch,row['name'],guard) as (fd,name):
        s=lookup(fd,name)
        identity(s,row)
        if op!='compare' and (s.st_size!=pos or str(s.st_mtime_ns)==row['stamp']):
            return None
        require(s.st_size==pos,'O tamanho do parcial mudou durante a conferência.')
        stamp,ctime=str(s.st_mtime_ns),str(s.st_ctime_ns)
        if op!='compare':
            db.execute('INSERT OR REPLACE INTO replay VALUES(?,?,?,?,?,0)',(token,i,stamp,ctime,pos))
            return dict(response(job),compare=0)
        saved=db.execute('SELECT * FROM replay WHERE token=?',(token,)).fetchone()
        require(saved and (saved['idx'],saved['stamp'],saved['ctime'],saved['pos'])==(i,stamp,ctime,pos),
                'Parcial mudou durante a conferência. Selecione novamente a origem.')
        start=saved['cursor']
        require(args.get('idx')==str(i) and args.get('cursor')==str(start) and
                len(data)==min(BLOCK,pos-start) and len(data)>0,'Posição de conferência inválida.')
        h=os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=fd)
        with os.fdopen(h,'rb') as f:
            def check():
                guard(h)
                for actual in (os.fstat(h),lookup(fd,name)):
                    identity(actual,row)
                    require(os.path.samestat(actual,s) and actual.st_size==pos and
                            str(actual.st_mtime_ns)==stamp and str(actual.st_ctime_ns)==ctime,
                            'Arquivo alterado durante a conferência.')
            check()
            f.seek(start)
            require(f.read(len(data))==data,'O trecho gravado difere da origem. Retomada bloqueada.')
            check()
        end=start+len(data)
        if end<pos:
            db.execute('UPDATE replay SET cursor=? WHERE token=?',(end,token))
            return dict(response(job),compare=end)
        db.execute('UPDATE parts SET stamp=? WHERE token=? AND idx=?',(stamp,token,i))
        db.execute('DELETE FROM replay WHERE token=?',(token,))
        return dict(response(job),rechecked=True)

def push(db,job,batch,guard,data,args):
    token,i,offset=job['token'],job['idx'],job['pos']
    require(i<job['count'] and args.get('idx')==str(i) and args.get('pos')==str(offset),
            'Posição mudou. Selecione a mesma origem para sincronizar.')
    def part():
        return db.execute('SELECT * FROM parts WHERE token=? AND idx=?',(token,i)).fetchone()
    row=part()
    require(len(data)==min(BLOCK,row['size']-offset),'Bloco incompleto.')
    with parent(db,job,batch,row['name'],guard,True) as (fd,name), ExitStack() as stack:
        flags=os.O_NOFOLLOW|os.O_RDWR|os.O_NONBLOCK
        fresh=row['inode'] is None
        if fresh:
            flags|=os.O_CREAT|os.O_EXCL
        handle=os.open(name,flags,0o600,dir_fd=fd)
        stack.callback(os.close,handle)
        s=os.fstat(handle)
        if fresh:
            require(stat.S_ISREG(s.st_mode) and s.st_nlink==1 and not s.st_size)
            try:guard(handle)
            except OSError as err:
                if err.errno!=errno.EXDEV or job['rid']=='torrents':raise
                handle=reopen_created_external(fd,name,handle,s,lambda *fds:[guard(x) for x in fds])
                stack.callback(os.close,handle)
            db.execute('UPDATE parts SET inode=? WHERE token=? AND idx=?',(str(s.st_ino),token,i))
            db.commit()
            row=part()
        guard(handle)
        require(os.path.samestat(s,lookup(fd,name)))
        require(offset<=s.st_size<=offset+len(data),f'Tamanho inesperado: {s.st_size} bytes, posição {offset}.')
        # A crash can leave a durable tail with no matching database commit.
        if s.st_size>offset:
            require(str(s.st_ino)==row['inode'] and stat.S_ISREG(s.st_mode) and s.st_nlink==1)
        else:
            verify(s,row)
        with os.fdopen(handle,'r+b',closefd=False) as f:
            f.seek(offset)
            tail=f.read(s.st_size-offset)
            require(len(tail)==s.st_size-offset and data.startswith(tail),'Bloco parcial diferente da origem.')
            f.seek(s.st_size)
            f.write(data[len(tail):])
            f.flush()
            os.fsync(handle)
            f.seek(offset)
            require(f.read(len(data))==data,'Falha na releitura do bloco.')
        guard(handle)
        s=os.fstat(handle)
        require(s.st_size==offset+len(data) and os.path.samestat(s,lookup(fd,name)))
        # Capture final metadata after all writable descriptors have been closed.
        stack.close()
        guard(fd)
        closed=lookup(fd,name)
        identity(closed,row)
        require(os.path.samestat(s,closed) and closed.st_size==s.st_size,
                'Arquivo mudou ao fechar o bloco.')
        if closed.st_mtime_ns!=s.st_mtime_ns:
            with os.fdopen(os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=fd),'rb') as check:
                guard(check.fileno())
                require(os.path.samestat(os.fstat(check.fileno()),closed),'Identidade mudou após fechar.')
                check.seek(offset)
                require(check.read(len(data))==data,'Bloco divergente após fechar.')
                verify(os.fstat(check.fileno()),dict(row,stamp=str(closed.st_mtime_ns)))
        db.execute('UPDATE parts SET stamp=? WHERE token=? AND idx=?',(str(closed.st_mtime_ns),token,i))
        end=s.st_size==row['size']
        db.execute('UPDATE jobs SET idx=?,pos=?,done=done+? WHERE token=?',
                   (i+int(end),0 if end else s.st_size,len(data),token))

def audit(db,job,batch,guard,cancel=False,resuming=False):
    token=job['token']
    for row in db.execute('SELECT * FROM parts WHERE token=? AND inode IS NOT NULL',(token,)):
        with parent(db,job,batch,row['name'],guard) as (fd,name):
            s=lookup(fd,name)
            if cancel and not s:continue
            if (resuming and row['idx']==job['idx'] and s and
                    job['pos']<s.st_size<=min(row['size'],job['pos']+BLOCK)):
                # push compares these unacknowledged bytes with the next chunk.
                require(stat.S_ISREG(s.st_mode) and s.st_nlink==1 and str(s.st_ino)==row['inode'])
                continue
            verify(s,row)
            if cancel:
                os.unlink(name,dir_fd=fd)
            else:
                expected=row['size'] if row['idx']<job['idx'] else job['pos']
                require(s.st_size==expected)
    if cancel:
        for row in db.execute('SELECT * FROM dirs WHERE token=? ORDER BY length(path) DESC',(token,)):
            with parent(db,job,batch,row['path'],guard) as (fd,name):
                s=lookup(fd,name)
                if s:
                    require(stat.S_ISDIR(s.st_mode) and str(s.st_ino)==row['inode'])
                    os.rmdir(name,dir_fd=fd)

def process(db,rid,owner,op,args,data,validate):
    volume=None if rid=='torrents' else volume_registry.get_registered_identity(tm.external_id(rid))
    def load():
        return db.execute('SELECT * FROM jobs WHERE rid=?',(rid,)).fetchone()
    job=load()
    if job:
        require(job['owner']==owner and job['volume']==volume,'O usuário ou a identidade do volume mudou.')
    with tm.root_directory(rid,volume) as (path,root):
        mount=_descriptor_mount_id(root)
        def guard(fd):
            require(os.path.samestat(path.lstat(),os.fstat(root)),'Raiz do volume alterada.')
            require(_descriptor_mount_id(fd)==mount,'Montagem divergente no descritor.')
            if rid!='torrents':verify_external_file(rid,root,fd)
        guard(root)
        if op=='status':
            return dict(job=response(job) if job else None,folders=folder_list(root))
        if op=='prepare':
            require(rid!='torrents','Escolha o HD externo.')
            folder='Importacao-'+secrets.token_hex(10)
            os.mkdir(folder,0o700,dir_fd=root)
            return dict(folder=folder)
        if op=='begin' and not job:
            create(db,rid,owner,volume,root,guard,data,validate)
            return response(load())
        require(job is not None,'Sem envio pendente. Atualize o destino.')
        token=job['token']
        if op=='begin':
            require(job['manifest']==hashlib.sha256(data).hexdigest(),
                    'Origem diferente. Selecione os mesmos arquivos, com os mesmos nomes, tamanhos e datas.')
        else:
            require(args.get('token')==token,'Envio alterado. Atualize o destino.')
        stage='.hh-upload-'+token
        final='Importacao-'+token
        if not lookup(root,stage) and op in ('finish','begin'):
            target=lookup(root,final)
            require(target and stat.S_ISDIR(target.st_mode) and str(target.st_ino)==job['inode']
                    and job['idx']==job['count'])
            clear(db,token)
            return dict(folder=final)
        with ExitStack() as stack:
            batch=os.open(stage,FLAGS,dir_fd=root)
            stack.callback(os.close,batch)
            guard(batch)
            require(str(os.fstat(batch).st_ino)==job['inode'],'Identidade da pasta temporária divergente.')
            if op in ('chunk','begin','compare'):
                replay=compare_prefix(db,job,batch,guard,op,args,data)
                if replay is not None:return replay
            if op=='chunk':
                disk=os.fstatvfs(root)
                require(disk.f_bavail*disk.f_frsize>=len(data)+256*1024**2,
                        'Espaço insuficiente. Libere espaço e retome o envio.')
                push(db,job,batch,guard,data,args)
            elif op=='begin':
                audit(db,job,batch,guard,resuming=True)
                with tm.service._guard:tm.capacity(root,job['total']-job['done'],rid)
            elif op in ('finish','cancel'):
                if op=='finish':
                    require(job['idx']==job['count'] and job['done']==job['total'],'Envio incompleto.')
                audit(db,job,batch,guard,op=='cancel')
                guard(batch)
                require(os.path.samestat(os.fstat(batch),lookup(root,stage)))
                if op=='cancel':
                    os.rmdir(stage,dir_fd=root)
                else:
                    require(lookup(root,final) is None)
                    os.rename(stage,final,src_dir_fd=root,dst_dir_fd=root)
                clear(db,token)
                return dict(folder=final if op=='finish' else None)
            else:raise Conflict('Operação inválida.')
            guard(batch)
            require(os.path.samestat(os.fstat(batch),lookup(root,stage)))
            return response(load())

def transfer(op,validate):
    if (request.headers.get('Origin')!='http://'+request.host or
        request.headers.get('X-Home-Server-Action')!='1' or not is_valid_session() or not validate_csrf()):
        return jsonify(success=False,message='Entre novamente.'),403
    if op not in ('status','prepare','begin','chunk','compare','finish','cancel'):
        return jsonify(success=False,message='Operação inválida.'),400
    limit=BLOCK if op in ('begin','chunk','compare') else 0
    if (request.mimetype!='application/octet-stream' or request.headers.get('Transfer-Encoding')
        or (request.content_length or 0)>limit):
        return jsonify(success=False,message='Tamanho de bloco inválido.'),400
    request.max_content_length=BLOCK
    if not upload_slot.acquire(blocking=False):
        return jsonify(success=False,message='Outra operação em andamento.'),423
    try:
        tm.check_live()
        data=request.get_data(cache=False) if limit else b''
        with closing(sqlite3.connect(tm._registry_dir.parent/'uploads-v1.sqlite3')) as db, db:
            connect(db)
            result=process(db,request.args.get('root',''),session['username'].casefold(),
                           op,request.args,data,validate)
        return jsonify(success=True,**result)
    except Conflict as e:
        import traceback
        point=traceback.extract_tb(e.__traceback__)[-2]
        return jsonify(success=False,message=f'{e} [{op} · {point.name} L{point.lineno}]'),409
    except ValueError as e:
        msg=str(e) if str(e).startswith(('O volume','Espaco insuficiente','O lote excede')) else 'Confira espaço, caminhos, nomes e limites.'
        return jsonify(success=False,message=msg),400
    except Exception as e:
        return jsonify(success=False,message='Confira volume, espaço e Transmission ('+type(e).__name__+').'),409
    finally:upload_slot.release()
