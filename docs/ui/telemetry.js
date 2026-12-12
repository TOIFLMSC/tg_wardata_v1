// Демо-срез на конец 12 декабря 2026 года, часы по Москве.
// Синтетические наблюдения нужны для сравнения одного интервала на разных вкладках.
function telemetry(params) {
  const tabs = {flow:"Обработка", models:"Модели и токены", db:"База и ресурсы", search:"Поиск и Заря"}
  const tab = Object.hasOwn(tabs,params.get("tab")) ? params.get("tab") : "flow"
  const days = [1,7,30].includes(+params.get("days")) ? +params.get("days") : 1
  const hours = days===1 ? 1 : days===7 ? 6 : 24
  const count = days*24/hours
  const model = ["Все модели","Текст","Фото","Видео"]
  const filter = [1,2,3].includes(+params.get("model")) ? +params.get("model") : 0
  const clamp = i=>Math.min(count-1,Math.max(0,Math.round(i)))
  let focus = params.has("at") && Number.isFinite(+params.get("at")) ? clamp(+params.get("at")) : count-1
  const path = (key,period=days,kind=filter)=>"telemetry?tab="+key+"&days="+period+"&model="+kind+
    (period===days?"&at="+focus:"")
  const sum = (rows,key)=>rows.reduce((s,r)=>s+r[key],0)
  const pct = (values,p)=>values.slice().sort((a,b)=>a-b)[Math.ceil(values.length*p)-1]
  const end = Date.UTC(2026,11,13)
  const stamp = i=>new Date(end-(count-i)*hours*3600000).toISOString()
  const date = i=>stamp(i).slice(8,10)+"."+stamp(i).slice(5,7)
  const time = i=>stamp(i).slice(11,16)
  const label = i=>hours===24?date(i):date(i)+" · "+time(i)+"–"+(time(i+1)==="00:00"?"24:00":time(i+1))
  const backlog = t=>Math.round(10+5*Math.sin(t*.61)+([14,40,61,52,36,19,6,0][t-712]??0))
  function sample(t) {
    const peak = t>=712 && t<=715
    const load = 8+Math.round(30+13*Math.sin((t%24-8)*.26)+6*Math.cos(t*1.7)+9*Math.sin(t/30))
    const queue = backlog(t)
    // Остаток состоит из недавних поступлений в конце часа.
    const active = peak?9:4
    const received = Math.max(load+(peak?26:0),queue+active+2)
    const previousActive = t>=713 && t<=716 ? 9 : 4
    const done = received+backlog(t-1)+previousActive-queue-active
    const edits = Math.floor(received/6)
    const fallback = peak?4: t%4===0?1:0
    const calls = [Math.round(done*.7),Math.round(done*.4),Math.ceil(done*.17)]
    const services = calls.map((n,k)=>{
      const errors = k===2 && peak ? 3 : (t+k)%9===0?1:0
      const tries = n+errors
      const input = tries*([670,1800,4100][k]+t%7*31)
      const output = n*([110,205,340][k]+t%5*7)
      const price = (input*[.4,1,2][k]+output*[1.6,4,8][k])/1e6
      const latency = Array.from({length:tries},(_,j)=>
        [650,2150,4910][k]+(j*283+t*17)%671+(k===2&&peak?5800:0))
      return {tries,errors,input,output,price,latency}
    })
    const duration = Array.from({length:done},(_,j)=>Math.round(
      (1+queue*.16+[1,2,3,7,12][j%5]+(j%5===4&&peak?10:0)) *10)/10)
    // В начале часа завершается самый старый пост из остатка предыдущего часа.
    duration[0] = Math.max(duration[0],Math.round(backlog(t-1)*1.5)+5)
    // Пятый завершённый пост каждого часа — пример с видео и последовательными этапами.
    const steps = [0.6,Math.round(queue*1.6)/10,3.8,peak?17:7,1.6]
    const ram = 5+queue*.07+Math.sin(t)*.5
    return {received,done,edits,queue,fallback,services,duration,steps,
      waiting:Math.round(queue*1.5), active,
      cpu:Math.round(20+load*.6+queue*.4),ram,
      quota:2400-(719-t)*5/24,db:190-(719-t)*.013, pool:Math.round(5+load/8+queue/5),
      read:Math.round(6+queue*.4),write:Math.round(10+queue*.7),
      queries:Math.ceil(load*.8),briefs:Math.ceil(load/10),partial:peak?1:0,
      empty:Math.floor(load/9),search:Math.round(57+queue*2),hybrid:Math.round(290+queue*6),
      errors:t%10===0?1:0}
  }
  const rows = Array.from({length:count},(_,i)=>{
    const group = Array.from({length:hours},(_,j)=>sample(720-days*24+i*hours+j))
    const r = {...group.at(-1),label:label(i)}
    for (const key of ["received","done","edits","fallback","queries","briefs","partial","empty","errors"])
      r[key]=sum(group,key)
    const durations = group.flatMap(s=>s.duration)
    r.median = pct(durations,.5)
    r.slow = pct(durations,.95)
    r.services = group.flatMap(s=>s.services).filter((_,j)=>!filter||j%3===filter-1)
    for (const key of ["input","output","price","tries","errorsModel"])
      r[key]=sum(r.services,key==="errorsModel"?"errors":key)
    const latencies = r.services.flatMap(s=>s.latency)
    r.call50 = pct(latencies,.5)
    r.call95 = pct(latencies,.95)
    return r
  })
  // Разрыв означает отсутствие замера. В остальных группах в этот час данные есть.
  if(hours===1) rows[2].ram=null
  const metrics = {
    flow:[
      ["Путь публикации","постов",["received","Принято"],["done","Завершено"]],
      ["Очередь обработки","постов",["queue","В ожидании"],["active","В работе"]],
      ["Время на пост","с",["slow","p95"],["median","Медиана"]],
      ["События обработки","событий",["edits","Правки"],["fallback","Базовый разбор"]]
    ],
    models:[
      ["Вызовы моделей","запросов",["tries","Попытки"],["errorsModel","Ошибки"]],
      ["Расход токенов","токенов",["input","Вход"],["output","Выход"]],
      ["Время вызова","мс",["call95","p95"],["call50","Медиана"]],
      ["Расходы по тарифу","USD",["price","Оценка"]]
    ],
    db:[
      ["Размер PostgreSQL","ГБ",["db","База с индексами"]],
      ["Оперативная память","ГБ",["ram","Занято из 16 ГБ"]],
      ["Загрузка CPU","%",["cpu","Узел · 8 ядер"]],
      ["Пул соединений","шт.",["pool","Занято из 32"]],
      ["Дисковые операции","мс",["read","Чтение"],["write","Запись"]],
      ["Объём WarData","ГБ",["quota","Занято из 3 000 ГБ"]]
    ],
    search:[
      ["Время ответа поиска","мс",["hybrid","Гибридный"],["search","По тексту"]],
      ["Запросы к архиву","запросов",["queries","Всего"],["empty","Без совпадений"]],
      ["Выборки для Зари","выборок",["briefs","Всего"],["partial","Неполные"]],
      ["Ошибки поиска","ошибок",["errors","Ошибки API"]]
    ]
  }[tab]
  const total = key=>sum(rows,key)
  const units = (v,unit)=>v===null?"Нет замера":num(v)+" "+unit
  const heading = {
    flow:`Принято <b>${num(total("received"))}</b> · Завершено <b>${num(total("done"))}</b> · Только базовый разбор <b>${num(total("fallback"))}</b>`,
    models:`Вызовов <b>${num(total("tries"))}</b> · Токенов <b>${num(total("input")+total("output"))}</b> · Оценка <b>${num(total("price"))} USD</b>`,
    db:`К концу периода · PostgreSQL <b>190 ГБ</b> · WarData <b>2 400 из 3 000 ГБ</b> · ${link("storage","Прогноз места","")}`,
    search:`Запросов <b>${num(total("queries"))}</b> · Выборок Зари <b>${num(total("briefs"))}</b> · Неполных <b>${num(total("partial"))}</b>`
  }[tab]
  const x = i=>70+448*i/(count-1)
  function chart([title,unit,...series],index) {
    const values=rows.flatMap(r=>series.map(([key])=>r[key])).filter(v=>v!==null)
    const min=["db","quota"].includes(series[0][0])?Math.floor(Math.min(...values)):0
    const max=({ram:16,cpu:100,pool:32})[series[0][0]] || Math.max(...values,0.01)
    const y=v=>119-102*(v-min)/(max-min||1)
    const tick=v=>series[0][0]==="quota"?Math.round(v):v>=1e6?num(v/1e6)+"М":v>=1000?num(Math.round(v/100)/10)+"к":num(v)
    const lines=series.map(([key],j)=>{
      let path=""
      rows.forEach((r,i)=>{
        if(r[key]!==null) path+=(i&&rows[i-1][key]!==null?"L":"M")+x(i)+" "+y(r[key])
      })
      return `<path class="trace t${j}" d="${path}"/><circle class="t${j}" data-y="${rows.map(r=>r[key]===null?"":y(r[key])).join(",")}" r="5"/>`
    }).join("")
    const ticks=[0,1,2].map(j=>{
      const v=min+(max-min)*j/2
      return `<path d="M70 ${y(v)}H518" stroke="#cad3cb"/><text x="62" y="${y(v)+5}" text-anchor="end">${tick(v)}</text>`
    }).join("")
    const times=[0,Math.floor(count/3),Math.floor(count*2/3),count-1].map((i,j)=>
      `<text x="${x(i)}" y="142" text-anchor="${j===0?"start":j===3?"end":"middle"}">${hours===1?time(i):date(i)+(hours===6?" "+time(i):"")}</text>`).join("")
    return `<section class="plot">
      <div class="between"><h3>${title}</h3><small>${unit}</small></div>
      <div class="plot-values">${series.map(([key,name],j)=>`<span class="t${j}">${name} <b data-value="${key}"></b></span>`).join("")}</div>
      <svg viewBox="0 0 536 150" aria-hidden="true">${ticks}${times}${lines}
      <path class="pointer" d="M0 10V120"/>
      <rect data-plot="${index}" x="70" y="0" width="448" height="130" fill="transparent"/></svg>
    </section>`
  }
  const descriptions = {
    flow:"В завершённые входят и посты, принятые раньше. Время считается от приёма, включая ожидание. У 95% завершённых постов время не превышает p95. Базовый разбор включает случаи отказа моделей.",
    models:"Оценка по условным тарифам. Вход и выход учитываются отдельно по каждой попытке. Данные не отражают фактические цены провайдеров.",
    db:"Нагрузка узла и пул соединений на конец интервала. Дисковые задержки даны по последнему замеру. Пробел в линии памяти означает пропуск измерения.",
    search:"Задержка поиска — последний замер контрольного запроса. Неполные выборки показаны отдельно от запросов без совпадений."
  }
  main.innerHTML=`<section class="telemetry">
    <div class="between"><h1>Телеметрия</h1>
    <div class="period" aria-label="Период" role="group">${[1,7,30].map(n=>`<a data-period="${n}" href="#${path(tab,n)}" ${days===n?'aria-current="true"':""}>${n===1?"24 часа":n+" дней"}</a>`).join("")}</div></div>
    <div class="between metric-tabs">${Object.entries(tabs).map(([id,title])=>`<a data-tab="${id}" href="#${path(id)}" ${tab===id?'aria-current="page"':""}>${title}</a>`).join("")}
    <small>${days===1?"":date(0)+" — "}12.12.2026 · МСК · Шаг ${hours} ч</small></div>
    <div class="between totals"><p>${heading}</p><small>Демо · Замер 23:59 МСК${tab==="db"&&hours===1?" · Пропуск в 02:00":""}</small>${tab==="models"?choice("model-filter","Тип модели",model):""}</div>
    <div class="timeline"><label for="interval">Интервал <output id="slot"></output></label>
    <input id="interval" type="range" min="0" max="${count-1}" value="${focus}">
    <button id="peak">Пик очереди</button></div>
    <div class="plots">${metrics.map(chart).join("")}</div>
    <div class="note between" id="diagnosis"></div>
    <p class="meta">${descriptions[tab]}</p>
    ${tab==="flow"?'<details><summary>Как обрабатывался один пост с видео</summary><div id="post-example"></div></details>':""}
    <details><summary>Значения по интервалам</summary><div class="measurements"></div></details>
    </section>`
  if(tab==="models"){
    $("model-filter").selectedIndex=filter
    $("model-filter").onchange=e=>location.hash=path(tab,days,e.target.selectedIndex)
  }
  const table=main.querySelector(".measurements")
  table.innerHTML=rows.map((r,i)=>`<section><h3>${r.label}</h3>
    <dl>${metrics.map(([title,unit,...series])=>series.map(([key,name])=>
      `<dt>${title} · ${name}</dt><dd>${units(r[key],unit)}</dd>`).join("")).join("")}</dl></section>`).join("")
  function show(i){
    focus=clamp(i)
    const r=rows[focus]
    $("interval").value=focus
    $("interval").setAttribute("aria-valuetext",r.label)
    $("slot").textContent=r.label
    main.querySelector("[data-period][aria-current]").href="#"+path(tab)
    main.querySelectorAll("[data-tab]").forEach(a=>a.href="#"+path(a.dataset.tab))
    main.querySelectorAll("[data-value]").forEach(el=>{
      const v=r[el.dataset.value]
      el.textContent=v===null?"Нет замера":num(v)
    })
    main.querySelectorAll(".pointer").forEach(el=>el.setAttribute("transform","translate("+x(focus)+" 0)"))
    main.querySelectorAll("[data-y]").forEach(el=>{
      const height=el.dataset.y.split(",")[focus]
      el.setAttribute("visibility",height?"visible":"hidden")
      el.setAttribute("cx",x(focus))
      el.setAttribute("cy",height||0)
    })
    if(tab==="flow"){
      const names=["Запись и базовый поиск","Ожидание","Загрузка видео","Разбор моделью","Обновление индекса"]
      const seconds=r.steps.reduce((a,b)=>a+b,0)
      $("post-example").innerHTML=`<p>Пример из последнего часа интервала · ${r.label} · Всего <b>${num(seconds)} с</b></p>
        <small>Этапы этого поста выполнялись последовательно. Текст доступен после первого этапа.</small>
        ${r.steps.map((value,j)=>`<div class="phase"><span>${names[j]}</span>
          <div aria-hidden="true"><i style="width:${100*value/seconds}%"></i></div><b>${num(value)} с</b></div>`).join("")}`
    }
    const info={
      flow:`Самое долгое ожидание в очереди · ${r.waiting} с. Завершено постов · ${r.done}.`,
      models:`Вызовов · ${r.tries}. Ошибок · ${r.errorsModel}. Токенов на вызов · ${num((r.input+r.output)/r.tries)}.`,
      db:r.ram===null?"Нет замера оперативной памяти. Остальные показатели доступны.":`Свободно памяти на узле · ${num(16-r.ram)} ГБ. Доступно соединений · ${32-r.pool}.`,
      search:`Полных выборок · ${r.briefs-r.partial} из ${r.briefs}. Запросов без совпадений · ${r.empty}.`
    }
    $("diagnosis").innerHTML=`<span>${info[tab]}</span>${tab==="db"?link("storage","Хранилище →",""):tab==="search"?link("search","Поиск →",""):link("jobs","Очередь →","")}`
  }
  function choose(i){
    show(i)
    history.replaceState(null,"","#"+path(tab))
  }
  $("interval").oninput=e=>choose(+e.target.value)
  $("peak").onclick=()=>choose(rows.findIndex(r=>r.queue===Math.max(...rows.map(s=>s.queue))))
  main.querySelectorAll("[data-plot]").forEach(area=>{
    area.onclick=e=>{
      const box=area.getBoundingClientRect()
      choose((e.clientX-box.left)/box.width*(count-1))
    }
  })
  show(focus)
}
