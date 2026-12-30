'use strict';
(() => {
  const generate=document.querySelector('#generate'), status=document.querySelector('#status'),
    remember=document.querySelector('#remember'), area=document.querySelector('#qr-area'),
    qr=document.querySelector('#qr'), code=document.querySelector('#code'), telegram=document.querySelector('#telegram');
  let generation=0;
  async function post(path,body){
    const response=await fetch('/crm/api/auth/qr/'+path,{method:'POST',credentials:'same-origin',cache:'no-store',
      headers:{'Content-Type':'application/json','Accept':'application/json'},body:JSON.stringify(body)});
    const data=await response.json();
    if(!response.ok)throw new Error(typeof data.detail==='string'?data.detail:'Не удалось выполнить запрос.');
    return data;
  }
  async function poll(token,version,deadline){
    if(version!==generation)return;
    if(Date.now()>=deadline){status.textContent='Время истекло. Получите новый QR.';area.hidden=true;generate.disabled=false;return;}
    try{
      const result=await post('poll',{token});
      if(version!==generation)return;
      if(result.status==='approved'){
        status.textContent='Вход подтверждён.';
        location.replace(result.target==='/admin/'?'/admin/':'/crm');return;
      }
      if(result.status!=='pending'){
        status.textContent=result.status==='rejected'?'Запрос отклонён.':'Запрос устарел. Получите новый QR.';
        area.hidden=true;generate.disabled=false;return;
      }
      status.textContent='Ожидаем подтверждение в Telegram…';
    }catch(error){status.textContent='Связь прервана. Повторяем проверку…';}
    setTimeout(()=>poll(token,version,deadline),2500);
  }
  generate.addEventListener('click',async()=>{
    const version=++generation;generate.disabled=true;area.hidden=true;status.textContent='Создаём защищённый запрос…';
    try{
      const target=new URLSearchParams(location.search).get('next')==='admin'?'admin':'crm';
      const data=await post('start',{remember:remember.checked,target});
      if(version!==generation)return;
      if(!/^https:\/\/t\.me\/[A-Za-z0-9_]+\?start=crmqr_[A-Za-z0-9_-]{32}$/.test(data.link)||
         !data.qr.startsWith('data:image/png;base64,'))throw new Error('Некорректный ответ сервера.');
      qr.src=data.qr;code.textContent=data.code;telegram.href=data.link;area.hidden=false;
      generate.textContent='↻ Получить новый QR';generate.disabled=false;
      status.textContent='Сверьте код и подтвердите запрос на телефоне.';
      await poll(data.token,version,Date.now()+data.expires_in*1000);
    }catch(error){status.textContent=error.message;generate.disabled=false;}
  });
})();
