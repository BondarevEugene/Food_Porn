'use strict';
(() => {
  const tg = window.Telegram?.WebApp;
  tg?.ready(); tg?.expand();
  const launch = tg?.initData || '';
  const now = new Date();
  const state = {financePeriod:'month',financeYear:now.getFullYear(),financeIndex:now.getMonth()+1,tab:'dashboard',days:30,page:1,search:'',product:'all',payment:'all',csrf:'',owner:false,data:null,version:0};
  const titles = {legend:'Little Legend · доставка',products:'Продукты',dashboard:'Обзор',customers:'Клиенты',orders:'Заказы',finance:'Финансы',ads:'Реклама',storage:'Хранилище',settings:'Настройки и VIP',audit:'Журнал действий'};
  const content = document.querySelector('#content');
  const esc = value => String(value ?? '').replace(/[&<>"']/g, char => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
  const num = value => new Intl.NumberFormat('ru-RU',{maximumFractionDigits:2}).format(Number(value||0));
  const date = value => value ? new Date(value).toLocaleDateString('ru-RU') : '—';
  const today = () => new Date().toISOString().slice(0,10);
  let toastTimer;
  function toast(text,error=false){const el=document.querySelector('#toast');el.textContent=text;el.className=error?'error':'';el.hidden=false;clearTimeout(toastTimer);toastTimer=setTimeout(()=>{el.hidden=true;},5500);}
  async function request(path, options={}, raw=false){
    const headers = {'Accept':'application/json',...options.headers};
    if(launch) headers.Authorization='tma '+launch;
    if(options.body){headers['Content-Type']='application/json';if(state.csrf)headers['X-CSRF-Token']=state.csrf;}
    const response=await fetch('/crm/api'+path,{...options,headers,credentials:'same-origin',cache:'no-store'});
    if(!response.ok){let message='Ошибка '+response.status;try{const body=await response.json();message=typeof body.detail==='string'?body.detail:'Проверьте заполненные поля';}catch{}throw new Error(message);}
    return raw?response:response.json();
  }
  const get = path => request(path);
  const write = (path,method,body) => request(path,{method,body:JSON.stringify(body)});
  function period(){return `<select id="period" aria-label="Период">${[[7,'7 дней'],[30,'30 дней'],[90,'90 дней'],[365,'365 дней']].map(([value,label])=>`<option value="${value}" ${state.days===value?'selected':''}>${label}</option>`).join('')}</select>`;}
  function heading(sub,extra=''){return `<div class="page-head"><div><p class="eyebrow">FOOD_PORN / ${esc(titles[state.tab])}</p><h1>${esc(titles[state.tab])}</h1><p class="sub">${sub}</p></div><div class="actions">${['dashboard','orders','finance','ads'].includes(state.tab)?period():''}${extra}<button class="secondary" data-action="refresh">↻ Обновить</button></div></div>`;}
  function badge(kind){const labels={cash:'Оплачено · UAH',stars:'Оплачено · Stars',vip:'VIP · бесплатно',unpaid:'Без оплаты',unclassified:'Уточнить провайдера',connected:'Подключено',error:'Ошибка',not_checked:'Не проверено',not_configured:'Не настроено'};return `<span class="badge ${['cash','stars','connected'].includes(kind)?'green':kind==='vip'?'gold':['error','unclassified'].includes(kind)?'red':''}">${esc(labels[kind]||kind)}</span>`;}
  function card(label,value,caption='',accent=false){return `<article class="card ${accent?'accent':''}"><div class="label">${label}<span>↗</span></div><div class="metric ${String(value).length>16?'compact':''}">${value}</div><div class="caption">${caption}</div></article>`;}
  function table(headers,rows){return rows.length?`<div class="table-wrap"><table><thead><tr>${headers.map(h=>`<th>${h}</th>`).join('')}</tr></thead><tbody>${rows.join('')}</tbody></table></div>`:`<div class="empty"><strong>Пока нет записей</strong>Здесь появятся реальные данные из вашей базы.</div>`;}
  function pager(data){return `<div class="pagination"><span>Всего: ${num(data.total)} · страница ${data.page}</span><div class="actions"><button class="button small" data-action="prev" ${data.page<=1?'disabled':''}>←</button><button class="button small" data-action="next" ${data.page*data.limit>=data.total?'disabled':''}>→</button></div></div>`;}
  function orderTable(rows){return table(['Заказ','Клиент','Статус / оплата','Цена счёта','Дата'],rows.map(row=>`<tr><td><span class="id-label">${row.product==='menu'?'M':'G'}-${row.id}</span><small>${row.product==='menu'?'Меню':'Карта желаний'}</small></td><td>${esc(row.name)}<small>Telegram ${row.telegram_id}</small></td><td>${badge(row.payment_kind)}<small>${esc(row.status)}${row.error?' · '+esc(row.error.slice(0,90)):''}</small></td><td>${row.payment_kind==='vip'?'Бесплатно':(row.provider==='telegram_stars'||(!row.paid&&Number(row.stars)>0))?num(row.stars)+' Stars':num(row.amount)+' UAH'}${row.provider?'<small>'+esc(row.provider)+'</small>':''}</td><td>${date(row.created_at)}</td></tr>`));}
  function scopeNotice(scope, metrics, production){
    const products=scope?.products||[];
    const byId=Object.fromEntries((metrics?.products||[]).map(p=>[p.id,p]));
    const counts=production?.counts||{};
    return '<section class="panel"><div class="panel-body">'+
      '<h2>Три продукта · операционная сводка</h2>'+
      '<div class="storage-kpis">'+products.map(p=>{
        const m=byId[p.id];
        const details=m
          ? '<small>Заказов: '+num(m.orders)+' · Оплачено: '+num(m.paid_orders)+
            ' · Клиентов: '+num(m.customers)+'</small>'+
            '<small>Выручка: '+num(m.revenue_uah)+' UAH · '+
            num(m.revenue_stars)+' Stars</small>'
          : p.id==='little_legend' && production
          ? '<small>Книги: в очереди '+num(counts.pending||0)+
            ' · в работе '+num(counts.processing||0)+
            ' · готовы '+num(counts.ready||0)+
            ' · ошибки '+num(counts.failed||0)+'</small>'+
            '<small>Финансовые данные не подключены</small>'
          : '<small>Метрики временно недоступны</small>';
        return '<div class="storage-kpi"><strong>'+esc(p.name)+'</strong>'+
          details+'</div>';
      }).join('')+'</div>'+
      '<p class="note">UAH и Stars учитываются раздельно. Выручка по дате оплаты, '+
      'заказы по дате создания. Little Legend пока не включён в общую выручку. '+
      'Не используйте эту сводку как консолидированную прибыль.</p></div></section>';
  }
  function dashboard(data){
    const month=data.calendar||{};
    const chart=data.daily.slice(-30);const max=Math.max(1,...chart.map(row=>row.orders));
    return heading('Текущий месяц: поступления и расходы по подключённым источникам.')+scopeNotice(data.productScope,data.productMetrics,data.legendProduction)+`<div class="cards">${card('Поступления за месяц',num(month.revenue_uah||0)+'<span class="unit">UAH</span>','По фактической дате оплаты',true)}${card('Расходы за месяц',num(month.expenses_total_uah||0)+'<span class="unit">UAH</span>','Ручные расходы и AI')}${card('Заказы за период',num(data.qualified_orders),`${num(data.orders)} попыток · ${num(data.draft_orders)} черновиков`)}${card('Активные клиенты',num(data.customers),`${num(data.customers_total)} всего в базе`)}</div>
    <div class="panels"><section class="panel"><div class="panel-head"><div><h2>Динамика заказов</h2><p>Последние ${chart.length} дней выбранного периода</p></div><span class="badge">${data.days} дней</span></div><div class="panel-body"><div class="chart">${chart.map(row=>`<div class="chart-col" title="${esc(row.day)}: ${row.orders} заказов, ${row.paid} коммерческих оплат"><div class="bar" style="height:${row.orders/max*100}%"><div class="bar-paid" style="height:${row.orders?row.paid/row.orders*100:0}%"></div></div></div>`).join('')}</div><div class="chart-labels"><span>${esc(chart[0]?.day)}</span><span>${esc(chart.at(-1)?.day)}</span></div><div class="legend"><span><i></i>Все заказы</span><span><i class="paid"></i>Коммерческие оплаты</span></div></div></section>
    <section class="panel"><div class="panel-head"><div><h2>Оплаты и воронка</h2><p>VIP и черновики исключены из коммерческого знаменателя</p></div><span class="badge green">${data.conversion}%</span></div><div class="panel-body">${[['Коммерчески оплачено',data.paid_orders],['Коммерческих возможностей',data.commercial_opportunities],['Бесплатный VIP-доступ',data.vip_orders],['Черновики',data.draft_orders],['Провайдер не определён',data.unclassified_orders]].map(([name,value])=>`<div class="funnel-row"><span>${name}</span><strong>${num(value)}</strong><div class="progress"><span style="width:${value/Math.max(1,data.orders)*100}%"></span></div></div>`).join('')}</div></section></div>
    <div class="note">Заказы считаются по дате создания, выручка — по дате подтверждения оплаты. Бесплатные VIP-заказы и черновики не уменьшают коммерческую конверсию.</div>
    ${data.unclassified_orders?'<div class="note warning">Есть оплаченные заказы без определённого провайдера. Их суммы исключены из коммерческой выручки.</div>':''}
    <section class="panel"><div class="panel-head"><div><h2>Последние заказы</h2><p>Меню и карта желаний в одной таблице</p></div><button class="button small" data-nav="orders">Все заказы →</button></div>${orderTable(data.recent)}</section>`;
  }
  function searchForm(extra=''){return `<form class="filters" id="search-form"><input name="search" value="${esc(state.search)}" placeholder="Имя, телефон или Telegram ID" aria-label="Поиск" style="max-width:300px">${extra}<button class="secondary" type="submit">Найти</button></form>`;}
  function customers(data){return heading('Клиенты обоих продуктов, история заказов и внутренние заметки.',`<button class="primary" data-action="export" data-kind="customers">↓ Экспорт CSV</button>`)+`<section class="panel">${searchForm()}${table(['Клиент','Контакт','Заказы','Заметка'],data.items.map(row=>`<tr><td><b>${esc(row.name||'Клиент Telegram')}</b><small>Telegram ${row.telegram_id} · ${esc(row.language||'—')}</small></td><td>${esc(row.phone||'Не указан')}<small>${esc([row.city,row.country].filter(Boolean).join(', ')||'Не указан')}</small></td><td>${row.orders}<small>${row.paid_orders} коммерческих оплат</small></td><td class="wrap">${esc(row.note||'—')}<br><button class="button small" data-action="note" data-id="${row.telegram_id}">Редактировать</button></td></tr>`))}${pager(data)}</section>`;}
  function orders(data){const extra=`<select id="product-filter" aria-label="Продукт">${[['all','Все продукты'],['menu','Меню'],['gift','Карта желаний']].map(([value,name])=>`<option value="${value}" ${state.product===value?'selected':''}>${name}</option>`).join('')}</select><select id="payment-filter" aria-label="Оплата">${[['all','Любая оплата'],['cash','Оплачено UAH'],['stars','Оплачено Stars'],['vip','VIP бесплатно'],['unpaid','Без оплаты'],['unclassified','Уточнить провайдера']].map(([value,name])=>`<option value="${value}" ${state.payment===value?'selected':''}>${name}</option>`).join('')}</select>`;return heading('Заказы, статусы, платёжные провайдеры и суммы счетов.',`<button class="primary" data-action="export" data-kind="orders">↓ Экспорт CSV</button>`)+`<section class="panel">${searchForm(extra)}${orderTable(data.items)}${pager(data)}</section><div class="note">Статусы оплаты устанавливаются платёжным обработчиком после проверки провайдера. Цена счёта — зафиксированная цена заказа.</div>`;}
  function calendarSelector(){
    const size={month:12,quarter:4,half:2,year:1}[state.financePeriod];
    return `<div class="filters calendar-filters"><select id="finance-period" aria-label="Тип периода">${[['month','Месяц'],['quarter','Квартал'],['half','Полугодие'],['year','Год']].map(([v,l])=>`<option value="${v}" ${v===state.financePeriod?'selected':''}>${l}</option>`).join('')}</select><input id="finance-year" type="number" min="2000" max="2100" value="${state.financeYear}" aria-label="Год"><select id="finance-index" aria-label="Номер периода">${Array.from({length:size},(_,i)=>`<option value="${i+1}" ${i+1===state.financeIndex?'selected':''}>${state.financePeriod==='month'?new Date(2024,i,1).toLocaleString('ru-RU',{month:'long'}):state.financePeriod==='quarter'?(i+1)+' квартал':state.financePeriod==='half'?(i+1)+' полугодие':'Весь год'}</option>`).join('')}</select></div>`;
  }
  function calendarSummary(data){
    return `<div class="cards">${card('Поступления UAH',num(data.revenue_uah)+'<span class="unit">UAH</span>','Подтверждённые платежи',true)}${card('Расходы UAH',num(data.expenses_total_uah)+'<span class="unit">UAH</span>','Ручные расходы + OpenAI')}${card('Результат UAH',num(data.balance_uah)+'<span class="unit">UAH</span>','Доходы минус учтённые расходы')}${card('Stars',num(data.revenue_stars)+'<span class="unit">Stars</span>','Без пересчёта в гривны')}</div><div class="note">Период: ${esc(data.start)} — ${esc(data.end_exclusive)} (конечная дата не включается). Меню: ${num(data.revenue_by_product.menu||0)} UAH; карта желаний: ${num(data.revenue_by_product.gift||0)} UAH. OpenAI: ${num(data.ai_cost_uah)} UAH (${data.ai_cost_source==='openai_actual'?'фактическая сверка':'локальная оценка'}). Другие валюты: ${esc(JSON.stringify(Object.fromEntries(Object.entries(data.expenses).filter(([k])=>k!=='UAH'))))}. Прочие неучтённые затраты в результат не входят.</div>`;
  }
  function products(data){
    const labels={menu_price_uah:'Меню · UAH',menu_price_stars:'Меню · Stars',gift_price_stars:'Карта желаний · Stars',video_economy_price_uah:'Видео Эконом · UAH',video_cinematic_price_uah:'Видео Кино · UAH',video_premium_price_uah:'Видео Премиум · UAH',price_electronic_uah:'Подарок электронный · UAH',price_print_uah:'Подарок печатный · UAH',little_legend_digital_price_uah:'Little Legend · цифровая книга · UAH',little_legend_print_price_uah:'Little Legend · печатная книга · UAH',little_legend_gift_surcharge_uah:'Little Legend · доплата за подарочный выпуск · UAH'};
    return heading('Управление коммерческими параметрами всех продуктов.')+`<section class="panel"><div class="panel-body"><form data-form="settings"><div class="form-grid">${Object.entries(labels).map(([key,label])=>`<div><label>${label}</label><input type="number" name="${key}" min="${key.includes('stars')||key==='little_legend_gift_surcharge_uah'?0:.01}" max="100000" step="${key.includes('stars')||(key.startsWith('price_')||key.startsWith('little_legend_'))?1:.01}" value="${esc(data.values[key]??(key==='little_legend_gift_surcharge_uah'?0:''))}" required></div>`).join('')}</div><div class="note">Тарифы видео пока не подключены к оплате и генерации. Изменение цены не запускает продажу видео. Уже выставленные счета не меняются.</div><button class="primary" type="submit">Сохранить цены</button></form></div></section>`;
  }
  function finance(data){const [stats,expenses,ledger,calendar]=data;const ai=stats.ai_costs||{};const actions=`${state.owner?'<button class="secondary" data-action="openai-sync">⇄ Сверить OpenAI</button>':''}<button class="primary" data-action="expense">+ Добавить расход</button>`;return heading('Коммерческие оплаты, расходы и журнал ledger.',actions)+calendarSelector()+calendarSummary(calendar)+`<div class="cards">${card('Выручка UAH',num(stats.revenue_uah)+'<span class="unit">UAH</span>','По дате подтверждённой оплаты',true)}${card('Все расходы',num(stats.expenses_total_uah||0)+'<span class="unit">UAH</span>',`${num(ai.operations||0)} AI-операций`)}${card('Учётный результат UAH',num(stats.balance_uah)+'<span class="unit">UAH</span>','Выручка минус ручные и AI-расходы')}${card('OpenAI',num(ai.effective_uah||0)+'<span class="unit">UAH</span>',ai.source==='openai_actual'?'Фактический счёт OpenAI':'Локальная оценка')}</div><div class="note">OpenAI: локальная детализация ${num(ai.estimated_usd||0)} USD / ${num(ai.estimated_uah||0)} UAH; фактически импортировано ${num(ai.actual_usd||0)} USD / ${num(ai.actual_uah||0)} UAH. В итог включается фактическая сумма, а до синхронизации — локальная оценка. ${Object.entries(stats.expenses).filter(([currency])=>currency!=='UAH').map(([currency,value])=>`Ручные расходы ${currency}: ${num(value)}.`).join(' ')}</div><section class="panel"><div class="panel-head"><div><h2>Ручные расходы</h2><p>Аннулирование сохраняет исходную запись и причину</p></div></div>${table(['Дата','Категория / описание','Сумма','Состояние'],expenses.items.map(row=>`<tr><td>${date(row.date)}</td><td class="wrap">${esc(row.description)}<small>${esc(row.category)} · ${esc(row.created_by)}</small></td><td>${num(row.amount)} ${esc(row.currency)}</td><td>${row.voided?'<span class="badge red">Аннулирован</span><small>'+esc(row.void_reason)+'</small>':`<button class="button small danger" data-action="void" data-id="${esc(row.id)}">Аннулировать</button>`}</td></tr>`))}${pager(expenses)}</section><section class="panel"><div class="panel-head"><div><h2>Ledger · последние транзакции</h2><p>Пополнение, удержание, списание и возврат удержания</p></div></div>${ledger.available?`<div class="panel-body stats-inline">Баланс: <b>${num(ledger.balance_minor)} мин. ед.</b> Удержано: <b>${num(ledger.held_minor)} мин. ед.</b><span>В модели ledger валюта не зафиксирована.</span></div>`+table(['Дата','Клиент / ссылка','Тип','Минимальные единицы'],ledger.items.map(row=>`<tr><td>${date(row.date)}</td><td>${esc(row.owner)}<small>${esc(row.reference)}</small></td><td>${esc(row.type)}</td><td>${num(row.amount_minor)}</td></tr>`)):`<div class="empty">Ledger-таблицы пока не созданы. Заказы и учёт расходов работают независимо.</div>`}</section>`;}
  const configFields={meta:[['ad_account_id','Ad Account ID','123456789'],['pixel_id','Pixel ID · необязательно',''],['api_version','Версия Graph API','v24.0']],google_ads:[['customer_id','Customer ID','1234567890'],['login_customer_id','Manager ID · необязательно',''],['client_id','OAuth Client ID',''],['api_version','Версия Google Ads API','v25']]};
  const secretFields={meta:[['access_token','Access Token']],google_ads:[['client_secret','OAuth Client Secret'],['refresh_token','OAuth Refresh Token'],['developer_token','Developer Token · необязательно']]};
  function advertising(data){return heading('Настройка аккаунтов и отчёты Meta / Google Ads.')+`<div class="note">Синхронизация читает статистику кампаний. Создание рекламы и изменение бюджетов здесь не выполняются. Рекламные расходы не переносятся в журнал автоматически.</div><div class="integration-grid">${['meta','google_ads'].map(provider=>{const item=data.items.find(row=>row.provider===provider)||{config:{},status:'not_configured',enabled:false};const report=item.report;return `<section class="panel"><div class="panel-body"><div class="integration-title"><div class="provider-heading"><span class="provider-icon">${provider==='meta'?'∞':'G'}</span><div><h2>${provider==='meta'?'Meta Ads':'Google Ads'}</h2><p class="sub">${provider==='meta'?'Facebook / Instagram':'Поиск и рекламная сеть'}</p></div></div>${badge(item.status)}</div><form data-form="integration" data-provider="${provider}"><div class="form-grid">${configFields[provider].map(([key,label,placeholder])=>`<div><label>${label}</label><input name="${key}" value="${esc(item.config[key]||(['api_version'].includes(key)?placeholder:''))}" placeholder="${placeholder}" ${!state.owner?'disabled':''}></div>`).join('')}${secretFields[provider].map(([key,label])=>`<div class="full"><label>${label}</label><input type="password" autocomplete="new-password" name="${key}" placeholder="${item.credentials_saved?'Ключ сохранён · оставьте пустым, чтобы сохранить':'Введите ключ'}" ${!state.owner?'disabled':''}></div>`).join('')}<label class="check full"><input type="checkbox" name="enabled" ${item.enabled?'checked':''} ${!state.owner?'disabled':''}>Интеграция включена</label></div>${state.owner?'<div class="form-footer"><button class="primary" type="submit">Сохранить</button><button class="secondary" type="button" data-action="sync" data-provider="'+provider+'">Проверить и синхронизировать</button></div>':'<p class="sub">API-ключами управляет владелец из ADMIN_TELEGRAM_IDS.</p>'}</form>${item.last_error?'<div class="note warning" style="margin-top:18px">'+esc(item.last_error)+'</div>':''}<p class="field-help" style="margin-top:14px">Последняя проверка: ${item.last_checked_at?esc(new Date(item.last_checked_at).toLocaleString('ru-RU')):'не выполнялась'}. Ключи зашифрованы и не возвращаются в браузер.</p>${report?`<div class="stats-inline"><span>${esc(report.account)}</span><span>${esc(report.since)} — ${esc(report.until)}</span><span>Расход: <b>${num(report.campaigns.reduce((sum,row)=>sum+Number(row.spend),0))} ${esc(report.currency)}</b></span></div>${report.truncated?'<div class="note warning">Отчёт ограничен первыми 5000 кампаниями.</div>':''}${table(['Кампания','Расход','Клики / показы','Конверсии'],report.campaigns.map(row=>`<tr><td class="wrap">${esc(row.name)}<small>${esc(row.id)}</small></td><td>${num(row.spend)} ${esc(row.currency)}</td><td>${num(row.clicks)} / ${num(row.impressions)}</td><td>${num(row.conversions)}</td></tr>`))}`:''}</div></section>`;}).join('')}</div>`;}
  function settings(data){const labels={menu_price_uah:'Меню · UAH',menu_price_stars:'Меню · Telegram Stars',gift_price_stars:'Подарок · Telegram Stars',video_economy_price_uah:'Видео Эконом · UAH',video_cinematic_price_uah:'Видео Кино · UAH',video_premium_price_uah:'Видео Премиум · UAH',usd_exchange_rate:'Курс USD → UAH',price_electronic_uah:'Электронный подарок · базовая цена UAH',price_print_uah:'Печать · базовая цена UAH'};const names={portmone:'Portmone',smtp:'Email / SMTP',openai:'OpenAI',openai_costs:'OpenAI Costs',encryption:'Шифрование'};return heading('Рабочие цены, доступ и состояние сервисов.')+`<div class="cards">${Object.entries(data.services).map(([key,ready])=>card(names[key]||key,ready?'✓':'—',ready?'Настройки присутствуют':'Не настроено')).join('')}</div><div class="panels"><section class="panel"><div class="panel-head"><div><h2>Цены и расчёт</h2><p>Изменения применяются к новым счетам</p></div></div><div class="panel-body"><form data-form="settings"><div class="form-grid">${Object.entries(labels).map(([key,label])=>`<div><label>${label}</label><input name="${key}" type="number" min="${key.includes('stars')?0:key==='usd_exchange_rate'||key.startsWith('video_')?.01:1}" max="${key==='usd_exchange_rate'?10000:100000}" step="${key.includes('stars')||key.startsWith('price_')?1:.01}" value="${esc(data.values[key])}" required></div>`).join('')}</div><div class="note" style="margin-top:18px">В Mini App цена карты желаний в UAH рассчитывается по измеренной стоимости API + 5%. Базовые цены относятся к традиционному сценарию подарка. Stars = 0 отключает коммерческую выдачу новых счетов данного продукта.</div><button class="primary" type="submit">Сохранить цены</button></form></div></section><section class="panel"><div class="panel-head"><div><h2>VIP и доступ к CRM</h2><p>Telegram usernames · регистр не важен</p></div></div><div class="panel-body"><div class="note warning">Пользователи этого списка получают бесплатную генерацию и доступ к CRM. Управление списком и рекламными ключами доступно владельцам по числовому ID.</div><form data-form="vip"><label>Логины через запятую</label><textarea name="names" ${!state.owner?'disabled':''}>${esc(data.vip.join(', '))}</textarea>${state.owner?'<div class="form-footer"><button class="primary">Сохранить VIP</button></div>':''}</form><p class="field-help" style="margin-top:18px">Владельцы ADMIN_TELEGRAM_IDS: ${esc(data.owner_ids.join(', ')||'не заданы')}. Изменяются в .env.</p></div></section></div>`;}
  function audit(data){return heading('Кто и когда изменил настройки, расходы и доступ.')+`<section class="panel">${table(['Время','Пользователь','Действие','Детали'],data.items.map(row=>`<tr><td>${esc(new Date(row.date).toLocaleString('ru-RU'))}</td><td>${esc(row.actor)}</td><td>${esc(row.action)}</td><td class="details">${esc(JSON.stringify(row.details))}</td></tr>`))}${pager(data)}</section>`;}
  function storage(data){
    const bytes = value => value == null ? 'Нет данных' :
      value < 1048576 ? (value / 1024).toFixed(1) + ' КБ' :
      value < 1073741824 ? (value / 1048576).toFixed(1) + ' МБ' :
      (value / 1073741824).toFixed(2) + ' ГБ';
    const cloud = data.cloud || {};
    const providers = cloud.providers || [];
    const bots = cloud.bots || [];
    const selected = state.storageBot || 'all';
    const scoped = providers.filter(p=>selected==='all'||p.bot_id===selected);
    const isComplete = !data.cloud_error && cloud.status==='ok';
    const status = p=>p.status==='ok'?'✓ Подключено':p.status==='partial'?'⚠ Частично':'⛔ Недоступно';
    const tabs = '<nav aria-label="Выбор бота" class="storage-tabs">'+
      '<button class="'+(selected==='all'?'primary':'secondary')+'" data-action="storage-bot" data-bot="all">◈ Все боты</button>'+
      bots.map(b=>'<button class="'+(selected===b.id?'primary':'secondary')+'" data-action="storage-bot" data-bot="'+esc(b.id)+'">'+esc(b.label)+'</button>').join('')+'</nav>';
    const total = scoped.reduce((n,p)=>n+(p.used_bytes||0),0);
    const totalFiles = scoped.reduce((n,p)=>n+(p.object_count||0),0);
    const complete = isComplete && scoped.every(p=>p.status==='ok' && !p.truncated);
    const stats = [
      ['☁ Облако',complete?bytes(total):'Нет данных','Объекты в выбранных подключениях'],
      ['▤ Файлы',complete?num(totalFiles):'Нет данных','В облачных подключениях'],
      ['⇄ Подключения',num(scoped.filter(p=>p.status==='ok').length)+' / '+num(scoped.length),'Работают / всего'],
      ['▣ Диск Railway',esc(data.percent)+'%',bytes(data.used_bytes)+' из '+bytes(data.total_bytes)]
    ];
    const metrics = '<div class="storage-kpis">'+stats.map(x=>
      '<div class="storage-kpi"><span>'+x[0]+'</span><strong>'+x[1]+'</strong><small>'+x[2]+'</small></div>').join('')+'</div>';
    const connectionRows = scoped.map(p=>'<tr>'+
      '<td><strong>'+esc(p.bot_id)+'</strong></td>'+
      '<td>'+esc(p.storage_provider)+' <small>'+esc(p.provider)+'</small></td>'+
      '<td>'+esc(p.bucket)+'<small>'+esc(p.prefix||'—')+'</small></td>'+
      '<td><span class="storage-status '+(p.status==='ok'?'ok':'warn')+'">'+esc(status(p))+'</span></td>'+
      '<td class="number">'+(p.object_count==null?'—':num(p.object_count))+'</td>'+
      '<td class="number">'+bytes(p.used_bytes)+'</td>'+
      '<td><details><summary aria-label="Детали подключения">Подробнее</summary>'+
      '<p class="sub">Доступная ёмкость не предоставляется API S3/R2.</p>'+
      (p.error?'<p role="alert">'+esc(p.error)+'</p>':'')+
      (p.truncated?'<p role="status">⚠ Инвентаризация неполная.</p>':'')+
      '</details></td></tr>').join('');
    const table = '<section class="panel storage-panel"><div class="storage-section-head"><h2>⇄ Подключения</h2>'+
      '<span class="sub">'+num(scoped.length)+' подключений</span></div>'+
      '<div class="storage-table-wrap"><table class="storage-table"><thead><tr>'+
      '<th>Бот</th><th>Провайдер</th><th>Бакет / каталог</th><th>Состояние</th>'+
      '<th>Файлов</th><th>Занято</th><th></th></tr></thead><tbody>'+
      (connectionRows||'<tr><td colspan="7">Подключения отсутствуют</td></tr>')+
      '</tbody></table></div></section>';
    const usage = (cloud.bot_usage||[]).filter(b=>selected==='all'||b.bot_id===selected);
    const validUsage = usage.filter(b=>b.used_bytes!=null&&b.used_bytes>0);
    const max = Math.max(1,...validUsage.map(b=>b.used_bytes));
    const chart = '<section class="panel storage-panel"><h2>▥ Использование по ботам</h2>'+
      (!usage.length?'<p class="sub">Нет подключённых ботов.</p>':
      usage.map(b=>'<div class="storage-bar-row"><div><strong>'+esc(b.bot_id)+'</strong>'+
        '<span>'+bytes(b.used_bytes)+'</span></div>'+
        '<div class="storage-track"><div class="storage-fill" style="width:'+
        (b.used_bytes==null?0:Math.max(0,Math.min(100,b.used_bytes/max*100))).toFixed(1)+'%"></div></div></div>').join(''))+
      '<p class="sub">Показан объём объектов в зарегистрированных префиксах, не полная ёмкость бакетов.</p></section>';
    const books = selected==='little_legend'?(cloud.books||[]):[];
    const fileQuery=(state.storageFileSearch||'').trim().toLowerCase();
    const order=state.storageDateOrder||'desc';
    const visibleBooks=books.filter(b=>!fileQuery ||
      String(b.story_id??'').includes(fileQuery) ||
      (b.files||[]).some(f=>String(f.key||'').toLowerCase().includes(fileQuery)))
      .sort((a,b)=>order==='asc'?
        String(a.created_at||'').localeCompare(String(b.created_at||'')):
        String(b.created_at||'').localeCompare(String(a.created_at||'')));
    const filterBar='<div class="storage-file-tools">'+
      '<label>⌕ Поиск по книге или файлу <input id="storage-file-search" type="search" value="'+
      esc(state.storageFileSearch||'')+'" placeholder="Номер книги или имя файла"></label>'+
      '<button class="secondary" data-action="storage-filter">Найти</button>'+
      '<button class="secondary" data-action="storage-date-sort">↕ Дата: '+
      (order==='desc'?'новые сначала':'старые сначала')+'</button></div>';

    const bookRows = visibleBooks.map(b=>'<tr><td>'+esc(b.story_id==null?'⚠ Без привязки':'📖 #'+b.story_id)+'</td>'+
      '<td>'+esc(b.created_at?date(b.created_at):'—')+'</td>'+
      '<td class="number">'+num(b.file_count)+'</td><td class="number">'+bytes(b.used_bytes)+'</td>'+
      '<td><details><summary>Файлы</summary><div class="storage-table-wrap"><table class="storage-table"><tbody>'+
      (b.files||[]).filter(f=>!fileQuery || String(f.key||'').toLowerCase().includes(fileQuery) || String(b.story_id??'').includes(fileQuery)).map(f=>'<tr><td><input class="r2-object" type="checkbox" data-provider="'+esc(f.provider)+'" value="'+esc(f.key)+'" aria-label="Выбрать файл для проверки"></td><td>🔒 '+esc(f.key)+'</td><td>'+esc(f.provider)+'</td><td>'+bytes(f.bytes)+'</td></tr>').join('')+
      '</tbody></table></div></details></td></tr>').join('');
    const booksMessage = selected==='all'?'Выберите конкретного бота для просмотра заказов.':
      selected!=='little_legend'?'Реестр заказов этого бота ещё не подключён.':
      cloud.book_index_status==='error'?'⚠ Neon недоступен: список заказов не загружен.':
      !complete?'⚠ Инвентаризация неполная. Список файлов может быть неполным.':
      !books.length?'Файлов, связанных с книгами, пока нет.':'';
    const bookSection = '<section class="panel storage-panel"><div class="storage-section-head"><h2>▤ Заказы и файлы</h2>'+
      '<span class="sub">🔒 Удаление заблокировано</span></div>'+
      (selected==='little_legend'?filterBar:'')+
      (booksMessage?'<p role="status">'+esc(booksMessage)+'</p>':'')+
      (bookRows?'<div class="storage-table-wrap"><table class="storage-table"><thead><tr>'+
      '<th>Книга / заказ</th><th>Изменено</th><th>Файлов</th><th>Объём</th><th>Состав</th>'+
      '</tr></thead><tbody>'+bookRows+'</tbody></table></div>':'')+
      (selected==='little_legend'&&books.length?
        '<div class="storage-file-actions"><button class="secondary" data-action="r2-preflight">🔍 Проверить выбранные файлы</button>'+
        '<span class="sub">Только проверка. Удаление недоступно.</span></div>':'')+
      '</section>';
    const buckets = (cloud.bucket_usage||[]).filter(b=>selected==='all'||b.bots.includes(selected));
    const bucketRows = buckets.map(b=>'<tr><td>'+esc(b.provider)+'</td><td>'+esc(b.bucket)+'</td>'+
      '<td>'+esc(b.bots.join(', '))+'</td><td class="number">'+bytes(b.used_bytes)+'</td></tr>').join('');
    const bucketSection = '<details class="panel storage-panel"><summary>▤ Общие бакеты · '+num(buckets.length)+'</summary>'+
      '<div class="storage-table-wrap"><table class="storage-table"><thead><tr><th>Провайдер</th>'+
      '<th>Бакет</th><th>Боты</th><th>Занято</th></tr></thead><tbody>'+
      (bucketRows||'<tr><td colspan="4">Нет данных</td></tr>')+'</tbody></table></div></details>';
    const historyRows=(data.preflightHistory||[]).map(item=>
      '<tr><td>'+esc(date(item.created_at))+'</td><td>'+esc(item.actor)+'</td>'+
      '<td>'+esc(item.bot_id)+'</td><td>'+esc(item.provider)+'</td>'+
      '<td class="number">'+num(item.count)+'</td><td>🔒 Проверено, удаление запрещено</td></tr>').join('');
    const historySection='<details class="panel storage-panel"><summary>▤ Журнал проверок файлов</summary>'+
      (data.historyError?'<p role="alert">Журнал временно недоступен.</p>':'')+
      '<div class="storage-table-wrap"><table class="storage-table"><thead><tr>'+
      '<th>Дата</th><th>Кто</th><th>Бот</th><th>Подключение</th><th>Файлов</th><th>Результат</th>'+
      '</tr></thead><tbody>'+(historyRows||'<tr><td colspan="6">Проверок пока нет.</td></tr>')+
      '</tbody></table></div></details>';
    const reconciliation = data.reconciliation;
    const rc = reconciliation?.counts || {};
    const reconcileStatus = !reconciliation || data.reconciliationError
      ? 'Недоступно' : reconciliation.status === 'complete'
      ? 'Инвентаризация завершена' : 'Частичная сверка';
    const issueLabels = {
      unregistered:'Нет регистрации в Neon',
      size_mismatch:'Размер отличается',
      missing_in_r2:'Не найден в R2',
      unexpected_after_delete:'Обнаружен после отметки удаления'
    };
    const findings = (reconciliation?.findings||[]).filter(f=>
      selected==='all'||f.bot_id===selected);
    const reconcileRows = findings.slice(0,100).map(f=>
      '<tr><td>'+esc(f.bot_id)+'</td><td>'+esc(f.provider)+'</td>'+
      '<td class="wrap">'+esc(f.key)+'</td><td>'+esc(issueLabels[f.status]||f.status)+'</td>'+
      '<td>🔒 Защищён</td></tr>').join('');
    const reconcilePanel = '<section class="panel storage-panel">'+
      '<div class="storage-section-head"><h2>⇄ Сверка R2 и Neon</h2>'+
      '<span class="storage-status '+(reconciliation?.status==='complete'?'ok':'warn')+'">'+
      esc(reconcileStatus)+'</span></div>'+
      '<p class="sub">Только диагностика. Удаление файлов запрещено. '+
      'Неизвестные объекты и неполные списки не считаются безопасными для очистки.</p>'+
      '<div class="storage-kpis">'+
      [['Зарегистрированы',rc.registered],['Без регистрации',rc.unregistered],
       ['Расхождения размера',rc.size_mismatch],['Нет в R2',rc.missing_in_r2],
       ['Недоступные подключения',rc.unavailable_providers]].map(([label,value])=>
         '<div class="storage-kpi"><span>'+esc(label)+'</span><strong>'+
         (reconciliation?num(value||0):'—')+'</strong></div>').join('')+
      '</div>'+
      (data.reconciliationError?'<p role="alert">Не удалось выполнить сверку. Данные не считаются полными.</p>':'')+
      (reconciliation?.findings_truncated?'<p role="status">Показана только часть расхождений.</p>':'')+
      (findings.length?'<div class="storage-table-wrap"><table class="storage-table"><thead>'+
        '<tr><th>Бот</th><th>Подключение</th><th>Ключ объекта</th><th>Проблема</th><th>Защита</th></tr>'+
        '</thead><tbody>'+reconcileRows+'</tbody></table></div>':
        '<p class="sub">'+(reconciliation?.status==='complete'?'Расхождений не обнаружено.':'Нет подтверждённых результатов сверки.')+'</p>')+
      '</section>';
    const editableConnectionRows = (data.connectionList||[]).map((c,i)=>
      '<tr><td>'+esc(c.bot_id)+'</td><td>'+esc(c.name)+'</td>'+
      '<td>'+esc(c.prefix)+'</td><td><button class="secondary" data-action="storage-remove-connection" data-index="'+i+'">✕ Убрать</button></td></tr>').join('');
    const connectionEditor = '<details class="panel"><summary>⚙ Управление подключениями · Neon</summary>'+
      '<p class="sub">Добавляйте подключения по именам переменных Railway. Секретные ключи здесь вводить нельзя.</p>'+
      (data.connectionError?'<p role="alert">Не удалось загрузить настройки подключений.</p>':'')+
      '<div style="overflow-x:auto"><table><thead><tr><th>Бот</th><th>Подключение</th><th>Префикс</th><th></th></tr></thead><tbody>'+
      editableConnectionRows+'</tbody></table></div>'+
      '<form id="storage-connection-form"><div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:10px">'+
      [['bot_id','Код бота (food_porn)'],['name','Название подключения'],['prefix','Префикс (food-porn/)'],
      ['endpoint_env','ENV адреса S3'],['bucket_env','ENV бакета'],['region_env','ENV региона'],
      ['access_env','ENV ключа доступа'],['secret_env','ENV секретного ключа']].map(([key,label])=>
      '<label>'+esc(label)+'<input name="'+key+'" required autocomplete="off" placeholder="'+esc(label)+'"></label>').join('')+
      '</div><button type="submit">＋ Добавить подключение</button></form>'+
      '<p class="sub">Сохранение обновляет только реестр в Neon. Подключения Railway и Little Legend сохраняются.</p></details>';
    const scratch = data.scratch||{};
    const disk = '<details class="panel storage-panel"><summary>⚙ Локальный диск и очистка</summary>'+
      '<p>Свободно: '+bytes(data.free_bytes)+' · Проверено файлов: '+num(scratch.examined)+
      ' · Можно освободить: '+bytes(scratch.reclaimable_bytes)+'</p>'+
      '<button class="secondary" data-action="storage-cleanup" '+(!scratch.eligible?'disabled':'')+
      '>🧹 Очистить временные файлы</button></details>';
    return heading('Контроль подключений, объёма и файлов по ботам.')+
      '<div class="storage-dashboard">'+tabs+metrics+
      (data.cloud_error?'<p role="alert">⚠ Не удалось получить инвентаризацию облака.</p>':'')+
      table+chart+reconcilePanel+bookSection+historySection+bucketSection+connectionEditor+disk+'</div>';
  }
  async function render(){
    const version=++state.version;content.innerHTML='<div class="loading">Загружаем данные…</div>';
    document.querySelector('#crumb').textContent=titles[state.tab];document.querySelectorAll('[data-nav]').forEach(el=>el.classList.toggle('active',el.dataset.nav===state.tab));
    const query=new URLSearchParams({days:state.days,page:state.page,search:state.search,product:state.product,payment:state.payment});
    try{
      let data;
      if(state.tab==='finance')data=await Promise.all([get('/dashboard?days='+state.days),get('/expenses?days='+state.days+'&page='+state.page),get('/ledger'),get('/finance/calendar?period='+state.financePeriod+'&year='+state.financeYear+'&index='+state.financeIndex)]);
      else if(state.tab==='ads')data=await get('/integrations');
      else if(state.tab==='storage'){const [local,cloud,connections,checks,reconciliation]=await Promise.allSettled([get('/storage'),get('/storage/r2'),get('/storage/connections'),get('/storage/r2/preflight/history'),get('/storage/r2/reconcile')]);if(local.status!=='fulfilled')throw local.reason;data={...local.value,cloud:cloud.status==='fulfilled'?cloud.value:{providers:[],total_used_bytes:0},cloud_error:cloud.status==='rejected'?cloud.reason.message:'',connectionList:connections.status==='fulfilled'?connections.value.connections:[],connectionError:connections.status==='rejected',preflightHistory:checks.status==='fulfilled'?checks.value.items:[],historyError:checks.status==='rejected',reconciliation:reconciliation.status==='fulfilled'?reconciliation.value:null,reconciliationError:reconciliation.status==='rejected'};}
      else if(state.tab==='legend'){
        const tasks=[get('/little-legend/delivery-queue'),get('/little-legend/paid-production?limit=100'),get('/little-legend/retention-operations?limit=20')];
        if(state.bookNumber)tasks.push(get('/little-legend/books/'+encodeURIComponent(state.bookNumber)+'/diagnostics'));
        const [delivery,production,retention,book]=await Promise.allSettled(tasks);
        if(version!==state.version)return;
        if(book)state.bookDiagnostics=book.status==='fulfilled'?book.value:null;
        data={...delivery.value,production:production.value,retention:retention.value,
              sectionsUnavailable:[delivery,production,retention].some(item=>item.status==='rejected'),
              bookError:book?.status==='rejected'?book.reason.message:''};
      }
      else if(state.tab==='products')data=await get('/settings');
      else if(state.tab==='dashboard'){const [overview,calendar,productScope,productMetrics,legendProduction]=await Promise.allSettled([get('/dashboard?days='+state.days),get('/finance/calendar?period=month&year='+now.getFullYear()+'&index='+(now.getMonth()+1)),get('/product-scope'),get('/product-metrics?days='+state.days),get('/little-legend/paid-production?limit=100')]);if(overview.status!=='fulfilled')throw overview.reason;if(calendar.status!=='fulfilled')throw calendar.reason;data={...overview.value,calendar:calendar.value,productScope:productScope.status==='fulfilled'?productScope.value:null,productMetrics:productMetrics.status==='fulfilled'?productMetrics.value:null,legendProduction:legendProduction.status==='fulfilled'?legendProduction.value:null};}
      else data=await get('/'+(state.tab==='audit'?'audit':state.tab)+'?'+query);
      if(version!==state.version)return;state.data=data;content.innerHTML=({dashboard,customers,orders,finance,products,ads:advertising,storage,settings,audit,legend}[state.tab])(data);
    }catch(error){if(version!==state.version)return;content.innerHTML=`<div class="auth-screen"><p class="eyebrow">FOOD_PORN / ДОСТУП</p><h1>Рабочее пространство недоступно</h1><p>${esc(error.message)}</p><a class="button primary" href="/admin/login">Войти через веб-админку</a><button class="secondary" data-action="refresh" style="margin-left:10px">Повторить</button></div>`;}
  }
  function bookDiagnostics(data) {
    const labels = {done:'Готово', active:'В работе', waiting:'Ожидает', check:'Проверить', error:'Ошибка'};
    const styles = {done:'green', active:'', waiting:'', check:'amber', error:'red'};
    return `<div class="ll-ops-result"><div class="ll-ops-summary">
      <div><h3>Книга №${esc(data.story_id)}</h3><p>${data.first_blocker ? 'Первый незавершённый этап: <strong>'+esc(data.first_blocker)+'</strong>' : 'Все этапы подтверждены.'}</p></div>
      <small>Проверено ${esc(new Date(data.checked_at).toLocaleTimeString('ru-RU',{hour:'2-digit',minute:'2-digit'}))}</small>
      </div><ol class="ll-ops-stages">${data.stages.map(stage=>`<li><div><strong>${esc(stage.name)}</strong><span class="badge ${esc(styles[stage.status]||'')}">${esc(labels[stage.status]||'Неизвестно')}</span></div><p>${esc(stage.detail)}</p></li>`).join('')}</ol></div>`;
  }
  function bookDiagnosticsPanel(error) {
    return `<section class="panel ll-ops"><div class="panel-head"><div><h2>Диагностика книги</h2>
      <p>Найдите первый незавершённый этап по номеру книги. Без запуска задач.</p></div></div>
      <div class="panel-body"><form id="ll-ops-form" class="ll-ops-form">
      <label for="ll-book-number">Номер книги</label><input id="ll-book-number" name="story_id" inputmode="numeric" type="number" min="1" max="2147483647" step="1" required placeholder="Например, 2" value="${esc(state.bookNumber||'')}">
      <button type="submit" class="primary">Проверить</button></form>
      <div id="ll-ops-result" aria-live="polite">${state.bookDiagnostics ? bookDiagnostics(state.bookDiagnostics) : esc(error)}</div>
      </div></section>`;
  }
  function paymentReviewPanel(){
    return `<section class="panel ll-ops"><div class="panel-head"><div><h2>Сверка оплаты</h2>
      <p>Отдельно от производства. Просмотр без списаний и возвратов.</p></div></div>
      <div class="panel-body"><form id="ll-payment-form" class="ll-ops-form">
      <label for="ll-quote-number">Номер счёта</label><input id="ll-quote-number" name="quote_id" inputmode="numeric" pattern="[0-9]{1,19}" required placeholder="Не номер книги">
      <button type="submit" class="primary">Сверить</button></form>
      <div id="ll-payment-result" aria-live="polite"></div></div></section>`;
  }
  function refundJournal(data){
    const eligible=data.attempts.filter(a=>a.refundable_minor>0 && a.refunded_minor<a.refundable_minor);
    const history=data.refund_history||[];
    const entries=data.attempts.filter(a=>a.refunded_minor>0);
    return `<section class="ll-refund-journal" aria-label="Журнал возвратов">
      <h3>Журнал возвратов</h3><p class="sub">Только записи по ручной сверке. Деньги отсюда не переводятся.</p>
      ${entries.length?`<ol class="ll-ops-stages">${entries.map(a=>`<li><div><strong>Попытка №${esc(a.id)}</strong><span class="badge ${a.refunded_minor===a.refundable_minor?'green':'amber'}">${a.refunded_minor===a.refundable_minor?'Полный':'Частичный'}</span></div><p>Записано: ${num(a.refunded_minor/100)} ${esc(a.currency)} · Остаток: ${num(Math.max(0,a.amount_minor-a.refunded_minor)/100)} ${esc(a.currency)}</p></li>`).join('')}</ol>`:'<p>Возвраты пока не записаны.</p>'}
      ${history.length?`<details class="ll-refund-history"><summary>История записей</summary><ol>${history.map(row=>`<li>Попытка №${esc(row.payment_id)} · +${num(row.increment_minor/100)} UAH · ${date(row.recorded_at)}</li>`).join('')}</ol></details>`:''}
      ${eligible.length?`<details class="ll-refund-history"><summary>Записать возврат</summary>
      <form id="ll-refund-form" data-quote="${esc(data.quote_id)}">
      <label for="ll-refund-attempt">Попытка оплаты</label><select id="ll-refund-attempt" name="payment_id" required>
      ${eligible.map(a=>`<option value="${esc(a.id)}" data-previous="${esc(a.refunded_minor)}" data-limit="${esc(a.refundable_minor)}">№${esc(a.id)} · уже записано ${num(a.refunded_minor/100)} из ${num(a.refundable_minor/100)} UAH</option>`).join('')}</select>
      <label for="ll-refund-total">Общая сумма возврата по попытке, UAH</label><input id="ll-refund-total" name="total" type="text" inputmode="decimal" maxlength="11" required placeholder="Например, 40,00">
      <p class="sub">Введите сумму всех подтверждённых возвратов, не только последнего.</p>
      <label class="check"><input type="checkbox" name="confirmed" required> Сумму сверил в кабинете WayForPay</label>
      <button class="primary" type="submit">Сохранить запись</button>
      <p class="sub" data-refund-message role="status"></p></form></details>`:''}</section>`;
  }
  function paymentReview(data){
    const labels={
      sandbox:['Тестовый платёж','waiting'], verified:['Подтверждён','done'], processing:['Проверяется банком','active'],
      duplicate_charge_review:['Возможное двойное списание','error'], refund_review:['Проверить возврат','check'],
      missing_receipt_review:['Квитанция не связана','check'],failed:['Не прошёл','error'],pending:['Ожидает','waiting']
    };
    const classes={done:'green',active:'',error:'red',check:'amber',waiting:''};
    const receipt={verified:'Подтверждена',mismatch:'Есть несоответствие',missing:'Нет подтверждения'};
    const states=new Set(data.attempts.map(a=>a.state));
    const banner=states.has('duplicate_charge_review')?
      ['Требуется сверка','Не запускайте повторную оплату. Сопоставьте попытки в кабинете WayForPay.','attention']:
      states.has('refund_review')||states.has('missing_receipt_review')||data.receipt_state==='mismatch'?
      ['Требуется сверка','Проверьте квитанцию и статус операции у провайдера.','attention']:
      data.receipt_state==='verified'?['Счёт оплачен','Есть подтверждённая квитанция.','success']:
      states.has('processing')?['Банк проверяет платёж','Дождитесь подтверждения. Не создавайте повторную попытку.','neutral']:
      ['Подтверждения нет','Новый платёж из этого экрана не запускается.','neutral'];
    return `<div class="ll-ops-result ll-pay-result">
      <div class="ll-pay-banner ${banner[2]}"><strong>${banner[0]}</strong><p>${banner[1]}</p></div>
      <div class="ll-pay-overview"><div><span>Счёт и книга</span><strong>№${esc(data.quote_id)} · книга №${esc(data.story_id)}</strong></div>
      <div><span>${data.package==='gift'?'Подарочный выпуск · итого':'Сумма счёта'}</span><strong>${num(data.price_minor/100)} ${esc(data.currency)}</strong>${data.package==='gift'?`<small>Книга ${num(data.base_price_minor/100)} + доплата ${num(data.gift_surcharge_minor/100)} ${esc(data.currency)}</small>`:''}</div>
      <div><span>Квитанция</span><strong>${esc(receipt[data.receipt_state]||'Неизвестно')}</strong></div></div>
      <h3>Попытки оплаты</h3>
      <ol class="ll-ops-stages">${data.attempts.map(a=>{
        const [label,tone]=labels[a.state]||['Неизвестно','waiting'];
        return `<li><div><strong>Попытка №${esc(a.id)}</strong><span class="badge ${classes[tone]}">${label}</span></div>
          <p>${num(a.amount_minor/100)} ${esc(a.currency)}${a.created_at?' · '+esc(date(a.created_at)):''}</p></li>`;
      }).join('')}</ol>
      ${data.attempts.length?'':'<p>Попыток оплаты пока нет.</p>'}${data.limited?'<p>Показаны 40 последних попыток.</p>':''}${refundJournal(data)}</div>`;
  }
  function legend(data){
    const items=data.items||[];
    const retention=data.retention||{runs:[],latest:null};
    const history=retention.runs||[];
    const latest=retention.latest;
    const alertDelivery=retention.alert_delivery||{};
    const alertStatus=alertDelivery.in_progress?'Отправка выполняется':alertDelivery.last_sent_at?'Последнее уведомление: '+date(alertDelivery.last_sent_at):'Уведомлений пока нет';
    const retentionRows=history.map(run=>`<tr><td>${date(run.checked_at)}</td><td>${esc(run.mode)}</td><td>${badge(run.status)}</td><td>${num(run.expired_not_deleted)}</td><td>${num(run.pending_over_24h)}</td><td>${num(run.physically_deleted)}</td><td>${esc((run.codes||[]).join(', ')||'—')}</td></tr>`).join('');
    const production=data.production||{counts:{},orders:[]};
    const orders=production.orders||[];
    const counts=production.counts||{};
    const labels={pending:'В очереди',processing:'Собирается',blocked:'Заблокировано',ready:'PDF готов',failed:'Ошибка'};
    const diagnosisLabels={waiting_for_worker:'Ожидает worker',render_in_progress:'Идёт сборка',possibly_stalled_render:'Возможное зависание',review_story_illustrations_or_storage:'Проверить иллюстрации и S3',ready_for_telegram:'Ожидает Telegram',telegram_delivery_requires_reconciliation:'Сверить Telegram вручную',delivered:'Доставлено',manual_failure_review:'Разобрать ошибку'};
    const orderRows=orders.map(item=>`<tr><td>#${esc(item.quote_id)}</td><td>${esc(labels[item.status]||item.status)}</td><td>${item.has_pdf?'PDF сохранён':'Нет PDF'}</td><td>${esc(diagnosisLabels[item.diagnosis]||item.diagnosis)}</td><td>${date(item.updated_at)}</td></tr>`).join('');
    const rows=items.map(item=>`<tr><td>#${esc(item.story_id)}</td><td>${esc(item.owner_id)}</td><td>${badge(item.effect_status)}</td><td>${date(item.updated_at)}</td><td>${item.requires_manual_review?'⚠ Требуется проверка':'Ожидает обработки'}</td><td><button class="secondary" data-action="legend-detail" data-owner="${esc(item.owner_id)}" data-story="${esc(item.story_id)}">Диагностика</button></td></tr>`).join('');
    return heading('Производство оплаченных книг, готовые PDF и контроль доставки. Без повторных отправок.')+bookDiagnosticsPanel(data.bookError)+paymentReviewPanel()+
      (data.sectionsUnavailable?'<p class="note warning" role="status">Некоторые сводки недоступны. Поиск по книге работает отдельно.</p>':'')+
      `<div class="legend-metrics">${[['pending','Ожидают'],['processing','В работе'],['blocked','Блокировки'],['ready','PDF готовы'],['failed','Ошибки']].map(([key,label])=>`<article class="card legend-metric"><p class="label">${label}</p><strong>${num(counts[key]||0)}</strong></article>`).join('')}</div>
      <section class="panel"><div class="panel-head"><div><h2>Оплаченные книги · ${orders.length}</h2><p>Последние 100 заказов из Neon. Содержимое детских книг не загружается.</p></div></div><div class="legend-table-scroll"><table><thead><tr><th>Заказ</th><th>Производство</th><th>Файл</th><th>Диагностика</th><th>Обновлено</th></tr></thead><tbody>${orderRows||'<tr><td colspan="5">Оплаченных книг пока нет</td></tr>'}</tbody></table></div></section>
      <section class="panel"><div class="panel-head"><div><h2>Сверка Telegram · ${items.length}</h2><p>Неопределённые доставки. Повторная отправка запрещена.</p></div></div><div class="legend-table-scroll"><table><thead><tr><th>Книга</th><th>Telegram ID</th><th>Состояние</th><th>Обновлено</th><th>Действие</th><th></th></tr></thead><tbody>${rows||'<tr><td colspan="6">Незавершённых доставок нет</td></tr>'}</tbody></table></div></section>
      <section class="panel"><div class="panel-head"><div><h2>Приватное хранилище · Retention</h2><p>Только агрегированная история очистки из Neon. Просмотр без удаления файлов. ${esc(alertStatus)}</p></div><span class="badge">${latest?esc(latest.status):'Нет запусков'}</span></div><div class="legend-metrics">${[['expired_not_deleted','Просрочены'],['pending_over_24h','Очередь 24ч+'],['exhausted_retries','Лимит попыток'],['deletion_failed','Ошибки удаления'],['physically_deleted','Удалено за запуск']].map(([key,label])=>`<article class="card legend-metric"><p class="label">${label}</p><strong>${num(latest?latest[key]:0)}</strong></article>`).join('')}</div><div class="legend-table-scroll"><table><thead><tr><th>Время</th><th>Режим</th><th>Статус</th><th>Просрочено</th><th>24ч+</th><th>Удалено</th><th>Коды</th></tr></thead><tbody>${retentionRows||'<tr><td colspan="7">Запусков очистки пока нет</td></tr>'}</tbody></table></div></section>
      <p class="sub">Если отправка могла пройти, сначала сверьте историю Telegram. Повторное скачивание клиентом доступно через защищённый API книги.</p>`;
  }
  function showDialog(html){document.querySelector('#dialog-body').innerHTML=html;document.querySelector('#dialog').showModal();}
  function closeDialog(){document.querySelector('#dialog').close();}
  document.addEventListener('click',async event=>{
    const el=event.target.closest('[data-nav],[data-action]');if(!el)return;
    if(el.dataset.nav){if(!state.owner && el.dataset.nav!=='dashboard'){toast('VIP: доступен обзор без персональных данных',true);return;}state.tab=el.dataset.nav;state.page=1;state.search='';await render();return;}
    const action=el.dataset.action;
    try{
      if(action==='refresh'){await render();return;}
      if(action==='legend-detail'){const owner=el.dataset.owner,story=el.dataset.story;const result=await get('/little-legend/delivery-queue/'+owner+'/'+story);showDialog(`<h2>Диагностика книги #${esc(story)}</h2><p>Состояние журнала: ${esc(result.effect_status||'нет')}</p><p>Состояние книги: ${esc(result.manifest_status||'нет')}</p><p>Решение: ${esc(result.action)}</p><p>Telegram message ID: ${esc(result.telegram_message_id||'нет')}</p><p class="sub">Восстановление не отправляет PDF повторно. Для неопределённых операций требуется ручная проверка.</p><div class="form-footer"><button class="primary" data-action="legend-repair" data-owner="${esc(owner)}" data-story="${esc(story)}" ${result.action==='repair_projection'?'':'disabled'}>Восстановить подтверждённый статус</button></div>`);return;}
      if(action==='legend-repair'){if(!window.confirm('Восстановить только подтверждённый статус? PDF не будет отправлен повторно.'))return;const result=await write('/little-legend/delivery-queue/'+el.dataset.owner+'/'+el.dataset.story+'/repair','POST',{});closeDialog();toast('Результат сверки: '+result.action);await render();return;}
      if(action==='storage-remove-connection'){
        const index=Number(el.dataset.index);
        const entries=[...(state.data?.connectionList||[])];
        if(!Number.isInteger(index)||index<0||index>=entries.length)return;
        if(!window.confirm('Убрать подключение '+entries[index].name+' из реестра? Файлы в S3 не удаляются.'))return;
        entries.splice(index,1);
        await write('/storage/connections','PUT',{connections:entries});
        toast('Подключение убрано из реестра');await render();return;
      }
      if(action==='storage-bot'){
        state.storageBot=el.dataset.bot;await render();return;
      }
      if(action==='storage-filter'){
        state.storageFileSearch=document.querySelector('#storage-file-search')?.value||'';
        await render();return;
      }
      if(action==='storage-date-sort'){
        state.storageDateOrder=state.storageDateOrder==='asc'?'desc':'asc';
        state.storageFileSearch=document.querySelector('#storage-file-search')?.value||'';
        await render();return;
      }
      if(action==='r2-preflight'){
        const checked=[...document.querySelectorAll('.r2-object:checked')];
        if(!checked.length){toast('Выберите хотя бы один файл',true);return;}
        if(checked.length>100){toast('Максимум 100 файлов',true);return;}
        const providers=[...new Set(checked.map(x=>x.dataset.provider))];
        if(providers.length!==1){toast('Проверяйте файлы одного подключения за раз',true);return;}
        const result=await write('/storage/r2/preflight','POST',{
          bot_id:state.storageBot||'little_legend',provider:providers[0],
          keys:checked.map(x=>x.value)
        });
        showDialog('<h2>🔍 Проверка файлов</h2><p>'+esc(result.message)+'</p>'+
          '<p>Объектов: '+num(result.files.length)+' · Удаление: 🔒 запрещено</p>'+
          '<div class="storage-table-wrap"><table class="storage-table"><thead><tr><th>Файл</th><th>Причина защиты</th></tr></thead><tbody>'+
          result.files.map(f=>'<tr><td>'+esc(f.key)+'</td><td>'+esc(f.reason)+'</td></tr>').join('')+
          '</tbody></table></div><button class="secondary" data-action="close-dialog">Закрыть</button>');
        return;
      }
      if(action==='storage-cleanup'){if(!window.confirm('Удалить только временные файлы gift_scratch старше 24 часов?'))return;const result=await write('/storage/cleanup','POST',{});toast('Удалено временных файлов: '+result.deleted);await render();return;}
      if(action==='prev'||action==='next'){state.page+=action==='next'?1:-1;await render();return;}
      if(action==='close-dialog'){closeDialog();return;}
      if(action==='note'){const row=state.data.items.find(row=>String(row.telegram_id)===el.dataset.id);showDialog(`<h2>Заметка о клиенте</h2><p class="sub" style="margin-bottom:15px">Telegram ${esc(el.dataset.id)}</p><form data-form="note" data-id="${esc(el.dataset.id)}"><textarea name="note" maxlength="4000">${esc(row.note||'')}</textarea><div class="form-footer"><button class="primary">Сохранить заметку</button></div></form>`);return;}
      if(action==='expense'){showDialog(`<h2>Новый расход</h2><form data-form="expense"><div class="form-grid"><div><label>Сумма</label><input name="amount" type="number" min="0.01" max="10000000" step="0.01" required></div><div><label>Валюта</label><select name="currency"><option>UAH</option><option>USD</option><option>EUR</option></select></div><div><label>Категория</label><select name="category">${[['ads','Реклама'],['api','OpenAI / API'],['printing','Печать'],['delivery','Доставка'],['hosting','Хостинг'],['other','Другое']].map(([v,n])=>`<option value="${v}">${n}</option>`).join('')}</select></div><div><label>Дата расхода</label><input name="occurred_on" type="date" value="${today()}" max="${today()}" required></div><div class="full"><label>Описание</label><textarea name="description" maxlength="500" required></textarea></div></div><div class="form-footer"><button class="primary">Записать расход</button></div></form>`);return;}
      if(action==='void'){showDialog(`<h2>Аннулировать расход</h2><p class="sub" style="margin-bottom:16px">Исходная запись сохранится в журнале. Это учётная корректировка, а не возврат платежа.</p><form data-form="void" data-id="${esc(el.dataset.id)}"><label>Причина</label><textarea name="reason" minlength="3" maxlength="500" required></textarea><div class="form-footer"><button class="primary">Аннулировать запись</button></div></form>`);return;}
      if(action==='openai-sync'){el.disabled=true;const data=await write('/openai-costs/sync?days='+Math.min(180,state.days),'POST',{});toast(`OpenAI: импортировано новых строк — ${num(data.imported)}`);await render();return;}
      if(action==='sync'){el.disabled=true;const data=await write('/integrations/'+el.dataset.provider+'/sync?days='+state.days,'POST',{});toast(data.last_error||'Подключение проверено, отчёт загружен',!!data.last_error);await render();return;}
      if(action==='export'){el.disabled=true;const query=new URLSearchParams({days:state.days,search:state.search,product:state.product,payment:state.payment});const response=await request('/export/'+el.dataset.kind+'?'+query,{},true);const blob=await response.blob();const url=URL.createObjectURL(blob);const link=document.createElement('a');link.href=url;link.download='foodporn_'+el.dataset.kind+'.csv';link.click();setTimeout(()=>URL.revokeObjectURL(url),5000);toast('Экспорт готов');}
    }catch(error){toast(error.message,true);}finally{el.disabled=false;}
  });
  document.addEventListener('change',async event=>{if(event.target.id==='finance-period'){state.financePeriod=event.target.value;state.financeIndex=1;}else if(event.target.id==='finance-year'){state.financeYear=Number(event.target.value);}else if(event.target.id==='finance-index'){state.financeIndex=Number(event.target.value);}else if(event.target.id==='period')state.days=Number(event.target.value);else if(event.target.id==='product-filter')state.product=event.target.value;else if(event.target.id==='payment-filter')state.payment=event.target.value;else return;state.page=1;await render();});
  document.addEventListener('submit',async event=>{
    const form=event.target;if(!form.matches('form'))return;event.preventDefault();
    if(form.id==='ll-refund-form'){
      const message=form.querySelector('[data-refund-message]'), button=form.querySelector('button');
      const f=new FormData(form), raw=String(f.get('total')).trim();
      const parts=raw.match(/^([0-9]+)(?:[.,]([0-9]{1,2}))?$/);
      const option=form.querySelector('select').selectedOptions[0];
      if(!parts || !option || !f.get('confirmed')){
        message.textContent='Проверьте сумму и подтверждение.';return;
      }
      const cents=Number(parts[1])*100+Number((parts[2]||'').padEnd(2,'0'));
      if(!Number.isSafeInteger(cents)||cents<=0||cents>Number(option.dataset.limit)){
        message.textContent='Сумма должна быть не больше суммы выбранной попытки.';return;
      }
      const result=document.querySelector('#ll-payment-result'), version=state.version;
      button.disabled=true;message.textContent='Сохраняем запись…';
      try{
        const saved=await write('/little-legend/quotes/'+encodeURIComponent(form.dataset.quote)+'/refund-journal','POST',{
          payment_id:Number(option.value),cumulative_minor:cents,expected_previous_minor:Number(option.dataset.previous),confirmed_in_portal:true
        });
        if(version!==state.version || !result.isConnected)return;
        result.innerHTML=paymentReview(saved.review);
        toast(saved.recorded?'Запись возврата сохранена':'Такая сумма уже записана');
      }catch(error){message.textContent=error.message;}finally{button.disabled=false;}
      return;
    }
    if(form.id==='ll-payment-form'){
      const result=document.querySelector('#ll-payment-result'),button=form.querySelector('button');
      const number=new FormData(form).get('quote_id');
      button.disabled=true;result.textContent='Проверяем записи об оплате…';
      try{
        const data=await get('/little-legend/quotes/'+encodeURIComponent(number)+'/payments');
        result.innerHTML=paymentReview(data);
      }catch(error){result.textContent=error.message;}finally{button.disabled=false;}
      return;
    }
    if(form.id==='ll-ops-form'){
      const result=document.querySelector('#ll-ops-result'), button=form.querySelector('button');
      const number=new FormData(form).get('story_id');
      const requestVersion=state.version;
      button.disabled=true; result.textContent='Проверяем этапы…';
      try{
        const data=await get('/little-legend/books/'+encodeURIComponent(number)+'/diagnostics');
        if(requestVersion!==state.version)return;
        state.bookNumber=number;state.bookDiagnostics=data;
        result.innerHTML=bookDiagnostics(data);
      }catch(error){
        if(requestVersion!==state.version)return;
        state.bookNumber=number;state.bookDiagnostics=null;result.textContent=error.message;
      }finally{button.disabled=false;}
      return;
    }
    if(form.id==='search-form'){state.search=new FormData(form).get('search').trim();state.page=1;await render();return;}
    const data=Object.fromEntries(new FormData(form));const submit=form.querySelector('[type="submit"],button.primary');if(submit)submit.disabled=true;
    try{
      const type=form.dataset.form;
      if(form.id==='storage-connection-form'){
        const entries=[...(state.data?.connectionList||[]),data];
        await write('/storage/connections','PUT',{connections:entries});
        toast('Подключение сохранено');await render();return;
      }
      if(type==='settings')await write('/settings','PATCH',{values:data});
      else if(type==='vip')await write('/vip','PUT',{names:data.names.split(',').map(s=>s.trim()).filter(Boolean)});
      else if(type==='note')await write('/customers/'+form.dataset.id+'/note','PUT',{note:data.note});
      else if(type==='expense'){form.dataset.requestId ||= crypto.randomUUID();await write('/expenses','POST',{...data,request_id:form.dataset.requestId});}
      else if(type==='void')await write('/expenses/'+form.dataset.id+'/void','POST',{reason:data.reason});
      else if(type==='integration'){const provider=form.dataset.provider;const config={};const credentials={};for(const [key]of configFields[provider])config[key]=data[key]||'';for(const [key]of secretFields[provider])if(data[key])credentials[key]=data[key];await write('/integrations/'+provider,'PUT',{enabled:data.enabled==='on',config,credentials});}
      else return;
      closeDialog();toast('Сохранено');await render();
    }catch(error){toast(error.message,true);}finally{if(submit)submit.disabled=false;}
  });
  (async()=>{try{const info=await get('/session');state.csrf=info.csrf;state.owner=info.owner;if(!state.owner){document.querySelectorAll('[data-nav]').forEach(el=>{if(el.dataset.nav!=='dashboard')el.hidden=true;});}document.querySelector('#profile-name').textContent=info.name;document.querySelector('.avatar').textContent=(info.name||'A').slice(0,1);await render();}catch(error){document.querySelector('#profile-name').textContent='Нет доступа';content.innerHTML=`<div class="auth-screen"><p class="eyebrow">FOOD_PORN / ДОСТУП</p><h1>Откройте CRM из бота</h1><p>${esc(error.message)}</p><a class="button primary" href="/admin/login">Войти через веб-админку</a><p class="field-help" style="margin-top:18px">В боте: /start → Mini CRM. Кнопка доступна администраторам и настроенным VIP-пользователям.</p></div>`;}})();
})();
