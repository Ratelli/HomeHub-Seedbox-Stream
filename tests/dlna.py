"""Update only ReadyMedia's seven existing SQL view prefixes in the staged copy.
Keep all ELF offsets, printf parameters, database schema and media paths intact.
"""
import hashlib
from pathlib import Path

QUERY = """WITH h AS MATERIALIZED(
SELECT x.OBJECT_ID i,x.PARENT_ID p FROM OBJECTS x JOIN OBJECTS r ON r.OBJECT_ID=x.PARENT_ID
JOIN DETAILS d ON d.ID=r.DETAIL_ID JOIN DETAILS f ON f.ID=x.DETAIL_ID
WHERE r.PARENT_ID='64' AND x.CLASS='container.storageFolder' AND r.CLASS=x.CLASS
AND (d.PATH GLOB'*/HomeHub-Beta/Torrents' OR d.PATH GLOB'*/HomeHub-Beta/Torrents-Externo') AND f.PATH=d.PATH||'/'||x.NAME
AND((length(x.NAME)=43 AND x.NAME GLOB'hh-*' AND substr(x.NAME,4) NOT GLOB'*[^a-f0-9]*')
OR(length(x.NAME)=31 AND x.NAME GLOB'Importacao-*' AND substr(x.NAME,12) NOT GLOB'*[^a-f0-9]*'))),
hh_visible AS(SELECT o.ID,o.OBJECT_ID,ifnull(h.p,o.PARENT_ID) PARENT_ID,o.REF_ID,o.DETAIL_ID,o.CLASS,o.NAME FROM OBJECTS o LEFT JOIN h ON h.i=o.PARENT_ID WHERE o.OBJECT_ID NOT IN(SELECT i FROM h)) """
ORIGINAL={'armeabi-v7a':'6f53ccfdcd4a1e5ad117b097688780d10c768939a1d39178f06a2ddf29316bdc',
          'arm64-v8a':'6843cc69bc7c0ce486a04bb28c7bc310bc76a31d2f493983b3442e040fe1faeb'}
def rewrite(raw,abi):
    if hashlib.sha256(raw).hexdigest()!=ORIGINAL[abi]:
        raise ValueError('MiniDLNA de origem desconhecida')
    start=raw.index(b'WITH hh_hidden AS MATERIALIZED')
    old=raw[start:raw.index(b' )  SELECT',start)+3]
    new=QUERY.encode('ascii')
    if raw.count(old)!=7 or len(new)>len(old) or b'%' in new:
        raise ValueError('Consultas DLNA incompatíveis')
    return raw.replace(old,new.ljust(len(old)))
