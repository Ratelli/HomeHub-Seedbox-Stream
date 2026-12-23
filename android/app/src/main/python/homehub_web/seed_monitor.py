"""One server-side operation at a time, scoped to the authenticated account."""
import threading, time, secrets
from collections import deque

class Busy(Exception):pass
class Expired(Exception):pass

class Monitor:
    def __init__(self):
        self.lock=threading.Lock()
        self.job=None
        self.meta=None

    def _expire(self):
        if self.job and self.job['state']!='running' and time.monotonic()-self.end>=28800:
            self.job=self.meta=None

    def status(self,owner):
        with self.lock:
            self._expire()
            if not self.job or owner!=self.owner:return None
            view=self.job.copy()
            if view['state']=='running' and time.monotonic()-self.last>10:
                view['speed']=0
            return view

    def start(self,owner,slot,worker,root='',folder='',data=None,ticket=None):
        with self.lock:
            self._expire()
            if self.job and self.job['state']=='running':raise Busy()
            if ticket is not None:
                if (not self.job or self.owner!=owner or self.job['state']!='ready'
                    or ticket!=self.job['id'] or not self.meta):raise Expired()
                data=self.meta
                root,folder=self.job['root'],self.job['folder']
            job=dict(id=secrets.token_hex(16),root=root,folder=folder,
                     operation='register' if ticket is not None else 'scan',
                     state='running',phase='scan',total=0,done=0,pieces=0,checked=0,matched=0,speed=0)
            thread=threading.Thread(target=self.run,args=(slot,worker,job,data),name='HomeHub-Pecas',daemon=True)
            if not slot.acquire(blocking=False):raise Busy()
            try:
                self.job,self.owner,self.meta=job,owner,None
                self.last=time.monotonic()
                thread.start()
            except BaseException:
                self.job=None
                slot.release()
                raise
            return job.copy()

    def run(self,slot,worker,job,data):
        samples=deque()
        def progress(phase,total,done,pieces,checked,matched):
            now=time.monotonic()
            if phase=='read' and job['phase']=='read' and now-self.last<0.35 and done!=total:return
            if phase=='read':samples.append((now,done))
            while len(samples)>2 and samples[1][0]<now-20:samples.popleft()
            rate=0
            if phase=='read' and samples and now-samples[0][0]>=1:
                rate=int((done-samples[0][1])/(now-samples[0][0]))
            with self.lock:
                self.last=now
                job.update(phase=phase,total=total,done=done,pieces=pieces,checked=checked,matched=matched,speed=rate)
        result={'state':'error','message':'Operação interrompida. Confira o volume e os arquivos.'}
        try:
            result=worker(job['root'],job['folder'],data,job['operation']=='register',progress)
        except Exception:
            if job['operation']=='register':
                result['message']='Cadastro não confirmado. Consulte Torrents antes de repetir.'
        finally:
            with self.lock:
                try:slot.release()
                finally:
                    self.end=time.monotonic()
                    self.meta=(data,result.pop('_identity')) if result['state']=='ready' else None
                    job.update(result)
                    job['speed']=0

monitor=Monitor()
