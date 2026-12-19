/* Intercept only calls to this catalogue API. All assets use ordinary HTTPS. */
(() => {
  const nativeFetch=window.fetch.bind(window);
  const worker=new Worker(new URL('./worker.js',document.baseURI));
  const pending=new Map();
  let nextId=0;
  let failure=null;
  worker.onmessage=({data})=>{
    const p=pending.get(data.id);
    if(!p)return;
    pending.delete(data.id);
    if(data.error)p.reject(new Error(data.error));
    else p.resolve(new Response(data.body,{status:data.status,headers:data.headers}));
  };
  worker.onerror=event=>{
    failure=new Error(event.message||'Не удалось запустить каталог');
    for(const p of pending.values())p.reject(failure);
    pending.clear();
  };
  const pathOf=input=>{
    const url=new URL(input instanceof Request?input.url:input,location.href);
    return url.origin===location.origin&&url.pathname.startsWith('/api/')?url.pathname+url.search:null;
  };
  window.fetch=async (input,init)=>{
    const path=pathOf(input);
    if(!path)return nativeFetch(input,init);
    if(failure)throw failure;
    const request=new Request(input,init);
    const headers=[...request.headers.entries()];
    const body=await request.arrayBuffer();
    headers.push(['Content-Length',String(body.byteLength)]);
    return new Promise((resolve,reject)=>{
      const id=++nextId;
      pending.set(id,{resolve,reject});
      worker.postMessage({id,path,method:request.method,headers,body},[body]);
    });
  };
  document.addEventListener('click',async event=>{
    const anchor=event.target.closest('a[download]');
    if(!anchor||!pathOf(anchor.href))return;
    event.preventDefault();
    try {
      const response=await fetch(anchor.href);
      if(!response.ok)throw new Error((await response.json()).error||'Ошибка скачивания');
      const name=response.headers.get('Content-Disposition')?.match(/filename\*=UTF-8''(.*)/)?.[1];
      const url=URL.createObjectURL(await response.blob());
      const a=document.createElement('a');
      a.href=url;
      a.download=name?decodeURIComponent(name):'file';
      a.click();
      setTimeout(()=>URL.revokeObjectURL(url),1000);
    }catch(error){alert(error.message);}
  });
})();
