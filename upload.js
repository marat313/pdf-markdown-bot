const el=id=>document.getElementById(id),input=el('pdf'),go=el('go'),msg=el('msg'),bar=el('bar');
const key=location.hash.slice(1),limit=100*1024*1024,part=4*1024*1024;
history.replaceState(null,'',location.pathname);
let uid,seq=0,local=true;
const wait=ms=>new Promise(resolve=>setTimeout(resolve,ms));
const sha=async data=>Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',data)),b=>b.toString(16).padStart(2,'0')).join('');
if(!key){msg.textContent='Открой ссылку из сообщения бота. Команда /large.';input.disabled=true}
input.onchange=()=>{
 const file=input.files[0];go.disabled=true;if(!file)return;
 el('pick').textContent=file.name+' · '+(file.size/1048576).toFixed(1)+' МБ';
 if(!/\.pdf$/i.test(file.name)||!file.size||file.size>limit){msg.textContent='Выбери PDF до 100 МБ.';return}
 go.disabled=false;msg.textContent='Файл выбран.'
};
async function storage(value){
 try{
  return await new Promise((resolve,reject)=>{
   const open=indexedDB.open('pdfscan3',1);
   open.onupgradeneeded=()=>open.result.createObjectStore('backups');
   open.onerror=open.onblocked=reject;
   open.onsuccess=()=>{
    const db=open.result,t=db.transaction('backups','readwrite'),s=t.objectStore('backups');
    const req=value===undefined?s.get(uid):value===null?s.delete(uid):s.put(value,uid);
    t.oncomplete=()=>{db.close();resolve(req.result)};
    t.onabort=t.onerror=()=>{db.close();reject()};
   }
  });
 }catch{local=false}
}
async function request(headers,body=null){
 for(let attempt=0;attempt<4;attempt++){
  const ctrl=new AbortController(),timeout=setTimeout(()=>ctrl.abort(),100000);
  try{
   const r=await fetch('/upload',{method:'POST',signal:ctrl.signal,headers:{'X-Key':key,'X-Upload':uid,...headers},body});
   if(r.ok)return r;
   if(r.status<500&&r.status!==429)throw new Error(await r.text());
  }catch(e){if(e.name==='Error')throw e}finally{clearTimeout(timeout)}
  msg.textContent='Восстанавливаю соединение…';
  await wait(1000*2**attempt)
 }
 throw Error('Связь прервалась. Нажми «Продолжить».')
}
const state=async()=>await (await request({'X-Action':'state','X-Seq':String(seq)})).json();
async function follow(){
 go.textContent='Загружено';bar.value=100;
 for(;;){
  const s=await state();
  if(s.cloud && s.end){msg.textContent=s.status;return}
  if(s.cloud && s.queued){msg.textContent=s.status+' · Можно закрыть вкладку. Результат придёт в Telegram.';return}
  if(!s.queued)throw Error('Повтори загрузку.');
  if(s.data){
   await storage({seq:s.seq,data:s.data});
   if(local)seq=s.seq;
  }
  if(s.end){
   if(s.end!=='error')await storage(null);
   msg.textContent=s.status;
   return
  }
  msg.textContent=s.status+' · '+(!local?'Браузер не сохраняет прогресс':seq?'В браузере сохранено страниц — '+seq:'Ожидаю сохранения первых страниц');
  await wait(12000);
 }
}
go.onclick=async()=>{
 go.disabled=input.disabled=true;
 try{
  const file=input.files[0],parts=[];
  msg.textContent='Проверяю PDF…';
  for(let offset=0;offset<file.size;offset+=2*part){
   const positions=[offset,offset+part].filter(i=>i<file.size);
   const batch=await Promise.all(positions.map(async pos=>{
    const blob=file.slice(pos,pos+part);
    return {offset:pos,blob,hash:await sha(await blob.arrayBuffer())}
   }));
   parts.push(...batch);
   msg.textContent='Проверяю PDF · '+Math.floor(100*Math.min(offset+2*part,file.size)/file.size)+'%';
  }
  uid=await sha(new TextEncoder().encode(parts.map(p=>p.hash).join('')));
  const status=await state();
  if(status.queued||status.cloud&&status.end)return await follow();
  const saved=status.cloud?null:await storage();
  if(saved){
   const backup=Uint8Array.from(atob(saved.data),c=>c.charCodeAt(0));
   try{
    await request({'X-Action':'restore'},backup);
    msg.textContent='Восстанавливаю страниц — '+saved.seq;
   }catch(e){
    if(!confirm(e.message+' Начать заново без сохранённого прогресса?'))throw e;
   }
  }
  const todo=parts.filter(p=>!status.received.includes(p.offset));
  const initial=file.size-todo.reduce((n,p)=>n+p.blob.size,0);
  let done=initial,start=performance.now(),queued=false,failed;
  async function send(p){
   const r=await request({'X-Elapsed-Ms':String(Math.round(performance.now()-start)),'X-Size':String(file.size),'X-Name':encodeURIComponent(file.name),'X-Offset':String(p.offset),'X-Digest':p.hash},p.blob);
   if(r.status===200)queued=true;
   done+=p.blob.size;
   const rate=(done-initial)*1000/Math.max(1,performance.now()-start);
   bar.value=Math.floor(100*done/file.size);
   msg.textContent=bar.value+'% · '+(rate/1048576).toFixed(1)+' МБ/с · около '+Math.ceil((file.size-done)/rate)+' с';
  }
  if(!initial)await send(todo.shift());
  const worker=async()=>{while(todo.length&&!failed&&!queued){try{await send(todo.shift())}catch(e){failed=e}}};
  const parallel=done>0 && (performance.now()-start<3500 || initial>0) && !navigator.connection?.saveData ? 3 : 2;
  await Promise.all(Array.from({length:parallel},worker));
  if(failed&&!queued)throw failed;
  if(!queued)await send(parts.at(-1));
  await follow();
 }catch(e){
  msg.textContent=e.message;go.disabled=false;go.textContent='Продолжить'
 }
};
