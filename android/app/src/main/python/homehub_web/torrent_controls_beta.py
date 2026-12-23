"""Bounded, authenticated torrent UI operations; no arbitrary RPC or filesystem paths."""
import json
import time
from . import torrent_manager_beta as manager
from . import native_transmission_service as service

SETTINGS=['download_limit','download_limited','upload_limit','upload_limited','peer_limit','honors_session_limits']

def one(h,fields):
    manager.valid_hash(h)
    manager.load_record(h)
    rows=service._rpc('torrent_get',{'ids':[h],'fields':['hash_string',*fields]}).get('torrents')
    if not isinstance(rows,list) or len(rows)!=1 or rows[0].get('hash_string')!=h:
        raise LookupError('Torrent nao encontrado')
    return rows[0]

def file_rows(h):
    record=manager.load_record(h)
    row=one(h,['files','file_stats'])
    files,stats=row['files'],row['file_stats']
    if (not isinstance(files,list) or not isinstance(stats,list) or len(files)!=len(stats)
            or len(files)!=len(record['files']) or {f['name']:f['length'] for f in files}!=record['files']):
        raise PermissionError('Metadados divergentes')
    return [{'index':i,'name':f['name'],'length':f['length'],'bytes_completed':f['bytes_completed'],
             'wanted':bool(st['wanted']),'priority':st['priority']} for i,(f,st) in enumerate(zip(files,stats))]

def details(h,tab):
    with service._guard:
        manager.check_live()
        if tab=='files': data=file_rows(h)
        elif tab=='limits': data=one(h,SETTINGS)
        elif tab=='general':
            data=one(h,['name','status','total_size','left_until_done','percent_done','eta','rate_download','rate_upload','downloaded_ever','uploaded_ever','upload_ratio','peers_connected','have_valid','recheck_progress','is_private'])
            data['root_id']=manager.load_record(h).get('root_id','torrents')
        elif tab=='peers':
            peers=one(h,['peers'])['peers']
            data=[{k:p.get(k) for k in ('address','port','client_name','progress','rate_to_client','rate_to_peer','is_encrypted')} for p in peers[:30]]
        elif tab=='trackers':data=manager.diagnostics(h)['diagnostics']['trackers']
        else:raise ValueError('Aba invalida')
        return {'success':True,'data':data}

def set_file(h,index,operation):
    if type(index) is not int or index<0 or operation not in ('want','skip','low','normal','high'):
        raise ValueError('Acao de arquivo invalida')
    with service._guard:
        manager.ensure_not_preparing(h)
        manager.check_live();t=manager.find(h)
        if manager.load_record(h).get('reuse_pending'):raise PermissionError('Selecao bloqueada durante reaproveitamento')
        live=t['status']!=0
        if live and operation in ('want','skip'):
            raise ValueError('Pause o torrent para alterar a seleção.')
        if t['status'] not in (0,3,4,5,6) or h in manager._seed_jobs:
            raise ValueError('Aguarde o fim da verificação ou da retomada.')
        with manager.authorized(t,live_priority=live,check_capacity=not live):
            files=file_rows(h)
            if index>=len(files):raise ValueError('Indice invalido')
            if operation=='skip' and files[index]['wanted'] and sum(f['wanted'] for f in files)<=1:
                raise ValueError('Mantenha pelo menos um arquivo selecionado')
            key={'want':'files_wanted','skip':'files_unwanted','low':'priority_low','normal':'priority_normal','high':'priority_high'}[operation]
            if live:
                current=manager.find(h)
                if (current['id']!=t['id'] or current['status'] not in (3,4,5,6)
                    or current['download_dir']!=t['download_dir'] or current['metadata_percent_complete']!=1):
                    raise PermissionError('Estado alterado. Atualize a lista.')
                record=manager.load_record(h)
                if record.get('root_id','torrents')!='torrents':
                    manager.validate_active_external_mount(h,manager._active_external.get(h),record)
            service._rpc('torrent_set',{'ids':[h],key:[index]})
            after=file_rows(h)
            if live and [(x['name'],x['wanted']) for x in after]!=[(x['name'],x['wanted']) for x in files]:
                raise RuntimeError('Seleção alterada durante a operação')
            row=after[index]
            if ((operation in ('want','skip') and row['wanted']!=(operation=='want')) or
                (operation in ('low','normal','high') and row['priority']!={'low':-1,'normal':0,'high':1}[operation])):
                raise RuntimeError('Alteracao nao confirmada')
        return {'success':True,'message':'Arquivo atualizado'}

def set_limits(h,values):
    if not isinstance(values,dict) or set(values)!=set(SETTINGS[:4]):raise ValueError('Limites invalidos')
    params={'ids':[manager.valid_hash(h)],**values}
    service.validate_torrent_set(params)
    with service._guard:
        manager.ensure_not_preparing(h)
        manager.check_live();t=manager.find(h)
        if t['status']!=0:raise ValueError('Pause o torrent primeiro')
        with manager.authorized(t):
            service.read_resource_limits()
            service._rpc('torrent_set',params)
            service.enforce_torrent_limits(h)
            row=one(h,SETTINGS)
            if any(type(row.get(k)) is not type(v) or row[k]!=v for k,v in values.items()):raise RuntimeError('Limites nao confirmados')
        return {'success':True,'message':'Limites individuais atualizados'}

def stats(reset=False):
    # Baseline affects only the displayed accumulated counters on the Torrents page.
    with service._guard:
        manager.check_live()
        data=service._rpc('session_stats')
        def integer(obj,key):
            v=obj[key]
            if type(v) is not int or v<0:raise RuntimeError('Estatistica invalida')
            return v
        total=data['cumulative_stats'];current=data['current_stats']
        up=integer(total,'uploaded_bytes');down=integer(total,'downloaded_bytes')
        path=manager._registry_dir.parent/'statistics-baseline-beta.json'
        if path.is_symlink():raise PermissionError('Referencia invalida')
        if reset:service._write_json(path,{'up':up,'down':down,'reset_at':int(time.time())})
        ref=json.loads(path.read_text()) if path.exists() else {'up':0,'down':0}
        u=integer(ref,'up');d=integer(ref,'down')
        if u>up or d>down:raise RuntimeError('Contadores do motor mudaram; redefina a referencia')
        up-=u;down-=d
        return {'success':True,'upload':integer(data,'upload_speed'),'download':integer(data,'download_speed'),
                'uploaded':up,'downloaded':down,'ratio':up/down if down else None,
                'total':integer(data,'torrent_count'),'active':integer(data,'active_torrent_count'),
                'paused':integer(data,'paused_torrent_count'),'seconds':integer(current,'seconds_active'),
                'session_uploaded':integer(current,'uploaded_bytes'),
                'session_downloaded':integer(current,'downloaded_bytes'),
                'baseline':path.exists(),'reset_at':ref.get('reset_at') if type(ref.get('reset_at')) is int and ref['reset_at']>0 else None}
