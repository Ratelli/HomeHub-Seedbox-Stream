import hashlib

def enc(x):
    if isinstance(x,bytes):return str(len(x)).encode()+b':'+x
    if type(x)==int:return b'i'+str(x).encode()+b'e'
    if isinstance(x,list):return b'l'+b''.join(map(enc,x))+b'e'
    return b'd'+b''.join(enc(k)+enc(x[k]) for k in sorted(x))+b'e'

def gerar(dest):
    dest.mkdir()
    name='HomeHub DEV17 - Coleção'
    root=dest/name
    root.mkdir()
    files=[]
    pending=bytearray()
    hashes=[]
    size=1024**2
    for i in range(130):
        rel=['Volume %02d'%(1+i//65),'Seção de teste','Arquivo com nome longo %03d.bin'%i]
        path=root.joinpath(*rel)
        path.parent.mkdir(parents=True,exist_ok=True)
        payload=hashlib.shake_256(('HomeHub-17-%d'%i).encode()).digest(256*1024)
        with path.open('xb') as f:f.write(payload)
        files.append({b'length':len(payload),b'path':[x.encode() for x in rel]})
        pending.extend(payload)
        if len(pending)==size:
            hashes.append(hashlib.sha1(pending).digest())
            pending.clear()
    if pending:hashes.append(hashlib.sha1(pending).digest())
    info={b'name':name.encode(),b'files':files,b'piece length':size,b'pieces':b''.join(hashes),b'private':1}
    (dest/'HomeHub-DEV17.torrent').write_bytes(enc({b'info':info}))
