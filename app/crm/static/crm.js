'use strict';
(() => {
  const tg = window.Telegram?.WebApp;
  tg?.ready(); tg?.expand();
  const launch = tg?.initData || '';
  const now = new Date();
  const state = {financePeriod:'month',financeYear:now.getFullYear(),financeIndex:now.getMonth()+1,tab:'dashboard',recovery:'payments',days:30,page:1,search:'',product:'all',payment:'all',csrf:'',owner:false,data:null,version:0};
  const titles = {legend:'Little Legend · доставка',products:'Продукты',dashboard:'Обзор',customers:'Клиенты',orders:'Заказы',recovery:'Проблемные заказы',finance:'Финансы',ads:'Реклама',storage:'Хранилище',system:'Система',settings:'Настройки и VIP',audit:'Журнал действий'};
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
  function period(){return `<select id="period" aria-label="${state.tab==='finance'?'Скользящий период операций':'Период'}">${[[7,'7 дней'],[30,'30 дней'],[90,'90 дней'],[365,'365 дней']].map(([value,label])=>`<option value="${value}" ${state.days===value?'selected':''}>${label}</option>`).join('')}</select>`;}
  function heading(sub,extra=''){return `<div class="page-head"><div><p class="eyebrow">FOOD_PORN / ${esc(titles[state.tab])}</p><h1>${esc(titles[state.tab])}</h1><p class="sub">${sub}</p></div><div class="actions">${['dashboard','orders','finance'].includes(state.tab)?period():''}${extra}<button class="secondary" data-action="refresh">↻ Обновить</button></div></div>`;}
  function badge(kind){const labels={cash:'Оплачено · UAH',stars:'Оплачено · Stars',vip:'VIP · бесплатно',unpaid:'Без оплаты',unclassified:'Уточнить провайдера',connected:'Подключено',error:'Ошибка',not_checked:'Не проверено',not_configured:'Не настроено'};return `<span class="badge ${['cash','stars','connected'].includes(kind)?'green':kind==='vip'?'gold':['error','unclassified'].includes(kind)?'red':''}">${esc(labels[kind]||kind)}</span>`;}
  function card(label,value,caption='',accent=false){return `<article class="card ${accent?'accent':''}"><div class="label">${label}<span>↗</span></div><div class="metric ${String(value).length>16?'compact':''}">${value}</div><div class="caption">${caption}</div></article>`;}
  function table(headers,rows){return rows.length?`<div class="table-wrap"${state.tab==='finance'?' tabindex="0" role="region" aria-label="Прокручиваемая финансовая таблица"':''}><table><thead><tr>${headers.map(h=>`<th scope="col">${h}</th>`).join('')}</tr></thead><tbody>${rows.join('')}</tbody></table></div>`:`<div class="empty"><strong>Пока нет записей</strong>Здесь появятся реальные данные из вашей базы.</div>`;}
  function pager(data){return `<div class="pagination"><span>Всего: ${num(data.total)} · страница ${data.page}</span><div class="actions"><button class="button small" data-action="prev" ${data.page<=1?'disabled':''}>←</button><button class="button small" data-action="next" ${data.page*data.limit>=data.total?'disabled':''}>→</button></div></div>`;}
  function orderTable(rows){return table(['Заказ','Клиент','Статус / оплата','Цена счёта','Дата'],rows.map(row=>`<tr><td><span class="id-label">${row.product==='menu'?'M':'G'}-${row.id}</span><small>${row.product==='menu'?'Меню':'Карта желаний'}</small>${row.product==='menu'&&state.owner?
    '<button type="button" class="button small" data-action="menu-order-details" data-id="'+esc(row.id)+'">Карточка сета</button>':''}</td><td>${esc(row.name)}<small>Telegram ${row.telegram_id}</small></td><td>${badge(row.payment_kind)}<small>${esc(row.status)}${row.error?' · '+esc(row.error.slice(0,90)):''}</small></td><td>${row.payment_kind==='vip'?'Бесплатно':(row.provider==='telegram_stars'||(!row.paid&&Number(row.stars)>0))?num(row.stars)+' Stars':num(row.amount)+' UAH'}${row.provider?'<small>'+esc(row.provider)+'</small>':''}</td><td>${date(row.created_at)}</td></tr>`));}
  function menuOrderDetails(data){
    const p=data.payment,s=data.production,d=data.delivery,a=data.actions;
    const statuses={draft:'Черновик',queued:'В очереди',images_ready:'Изображения готовы',
      partial_success:'Частично готов',waiting_for_payment:'Ожидает оплату',
      paid:'Оплачен',sent_to_printshop:'Передан в типографию',completed:'Закрыт',failed:'Сбой'};
    const stages={replace_photo:'Нужно заменить фото',inputs:'Не хватает блюд или фото',images:'Изображения',
      recipes:'Рецепты',assembly_or_delivery:'Сборка комплекта или доставка',processing:'В обработке',
      ready:'Документы сохранены',unknown:'Нет данных об этапе'};
    const deliveries={not_telegram:'Не в Telegram',awaiting_payment:'Ожидает оплату',
      sent:'Telegram подтвердил отправку',scheduled:'Ожидает автоматическую отправку',
      check_telegram:'Последняя отправка не подтверждена: сначала проверьте Telegram клиента',
      unverified:'Подтверждения отправки нет',not_ready:'Комплект пока не готов'};
    const formats={a3:'A3 · типография',a4:'A4 · домашняя печать',mobile:'Вертикальный · телефон'};
    return '<h2>Сет №'+esc(data.id)+'</h2><p class="sub">Формат: '+esc(formats[data.format]||data.format)+(data.kids_world?' · Детское меню: '+esc(data.kids_world):'')+'</p>'+
      '<dl class="menu-order-steps"><dt>Оплата</dt><dd>'+badge(p.kind)+
      (p.provider?' · '+esc(p.provider):'')+
      (p.kind==='stars'?' · '+num(p.stars)+' Stars':p.kind==='cash'?' · '+num(p.amount_uah)+' UAH':'')+
      (p.paid_at?' · '+esc(date(p.paid_at)):'')+'</dd>'+
      '<dt>Сборка</dt><dd>'+esc(s.stalled?'Нет активной обработки':statuses[s.status]||s.status)+
      '<small>'+esc(stages[s.stage]||s.stage)+' · Фото '+num(s.images_done)+'/'+num(s.items)+
      ' · Рецепты '+num(s.recipes_done)+'/'+num(s.items)+'</small>'+
      (s.needs_photo?'<small>Клиент должен прислать другое фото, не создавая новый заказ.</small>':'')+
      (!s.portraits_allowed&&!d.booklet?'<small>Обработка портретов недоступна или нет согласия.</small>':'')+'</dd>'+
      '<dt>Доставка</dt><dd>'+esc(deliveries[d.status]||d.status)+
      (d.confirmed_at?' · '+esc(date(d.confirmed_at)):'')+
      '<small>PDF меню '+(d.booklet?'есть':'нет')+' · PDF рецептов '+(d.recipes?'есть':'нет')+'</small></dd></dl>'+
      '<div class="form-footer">'+
      (a.retry?'<button class="primary" data-action="menu-order-retry" data-id="'+esc(data.id)+'">Продолжить сборку</button>':'')+
      (a.resend?'<button class="secondary" data-action="menu-order-resend" data-id="'+esc(data.id)+'">Переотправить PDF</button>':'')+
      (data.archive_pdf?'<button class="secondary" data-action="menu-order-archive-pdf" data-id="'+esc(data.id)+'">Скачать PDF из R2</button>':'')+
      (data.can_archive?(data.archive_configured?
        '<button class="secondary" data-action="menu-order-archive" data-id="'+esc(data.id)+'">Копия в R2</button>':
        '<span class="sub">Архив заказов в R2 не подключён</span>'):'')+
      '</div>';
  }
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
  function orderRecovery(data){
    const modes=[['payments','Оплачено, не выдано'],['menu','Сбой сборки меню']];
    const explanation=state.recovery==='payments'
      ?'Подтверждённые оплаты WayForPay без отметки о выдаче больше 15 минут. Пока работает автоматическая выдача, повторная отправка из карточки заблокирована.'
      :'Сбои сборки меню за последние 7 дней. В карточке сета видно, можно ли продолжить сборку или отправить готовые PDF.';
    return heading(explanation)+
      '<section class="panel recovery-panel"><div class="recovery-tabs" aria-label="Причина сбоя">'+
      modes.map(([key,title])=>'<button class="secondary" data-action="recovery-filter" data-key="'+key+
        '" aria-pressed="'+(key===state.recovery)+'">'+title+'</button>').join('')+'</div>'+
      (data.items.length?'<ul class="recovery-list">'+data.items.map(row=>{
        const menu=row.product==='menu';
        return '<li><div><b>'+ (menu?'Меню M-':'Коллаж G-') +esc(row.id)+'</b><small>'+
          esc(new Date(row.since).toLocaleString('ru-RU'))+'</small></div>'+
          (menu?'<button class="secondary" data-action="menu-order-details" data-id="'+esc(row.id)+
            '">Открыть карточку</button>':'<small>Проверить выдачу вручную</small>')+'</li>';
      }).join('')+'</ul>':'<div class="note">В этой очереди сейчас нет заказов.</div>')+pager(data)+'</section>';
  }
  function calendarSelector(){
    const size={month:12,quarter:4,half:2,year:1}[state.financePeriod];
    return `<div class="filters calendar-filters"><span class="finance-period-label">Календарный отчёт</span><select id="finance-period" aria-label="Тип периода">${[['month','Месяц'],['quarter','Квартал'],['half','Полугодие'],['year','Год']].map(([v,l])=>`<option value="${v}" ${v===state.financePeriod?'selected':''}>${l}</option>`).join('')}</select><input id="finance-year" type="number" min="2000" max="2100" value="${state.financeYear}" aria-label="Год"><select id="finance-index" aria-label="Номер периода">${Array.from({length:size},(_,i)=>`<option value="${i+1}" ${i+1===state.financeIndex?'selected':''}>${state.financePeriod==='month'?new Date(2024,i,1).toLocaleString('ru-RU',{month:'long'}):state.financePeriod==='quarter'?(i+1)+' квартал':state.financePeriod==='half'?(i+1)+' полугодие':'Весь год'}</option>`).join('')}</select></div>`;
  }
  function financeSummary(title,rows,note=''){
    return '<section class="panel"><div class="panel-head"><h2>'+esc(title)+'</h2></div>'+
      table(['Показатель','Значение','Как считается'],rows.map(([name,value,detail])=>
        '<tr><td>'+esc(name)+'</td><td class="finance-number">'+esc(value)+'</td><td class="wrap">'+esc(detail)+'</td></tr>'))+
      (note?'<p class="finance-summary-note">'+esc(note)+'</p>':'')+'</section>';
  }
  function calendarSummary(data){
    return financeSummary('Календарная сводка',[
      ['Поступления',num(data.revenue_uah)+' UAH','Подтверждённые оплаты меню и карты желаний. Little Legend учитывается в отчёте по рентабельности.'],
      ['Расходы',num(data.expenses_total_uah)+' UAH','Ручные расходы и OpenAI'],
      ['Результат',num(data.balance_uah)+' UAH','Поступления минус учтённые расходы'],
      ['Stars',num(data.revenue_stars)+' Stars','Без пересчёта в гривны'],
      ['Меню',num(data.revenue_by_product.menu||0)+' UAH','Оплаты меню'],
      ['Карта желаний',num(data.revenue_by_product.gift||0)+' UAH','Оплаты подарков'],
      ['OpenAI',num(data.ai_cost_uah)+' UAH',data.ai_cost_source==='openai_actual'?'Списания проекта':'Локальная оценка'],
      ...Object.entries(data.expenses).filter(([currency])=>currency!=='UAH').map(([currency,value])=>
        ['Ручные расходы',num(value)+' '+currency,'Не включены в итог UAH']),
    ],'Период: '+data.start+' — '+data.end_exclusive+' (конечная дата не включается).')+projectOpenAINote(data.openai_project_cost);
  }
  function projectOpenAINote(cost){
    if(!cost)return '';
    const label={
      unconfigured:'Выделенный проект не подтверждён.',
      unavailable:'За выбранный период нет проверенного импорта.',
      partial:'Покрыта только часть периода: в финансовом итоге используется локальная оценка.',
      complete:'Покрыт весь период. В финансовом итоге используются списания проекта.',
    }[cost.state]||'Статус неизвестен.';
    const amount=cost.amount_usd==null?'—':new Intl.NumberFormat('ru-RU',{minimumFractionDigits:2,maximumFractionDigits:8}).format(Number(cost.amount_usd))+' USD';
    const covered=cost.from_utc&&cost.through_utc?'<small>Покрытие UTC: '+esc(cost.from_utc)+' → '+esc(cost.through_utc)+'</small>':'';
    return '<div class="note"><b>Списания OpenAI по боту: '+amount+'</b><br>'+esc(label)+' '+covered+'</div>';
  }
  const taxMonths=['Январь','Февраль','Март','Апрель','Май','Июнь','Июль','Август','Сентябрь','Октябрь','Ноябрь','Декабрь'];
  const taxMoney=value=>value===null||value===undefined?'—':num(value)+' ₴';
  function taxPanel(report){
    const head='<section class="panel tax-panel" id="finance-tax" aria-labelledby="tax-title"><div class="panel-head"><h2 id="tax-title">Налоговый калькулятор</h2></div>';
    if(!report)return head+'<p class="finance-summary-note" role="status">Данные калькулятора сейчас недоступны.</p></section>';
    const monthRows=report.months.map(row=>{
      const active=row.can_edit_rate;
      const label=taxMonths[row.month-1];
      const cell=(value)=>'<td class="finance-number">'+taxMoney(value)+'</td>';
      return '<tr><th scope="row">'+esc(label)+'</th>'+cell(active?row.cash_uah:null)+
        '<td class="finance-number">'+(active?num(row.stars_excluded):'—')+'</td>'+
        '<td class="finance-number">'+(row.rate_pct===null?'—':num(row.rate_pct)+' %')+'</td>'+
        cell(row.estimated_uah)+cell(active?row.paid_uah:null)+cell(row.remaining_uah)+cell(row.overpaid_uah)+
        '<td class="tax-actions">'+(active?'<button class="button small" data-action="tax-rate" data-month="'+esc(row.month)+
        '" aria-label="'+(row.rate_pct===null?'Задать ставку':'Изменить ставку')+'">Ставка</button>':'')+
        (row.can_record_payment?'<button class="button small" data-action="tax-payment" data-month="'+esc(row.month)+'" aria-label="Записать оплату">Оплата</button>':'')+'</td></tr>';
    });
    const history=report.payments.map(row=>'<tr><th scope="row">'+esc(taxMonths[row.month-1])+'</th><td>'+
      esc(row.paid_on.split('-').reverse().join('.'))+'</td><td class="finance-number">'+(row.reversal?'−':'')+taxMoney(row.amount_uah)+'</td><td class="wrap">'+
      esc(row.note||'—')+'</td><td>'+(row.reversal?'Корректировка':row.reversed?'Скорректирована':'Записана')+'</td><td>'+date(row.recorded_at)+'</td><td>'+
      (!row.reversal&&!row.reversed?'<button class="button small" data-action="tax-reverse" data-id="'+esc(row.id)+'">Скорректировать</button>':'')+'</td></tr>');
    const undated=report.undated?.cash_count?'<p class="finance-summary-note">Не разнесено по месяцам за всё время: '+num(report.undated.cash_count)+' оплат, '+taxMoney(report.undated.cash_uah)+'. У них нет сохранённой даты оплаты.</p>':'';
    return head+'<p class="finance-summary-note"><b>' +esc(report.year)+' год.</b> Основа расчёта: учтённые денежные поступления UAH по трём продуктам. Stars показаны отдельно. Другие поступления и банковские данные не подгружаются. Ставку вводите сами; расчёт ориентировочный, не декларация и не платёж.</p>'+undated+
      '<p class="finance-summary-note"><b>Уплачено за месяцы года: '+taxMoney(report.total_paid_uah)+'</b></p>'+
      '<p class="finance-summary-note tax-scroll-hint">Прокрутите таблицу вправо, чтобы увидеть итог и действия.</p>'+
      table(['Месяц','Поступления UAH','Stars отдельно','Ставка','Расчёт','Уплачено','Осталось','Сверх расчёта','Действия'],monthRows)+
      '<details class="tax-history"'+(state.taxHistoryOpen?' open':'')+'><summary>Журнал фактических оплат · '+num(report.payments.length)+'</summary>'+
      '<p>Учитывайте фактическую дату и сумму. Поправка создаёт отдельную запись, исходная оплата остаётся в истории.</p>'+
      table(['За какой месяц','Дата оплаты','Сумма','Примечание','Статус','Дата записи','Действие'],history)+'</details></section>';
  }
  function openTaxDialog(action,el){
    if(!state.owner||state.tab!=='finance')return;
    const report=state.data?.[9];
    if(!report)return;
    if(action==='tax-reverse'){
      const record=report.payments.find(row=>row.id===el.dataset.id&&!row.reversed&&!row.reversal);
      if(!record)return;
      showDialog('<h2>Скорректировать оплату</h2><p>Сумма '+taxMoney(record.amount_uah)+' уйдёт из итога. Исходная запись останется в истории. Это не возврат денег.</p>'+
        '<form data-form="tax-reverse" data-id="'+esc(record.id)+'"><label>Причина <input name="reason" minlength="3" maxlength="160" required></label>'+
        '<div class="form-footer"><button type="submit" class="primary">Записать корректировку</button></div></form>');
      return;
    }
    const row=report.months.find(m=>String(m.month)===el.dataset.month);
    if(!row)return;
    const caption=taxMonths[row.month-1]+' '+report.year;
    const hidden='<input type="hidden" name="year" value="'+esc(report.year)+'"><input type="hidden" name="month" value="'+esc(row.month)+'">';
    if(action==='tax-rate'&&row.can_edit_rate){
      showDialog('<h2>Ставка · '+esc(caption)+'</h2><p>Пустое поле убирает ставку. Нулевая ставка вводится явно.</p>'+
        '<form data-form="tax-rate">'+hidden+'<label>Ставка, % <input name="rate_pct" type="number" step="0.01" min="0" max="100" inputmode="decimal" value="'+esc(row.rate_pct??'')+'"></label>'+
        '<div class="form-footer"><button type="submit" class="primary">Сохранить ставку</button></div></form>');
    }
    if(action==='tax-payment'&&row.can_record_payment){
      showDialog('<h2>Записать оплату · '+esc(caption)+'</h2><p>Укажите уже уплаченные средства. Mini CRM не проводит платёж.</p>'+
        '<form data-form="tax-payment">'+hidden+
        '<label>Фактическая дата оплаты <input name="paid_on" type="date" min="2000-01-01" max="'+esc(report.today)+'" value="'+esc(report.today)+'" required></label>'+
        '<label>Сумма, UAH <input name="amount_uah" type="number" min="0.01" max="100000000" step="0.01" inputmode="decimal" required></label>'+
        '<label>Примечание (необязательно) <input name="note" maxlength="160"></label>'+
        '<div class="form-footer"><button type="submit" class="primary">Записать оплату</button></div></form>');
    }
  }
  function products(data){
    const currencyLabels={stars:'Stars',uah:'Гривны (₴)',usd:'Доллары ($)'};
    const modes={public:'Всем',test:'VIP и владельцу',off:'Только VIP'};
    const fields=(row)=>Object.entries(currencyLabels).map(([currency,label])=>{
      const value=row.prices[currency]??'';
      if(row.computed)return `<div class="catalog-field"><span>${label}</span><b>${esc(value||'—')}</b></div>`;
      const integer=currency==='stars'||(currency==='uah'&&row.id==='little_legend');
      const key=`price:${row.id}:${currency}`;
      return `<label class="catalog-field"><span>${label}</span><input name="${key}" data-original="${esc(value)}" type="number"
        inputmode="${integer?'numeric':'decimal'}" min="${currency==='uah'?row.id==='menu'?1:row.id==='little_legend'?0:.01:0}"
        max="100000" step="${integer?1:.01}" value="${esc(value)}" placeholder="—"></label>`;
    }).join('');
    return heading('Цены для бота и видимость продуктов в одном месте.')+
      `<section class="panel"><div class="panel-body"><form data-form="product-catalog">
      <div class="product-catalog">${data.rows.map(row=>`<section class="catalog-row${row.computed?' catalog-computed':''}">
        <div><h2>${esc(row.name)}</h2>${row.computed?'<p class="sub">Сумма цен коллажа и видео</p>':row.id==='menu'?'<p class="sub">Завтраки, ужины и детское меню</p>':''}</div>
        ${fields(row)}
        ${row.computed
          ?`<div class="catalog-field"><span>Видимость</span><b>${esc(modes[row.visibility]||'—')}</b></div>`
          :`<label class="catalog-field"><span>Видимость</span><select name="mode:${esc(row.id)}" data-original="${esc(row.visibility)}">
          ${Object.entries(modes).map(([mode,label])=>`<option value="${mode}" ${row.visibility===mode?'selected':''}>${label}</option>`).join('')}
          </select></label>`}
      </section>`).join('')}</div>
      <p class="field-help">VIP видят все продукты независимо от режима. Долларовый тариф задаётся вручную и отображается справочно: оплата в USD не подключается.</p>
      <p class="field-help">Пустое поле не меняет сохранённую цену. 0 скрывает тариф Stars или USD. Ранее выставленные счета не меняются.</p>
      <div class="form-footer"><button class="primary" type="submit">Сохранить продукты и цены</button></div>
      </form></div></section>`;
  }
  function balanceGuardian(b){
    if(!b)return '<section class="panel"><h2>OpenAI Balance Guardian</h2><p>Данные мониторинга недоступны.</p></section>';
    if(b.scope==='project')return '<section class="panel"><h2>Баланс аккаунта OpenAI</h2><p>Импорт ограничен выделенным проектом. По нему нельзя рассчитать общий остаток аккаунта. Списания бота смотрите в календарном отчёте выше.</p></section>';
    const usd=v=>v==null?'—':num(v)+' USD';
    const status={normal:'Норма',warning:'Предупреждение',critical:'Критический остаток',unconfigured:'Не настроен'}[b.status];
    const color={normal:'green',warning:'amber',critical:'red',unconfigured:''}[b.status];
    const max=Math.max(0.01,...b.daily.map(x=>Number(x.usd)));
    return '<section class="panel"><div class="panel-head"><div><h2>OpenAI Balance Guardian</h2><p>Организация OpenAI · расчётный остаток, не банковская выписка</p></div><span class="badge '+color+'">'+esc(status)+'</span></div>'+
      '<div class="cards">'+card('Расчётный остаток',usd(b.estimated_usd),'По введённому остатку и импортированным списаниям',true)+card('Сегодня UTC',usd(b.today_usd),'Импортировано OpenAI')+card('7 дней',usd(b.seven_day_usd),'Импортировано OpenAI')+card('30 дней',usd(b.thirty_day_usd),'Импортировано OpenAI')+card('Среднее / день',usd(b.thirty_day_usd/30),'За последние 30 дней')+card('Расход с контрольной даты',usd(b.spent_since_anchor),'Без двойного учёта локальных оценок')+card('До критического порога',b.days_to_critical==null?'—':num(b.days_to_critical)+' дн.','Оценка по 7 завершённым дням')+card('До нулевого остатка',b.days_to_zero==null?'—':num(b.days_to_zero)+' дн.','При сохранении темпа расходов')+'</div>'+
      '<div class="note">Последняя сверка: '+esc(b.last_sync||'нет данных')+' · '+(b.configured?'Admin API настроен':'Admin API не настроен')+'. Расходы могут поступать с задержкой. Пополнения и корректировки требуют нового контрольного остатка.</div>'+
      '<div class="panel-body"><h3>Расходы по дням · 30 дней</h3>'+b.daily.map(x=>'<div style="display:grid;grid-template-columns:90px 1fr 90px;gap:8px;align-items:center;margin:5px 0"><small>'+esc(x.date)+'</small><div style="height:10px;background:#64748b33;border-radius:4px"><div style="height:100%;background:#38bdf8;border-radius:4px;width:'+Math.max(0,Math.min(100,Number(x.usd)/max*100))+'%"></div></div><b>'+usd(x.usd)+'</b></div>').join('')+
      '<h3>По типам списаний · 30 дней</h3>'+table(['Категория','USD'],Object.entries(b.line_items).sort((a,c)=>Number(c[1])-Number(a[1])).map(([k,v])=>'<tr><td>'+esc(k)+'</td><td>'+num(v)+'</td></tr>'))+
      '<h3>По проектам OpenAI · 30 дней</h3>'+table(['Проект','USD'],Object.entries(b.projects).sort((a,c)=>Number(c[1])-Number(a[1])).map(([k,v])=>'<tr><td>'+esc(k)+'</td><td>'+num(v)+'</td></tr>'))+
      '<h3>Контрольный остаток и пороги</h3><p>Введите фактический остаток на начало указанного дня UTC. При пополнении обновите контрольный остаток. Не вводите текущий внутридневной баланс как остаток на начало дня.</p><form data-form="openai-balance"><div class="form-grid"><div><label>Остаток USD</label><input name="balance" type="number" min="0" step="0.01" required value="'+esc(b.config.balance??'')+'"></div><div><label>Дата UTC</label><input name="date" type="date" max="'+today()+'" value="'+esc(b.config.date||today())+'" required></div><div><label>Предупреждение USD</label><input name="warning" type="number" min="0.01" step="0.01" value="'+esc(b.warning)+'" required></div><div><label>Критический порог USD</label><input name="critical" type="number" min="0" step="0.01" value="'+esc(b.critical)+'" required></div></div><button class="primary" type="submit">Сохранить контрольный остаток</button></form><p><a href="https://platform.openai.com/settings/organization/billing/overview" target="_blank" rel="noopener noreferrer">Фактический баланс в OpenAI ↗</a></p></div></section>';
  }
  function profitabilityPanel(p){
    if(!p)return '<section class="panel"><h2>Рентабельность</h2><p>Отчёт недоступен.</p></section>';
    const rows=p.months, names=['Янв','Фев','Мар','Апр','Май','Июн','Июл','Авг','Сен','Окт','Ноя','Дек'];
    const u=v=>v==null?'—':num(v)+' ₴', pct=v=>v==null?'—':num(v)+'%';
    const max=Math.max(1,...rows.flatMap(x=>[Math.abs(Number(x.revenue_uah)),Math.abs(Number(x.expenses_total_uah)),Math.abs(Number(x.cumulative_profit_uah))]));
    const bar=(value,color)=>'<div style="height:9px;width:'+Math.min(100,Math.abs(Number(value))/max*100)+'%;background:'+color+';border-radius:3px"></div>';
    return '<section class="panel"><div class="panel-head"><div><h2>Финансовый результат · '+esc(p.year)+'</h2><p>Накопительный итог с января · UAH</p></div></div><div class="cards">'+card('Выручка',u(p.totals.revenue),'Учтённые денежные оплаты',true)+card('Расходы',u(p.totals.cost),'Учтённые расходы')+card('Финансовый результат',u(p.totals.profit),'Доходы минус учтённые расходы')+card('Маржинальность',pct(p.margin_pct),'Результат / выручка')+card('Рентабельность затрат',pct(p.return_on_cost_pct),'Результат / расходы')+'</div><div class="panel-body"><h3>Выручка / расходы / накопленный результат</h3><p>Синий — выручка, оранжевый — расходы, зелёный — положительный накопленный результат, красный — отрицательный.</p>'+rows.map(x=>'<div style="display:grid;grid-template-columns:45px 1fr 95px;gap:8px;margin:8px 0"><b>'+names[x.month-1]+'</b><div>'+bar(x.revenue_uah,'#38bdf8')+bar(x.expenses_total_uah,'#f59e0b')+bar(x.cumulative_profit_uah,Number(x.cumulative_profit_uah)<0?'#ef4444':'#22c55e')+'</div><small>'+u(x.cumulative_profit_uah)+'</small></div>').join('')+
      '<h3>Помесячный отчёт</h3>'+table(['Месяц','Выручка','Расходы','Результат','Маржа','Рентабельность','Накопленный итог','Stars','Период'],rows.map(x=>'<tr><td>'+names[x.month-1]+'</td><td>'+u(x.revenue_uah)+'</td><td>'+u(x.expenses_total_uah)+'</td><td><span class="badge '+(Number(x.balance_uah)<0?'red':'green')+'">'+u(x.balance_uah)+'</span></td><td>'+pct(x.margin_pct)+'</td><td>'+pct(x.return_on_cost_pct)+'</td><td>'+u(x.cumulative_profit_uah)+'</td><td>'+num(x.revenue_stars)+'</td><td>'+ (x.closed?'<span class="badge green">Закрыт</span>':'Открыт')+' '+((p.year<now.getFullYear()||(p.year===now.getFullYear()&&x.month<now.getMonth()+1))?'<button class="secondary" data-action="finance-period" data-month="'+x.month+'" data-closed="'+(x.closed?'1':'0')+'">'+(x.closed?'Открыть':'Закрыть')+'</button>':'')+'</td></tr>'))+
      '<h3>Продукты · расчётная прямая AI-себестоимость</h3>'+table(['Месяц','Продукт','Оплаты','Заказы с AI-учётом','Выручка','AI-расходы','Распределённые расходы','Полная учтённая стоимость','На AI-учтённый заказ','Результат после распределения','Маржа'],rows.flatMap(x=>x.products.map(y=>'<tr><td>'+names[x.month-1]+'</td><td>'+esc(({menu:'Меню',gift:'Карта желаний',little_legend:'Little Legend',unallocated:'Не распределено'})[y.product]||y.product)+'</td><td>'+num(y.paid_orders)+'</td><td>'+num(y.tracked_orders)+'</td><td>'+u(y.revenue_uah)+'</td><td>'+u(y.direct_ai_uah)+'</td><td>'+u(y.allocated_expenses_uah)+'</td><td>'+u(y.full_tracked_cost_uah)+'</td><td>'+u(y.full_cost_per_tracked_order_uah)+'</td><td>'+u(y.result_after_allocated_expenses_uah)+'</td><td>'+pct(y.margin_after_allocated_expenses_pct)+'</td></tr>')))+'</div><div class="note">Управленческий отчёт, не налоговая отчётность. В годовом отчёте Little Legend учитывается по подтверждённым квитанциям; ранее закрытые снимки сохраняют исходный охват; Stars и иностранные валюты отдельно. Себестоимость по продуктам — локальная оценка AI плюс распределённые ручные расходы. Нераспределённые затраты остаются в общем отчёте. Налоги, комиссии и прочие затраты учитываются только если внесены. Отчёт по датам оплаты и расходов, не по закрытым заказам.</div></section>';
  }
  function scenarioPanel(scenarios){
    if(!scenarios)return '<section class="panel"><h2>Безубыточность</h2><p>Данные недоступны.</p></section>';
    const names={menu:'Ресторанное меню',gift:'Карта желаний',little_legend:'Little Legend'};
    return '<section class="panel"><div class="panel-head"><div><h2>Точка безубыточности</h2><p>Месячная модель · UAH · параметры задаются вручную</p></div></div><div class="panel-body">'+Object.entries(names).map(([key,name])=>{
      const x=scenarios[key];
      if(!x)return '<div class="note">'+esc(name)+' · модель не настроена <button class="secondary" data-action="finance-scenario" data-id="'+key+'">Настроить</button></div>';
      const target=x.orders==null?null:Number(x.orders), price=Number(x.price), variable=Number(x.variable_cost), fixed=Number(x.fixed_cost);
      const n=Math.max(10,(target||10)*2), max=Math.max(1,n*price,fixed+n*variable);
      const points=Array.from({length:9},(_,i)=>{const q=n*i/8;return {x:30+i*40,r:120-100*q*price/max,c:120-100*(fixed+q*variable)/max};});
      return '<h3>'+esc(name)+' <button class="secondary" data-action="finance-scenario" data-id="'+key+'">Изменить</button></h3><div class="cards">'+card('Цена',num(price)+' ₴','За единицу')+card('Переменные затраты',num(variable)+' ₴','За единицу')+card('Постоянные затраты',num(fixed)+' ₴','За месяц')+card('Минимум продаж',target==null?'Недостижимо':num(target)+' шт.','Маржинальный доход '+num(x.contribution)+' ₴')+card('Необходимая выручка',x.revenue==null?'—':num(x.revenue)+' ₴','При заданных параметрах')+'</div><svg viewBox="0 0 380 145" role="img" aria-label="График выручки и затрат" style="width:100%;max-width:650px"><path d="M30 15 V120 H350" fill="none" stroke="currentColor" opacity=".5"/><polyline fill="none" stroke="#22c55e" stroke-width="3" points="'+points.map(p=>p.x+','+p.r).join(' ')+'"/><polyline fill="none" stroke="#f59e0b" stroke-width="3" points="'+points.map(p=>p.x+','+p.c).join(' ')+'"/><text x="30" y="139" fill="currentColor" font-size="10">0</text><text x="320" y="139" fill="currentColor" font-size="10">'+Math.round(n)+' шт.</text></svg><p class="note">Зелёный — выручка; оранжевый — затраты. Сценарий, не прогноз продаж.</p>';
    }).join('')+'</div></section>';
  }
  function budgetPanel(b){
    if(!b)return '<section class="panel"><h2>Бюджетирование</h2><p>Отчёт недоступен.</p></section>';
    const names=['Янв','Фев','Мар','Апр','Май','Июн','Июл','Авг','Сен','Окт','Ноя','Дек'];
    const currencies=['UAH','USD','EUR'];
    const sums=currency=>b.months.reduce((a,m)=>({planned:a.planned+Number(m.currencies[currency].planned),actual:a.actual+Number(m.currencies[currency].actual)}),{planned:0,actual:0});
    const max=Math.max(1,...b.months.flatMap(m=>[Number(m.currencies.UAH.planned),Number(m.currencies.UAH.actual)]));
    const bar=(v,color)=>'<div style="height:8px;background:'+color+';border-radius:3px;width:'+Math.min(100,Math.max(0,Number(v)/max*100))+'%"></div>';
    return '<section class="panel"><div class="panel-head"><div><h2>Бюджет и регулярные расходы · '+esc(b.year)+'</h2><p>Только ручные расходы; AI-списания отдельно. План не является фактической оплатой.</p></div><button class="primary" data-action="finance-plan">+ Плановая статья</button></div><div class="cards">'+currencies.map(c=>{const t=sums(c);return card('Бюджет '+c,num(t.planned)+' '+c,'Факт '+num(t.actual)+' · остаток '+num(t.planned-t.actual));}).join('')+'</div><div class="panel-body"><h3>План-факт · UAH</h3><p>Синий — план, зелёный — в пределах бюджета, красный — превышение.</p>'+b.months.map(m=>{const x=m.currencies.UAH;return '<div style="display:grid;grid-template-columns:45px 1fr 100px;gap:8px;margin:8px 0"><b>'+names[m.month-1]+'</b><div>'+bar(x.planned,'#38bdf8')+bar(x.actual,Number(x.variance)<0?'#ef4444':'#22c55e')+'</div><small>'+num(x.actual)+' / '+num(x.planned)+'</small></div>';}).join('')+
      table(['Месяц','Валюта','План','Факт','Отклонение'],b.months.flatMap(m=>currencies.map(c=>{const x=m.currencies[c];return '<tr><td>'+names[m.month-1]+'</td><td>'+c+'</td><td>'+num(x.planned)+'</td><td>'+num(x.actual)+'</td><td><span class="badge '+(Number(x.variance)<0?'red':'green')+'">'+num(x.variance)+'</span></td></tr>';})))+
      '<h3>Регулярные статьи</h3>'+table(['Название','Сумма','Периодичность','Начало / конец','Статус','Управление'],b.plans.map(x=>'<tr><td>'+esc(x.name)+'<small>'+esc(x.category)+'</small></td><td>'+num(x.amount)+' '+esc(x.currency)+'</td><td>'+esc(({once:'Разово',monthly:'Ежемесячно',quarterly:'Ежеквартально',yearly:'Ежегодно'})[x.repeat])+'</td><td>'+esc(x.start)+' / '+esc(x.end||'—')+'</td><td>'+ (x.active?'Активна':'Отключена')+'</td><td><button class="secondary" data-action="finance-plan" data-id="'+esc(x.id)+'">Изменить</button></td></tr>'))+'</div></section>';
  }
  function lifetimePanel(p){
    if(!p)return '<section class="panel"><h2>За весь период</h2><p>Данные недоступны.</p></section>';
    const u=v=>num(v)+' ₴';
    return '<section class="panel"><div class="panel-head"><div><h2>За весь период · '+esc(p.first_year)+'–'+esc(p.last_year)+'</h2><p>Учтённые денежные операции UAH</p></div></div><div class="cards">'+card('Выручка',u(p.totals.revenue),'Накопительно',true)+card('Расходы',u(p.totals.cost),'Накопительно')+card('Финансовый результат',u(p.totals.profit),'Накопительно')+card('Маржинальность',p.margin_pct==null?'—':num(p.margin_pct)+'%','Результат / выручка')+'</div>'+table(['Год','Выручка','Расходы','Результат','Накопленный результат'],p.years.map(y=>'<tr><td>'+y.year+'</td><td>'+u(y.revenue)+'</td><td>'+u(y.cost)+'</td><td>'+u(y.profit)+'</td><td><span class="badge '+(Number(y.cumulative_profit)<0?'red':'green')+'">'+u(y.cumulative_profit)+'</span></td></tr>'))+'</section>';
  }
  function finance(data){const [stats,expenses,ledger,calendar,balance,profitability,budget,scenarios,lifetime,tax]=data;const ai=stats.ai_costs||{};const actions=`${state.owner?'<button class="secondary" data-action="openai-sync">⇄ Сверить OpenAI</button><button class="secondary" data-action="expense-categories">⚙ Категории расходов</button><button class="secondary" data-action="finance-export">↓ Excel</button>':''}<button class="primary" data-action="expense">+ Добавить расход</button>`;return heading('Коммерческие оплаты, расходы и внутренний баланс.',actions)+'<nav class="finance-shortcuts" aria-label="Разделы финансов"><a href="#finance-tax">Налоговый калькулятор</a></nav>'+calendarSelector()+calendarSummary(calendar)+taxPanel(tax)+balanceGuardian(balance)+profitabilityPanel(profitability)+budgetPanel(budget)+scenarioPanel(scenarios)+lifetimePanel(lifetime)+financeSummary('Операции за '+state.days+' дней',[
      ['Выручка',num(stats.revenue_uah)+' UAH','По дате подтверждённой оплаты'],
      ['Все расходы',num(stats.expenses_total_uah||0)+' UAH',num(ai.operations||0)+' AI-операций'],
      ['Учётный результат',num(stats.balance_uah)+' UAH','Выручка минус ручные и AI-расходы'],
      ['OpenAI',num(ai.effective_uah||0)+' UAH',ai.source==='openai_actual'?'Списания проекта':'Локальная оценка'],
    ])+`<div class="note">OpenAI: расчёт по операциям ${num(ai.estimated_usd||0)} USD / ${num(ai.estimated_uah||0)} UAH. Проектные списания и расчёт не складываются. ${Object.entries(stats.expenses).filter(([currency])=>currency!=='UAH').map(([currency,value])=>`Ручные расходы ${currency}: ${num(value)}.`).join(' ')}</div><section class="panel"><div class="panel-head"><div><h2>Ручные расходы</h2><p>Аннулирование сохраняет исходную запись и причину</p></div></div>${table(['Дата','Категория / описание','Сумма','Состояние'],expenses.items.map(row=>`<tr><td>${date(row.date)}</td><td class="wrap">${esc(row.description)}<small>${esc(row.category)} · ${esc(row.created_by)}</small></td><td>${num(row.amount)} ${esc(row.currency)}</td><td>${row.voided?'<span class="badge red">Аннулирован</span><small>'+esc(row.void_reason)+'</small>':`<button class="button small danger" data-action="void" data-id="${esc(row.id)}">Аннулировать</button>`}</td></tr>`))}${pager(expenses)}</section><section class="panel"><div class="panel-head"><div><h2>Ledger · последние транзакции</h2><p>Пополнение, удержание, списание и возврат удержания</p></div></div>${ledger.available?`<div class="panel-body stats-inline">Баланс: <b>${num(ledger.balance_minor)} мин. ед.</b> Удержано: <b>${num(ledger.held_minor)} мин. ед.</b><span>В модели ledger валюта не зафиксирована.</span></div>`+table(['Дата','Клиент / ссылка','Тип','Минимальные единицы'],ledger.items.map(row=>`<tr><td>${date(row.date)}</td><td>${esc(row.owner)}<small>${esc(row.reference)}</small></td><td>${esc(row.type)}</td><td>${num(row.amount_minor)}</td></tr>`)):`<div class="empty">Ledger-таблицы пока не созданы. Заказы и учёт расходов работают независимо.</div>`}</section>`;}
  const configFields={meta:[['ad_account_id','Ad Account ID','123456789'],['pixel_id','Pixel ID · необязательно',''],['api_version','Версия Graph API','v24.0']],google_ads:[['customer_id','Customer ID','1234567890'],['login_customer_id','Manager ID · необязательно',''],['client_id','OAuth Client ID',''],['api_version','Версия Google Ads API','v25']]};
  const secretFields={meta:[['access_token','Access Token']],google_ads:[['client_secret','OAuth Client Secret'],['refresh_token','OAuth Refresh Token'],['developer_token','Developer Token · необязательно']]};
  function advertisingReports(data,providers=['meta','google_ads']){return `<div class="note">Синхронизация читает статистику кампаний. Создание рекламы и изменение бюджетов здесь не выполняются. Рекламные расходы не переносятся в журнал автоматически.</div><div class="integration-grid">${providers.map(provider=>{const item=data.items.find(row=>row.provider===provider)||{config:{},status:'not_configured',enabled:false};const report=item.report?.scope==='instagram'?null:item.report;return `<section class="panel"><div class="panel-body"><div class="integration-title"><div class="provider-heading"><span class="provider-icon">${provider==='meta'?'∞':'G'}</span><div><h2>${provider==='meta'?'Подключить Instagram Ads':'Google Ads'}</h2><p class="sub">${provider==='meta'?'Рекламный кабинет Meta · только чтение':'Поиск и рекламная сеть'}</p></div></div>${badge(item.status)}</div><form data-form="integration" data-provider="${provider}"><div class="form-grid">${configFields[provider].map(([key,label,placeholder])=>`<div><label>${label}</label><input name="${key}" value="${esc(item.config[key]||(['api_version'].includes(key)?placeholder:''))}" placeholder="${placeholder}" ${!state.owner?'disabled':''}></div>`).join('')}${secretFields[provider].map(([key,label])=>`<div class="full"><label>${label}</label><input type="password" autocomplete="new-password" name="${key}" placeholder="${item.credentials_saved?'Ключ сохранён · оставьте пустым, чтобы сохранить':'Введите ключ'}" ${!state.owner?'disabled':''}></div>`).join('')}<label class="check full"><input type="checkbox" name="enabled" ${item.enabled?'checked':''} ${!state.owner?'disabled':''}>Интеграция включена</label></div>${state.owner?'<div class="form-footer"><button class="primary" type="submit">Сохранить</button><button class="secondary" type="button" data-action="sync" data-provider="'+provider+'">Проверить и синхронизировать</button></div>':'<p class="sub">API-ключами управляет владелец из ADMIN_TELEGRAM_IDS.</p>'}</form>${item.last_error?'<div class="note warning" style="margin-top:18px">'+esc(item.last_error)+'</div>':''}<p class="field-help" style="margin-top:14px">Последняя проверка: ${item.last_checked_at?esc(new Date(item.last_checked_at).toLocaleString('ru-RU')):'не выполнялась'}. Ключи зашифрованы и не возвращаются в браузер.</p>${report?`<div class="stats-inline"><span>${esc(report.account)}</span><span>${esc(report.since)} — ${esc(report.until)}</span><span>Расход: <b>${num(report.campaigns.reduce((sum,row)=>sum+Number(row.spend),0))} ${esc(report.currency)}</b></span></div>${report.truncated?'<div class="note warning">Отчёт ограничен первыми 5000 кампаниями.</div>':''}${table(['Кампания','Расход','Клики / показы','Конверсии'],report.campaigns.map(row=>`<tr><td class="wrap">${esc(row.name)}<small>${esc(row.id)}</small></td><td>${num(row.spend)} ${esc(row.currency)}</td><td>${num(row.clicks)} / ${num(row.impressions)}</td><td>${num(row.conversions)}</td></tr>`))}`:''}</div></section>`;}).join('')}</div>`;}
  const adProducts={menu:'Подарочное меню',kids_menu:'Детское меню',gift:'Карта желаний',video:'Видеоистория',little_legend:'Персональная сказка'};
  const adChannels={instagram:'Instagram',telegram:'Telegram',facebook:'Facebook',google:'Google',other:'Другая площадка'};
  const adChoice=(labels)=>Object.entries(labels).map(([key,label])=>'<option value="'+esc(key)+'">'+esc(label)+'</option>').join('');
  function adDraftForm(row=null){
    const editing=!!row,value=key=>esc(row?.[key]??'');
    return '<form class="ads-form" data-form="ad-draft" data-code="'+value('code')+'">'+
      '<div class="form-grid"><div class="full"><label for="ad-title">Название теста</label>'+
      '<input id="ad-title" name="title" maxlength="100" required value="'+value('title')+'" placeholder="Например: Детское меню · первый пост"></div>'+
      (editing?'':'<div><label for="ad-product">Что продвигаем</label><select id="ad-product" name="product">'+adChoice(adProducts)+'</select></div>'+
      '<div><label for="ad-channel">Где покажем</label><select id="ad-channel" name="channel">'+adChoice(adChannels)+'</select></div>')+
      '<div><label for="ad-audience">Кому показываем · необязательно</label>'+
      '<input id="ad-audience" name="audience" maxlength="160" value="'+value('audience')+'" placeholder="Например: родители школьников"></div>'+
      '<div><label for="ad-budget">План на день, грн · необязательно</label>'+
      '<input id="ad-budget" name="budget_uah" type="number" min="0" max="1000000" step="0.01" value="'+value('budget_uah')+'" placeholder="0">'+
      '<p class="field-help">Это заметка, не лимит в рекламном кабинете. Ничего не спишется.</p></div>'+
      '<div class="full"><label for="ad-note">Что покажем или напишем · необязательно</label>'+
      '<textarea id="ad-note" name="note" maxlength="800" placeholder="Например: показать готовое меню «Школа магии»">'+value('note')+'</textarea></div></div>'+
      '<div class="form-footer"><button class="primary" type="submit">'+(editing?'Сохранить изменения':'Сохранить и получить ссылку')+'</button></div></form>';
  }
  function adDraftCard(row, importedAd){
    const instagramMenu=row.channel==='instagram'&&['menu','kids_menu'].includes(row.product);
    const binding=instagramMenu?(row.meta_ad_id
      ?'<p>Объявление Meta: <b>'+esc(importedAd?.name||row.meta_ad_id)+'</b> · ID '+esc(row.meta_ad_id)+'</p>'
      :row.archived?'':'<details class="ads-bind"><summary>Связать с объявлением Instagram</summary>'+
        '<form data-form="ig-bind" data-code="'+esc(row.code)+'">'+
        '<label>Идентификатор объявления из Ads Manager<input name="ad_id" inputmode="numeric" required pattern="[0-9]{4,30}" maxlength="30"></label>'+
        '<p class="field-help">Укажи ID объявления, не кампании. В это объявление нужно вставить именно эту ссылку. Связь сохраняется один раз.</p>'+
        '<button class="secondary" type="submit">Связать объявление</button></form></details>'):'';

    return '<article class="ad-draft-card"><div class="ad-draft-head"><div><h3>'+esc(row.title)+'</h3>'+
      '<p>'+esc(adProducts[row.product]||row.product)+' · '+esc(adChannels[row.channel]||row.channel)+'</p></div>'+
      '<span class="badge">'+(row.archived?'В архиве':'Черновик')+'</span></div>'+
      '<p><strong>'+esc(num(row.unique_starts))+'</strong> уникальных стартов по ссылке · '+
      (row.budget_uah===null?'без планового бюджета':esc(num(row.budget_uah))+' грн/день по плану')+'</p>'+
      '<p>Нажали кнопку создания: <b>'+num(row.unique_create_clicks||0)+'</b> · с момента обновления</p>'+
      (['gift','video'].includes(row.product)?'<p>Дошли до оплаты: <b>'+num(row.approved_orders||0)+'</b> · Оплачено: <b>'+num(row.paid_orders||0)+'</b> · без тестовых и VIP</p>':'')+
      (instagramMenu?'<p>Подтверждено: <b>'+num(row.approved_orders||0)+'</b> · С оплатой: <b>'+num(row.paid_orders||0)+'</b> · за всё время</p>':'')+
      binding+
      (row.audience?'<p>Кому: '+esc(row.audience)+'</p>':'')+
      (row.note?'<p class="ad-note">'+esc(row.note)+'</p>':'')+
      (row.link?'<label class="ad-link-label">Ссылка в Telegram<input readonly value="'+esc(row.link)+
        '" data-ad-link aria-label="Ссылка в Telegram"></label>':'')+
      (!row.archived?'<div class="actions">'+(row.link?'<button class="secondary" type="button" data-action="ad-copy">Скопировать ссылку</button>':'')+
        '<button class="secondary" type="button" data-action="ad-edit" data-code="'+esc(row.code)+'">Редактировать</button>'+
        '<button class="secondary" type="button" data-action="ad-archive" data-code="'+esc(row.code)+'">В архив</button></div>':'')+'</article>';
  }
  const igPlacements={feed:'Лента',stream:'Лента',story:'Stories',reels:'Reels',explore:'Интересное',explore_home:'Главная «Интересное»',profile_feed:'Лента профиля',profile_reels:'Reels в профиле',search:'Поиск'};
  function instagramReport(report,linked){
    if(!report||report.scope!=='instagram')return '<p class="sub">Отчёта Instagram ещё нет. Подключи кабинет и нажми «Проверить и синхронизировать».</p>';
    const money=value=>esc(num(value))+' '+esc(report.currency);
    const ads=report.ads||[];
    const cells=(row)=>'<td>'+money(row.spend)+'</td><td>'+num(row.impressions)+'</td><td>'+num(row.link_clicks)+'</td>';
    return '<div class="cards">'+card('Расход в Instagram',money(report.spend),'Только данные Meta')+
      card('Показы',num(report.impressions),'Instagram')+card('Клики по ссылке',num(report.link_clicks),'По данным Meta')+'</div>'+
      '<p class="field-help">'+esc(report.account)+' · '+esc(report.since)+' — '+esc(report.until)+' · '+esc(report.timezone)+'</p>'+
      (report.truncated?'<p class="note warning">Отчёт неполный. Выбери более короткий период и обнови данные.</p>':'')+
      (ads.length?table(['Объявление и места','Расход','Показы','Клики по ссылке','Telegram · за всё время'],ads.slice(0,100).map(ad=>{
        const draft=linked.get(ad.id);
        const tg=draft?num(draft.unique_starts)+' стартов · '+num(draft.unique_create_clicks||0)+' нажали создание · '+num(draft.approved_orders)+' подтверждено · '+num(draft.paid_orders)+' с оплатой':'Не связано';
        return '<tr><td class="wrap"><b>'+esc(ad.name||ad.id)+'</b><small>'+esc(ad.campaign_name)+' / '+esc(ad.adset_name)+' · ID '+esc(ad.id)+'</small>'+
          '<details><summary>Разбивка по местам</summary>'+
          ad.placements.map(p=>'<small>'+esc(igPlacements[p.position]||p.position)+' · '+money(p.spend)+' · '+num(p.impressions)+' показов · '+num(p.link_clicks)+' кликов</small>').join('')+
          '</details></td>'+cells(ad)+'<td>'+esc(tg)+'</td></tr>';
      })):'<p>Meta не вернула показов в Instagram за этот период. Это не ошибка подключения.</p>')+
      (ads.length>100?'<p class="field-help">Показаны первые 100 объявлений по расходу. Итоги относятся ко всему загруженному отчёту.</p>':'');
  }
  function advertising(data){
    const drafts=data.drafts?.items||[];
    const meta=data.integrations.items.find(i=>i.provider==='meta');
    const ads=new Map((meta?.report?.ads||[]).map(ad=>[ad.id,ad]));
    const linked=new Map(drafts.filter(row=>row.meta_ad_id).map(row=>[row.meta_ad_id,row]));
    return heading('Instagram Ads: показы, расходы и заказы из Telegram в одном месте.')+
      '<section class="panel"><div class="panel-body"><h2>Отчёт по Instagram</h2>'+
      '<p class="sub">Meta считает показы и клики. Mini CRM считает старты и заказы по отдельной ссылке объявления.</p>'+
      '<div class="actions">'+period()+'<span class="sub">Период отчёта Meta</span>'+
      (meta?.enabled?'<button class="secondary" data-action="sync" data-provider="meta">Обновить отчёт</button>':'')+'</div>'+
      (meta?.last_error?'<p role="alert" class="note warning">'+esc(meta.last_error)+(meta.report?' Показан последний успешный отчёт.':'')+'</p>':'')+
      instagramReport(meta?.report,linked)+'</div></section>'+
      (data.integrationsError?'<p role="alert">Не удалось загрузить настройки кабинета.</p>':
        '<details class="panel ads-advanced" '+(!meta?.enabled?'open':'')+'><summary>Настройки подключения Instagram</summary>'+
        '<div class="panel-body"><p>Понадобятся ID рекламного кабинета Meta и токен с правом чтения. Не присылай токен в чат.</p>'+
        '<p><a href="https://adsmanager.facebook.com/" target="_blank" rel="noopener noreferrer">Открыть Ads Manager</a></p>'+
        advertisingReports(data.integrations,['meta'])+'</div></details>')+
      '<section class="panel"><div class="panel-body"><h2>Ссылка для объявления или сторис</h2>'+
      '<p class="sub">Одна ссылка на объявление. Свяжи её с ID объявления и добавь в него как адрес перехода.</p>'+
      (data.draftsError?'<p role="alert">Ссылки временно недоступны.</p>':adDraftForm())+
      '</div></section>'+
      '<section class="panel"><div class="panel-body"><h2>Черновики и ссылки</h2>'+
      (data.drafts&&!data.drafts.bot_ready?'<p role="status">Бот пока не сообщил имя. Ссылки появятся после подключения рабочего бота.</p>':'')+
      (!data.draftsError?'<div class="ad-draft-list">'+(drafts.length?drafts.map(row=>adDraftCard(row,ads.get(row.meta_ad_id))).join(''):'<p>Пока нет ссылок.</p>')+'</div>':'')+
      '<p class="field-help">Для меню учитывается последняя подходящая ссылка Instagram за 7 дней до подтверждения заказа. Оплата: WayForPay или Stars, без VIP. Одна ссылка, использованная в нескольких местах, не позволяет разделить заказы по этим местам.</p></div></section>'+
      (data.integrationsError?'':'<details class="panel ads-advanced" '+(state.adsAdvanced?'open':'')+'><summary>Дополнительно · Google Ads</summary>'+
        '<div class="panel-body">'+advertisingReports(data.integrations,['google_ads'])+'</div></details>');
  }
  function seasonalPeriod(row){
    if(!row.starts_on||!row.ends_on)return 'Без ограничения дат';
    const display=day=>row.repeat_yearly?day.slice(8,10)+'.'+day.slice(5,7):day.split('-').reverse().join('.');
    return display(row.starts_on)+' – '+display(row.ends_on)+(row.repeat_yearly?' · ежегодно':'');
  }
  function seasonalLookForm(row={}){
    const code=row.code||'';
    return `<form data-form="seasonal-look" class="panel-body">
      <h3>${esc(row.title_ru||'Новый тематический образ')}</h3>
      <div class="form-grid">
      <label>Код (s_ + латиница)<input name="code" pattern="s_[a-z0-9_]{1,20}" maxlength="22" required value="${esc(code)}" ${code?'readonly':''}></label>
      ${['ru','uk','en'].map(lang=>`<label>Название · ${lang.toUpperCase()}<input name="title_${lang}" required maxlength="48" value="${esc(row['title_'+lang]||'')}"></label>`).join('')}
      <label class="full">Описание образа для генерации (одежда, цвет, аксессуары, атмосфера)<textarea name="direction" required minlength="10" maxlength="230">${esc(row.direction||'')}</textarea></label>
      <label class="check"><input type="checkbox" name="national" ${row.national?'checked':''}> Использовать страну из анкеты клиента</label>
      <label class="check"><input type="checkbox" name="enabled" ${row.enabled?'checked':''}> Разрешить показ клиентам</label>
      <label>Дата начала<input type="date" name="starts_on" value="${esc(row.starts_on||'')}"></label>
      <label>Дата окончания<input type="date" name="ends_on" value="${esc(row.ends_on||'')}"></label>
      <label class="check full"><input type="checkbox" name="repeat_yearly" ${row.repeat_yearly?'checked':''}> Повторять ежегодно (день и месяц, включая переход через Новый год)</label>
      <p class="field-help full">Обе даты включительно, по Киеву. Оставьте обе пустыми для постоянной доступности. Выключенный образ скрыт независимо от дат.</p>
      </div><button type="submit" class="primary">${code?'Сохранить образ':'Добавить образ'}</button>
      </form>`;
  }
  function settings(data){
    const names={portmone:'Portmone',mono:'Monobank',smtp:'Email / SMTP',openai:'OpenAI',openai_costs:'OpenAI Costs',encryption:'Шифрование'};
    return heading('Доступ и состояние сервисов.')+
      `<div class="cards">${Object.entries(data.services).map(([key,ready])=>card(names[key]||key,ready?'✓':'—',ready?'Настроено':'Не настроено')).join('')}</div>
      <section class="panel"><div class="panel-head"><div><h2>VIP и доступ к CRM</h2><p>Имена в Telegram · регистр не важен</p></div></div>
      <div class="panel-body"><form data-form="vip"><label>Логины через запятую</label>
      <textarea name="names" ${!state.owner?'disabled':''}>${esc(data.vip.join(', '))}</textarea>
      ${state.owner?'<div class="form-footer"><button class="primary">Сохранить VIP</button></div>':''}
      </form></div></section>
      <section class="panel"><div class="panel-head"><div><h2>Personal Look · Лимиты генераций</h2><p>Дополнительные попытки на заказ, первые два портрета не учитываются</p></div></div>
      <div class="panel-body"><form data-form="portrait-limits"><div class="form-grid">
      <label>Обычный клиент<input type="number" min="0" max="100" step="1" required name="portrait_revision_standard" value="${esc(data.values.portrait_revision_standard)}" ${!state.owner?'disabled':''}></label>
      <label>VIP<input type="number" min="0" max="100" step="1" required name="portrait_revision_vip" value="${esc(data.values.portrait_revision_vip)}" ${!state.owner?'disabled':''}></label>
      </div><p>Администратор: ∞ Без ограничений</p>${state.owner?'<div class="form-footer"><button class="primary">Сохранить лимиты</button></div>':''}</form></div></section>`+
      (state.owner?`<section class="panel"><div class="panel-head"><div><h2>🎭 Сезонные образы</h2><p>12 основных образов доступны всегда. Тематические видны только при включении и в назначенный период. Уже выбранные образы в заказах не меняются.</p></div></div>
      ${(data.seasonal_looks||[]).map(row=>`<details class="panel"><summary>${esc(row.title_ru)} · ${row.available_now?'Доступен сейчас':row.enabled?'Вне периода':'Выключен'} · ${esc(seasonalPeriod(row))}</summary>${seasonalLookForm(row)}</details>`).join('')}
      <details class="panel"><summary>➕ Добавить тематический образ</summary>${seasonalLookForm()}</details></section>`:'')+
      (state.owner?`<section class="panel"><div class="panel-head"><div><h2>🔐 Доверенные устройства</h2><p>QR-сессии твоего Telegram-аккаунта. Потерянный компьютер можно отключить.</p></div></div><div class="panel-body">
      ${(data.trusted_devices||[]).length?(data.trusted_devices||[]).map(row=>`<div class="actions"><span>${esc(row.label)} · до ${esc(date(row.expires_at))}${row.current?' · это устройство':''}</span><button class="secondary small" data-action="revoke-device" data-id="${esc(row.id)}">Закрыть сессию</button></div>`).join(''):'<p>Нет активных QR-сессий.</p>'}
      <p class="field-help">Если компьютер недоступен, команда /crm_logout_all в личном чате с ботом закроет все твои QR-сессии.</p></div></section>`:'');
  }
  function audit(data){return heading('Кто и когда изменил настройки, расходы и доступ.')+`<section class="panel">${table(['Время','Пользователь','Действие','Детали'],data.items.map(row=>`<tr><td>${esc(new Date(row.date).toLocaleString('ru-RU'))}</td><td>${esc(row.actor)}</td><td>${esc(row.action)}</td><td class="details">${esc(JSON.stringify(row.details))}</td></tr>`))}${pager(data)}</section>`;}
  const storageBytes = value => value == null ? 'Нет данных' :
      value < 1024 ? num(value)+' Б' :
      value < 1048576 ? (value / 1024).toFixed(1) + ' КБ' :
      value < 1073741824 ? (value / 1048576).toFixed(1) + ' МБ' :
      (value / 1073741824).toFixed(2) + ' ГБ';
  const localSelection=new Map();
  const LOCAL_SELECTION_LIMIT=500;
  let allLocalMatches=false;
  let localScope='';
  const localFilterKey=()=>JSON.stringify([state.localStorageCategory||'all',state.localStorageSearch||'']);
  const localFileKey=f=>JSON.stringify([f.path,f.modified_at,f.bytes]);
  function clearLocalSelection(){
    localSelection.clear();
    allLocalMatches=false;
  }
  function localSelectionTotals(local){
    if(allLocalMatches && local?.status==='ok')return {count:local.total,bytes:local.matched_bytes};
    return {count:localSelection.size,bytes:[...localSelection.values()].reduce((sum,f)=>sum+Number(f.bytes||0),0)};
  }
  function syncLocalSelection(){
    const panel=document.querySelector('#storage-local-panel');
    if(!panel)return;
    const {count,bytes}=localSelectionTotals(state.data?.localFiles);
    const status=panel.querySelector('#storage-local-selection');
    const controls=[...panel.querySelectorAll('.storage-local-choice')];
    const all=panel.querySelector('#storage-local-select-page');
    const submit=panel.querySelector('#storage-local-preview');
    if(status)status.textContent=(allLocalMatches?'По фильтру: ':'Выбрано: ')+num(count)+' · '+storageBytes(bytes);
    if(submit)submit.disabled=!count || panel.getAttribute('aria-busy')==='true';
    for(const box of controls){
      const file=state.data?.localFiles?.items?.[Number(box.dataset.index)];
      box.disabled=allLocalMatches;
      box.checked=!!file&&(allLocalMatches||localSelection.has(file.path));
    }
    if(all){
      const checked=controls.filter(input=>input.checked).length;
      all.checked=checked>0&&checked===controls.length;
      all.indeterminate=checked>0&&checked<controls.length;
      all.disabled=allLocalMatches;
    }
  }
  function selectLocalFile(input, checked){
    const file=state.data?.localFiles?.items?.[Number(input.dataset.index)];
    if(!state.owner||!file||allLocalMatches)return false;
    if(checked){
      if(!localSelection.has(file.path)&&localSelection.size>=LOCAL_SELECTION_LIMIT)return false;
      localSelection.set(file.path,file);
    }else localSelection.delete(file.path);
    return true;
  }
  function localFileSection(data, showFiles){
    const local=data.localFiles;
    const groups=local?.groups||state.localStorageGroups||[];
    const typeLabel=Object.fromEntries(groups.map(group=>[group.id,group.label]));
    const selected=state.localStorageCategory||'all';
    const page=local?.page||1;
    const partial=local?.status==='partial';
    if(localFilterKey()!==localScope){
      clearLocalSelection();
      localScope=localFilterKey();
    }
    if(local?.groups)state.localStorageGroups=local.groups;
    if(partial || !local?.total)allLocalMatches=false;
    const groupCards=groups.map(g=>{
      const value='<span>'+esc(g.label)+'</span><strong>'+
        (partial?'≥ ':'')+storageBytes(g.bytes)+'</strong><small>Файлов: '+num(g.files)+'</small>';
      return showFiles?'<button class="storage-kpi storage-product-button" type="button" data-action="storage-local-product" data-category="'+
        esc(g.id)+'" aria-pressed="'+(selected===g.id)+'">'+value+'</button>':'<div class="storage-kpi">'+value+'</div>';
    }).join('');
    for(const f of local?.items||[]){
      if(localSelection.has(f.path)&&localFileKey(localSelection.get(f.path))!==localFileKey(f)){
        localSelection.delete(f.path);
      }
    }
    const canSelect=state.owner&&!!local?.items?.length;
    const items=(local?.items||[]).map((f,index)=>'<li class="storage-local-file">'+
      (canSelect?'<label class="storage-local-flag storage-plan-file"><input type="checkbox" class="storage-local-choice" data-index="'+
        index+'" '+(allLocalMatches||localSelection.has(f.path)?'checked ':'')+(allLocalMatches?'disabled':'')+'><strong>'+esc(f.path)+'</strong></label>':
        '<strong>'+esc(f.path)+'</strong>')+
      '<span>'+esc(typeLabel[f.category])+' · '+storageBytes(f.bytes)+' · '+esc(date(f.modified_at))+'</span>'+
      (f.archive_status==='restore_unverified'?'<small>Восстановление из архива не проверено · защищён</small>':'')+'</li>').join('');
    return '<section id="storage-local-panel" class="panel storage-panel storage-local-panel">'+
      '<div class="storage-section-head"><h2>▣ Food_Porn · файлы Railway</h2><span class="sub">Исходные фото и активные заказы защищены</span></div>'+
      '<p class="sub">Объём файлов этого сервиса, не ёмкость всего диска.</p>'+
      (showFiles?'<p class="sub">Галочки нужны для оценки объёма. Защищённые файлы не удаляются. Совпадение имени в Telegram или R2 не подтверждает восстановление.</p>':'')+
      (data.localFilesError?'<p role="alert">Локальные файлы пока недоступны.</p>':'')+
      (partial?'<p role="status">⚠ Сканирование неполное. Можно выбрать видимые файлы, но не весь фильтр.</p>':'')+
      (groups.length?'<div class="storage-kpis storage-local-kpis">'+groupCards+'</div>':'')+
      (!showFiles?'<button class="secondary" data-action="storage-bot" data-bot="food_porn">Посмотреть файлы Food_Porn</button>':
        '<form id="storage-local-form" class="storage-file-tools">'+
        '<label>Поиск по имени или № сета <input name="search" type="search" maxlength="100" value="'+
        esc(state.localStorageSearch||'')+'" placeholder="Например: 144"></label>'+
        '<label>Категория <select name="category"><option value="all">Все файлы</option>'+
        groups.map(g=>'<option value="'+esc(g.id)+'" '+(selected===g.id?'selected':'')+'>'+esc(g.label)+'</option>').join('')+
        '</select></label><label>Сортировка <select name="sort"><option value="size">Крупные сначала</option>'+
        '<option value="date" '+(state.localStorageSort==='date'?'selected':'')+'>Новые сначала</option>'+
        '<option value="oldest" '+(state.localStorageSort==='oldest'?'selected':'')+'>Старые сначала</option></select></label>'+
        '<button type="submit" class="secondary">Показать</button></form>'+
        (canSelect?'<div class="storage-bulk-tools">'+
          '<label class="storage-local-flag"><input type="checkbox" id="storage-local-select-page"> Вся страница</label>'+
          (local.status==='ok'&&Number.isFinite(local.matched_bytes)?'<button type="button" class="secondary" data-action="storage-local-all">Все по фильтру · '+num(local.total)+'</button>':'')+
          '<span id="storage-local-selection" aria-live="polite">Выбрано: 0</span>'+
          '<button type="button" id="storage-local-preview" class="secondary" data-action="storage-local-preview" disabled>Проверить выбор</button>'+
          '<button type="button" class="secondary" data-action="storage-local-clear">Снять выбор</button></div>':'')+
        (!local?'':items?'<ul class="storage-local-files">'+items+'</ul>':'<p class="sub">Файлы не найдены.</p>')+
        (!local?'':'<div class="pagination"><span>Найдено: '+num(local.total)+' · страница '+num(page)+'</span><div class="actions">'+
        '<button class="secondary" data-action="storage-local-page" data-page="'+(page-1)+'" '+(page<=1?'disabled':'')+'>←</button>'+
        '<button class="secondary" data-action="storage-local-page" data-page="'+(page+1)+'" '+(page*local.limit>=local.total?'disabled':'')+'>→</button>'+
        '</div></div>'))+'</section>';
  }
  function storage(data){
    const bytes=storageBytes;
    const cloud = data.cloud || {};
    const providers = cloud.providers || [];
    const bots = [...new Map([
      {id:'food_porn',label:'Food_Porn'}, {id:'little_legend',label:'Little Legend'},
      ...(cloud.bots||[]).filter(b=>!['food_porn','little_legend'].includes(b.id)),
    ].map(b=>[b.id,b])).values()];
    const selected = state.storageBot || 'all';
    const scoped = providers.filter(p=>selected==='all'||p.bot_id===selected);
    const isComplete = !data.cloud_error && scoped.length>0;
    const status = p=>p.status==='ok'?'✓ Подключено':p.status==='partial'?'⚠ Частично':'⛔ Недоступно';
    const tabs = '<nav aria-label="Выбор бота" class="storage-tabs">'+
      '<button class="'+(selected==='all'?'primary':'secondary')+'" data-action="storage-bot" data-bot="all">◈ Все боты</button>'+
      bots.map(b=>'<button class="'+(selected===b.id?'primary':'secondary')+'" data-action="storage-bot" data-bot="'+esc(b.id)+'">'+esc(b.label)+'</button>').join('')+'</nav>';
    const total = scoped.reduce((n,p)=>n+(p.usage_duplicate?0:p.used_bytes||0),0);
    const totalFiles = scoped.reduce((n,p)=>n+(p.usage_duplicate?0:p.object_count||0),0);
    const complete = isComplete && scoped.every(p=>p.status==='ok' && !p.truncated);
    const stats = [
      ['☁ Облако',complete?bytes(total):'Нет данных','Объекты в выбранных подключениях'],
      ['▤ Файлы',complete?num(totalFiles):'Нет данных','В облачных подключениях'],
      ['▤ Food_Porn на диске',selected==='all'||selected==='food_porn'?
        (data.localFiles?.status==='partial'?'≥ ':'')+bytes(data.localFiles?.used_bytes):'—',
        'Учтённые файлы, не весь диск'],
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
      (p.usage_duplicate?'<p>Общий префикс: в итогах посчитан один раз.</p>':'')+
      '</details></td></tr>').join('');
    const table = '<section class="panel storage-panel"><div class="storage-section-head"><h2>⇄ Облачные подключения</h2>'+
      '<span class="sub">'+num(scoped.length)+' подключений</span></div>'+
      '<div class="storage-table-wrap"><table class="storage-table"><thead><tr>'+
      '<th>Бот</th><th>Провайдер</th><th>Бакет / каталог</th><th>Состояние</th>'+
      '<th>Файлов</th><th>Занято</th><th></th></tr></thead><tbody>'+
      (connectionRows||'<tr><td colspan="7">Подключения отсутствуют</td></tr>')+
      '</tbody></table></div></section>';
    const usage = bots.filter(b=>selected==='all'||b.id===selected).map(b=>{
      const remote=(cloud.bot_usage||[]).find(row=>row.bot_id===b.id);
      return {...b,connected:!!remote,used_bytes:remote?.used_bytes};
    });
    const validUsage = usage.filter(b=>b.used_bytes!=null&&b.used_bytes>0);
    const max = Math.max(1,...validUsage.map(b=>b.used_bytes));
    const chart = '<section class="panel storage-panel"><h2>▥ Облачные файлы по ботам</h2>'+
      (!usage.length?'<p class="sub">Нет подключённых ботов.</p>':
      usage.map(b=>'<div class="storage-bar-row"><div><strong>'+esc(b.label)+'</strong>'+
        '<span>'+(b.connected?bytes(b.used_bytes):data.cloud_error?'Недоступно':'Нет облачного подключения')+'</span></div>'+
        '<div class="storage-track"><div class="storage-fill" style="width:'+
        (b.used_bytes==null?0:Math.max(0,Math.min(100,b.used_bytes/max*100))).toFixed(1)+'%"></div></div></div>').join(''))+
      '<p class="sub">Показан объём объектов в зарегистрированных префиксах, не полная ёмкость бакетов.</p></section>';
    const books = selected==='little_legend'?(cloud.books||[]):[];
    const remoteFiles=selected==='all'||selected==='little_legend'?[]:scoped.flatMap(p=>
      (p.objects||[]).map(f=>({...f,provider:p.provider})));
    const genericCloudSection = !remoteFiles.length?'':'<section class="panel storage-panel storage-local-panel">'+
      '<h2>☁ Файлы в выбранных подключениях</h2><p class="sub">Показаны до 50 объектов. Просмотр без удаления.</p>'+
      '<ul class="storage-local-files">'+remoteFiles.slice(0,50).map(f=>'<li class="storage-local-file">'+
      '<strong>'+esc(f.key)+'</strong><span>'+esc(f.provider)+' · '+bytes(f.bytes)+' · '+esc(date(f.created_at))+
      '</span></li>').join('')+'</ul></section>';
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
      selected!=='little_legend'?'Реестр облачных заказов этого бота ещё не подключён.':
      cloud.book_index_status==='error'?'⚠ Neon недоступен: список заказов не загружен.':
      !complete?'⚠ Инвентаризация неполная. Список файлов может быть неполным.':
      !books.length?'Файлов, связанных с книгами, пока нет.':'';
    const bookSection = selected==='food_porn'?'':'<section class="panel storage-panel"><div class="storage-section-head"><h2>▤ Заказы и файлы</h2>'+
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
    const editorConnectionRows = (data.connectionList||[]).map((c,i)=>
      '<tr><td>'+esc(c.bot_id)+'</td><td>'+esc(c.name)+'</td>'+
      '<td>'+esc(c.prefix)+'</td><td><button class="secondary" data-action="storage-remove-connection" data-index="'+i+'">✕ Убрать</button></td></tr>').join('');
    const connectionEditor = '<details class="panel"><summary>⚙ Управление подключениями · Neon</summary>'+
      '<p class="sub">Добавляйте подключения по именам переменных Railway. Секретные ключи здесь вводить нельзя.</p>'+
      (data.connectionError?'<p role="alert">Не удалось загрузить настройки подключений.</p>':'')+
      '<div style="overflow-x:auto"><table><thead><tr><th>Бот</th><th>Подключение</th><th>Префикс</th><th></th></tr></thead><tbody>'+
      editorConnectionRows+'</tbody></table></div>'+
      '<form id="storage-connection-form"><div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:10px">'+
      [['bot_id','Код бота (food_porn)'],['name','Название подключения'],['prefix','Префикс (food-porn/)'],
      ['endpoint_env','ENV адреса S3'],['bucket_env','ENV бакета'],['region_env','ENV региона'],
      ['access_env','ENV ключа доступа'],['secret_env','ENV секретного ключа']].map(([key,label])=>
      '<label>'+esc(label)+'<input name="'+key+'" required autocomplete="off" placeholder="'+esc(label)+'"></label>').join('')+
      '</div><button type="submit">＋ Добавить подключение</button></form>'+
      '<p class="sub">Сохранение обновляет только реестр в Neon. Подключения Railway и Little Legend сохраняются.</p></details>';
    const policy = data.archive_auto;
    const automaticArchive = policy ? '<section class="panel storage-panel"><h2>Автоархив меню</h2>'+
      '<p class="sub">Копирует и проверяет печатный PDF в закрытом R2. Без отдельной настройки оригинал остаётся на Railway.</p>'+
      (policy.configured?'':'<p role="status">Архив R2 не подключён. Можно сохранить срок, но нельзя включить копирование.</p>')+
      '<form id="menu-archive-policy-form">'+
      '<label><input type="checkbox" name="enabled" '+(policy.enabled?'checked ':'')+
      (!policy.configured&&!policy.enabled?'disabled':'')+'> Копировать автоматически</label>'+
      '<label>Дней после завершения или последнего изменения заказа / PDF'+
      '<input type="number" name="days" min="1" max="365" step="1" required value="'+esc(policy.days)+'"></label>'+
      '<button type="submit">Сохранить настройки архива</button></form>'+
      '<small>Проверка каждые 15 минут.</small>'+
      (policy.enabled && policy.configured ? '<hr><h3>Освобождение места на Railway</h3>'+
        '<p class="sub">Только печатные PDF новых меню, созданных после включения. После проверки копии PDF остаётся доступен из R2. Рецепты, фото, коллажи, книги и записи заказов не удаляются.</p>'+
        '<form id="menu-archive-disk-release-form" data-release="'+(data.archive_disk_release?'off':'on')+'">'+
        (data.archive_disk_release?'<p>Освобождение места включено.</p>':
          '<label>Для включения введи ОСВОБОЖДАТЬ ДИСК<input name="confirmation" required autocomplete="off"></label>')+
        '<button type="submit" class="secondary">'+(data.archive_disk_release?'Выключить освобождение места':'Включить освобождение места')+
        '</button></form>' : '')+'</section>' : '';
    const scratch = data.scratch||{};
    const diskWarning = data.disk_warning;
    const diskWarningPanel = diskWarning ? '<section class="panel storage-panel"><h2>Оповещения о диске</h2>'+
      '<p class="sub">Одно сообщение в Telegram, когда заполнение превышает порог. Пока диск остаётся заполненным, уведомления не повторяются.</p>'+
      '<form id="disk-warning-form"><label><input type="checkbox" name="enabled" '+(diskWarning.enabled?'checked':'')+
      '> Уведомлять в Telegram</label><label>Порог заполнения, %'+
      '<input type="number" name="threshold" min="1" max="99" step="1" required value="'+esc(diskWarning.threshold_percent)+'"></label>'+
      '<button class="secondary" type="submit">Сохранить порог</button></form></section>' : '';
    const disk = '<details class="panel storage-panel"><summary>⚙ Локальный диск и очистка</summary>'+
      '<p>Свободно: '+bytes(data.free_bytes)+' · Проверено временных файлов: '+num(scratch.examined)+
      ' · Можно освободить: '+bytes(scratch.reclaimable_bytes)+'</p>'+
      '<button class="secondary" data-action="storage-cleanup" '+(!scratch.eligible?'disabled':'')+
      '>🧹 Очистить временные файлы</button></details>'+
      '<section class="panel storage-panel"><h2>Старые тестовые меню</h2>'+
      '<p class="sub">Только готовые файлы меню до смены базы. Заказы текущей базы, фото, коллажи и архив R2 не затрагиваются.</p>'+
      '<button class="secondary" data-action="storage-legacy-menu-preview">Проверить, сколько места можно освободить</button></section>';
    return heading('Контроль подключений, объёма и файлов по ботам.')+
      '<div class="storage-dashboard">'+tabs+metrics+
      (data.cloud_error?'<p role="alert">⚠ Не удалось получить инвентаризацию облака.</p>':'')+
      (selected==='all'||selected==='food_porn'?diskWarningPanel+automaticArchive+localFileSection(data,selected==='food_porn')+disk:'')+
      table+chart+genericCloudSection+reconcilePanel+bookSection+
      historySection+bucketSection+connectionEditor+'</div>';
  }
  function getLocalFiles(){
    return get('/storage/local?'+new URLSearchParams({
      page:state.localStoragePage||1, search:state.localStorageSearch||'',
      category:state.localStorageCategory||'all', sort:state.localStorageSort||'size',
    }));
  }
  let localRefresh=0;
  async function refreshLocalFiles(){
    const version=state.version, request=++localRefresh;
    const panel=document.querySelector('#storage-local-panel');
    if(!panel)return;
    panel.setAttribute('aria-busy','true');
    try{
      const localFiles=await getLocalFiles();
      if(request!==localRefresh||version!==state.version||!panel.isConnected)return;
      state.localStorageGroups=localFiles.groups;
      state.data={...state.data,localFiles,localFilesError:false};
      panel.outerHTML=localFileSection(state.data,true);
    }catch(error){
      if(request===localRefresh&&version===state.version&&panel.isConnected){
        clearLocalSelection();
        state.data={...state.data,localFiles:null,localFilesError:true};
        panel.outerHTML=localFileSection(state.data,true);
        throw error;
      }
    }finally{if(request===localRefresh){panel.removeAttribute('aria-busy');syncLocalSelection();}}
  }
  function systemStatus(data){
    const notSet='—', yes=value=>value?'Да':'Нет';
    const val=value=>value===null||value===undefined||value===''?notSet:value;
    const time=value=>value?new Date(value).toLocaleString('ru-RU',{
      timeZone:'Europe/Kyiv',day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit'
    })+' · Киев':notSet;
    const on=value=>value?'Включено':'Выключено';
    const configured=value=>value?'Настроено':'Не настроено';
    const model=value=>value==='custom_model'?'Другая модель':val(value);
    const kv=(rows)=>'<dl class="system-kv">'+rows.map(([key,value])=>'<dt>'+esc(key)+
      '</dt><dd>'+esc(val(value))+'</dd>').join('')+'</dl>';
    const panel=(title,description,body)=>'<section class="panel system-panel"><h2>'+esc(title)+'</h2>'+
      '<p class="sub">'+esc(description)+'</p>'+body+'</section>';
    const size=value=>value===null||value===undefined?notSet:storageBytes(value);
    const disks=data.storage.filesystems||[];
    const roles={railway_volume:'Том Railway',project_storage:'Хранилище приложения',uploads:'Загрузки',
      generated:'Готовые файлы',cache:'Кэш',temporary:'Временные файлы'};
    const pressure={warning:'Внимание',high:'Мало места',critical:'Критически мало места'};
    const disksHtml=disks.map(fs=>{
      const p=fs.percent===null?null:Math.max(0,Math.min(100,Number(fs.percent)||0));
      return '<article class="system-disk"><div class="system-disk-head"><strong>'+
        esc(fs.roles.map(role=>roles[role]||role).join(' · '))+'</strong><span>'+
        esc(p===null?notSet:p+'%')+'</span></div>'+
        (p===null?'':'<progress class="system-capacity '+(fs.pressure?'pressure-'+esc(fs.pressure):'')+
          '" max="100" value="'+p+'" aria-label="Занято места"></progress>')+
        '<p>'+esc(size(fs.used_bytes))+' занято · '+esc(size(fs.free_bytes))+' свободно · '+esc(size(fs.total_bytes))+' всего</p>'+
        '<small>'+esc(fs.verified_railway_mount?'Проверенный том Railway':'Файловая система текущего контейнера')+
        (fs.pressure?' · '+esc(pressure[fs.pressure]):'')+'</small></article>';
    }).join('');
    const r=data.railway, db=data.database, res=data.resources, a=data.ai, cfg=data.configuration;
    const q=data.runtime.menu_pipeline, sv=data.service_config, w=data.runtime.registered_workers;
    const workerLabels={factory_storage_monitor:'Монитор диска',scheduled_delivery:'Отложенная доставка',
      openai_cost_sync:'Сверка затрат OpenAI',wayforpay_delivery:'Доставка WayForPay',video_retention:'Хранение видео'};
    const volume={verified:'Подключение подтверждено',unverified:'Объявлен, но точка монтирования не подтверждена',
      not_declared:'Не заявлен в окружении Railway'};
    const revisionText=db.applied_revisions===null?notSet:db.applied_revisions.join(', ')||'Нет';
    const expected=db.expected_revisions||[];
    const migrationState=db.applied_revisions===null||!expected.length?'Не удалось сверить':
      expected.length===db.applied_revisions.length&&expected.every(v=>db.applied_revisions.includes(v))?
        'Схема соответствует версии кода':'Версии схемы и кода различаются';
    const liveModels=(data.ai_activity||[]).map(row=>'<tr><td>'+esc(model(row.model))+
      '</td><td>'+esc(num(row.calls))+'</td><td>'+esc(time(row.last_seen_at))+'</td></tr>');
    return heading('Диагностика только для владельца. Обновление не запускает генерацию и не меняет настройки.')+
      '<p class="system-checked">Снимок: '+esc(time(data.checked_at))+'</p>'+
      '<div class="system-grid">'+
      panel('Диски и место','Одна строка на файловую систему. Пути на одном диске не суммируются.',
        disksHtml+(!disks.length?'<p role="status">Нет данных о файловых системах.</p>':'')+
        (data.storage.unavailable.length?'<p class="sub">Недоступны: '+
          esc(data.storage.unavailable.map(key=>roles[key]||key).join(', '))+'</p>':'')+
        '<button class="secondary" data-nav="storage">Файлы и облачные бакеты</button>')+
      panel('Railway и версия','Параметры этого сервиса, не всех сервисов проекта.',
        kv([['Платформа',r.available?'Railway':'Не определена'],['Проект',r.project],['Сервис',r.service],
          ['Окружение',r.environment],['Регион',r.region],['Коммит',r.commit],['Том',r.volume_name],
          ['Точка монтирования',r.mount_path],['Состояние тома',volume[data.storage.volume_state]]]))+
      panel('ИИ: настройки и модели','Модели из настроек работающего приложения. Провайдер не опрашивается.',
        kv([['Изображения блюд и портретные сцены',model(a.models.menu_images)],
          ['Рецепты',model(a.models.recipes)],['Карта желаний',model(a.models.wish_collage)],
          ['Концепция подарка',model(a.models.gift_concept)],['Озвучка',model(a.models.voice)],
          ['Голос',a.settings.voice_name],['Размер фото меню',a.settings.menu_image_size],
          ['Качество фото меню',a.settings.menu_image_quality],['Качество коллажа',a.settings.collage_image_quality],
          ['Длительность видео',a.settings.video_seconds+' сек.']]))+
      panel('ИИ: фактические вызовы','За 24 часа в выборке до '+data.ai_sample_limit+' последних записей. Считаются успешные, это не полный биллинг.',
        data.ai_activity===null?'<p role="status">Журнал ИИ недоступен.</p>':
        !liveModels.length?'<p>Нет успешных записей в выборке за 24 часа.</p>':
        table(['Модель','Вызовы','Последний вызов'],liveModels))+
      panel('База и миграции','Проверка чтения, ничего не изменяет. Без реквизитов подключения.',
        kv([['Доступность',db.status==='connected'?'Ответила':'Нет ответа'],['Драйвер БД',db.dialect],
          ['Версия сервера',db.server_version],['Ответ БД',db.latency_ms===null?notSet:db.latency_ms+' мс'],
          ['Миграции базы',revisionText],['Миграции кода',expected.join(', ')||notSet],['Сверка',migrationState]]))+
      panel('Ресурсы процесса','Память и квоты контейнера; неизвестные значения показаны прочерком.',
        kv([['Python',res.python],['ОС / архитектура',[res.os,res.architecture].filter(Boolean).join(' / ')],
          ['Процесс в работе',Math.floor(res.process_uptime_s/60)+' мин.'],['Видимых CPU',res.visible_cpu_count],
          ['Квота CPU',res.cpu_quota_cores],['Память используется',size(res.memory_current_bytes)],
          ['Лимит памяти',size(res.memory_limit_bytes)],['FFmpeg найден',yes(res.ffmpeg_available)],
          ...Object.entries(res.packages||{})]))+
      panel('Очередь и процессы','Счётчики только текущего процесса, не общая очередь всех реплик.',
        kv([['Telegram инициализирован',yes(data.runtime.bot_initialized)],
          ['Меню в очереди',q?.waiting],['Меню в работе',q?.active],
          ['Воркеры меню',q?q.workers_running+' из '+q.workers_configured:notSet],
          ...Object.entries(workerLabels).map(([key,label])=>[label,w[key]?'Зарегистрирован':'Не запущен'])]))+
      panel('Интеграции','Проверяется наличие конфигурации, а не доступность внешнего API.',
        kv([['OpenAI',configured(sv.openai)],['Импорт затрат OpenAI',configured(sv.openai_cost_import)],
          ['Telegram',configured(sv.telegram_bot)],['WayForPay',configured(sv.wayforpay)],
          ['WayForPay: тестовый режим',on(sv.wayforpay_test_mode)],['Portmone',configured(sv.portmone)],
          ['Portmone: тестовый режим',on(sv.portmone_test_mode)],['Monobank',configured(sv.monobank)],
          ['Оплата меню в Stars',configured(sv.telegram_stars_menu)],['Spoonacular',configured(sv.spoonacular)],
          ['SMTP',configured(sv.smtp)]]))+
      panel('Параметры генерации','Активные параметры процесса. Ключи, токены и пароли не передаются.',
        kv([['Окружение приложения',cfg.app_environment],['Уровень журналов',cfg.log_level],
          ['Лимит загрузки',cfg.max_upload_mb+' МБ'],['Параллельность',cfg.image_concurrency],
          ['Число повторов генерации',cfg.image_retries],['Пауза по лимиту OpenAI',cfg.quota_cooldown_s+' сек.'],
          ['Кэш изображений',on(cfg.image_cache)],['Тестовые изображения',on(cfg.mock_images)],
          ['Детское меню',on(cfg.kids_menu)],['Портретная студия',on(cfg.portrait_studio)],
          ['Интервал импорта затрат',cfg.openai_cost_sync_minutes===null?notSet:cfg.openai_cost_sync_minutes+' мин.']]))+
      '</div>';
  }
  async function render(){
    document.body.classList.toggle('crm-finance',state.tab==='finance');
    const version=++state.version;content.innerHTML='<div class="loading">Загружаем данные…</div>';
    document.querySelector('#crumb').textContent=titles[state.tab];document.querySelectorAll('[data-nav]').forEach(el=>el.classList.toggle('active',el.dataset.nav===state.tab));
    const query=new URLSearchParams({days:state.days,page:state.page,search:state.search,product:state.product,payment:state.payment});
    try{
      let data;
      if(state.tab==='finance')data=await Promise.all([get('/dashboard?days='+state.days),get('/expenses?days='+state.days+'&page='+state.page),get('/ledger'),get('/finance/calendar?period='+state.financePeriod+'&year='+state.financeYear+'&index='+state.financeIndex),get('/openai-balance').catch(()=>null),get('/finance/profitability?year='+state.financeYear).catch(()=>null),get('/finance/budget?year='+state.financeYear).catch(()=>null),get('/finance/scenarios').catch(()=>null),get('/finance/lifetime').catch(()=>null),get('/finance/tax?year='+state.financeYear).catch(()=>null)]);
      else if(state.tab==='ads'){
        const [drafts,integrations]=await Promise.allSettled([get('/ads/drafts'),get('/integrations')]);
        data={drafts:drafts.status==='fulfilled'?drafts.value:null,draftsError:drafts.status==='rejected',
          integrations:integrations.status==='fulfilled'?integrations.value:{items:[]},integrationsError:integrations.status==='rejected'};
      }
      else if(state.tab==='storage'){const [local,cloud,connections,checks,reconciliation,localFiles]=await Promise.allSettled([get('/storage'),get('/storage/r2'),get('/storage/connections'),get('/storage/r2/preflight/history'),get('/storage/r2/reconcile'),getLocalFiles()]);if(local.status!=='fulfilled')throw local.reason;data={...local.value,localFiles:localFiles.status==='fulfilled'?localFiles.value:null,localFilesError:localFiles.status==='rejected',cloud:cloud.status==='fulfilled'?cloud.value:{providers:[],total_used_bytes:0},cloud_error:cloud.status==='rejected'?cloud.reason.message:'',connectionList:connections.status==='fulfilled'?connections.value.connections:[],connectionError:connections.status==='rejected',preflightHistory:checks.status==='fulfilled'?checks.value.items:[],historyError:checks.status==='rejected',reconciliation:reconciliation.status==='fulfilled'?reconciliation.value:null,reconciliationError:reconciliation.status==='rejected'};}
      else if(state.tab==='legend'){const [delivery,production,retention]=await Promise.all([get('/little-legend/delivery-queue'),get('/little-legend/paid-production?limit=100'),get('/little-legend/retention-operations?limit=20')]);data={...delivery,production,retention};}
      else if(state.tab==='system')data=await get('/system');
      else if(state.tab==='recovery')data=await get('/order-recovery?queue='+state.recovery+'&page='+state.page);
      else if(state.tab==='products')data=await get('/product-catalog');
      else if(state.tab==='dashboard'){const [overview,calendar,productScope,productMetrics,legendProduction]=await Promise.allSettled([get('/dashboard?days='+state.days),get('/finance/calendar?period=month&year='+now.getFullYear()+'&index='+(now.getMonth()+1)),get('/product-scope'),get('/product-metrics?days='+state.days),get('/little-legend/paid-production?limit=100')]);if(overview.status!=='fulfilled')throw overview.reason;if(calendar.status!=='fulfilled')throw calendar.reason;data={...overview.value,calendar:calendar.value,productScope:productScope.status==='fulfilled'?productScope.value:null,productMetrics:productMetrics.status==='fulfilled'?productMetrics.value:null,legendProduction:legendProduction.status==='fulfilled'?legendProduction.value:null};}
      else data=await get('/'+(state.tab==='audit'?'audit':state.tab)+'?'+query);
      if(version!==state.version)return;state.data=data;content.innerHTML=({dashboard,customers,orders,recovery:orderRecovery,finance,products,ads:advertising,storage,system:systemStatus,settings,audit,legend}[state.tab])(data);
      if(state.tab==='storage')syncLocalSelection();
    }catch(error){if(version!==state.version)return;content.innerHTML=`<div class="auth-screen"><p class="eyebrow">FOOD_PORN / ДОСТУП</p><h1>Рабочее пространство недоступно</h1><p>${esc(error.message)}</p><a class="button primary" href="/crm/login">🔐 Войти через Telegram QR</a> <a class="button secondary" href="/admin/login">Пароль</a><button class="secondary" data-action="refresh" style="margin-left:10px">Повторить</button></div>`;}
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
    return heading('Производство оплаченных книг, готовые PDF и контроль доставки. Без повторных отправок.')+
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
    if(state.tab==='ads')state.adsAdvanced=!!content.querySelector('.ads-advanced')?.open;
    try{
      if(action==='logout'){await write('/auth/logout','POST',{});location.replace('/crm/login');return;}
      if(action==='revoke-device'){
        if(!confirm('Закрыть сессию на этом устройстве?'))return;
        const result=await write('/auth/devices/'+encodeURIComponent(el.dataset.id)+'/revoke','POST',{});
        if(result.current){location.replace('/crm/login');return;}
        toast('Сессия закрыта');await render();return;
      }
      if(action==='refresh'){await render();return;}
      if(action==='recovery-filter' && ['payments','menu'].includes(el.dataset.key)){
        state.recovery=el.dataset.key;state.page=1;await render();return;
      }
      if(action==='menu-order-details'){
        const details=await get('/orders/menu/'+encodeURIComponent(el.dataset.id));
        showDialog(menuOrderDetails(details));return;
      }
      if(action==='menu-order-archive-pdf'){
        if(!state.owner)return;
        const menuId=Number(el.dataset.id);
        if(!Number.isSafeInteger(menuId)||menuId<1)return;
        el.disabled=true;
        const response=await request('/orders/menu/'+menuId+'/archive/pdf',{},true);
        const url=URL.createObjectURL(await response.blob());
        const link=document.createElement('a');link.href=url;
        link.download='food_porn_menu_'+menuId+'_R2.pdf';link.click();
        setTimeout(()=>URL.revokeObjectURL(url),5000);
        toast('PDF прочитан из R2. Оригинал не изменён.');return;
      }
      if(action==='menu-order-archive'){
        if(!state.owner)return;
        const menuId=Number(el.dataset.id);
        if(!Number.isSafeInteger(menuId)||menuId<1)return;
        showDialog('<h2>Копия печатного PDF сета #'+num(menuId)+'</h2>'+
          '<p>Один готовый PDF будет скопирован в закрытый архив заказов R2 и проверен скачиванием. Локальный файл останется на месте.</p>'+
          '<form data-form="menu-order-archive" data-id="'+esc(menuId)+'">'+
          '<label>Введите АРХИВИРОВАТЬ <input name="confirmation" required pattern="АРХИВИРОВАТЬ" autocomplete="off"></label>'+
          '<button class="primary" type="submit">Скопировать и проверить</button></form>');return;
      }
      if(action==='menu-order-retry'||action==='menu-order-resend'){
        const retry=action==='menu-order-retry';
        const id=encodeURIComponent(el.dataset.id);
        const confirmText=retry
          ?'Продолжить сборку этого сета? Готовые материалы используются повторно. Недостающие могут потребовать расхода ИИ.'
          :'Отправить сохранённые PDF в личный Telegram клиента? Если предыдущая отправка не подтверждена, сначала проверьте её.';
        if(el.disabled||!window.confirm(confirmText))return;
        el.disabled=true;
        try{
          const result=await write('/orders/menu/'+id+'/action','POST',{
            action:retry?'retry':'resend',confirmation:retry?'ПОВТОРИТЬ':'ОТПРАВИТЬ',
          });
          toast(result.result==='queued'?'Сет в очереди':result.result==='sent'?'Оба PDF отправлены':'PDF отправлены, журнал ещё не подтверждён');
          const body=document.querySelector('#dialog-body');
          if(document.querySelector('#dialog').open)body.innerHTML=menuOrderDetails(await get('/orders/menu/'+id));
          if(state.tab==='recovery')await render();
        }catch(error){
          toast(error.message,true);
          const body=document.querySelector('#dialog-body');
          if(document.querySelector('#dialog').open){
            try{body.innerHTML=menuOrderDetails(await get('/orders/menu/'+id));}catch{}
          }
        }
        return;
      }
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
      if(action==='storage-local-page'){
        state.localStoragePage=Number(el.dataset.page);
        await refreshLocalFiles();return;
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
      if(action==='storage-local-product'){
        if(!['menu','gift','shared'].includes(el.dataset.category))return;
        state.localStorageCategory=el.getAttribute('aria-pressed')==='true'?'all':el.dataset.category;
        state.localStorageSearch='';
        state.localStoragePage=1;
        clearLocalSelection();
        syncLocalSelection();
        await refreshLocalFiles();return;
      }
      if(action==='storage-local-clear'){
        clearLocalSelection();
        syncLocalSelection();return;
      }
      if(action==='storage-local-all'){
        const local=state.data?.localFiles;
        if(!state.owner||local?.status!=='ok'||!local.total||!Number.isFinite(local.matched_bytes)||document.querySelector('#storage-local-panel')?.getAttribute('aria-busy')==='true')return;
        localSelection.clear();
        allLocalMatches=true;
        syncLocalSelection();return;
      }
      if(action==='storage-local-preview'){
        const local=state.data?.localFiles;
        const {count,bytes}=localSelectionTotals(local);
        if(!state.owner||!count||document.querySelector('#storage-local-panel')?.getAttribute('aria-busy')==='true')return;
        const files=(allLocalMatches?(local?.items||[]):[...localSelection.values()]).slice(0,30);
        showDialog('<h2>Проверка выбранных файлов</h2><p>Файлов: '+num(count)+' · '+storageBytes(bytes)+'</p>'+
          (allLocalMatches?'<p>Включены все страницы фильтра. Ниже только файлы текущей страницы.</p>':
            count>files.length?'<p>Ниже первые '+num(files.length)+' выбранных файлов.</p>':'')+
          '<ul class="storage-delete-preview">'+files.map(f=>'<li>'+esc(f.path)+' · '+storageBytes(f.bytes)+'</li>').join('')+
          '</ul><p>Это объём выборки, не обещание освободить место. Удаление файлов заказов в этом окне недоступно.</p>'+
          '<button type="button" class="secondary" data-action="close-dialog">Закрыть</button>');return;
      }
      if(action==='storage-legacy-menu-preview'){
        if(!state.owner)return;
        el.disabled=true;
        const plan=await get('/storage/legacy-menu-cleanup');
        if(!plan.total_files){toast('Старых файлов для очистки не найдено.');return;}
        showDialog('<h2>Очистка старых меню</h2>'+
          '<p>Всего: '+num(plan.total_files)+' файлов · '+storageBytes(plan.total_bytes)+'.</p>'+
          '<p>В этой партии: '+num(plan.batch_files)+' файлов · '+storageBytes(plan.batch_bytes)+
          '. Удаление с Railway необратимо. Записи заказов и архив R2 не меняются.</p>'+
          '<ul class="storage-delete-preview">'+plan.examples.map(path=>'<li>'+esc(path)+'</li>').join('')+'</ul>'+
          '<form data-form="storage-legacy-menu-cleanup" data-manifest="'+esc(plan.manifest)+'">'+
          '<label>Введи УДАЛИТЬ СТАРЫЕ ФАЙЛЫ<input required name="confirmation" autocomplete="off"></label>'+
          '<button type="submit">Удалить эту партию</button></form>');
        return;
      }
      if(action==='storage-cleanup'){if(!window.confirm('Удалить только временные файлы gift_scratch старше 24 часов?'))return;const result=await write('/storage/cleanup','POST',{});toast('Удалено временных файлов: '+result.deleted);await render();return;}
      if(action==='prev'||action==='next'){state.page+=action==='next'?1:-1;await render();return;}
      if(action==='close-dialog'){closeDialog();return;}
      if(action==='note'){const row=state.data.items.find(row=>String(row.telegram_id)===el.dataset.id);showDialog(`<h2>Заметка о клиенте</h2><p class="sub" style="margin-bottom:15px">Telegram ${esc(el.dataset.id)}</p><form data-form="note" data-id="${esc(el.dataset.id)}"><textarea name="note" maxlength="4000">${esc(row.note||'')}</textarea><div class="form-footer"><button class="primary">Сохранить заметку</button></div></form>`);return;}
      if(['tax-rate','tax-payment','tax-reverse'].includes(action)){openTaxDialog(action,el);return;}
      if(action==='finance-period'){
        const closed=el.dataset.closed==='1';
        showDialog('<h2>'+(closed?'Открыть':'Закрыть')+' отчётный месяц</h2><p>При закрытии сохраняется снимок P&L. Ручные расходы защищены от изменений.</p><form data-form="finance-period"><input type="hidden" name="year" value="'+state.financeYear+'"><input type="hidden" name="month" value="'+esc(el.dataset.month)+'"><input type="hidden" name="closed" value="'+(!closed)+'"><label>Причина</label><textarea name="reason" minlength="3" maxlength="500" required></textarea><button class="primary">Подтвердить</button></form>');return;
      }
      if(action==='finance-scenario'){
        const scenarios=await get('/finance/scenarios'), key=el.dataset.id;
        const x=scenarios[key]||{price:'',variable_cost:'0',fixed_cost:'0'};
        showDialog('<h2>Параметры безубыточности</h2><form data-form="finance-scenario"><input type="hidden" name="product" value="'+esc(key)+'"><div class="form-grid">'+[['price','Цена продажи'],['variable_cost','Переменные затраты на единицу'],['fixed_cost','Постоянные расходы за месяц']].map(([k,label])=>'<div><label>'+label+' · UAH</label><input name="'+k+'" type="number" min="'+(k==='price'?'0.01':'0')+'" max="10000000" step="0.01" required value="'+esc(x[k])+'"></div>').join('')+'</div><button class="primary">Сохранить сценарий</button></form>');return;
      }
      if(action==='finance-plan'){
        const [budget,categories]=await Promise.all([get('/finance/budget?year='+state.financeYear),get('/expense-categories')]);
        const p=budget.plans.find(x=>x.id===el.dataset.id)||{id:crypto.randomUUID(),name:'',category:'hosting',amount:'',currency:'UAH',start:today(),end:'',repeat:'monthly',active:true};
        const opts=(values,current)=>values.map(([v,n])=>'<option value="'+esc(v)+'" '+(v===current?'selected':'')+'>'+esc(n)+'</option>').join('');
        showDialog('<h2>Плановая статья</h2><form data-form="finance-plan"><input type="hidden" name="id" value="'+esc(p.id)+'"><div class="form-grid"><div><label>Название</label><input name="name" maxlength="120" required value="'+esc(p.name)+'"></div><div><label>Категория</label><select name="category">'+opts(categories.filter(x=>x.active||x.key===p.category).map(x=>[x.key,x.name]),p.category)+'</select></div><div><label>Сумма</label><input name="amount" type="number" min="0.01" max="10000000" step="0.01" required value="'+esc(p.amount)+'"></div><div><label>Валюта</label><select name="currency">'+opts(['UAH','USD','EUR'].map(x=>[x,x]),p.currency)+'</select></div><div><label>Начало</label><input name="start" type="date" required value="'+esc(p.start)+'"></div><div><label>Окончание (необязательно)</label><input name="end" type="date" value="'+esc(p.end||'')+'"></div><div><label>Повторение</label><select name="repeat">'+opts([['once','Разово'],['monthly','Ежемесячно'],['quarterly','Ежеквартально'],['yearly','Ежегодно']],p.repeat)+'</select></div></div><label><input name="active" type="checkbox" '+(p.active?'checked':'')+'> Активна</label><button class="primary">Сохранить план</button></form>');return;
      }
      if(action==='expense-categories'){
        const categories=await get('/expense-categories');
        showDialog('<h2>Категории расходов</h2><p>Коды сохраняются в исторических записях.</p>'+categories.map(c=>'<form data-form="expense-category"><input type="hidden" name="key" value="'+esc(c.key)+'"><div class="form-grid"><div><label>Код: '+esc(c.key)+'</label><input name="name" maxlength="100" required value="'+esc(c.name)+'"></div><div><label>Родительская категория</label><select name="parent"><option value="">—</option>'+categories.filter(x=>x.key!==c.key&&!x.parent).map(x=>'<option value="'+esc(x.key)+'" '+(x.key===c.parent?'selected':'')+'>'+esc(x.name)+'</option>').join('')+'</select></div></div><label><input type="checkbox" name="active" '+(c.active?'checked':'')+'> Активна</label><button type="submit" class="secondary">Сохранить</button></form>').join('<hr>')+'<hr><h3>Новая категория</h3><form data-form="expense-category"><div class="form-grid"><div><label>Код (латиница)</label><input name="key" pattern="[a-z0-9_]+" maxlength="30" required></div><div><label>Название</label><input name="name" maxlength="100" required></div></div><label>Родительская категория</label><select name="parent"><option value="">—</option>'+categories.filter(x=>!x.parent).map(x=>'<option value="'+esc(x.key)+'">'+esc(x.name)+'</option>').join('')+'</select><label><input name="active" type="checkbox" checked> Активна</label><button class="primary">Добавить</button></form>');return;
      }
      if(action==='expense'){
        const categories=await get('/expense-categories');
        showDialog('<h2>Новый расход</h2><form data-form="expense"><div class="form-grid"><div><label>Сумма</label><input name="amount" type="number" min="0.01" max="10000000" step="0.01" required></div><div><label>Валюта</label><select name="currency"><option>UAH</option><option>USD</option><option>EUR</option></select></div><div><label>Категория</label><select name="category">'+categories.filter(x=>x.active).map(x=>'<option value="'+esc(x.key)+'">'+esc((x.parent?((categories.find(c=>c.key===x.parent)?.name||x.parent)+' / '):'')+x.name)+'</option>').join('')+'</select></div><div><label>Дата расхода</label><input name="occurred_on" type="date" value="'+today()+'" max="'+today()+'" required></div><div><label>Продукт</label><select name="product"><option value="all">Общие расходы</option><option value="menu">Меню</option><option value="gift">Карта желаний</option><option value="little_legend">Little Legend</option></select></div><div><label>Распределение общих затрат</label><select name="allocation"><option value="none">Не распределять</option><option value="revenue">По выручке</option><option value="orders">По денежным оплатам</option><option value="equal">Равными долями</option><option value="manual">Ручные доли</option></select></div><div class="full"><label>Ручные веса (только для ручного распределения)</label><div class="form-grid"><div><label>Меню</label><input type="number" min="0" step="0.01" name="weight_menu" value="0"></div><div><label>Карта желаний</label><input type="number" min="0" step="0.01" name="weight_gift" value="0"></div><div><label>Little Legend</label><input type="number" min="0" step="0.01" name="weight_little_legend" value="0"></div></div></div><div class="full"><label>Описание</label><textarea name="description" maxlength="500" required></textarea></div></div><p class="note">USD и EUR ведутся отдельно. Не дублируйте автоматические списания OpenAI ручными расходами.</p><button class="primary">Записать расход</button></form>');return;
      }
      if(action==='void'){showDialog(`<h2>Аннулировать расход</h2><p class="sub" style="margin-bottom:16px">Исходная запись сохранится в журнале. Это учётная корректировка, а не возврат платежа.</p><form data-form="void" data-id="${esc(el.dataset.id)}"><label>Причина</label><textarea name="reason" minlength="3" maxlength="500" required></textarea><div class="form-footer"><button class="primary">Аннулировать запись</button></div></form>`);return;}
      if(action==='openai-sync'){el.disabled=true;const data=await write('/openai-costs/sync?days='+Math.min(180,state.days),'POST',{});toast(`OpenAI: импортировано новых строк — ${num(data.imported)}`);await render();return;}
      if(action==='ad-copy'){
        const field=el.closest('.ad-draft-card')?.querySelector('[data-ad-link]');
        if(!field)return;
        try{await navigator.clipboard.writeText(field.value);toast('Ссылка скопирована');}
        catch{field.focus();field.select();toast('Ссылка выделена. Нажмите «Копировать».');}
        return;
      }
      if(action==='ad-edit'){
        const row=state.data?.drafts?.items.find(item=>item.code===el.dataset.code);
        if(row&&!row.archived)showDialog('<h2>Редактировать черновик</h2>'+adDraftForm(row));
        return;
      }
      if(action==='ad-archive'){
        if(!window.confirm('Убрать черновик в архив? Ссылка по-прежнему откроет бота, но новые старты не будут учитываться.'))return;
        await write('/ads/drafts/'+encodeURIComponent(el.dataset.code)+'/archive','POST',{});
        toast('Черновик в архиве');await render();return;
      }
      if(action==='sync'){el.disabled=true;const data=await write('/integrations/'+el.dataset.provider+'/sync?days='+state.days,'POST',{});toast(data.last_error||'Подключение проверено, отчёт загружен',!!data.last_error);await render();return;}
      if(action==='finance-export'){
        el.disabled=true;
        try{
          const response=await request('/finance/export?year='+state.financeYear,{},true);
          const url=URL.createObjectURL(await response.blob());
          const link=document.createElement('a');link.href=url;link.download='foodporn_finance_'+state.financeYear+'.xlsx';link.click();
          setTimeout(()=>URL.revokeObjectURL(url),5000);toast('Финансовый отчёт скачан');
        }finally{el.disabled=false;}
        return;
      }
      if(action==='export'){el.disabled=true;const query=new URLSearchParams({days:state.days,search:state.search,product:state.product,payment:state.payment});const response=await request('/export/'+el.dataset.kind+'?'+query,{},true);const blob=await response.blob();const url=URL.createObjectURL(blob);const link=document.createElement('a');link.href=url;link.download='foodporn_'+el.dataset.kind+'.csv';link.click();setTimeout(()=>URL.revokeObjectURL(url),5000);toast('Экспорт готов');}
    }catch(error){toast(error.message,true);}finally{el.disabled=false;}
  });
  document.addEventListener('change',event=>{
    const input=event.target;
    if(input.closest?.('#storage-local-panel')?.getAttribute('aria-busy')==='true'){syncLocalSelection();return;}
    if(input.id==='storage-local-select-page'){
      const checked=input.checked;
      for(const box of document.querySelectorAll('.storage-local-choice')){
        if(!selectLocalFile(box,checked)){toast('Для ручного выбора максимум '+LOCAL_SELECTION_LIMIT+' файлов. Используйте «Все по фильтру».',true);break;}
      }
    }else if(input.matches('.storage-local-choice')){
      if(!selectLocalFile(input,input.checked))toast('Для ручного выбора максимум '+LOCAL_SELECTION_LIMIT+' файлов.',true);
    }
    else return;
    syncLocalSelection();
  });
  document.addEventListener('change',async event=>{if(event.target.id==='finance-period'){state.financePeriod=event.target.value;state.financeIndex=1;}else if(event.target.id==='finance-year'){state.financeYear=Number(event.target.value);}else if(event.target.id==='finance-index'){state.financeIndex=Number(event.target.value);}else if(event.target.id==='period'){state.days=Number(event.target.value);if(state.tab==='ads')state.adsAdvanced=true;}else if(event.target.id==='product-filter')state.product=event.target.value;else if(event.target.id==='payment-filter')state.payment=event.target.value;else return;state.page=1;await render();});
  document.addEventListener('submit',async event=>{
    const form=event.target;if(!form.matches('form'))return;event.preventDefault();
    if(form.id==='search-form'){state.search=new FormData(form).get('search').trim();state.page=1;await render();return;}
    const data=Object.fromEntries(new FormData(form));const submit=form.querySelector('[type="submit"],button.primary');if(submit)submit.disabled=true;
    try{
      const type=form.dataset.form;
      if(form.id==='storage-local-form'){
        const before=localFilterKey();
        state.localStorageSearch=data.search.trim();
        state.localStorageCategory=data.category;
        if(before!==localFilterKey()){clearLocalSelection();syncLocalSelection();}
        state.localStorageSort=data.sort;
        state.localStoragePage=1;
        await refreshLocalFiles();return;
      }
      if(form.id==='disk-warning-form'){
        if(!state.owner)return;
        const threshold_percent=Number(data.threshold);
        if(!Number.isInteger(threshold_percent)||threshold_percent<1||threshold_percent>99)return;
        await write('/storage/disk-warning','PUT',{enabled:data.enabled==='on',threshold_percent});
        toast('Порог оповещения сохранён.');await render();return;
      }
      if(form.id==='menu-archive-disk-release-form'){
        if(!state.owner)return;
        const enabled=form.dataset.release==='on';
        if(enabled && (data.confirmation||'').trim().toUpperCase()!=='ОСВОБОЖДАТЬ ДИСК'){
          toast('Введи ОСВОБОЖДАТЬ ДИСК.',true);return;
        }
        await write('/storage/menu-archive-disk-release','PUT',{enabled,confirmation:enabled?'ОСВОБОЖДАТЬ ДИСК':null});
        toast(enabled?'Освобождение места включено для новых меню.':'Освобождение места выключено.');
        await render();return;
      }
      if(form.id==='menu-archive-policy-form'){
        if(!state.owner)return;
        const days=Number(data.days);
        if(!Number.isInteger(days)||days<1||days>365)return;
        await write('/storage/menu-archive-policy','PUT',{enabled:data.enabled==='on',days});
        toast('Настройки автоархива сохранены.');await render();return;
      }
      if(type==='menu-order-archive'){
        if(!state.owner)return;
        const menuId=Number(form.dataset.id);
        if(!Number.isSafeInteger(menuId)||menuId<1)return;
        const result=await write('/orders/menu/'+menuId+'/archive','POST',{confirmation:data.confirmation});
        closeDialog();
        toast('Копия проверена: '+storageBytes(result.bytes)+'. Оригинал сохранён.');
        return;
      }
      if(type==='storage-legacy-menu-cleanup'){
        if(!state.owner)return;
        if(data.confirmation.trim().toUpperCase()!=='УДАЛИТЬ СТАРЫЕ ФАЙЛЫ'){
          toast('Введи УДАЛИТЬ СТАРЫЕ ФАЙЛЫ.',true);return;
        }
        const result=await write('/storage/legacy-menu-cleanup','POST',{
          manifest:form.dataset.manifest,confirmation:'УДАЛИТЬ СТАРЫЕ ФАЙЛЫ',
        });
        closeDialog();
        toast('Удалено: '+num(result.deleted)+' · '+storageBytes(result.bytes)+
          (result.skipped?' · защищено при повторной проверке: '+num(result.skipped):''));
        await render();return;
      }
      if(form.id==='storage-connection-form'){
        const entries=[...(state.data?.connectionList||[]),data];
        await write('/storage/connections','PUT',{connections:entries});
        toast('Подключение сохранено');await render();return;
      }
      if(type==='ig-bind'){
        if(!window.confirm('Связать эту ссылку с объявлением '+data.ad_id+'? Позже изменить связь нельзя.'))return;
        await write('/ads/drafts/'+encodeURIComponent(form.dataset.code)+'/instagram','PUT',{ad_id:data.ad_id});
        toast('Связь сохранена. Теперь вставь ссылку в объявление.');await render();return;
      }
      if(type==='ad-draft'){
        const code=form.dataset.code;
        const draft={title:data.title,audience:data.audience,note:data.note,budget_uah:data.budget_uah===''?null:data.budget_uah};
        if(code)await write('/ads/drafts/'+encodeURIComponent(code),'PATCH',draft);
        else await write('/ads/drafts','POST',{...draft,product:data.product,channel:data.channel});
        closeDialog();toast(code?'Черновик обновлён':'Черновик сохранён. Ссылка в списке ниже.');
        await render();
        if(!code)content.querySelector('.ad-draft-list')?.scrollIntoView({block:'nearest'});
        return;
      }
      if(type==='integration')state.adsAdvanced=true;
      if(type==='product-catalog'){
        const rows={};
        for(const input of form.querySelectorAll('[data-original]')){
          const [kind,product,currency]=input.name.split(':');
          const value=input.value.trim();
          if(!value||value===input.dataset.original||(kind==='price'&&Number(value)===Number(input.dataset.original)&&input.dataset.original!==''))continue;
          const row=rows[product]??={};
          if(kind==='mode')row.visibility=value;
          else (row.prices??={})[currency]=value;
        }
        if(!Object.keys(rows).length){toast('Изменений нет');return;}
        await write('/product-catalog','PATCH',{rows});toast('Продукты и цены сохранены');await render();return;
      }
      if(['tax-rate','tax-payment','tax-reverse'].includes(type)){
        if(!state.owner)return;
        if(type==='tax-rate'){
          await write('/finance/tax/rate','PUT',{year:Number(data.year),month:Number(data.month),rate_pct:data.rate_pct===''?null:data.rate_pct});
        }else{
          form.dataset.requestId ||= crypto.randomUUID();
          if(type==='tax-payment')await write('/finance/tax/payments','POST',{...data,year:Number(data.year),month:Number(data.month),request_id:form.dataset.requestId});
          else await write('/finance/tax/payments/'+encodeURIComponent(form.dataset.id)+'/reverse','POST',{reason:data.reason,request_id:form.dataset.requestId});
        }
        state.taxHistoryOpen=type!=='tax-rate';
        closeDialog();toast('Сохранено');await render();
        document.getElementById('finance-tax')?.scrollIntoView({block:'start'});
        return;
      }
      if(type==='openai-balance'){await write('/openai-balance','PUT',data);toast('Контрольный остаток сохранён');await render();return;}
      if(type==='seasonal-look'){if(!state.owner)return;await write('/seasonal-looks','PUT',{...data,enabled:data.enabled==='on',national:data.national==='on',starts_on:data.starts_on||null,ends_on:data.ends_on||null,repeat_yearly:data.repeat_yearly==='on'});}
      else if(type==='portrait-limits')await write('/settings','PATCH',{values:data});
      else if(type==='vip')await write('/vip','PUT',{names:data.names.split(',').map(s=>s.trim()).filter(Boolean)});
      else if(type==='note')await write('/customers/'+form.dataset.id+'/note','PUT',{note:data.note});
      else if(type==='finance-period'){await write('/finance/period','PUT',{...data,year:Number(data.year),month:Number(data.month),closed:data.closed==='true'});}
      else if(type==='finance-scenario'){await write('/finance/scenarios','PUT',data);}
      else if(type==='finance-plan'){await write('/finance/plans','PUT',{...data,end:data.end||null,active:data.active==='on'});}
      else if(type==='expense-category'){await write('/expense-categories','PUT',{key:data.key,name:data.name,active:data.active==='on',parent:data.parent||null});}
      else if(type==='expense'){form.dataset.requestId ||= crypto.randomUUID();const {weight_menu,weight_gift,weight_little_legend,...expense}=data;await write('/expenses','POST',{...expense,weights:expense.allocation==='manual'?{menu:weight_menu||'0',gift:weight_gift||'0',little_legend:weight_little_legend||'0'}:{},request_id:form.dataset.requestId});}
      else if(type==='void')await write('/expenses/'+form.dataset.id+'/void','POST',{reason:data.reason});
      else if(type==='integration'){const provider=form.dataset.provider;const config={};const credentials={};for(const [key]of configFields[provider])config[key]=data[key]||'';for(const [key]of secretFields[provider])if(data[key])credentials[key]=data[key];await write('/integrations/'+provider,'PUT',{enabled:data.enabled==='on',config,credentials});}
      else return;
      closeDialog();toast('Сохранено');await render();
    }catch(error){toast(error.message,true);}finally{if(submit)submit.disabled=false;}
  });
  (async()=>{try{const info=await get('/session');state.csrf=info.csrf;state.owner=info.owner;const entry=location.hash.match(/^#recovery-(payments|menu)$/);if(state.owner&&entry){state.tab='recovery';state.recovery=entry[1];}if(!state.owner){document.querySelectorAll('[data-nav]').forEach(el=>{if(el.dataset.nav!=='dashboard')el.hidden=true;});}document.querySelector('#profile-name').textContent=info.name;document.querySelector('#logout-button').hidden=false;document.querySelector('.avatar').textContent=(info.name||'A').slice(0,1);await render();}catch(error){document.querySelector('#profile-name').textContent='Нет доступа';content.innerHTML=`<div class="auth-screen"><p class="eyebrow">FOOD_PORN / ДОСТУП</p><h1>Откройте CRM из бота</h1><p>${esc(error.message)}</p><a class="button primary" href="/crm/login">🔐 Войти через Telegram QR</a> <a class="button secondary" href="/admin/login">Пароль</a><p class="field-help" style="margin-top:18px">В боте: /start → Mini CRM. Кнопка доступна администраторам и настроенным VIP-пользователям.</p></div>`;}})();
})();
