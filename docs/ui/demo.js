// Сценарии макета. Все данные вымышлены, запись на диск и сетевые обращения отсутствуют.
const main = document.querySelector("main")
const $ = id => document.getElementById(id)
const num = n => new Intl.NumberFormat("ru-RU",{maximumFractionDigits:2}).format(n)
const link = (to,name,style="button") => `<a href="#${to}" class="${style}">${name}</a>`
const choice = (id,name,values) => `<label>${name}<select id="${id}">${values.map(x=>`<option>${x}</option>`).join("")}</select></label>`
const field = (id,label,val,min=0,max=1000000) => `<label>${label}<input type="number" id="${id}" min="${min}" max="${max}" step="any" value="${val}" required></label>`
const channels = ["Городская афиша","Северный архив","Музей у моря"]
const records = [
 [0,23,23,"11:12","Открытие выставки «Север»","23 мая 2025 года Анна Орлова открыла выставку «Север» в музее. В первом зале собрали путевые плакаты, фотографии побережья и дневники экспедиции.","Фото","Анна Орлова"],
 [1,23,22,"10:17","Первая экспозиция в новом зале","Вчера мы закончили развеску плакатов. Экспозиция рассказывает о первых поездках художников к Белому морю.","Текст",""],
 [2,23,23,"09:40","Как создавали афишу","Выставка «Север» открывается сегодня. В ролике художница Анна Орлова показывает эскизы с изображением маяка.","Видео","Анна Орлова"],
 [1,23,22,"08:05","Снимки старой пристани","На выставку привезли серию стеклянных негативов. Передача состоялась 22 мая.","Фото",""],
 [2,24,23,"12:04","Первый день в музее","Вчера открылась выставка «Север». Публикуем ещё один вариант афиши.","Фото",""],
 [0,22,22,"16:15","Разговор с куратором","Анна Орлова рассказала о подготовке выставки и работе с архивными снимками.","Текст","Анна Орлова"],
 [1,21,21,"14:40","Печать каталога","Вышел каталог выставки с репродукциями плакатов.","Текст",""],
 [2,25,25,"15:30","Экскурсия по залам","Кураторы провели экскурсию по выставке для студентов.","Текст",""]
]
function poster(alt=false){
return `<svg class="poster" viewBox="0 0 640 232" role="img" aria-label="Демонстрационная афиша Север. Маяк на скалистом берегу на фоне солнца">
<defs><pattern id="sea" width="70" height="9" patternUnits="userSpaceOnUse"><path d="M0 1h46m8 0h8M23 6h32" stroke="#90c4b8" stroke-width="1"/></pattern></defs>
<path fill="${alt?"#e8c396":"#f1deb2"}" d="M0 0h640v232H0z"/>
<circle cx="${alt?354:461}" cy="95" r="79" fill="#df572f"/>
<path fill="#71a7a3" d="M0 146L85 125l39 6 65-13 40 14 67-8 39-21 32 14 20-6 69 37H0"/>
<path fill="#23666a" d="M0 143h640v89H0z"/><path fill="url(#sea)" d="M0 146h640v86H0z"/>
<path fill="#153d43" d="M260 232l87-28 41-4 36-19 18-21 31-16 80-20 27-15 60-10v133Z"/>
<g fill="#12363d"><path fill="#ffefc9" d="M488 143l10-81h23l12 69z"/><path d="M508 142l4-77h10l12 70zM492 61h36v6h-36zm4-17 14-10 14 10zM509 24h2v13h-2zm-11 20h24v17h-24z"/><path fill="#fff1bc" d="M501 47h8v11h-8zm10 0h8v11h-8z"/><path d="M532 128v-19l15-10 16 9v17z"/></g>
<path d="M331 54q11-3 16 5 5-11 17-11m12-16q7 0 10 5 5-8 12-6" fill="none" stroke="#143d43" stroke-width="3"/>
<g fill="#153d43"><text x="26" y="83" font-family="Georgia" font-size="83" font-weight="bold">СЕВЕР</text><text x="32" y="112" font-family="Arial" font-size="16" letter-spacing="3">23 МАЯ — 17 ИЮНЯ</text></g></svg>`
}
function archive(params){
const sel=params.get("id"), isDetail=sel!==null
main.className="wrap"+(isDetail?" reading":"")
main.innerHTML=`<form id="lookup">
<div class="heading"><h1>Архив</h1><div class="search"><input id="query" aria-label="Поисковый запрос" type="search" placeholder="Имя, событие или фраза"><button class="primary">Найти</button></div></div>
<div class="filters">${choice("basis","Искать по дате",["Публикации","События"])}
${choice("period","Период",["Май 2025","Весь архив"])}
${choice("area","Где искать",["Во всех полях","В именах","В тексте"])}
${choice("source","Источник",["Все каналы",...channels])}</div></form>
<div id="results"></div>`
$("query").value=params.get("q")??"выставка"
for(const key of ["basis","area","source","period"]) $(key).selectedIndex=Number(params.get(key))||0
const day=Number(params.get("day")??23)
function path(d,id){
 const u=new URLSearchParams({q:$("query").value,day:d})
 for(const key of ["basis","area","source","period"]) u.set(key,$(key).selectedIndex)
 if(id!==undefined) u.set("id",id)
 return "search?"+u.toString()
}
$("lookup").onsubmit=e=>{e.preventDefault();location.hash=path($("period").selectedIndex?0:day)}
$("lookup").onchange=e=>{if(e.target.tagName==="SELECT")location.hash=path(e.target.id==="period"?0:day)}
const q=$("query").value.trim().toLowerCase(), mode=1+$("basis").selectedIndex
const found=records.map((r,i)=>({r,i})).filter(({r})=>{
 const s=$("source").selectedIndex,a=$("area").selectedIndex
 const str=(a===1?r[7]:a===2?r[5]:r.join(" ")).toLowerCase()
 return (!s||s===r[0]+1)&&(str.includes(q)||(a===0&&q==="выставка"&&/экспозиц|выставк/.test(str)))
})
const shown=found.filter(({r})=>!day||r[mode]===day).sort((a,b)=>b.r[1]-a.r[1])
const active=shown.find(x=>x.i===Number(sel))||shown[0]
const days=[20,21,22,23,24,25,26]
const nav=days.map(d=>{
 const count=found.filter(({r})=>r[mode]===d).length
 return `<button style="--h:${2+count*7}px" aria-label="${d} мая, записей ${count}" aria-pressed="${d===day}" data-day="${d}">${d}</button>`
}).join("")
$("results").innerHTML=`<div class="shelf ${isDetail&&active?"detail":""}"><section class="list">
<div class="between listhead"><h2>${day?day+" мая":$("period").value}</h2><b>Найдено · ${shown.length}</b></div>
<div class="between"><small>20–26 мая 2025 · Москва</small>${link(path(0),"Все дни","")}</div>
<div class="ruler">${nav}</div>
${shown.map(({r,i})=>`<a class="entry" href="#${path(day,i)}" ${active.i===i?'aria-current="true"':""}>
<div class="between"><b>${channels[r[0]]}</b><small>${day===r[1]?"":r[1]+" мая · "}${r[3]}</small></div>
<p>${r[5].split(". ").find(s=>s.toLowerCase().includes(q)||q==="выставка"&&/экспозиц|выставк/.test(s.toLowerCase()))?.replace(/\.$/,"").replace(/(выставк[уаие]|[Ээ]кспозиция)/g,m=>q==="выставка"?"<mark>"+m+"</mark>":m)??r[4]}.</p>
<small>${r[6]} · ${i===1&&q==="выставка"?"Синоним «экспозиция»":i===2?"Только подпись":r[4]}</small></a>`).join("")||`<p>В демо-наборе совпадений нет.</p><p>${link("search","Вернуть пример")}</p>`}
<small class="line">Восемь вымышленных записей. Попробуйте «Орлова» или «маяка».</small></section>
${active?detail(active,path(day)):""}</div>`
document.querySelectorAll("[data-day]").forEach(b=>b.onclick=()=>location.hash=path(b.dataset.day))
}
function detail({r,i},back){
return `<article>${link(back,"← К результатам","back")}<div class="between"><b>${channels[r[0]]}</b><small>${r[1]} мая 2025 · ${r[3]} МСК</small></div>
<h2>${r[4]}</h2>${[0,4].includes(i)?`<figure>${poster(i===4)}<figcaption class="between"><small>Афиша · Сжатая копия</small>${link("similar","Похожие изображения →","")}</figcaption></figure>`:""}
<p class="copy">${r[5]}</p>
${i===2?'<p class="note warnbox">Речь не разобрана. Доступна подпись. <a href="#jobs">Проверить очередь</a></p>':i===3?'<p class="note">Полный файл очищен по лимиту. Поисковые признаки сохранены.</p>':""}
<details open><summary>Разметка публикации</summary><dl><dt>Событие</dt><dd>${r[4]} · ${r[2]} мая</dd>${r[7]?"<dt>Имя</dt><dd>Анна Орлова</dd>":""}<dt>Рубрика</dt><dd>Культура / Выставки</dd></dl></details>
<details><summary>История и источник</summary><p>Запись № ${i+1} · Версия 1. Вымышленный канал, внешней ссылки нет.</p></details></article>`
}
function similar(){
main.innerHTML=`<div class="between"><h1>Похожие изображения</h1>${link("search","К поиску")}</div><div class="grid">
<section class="block"><h2>Исходная афиша</h2>${poster()}<p>Городская афиша · 23 мая</p></section>
<section class="block"><h2>Похожий сюжет</h2>${poster(true)}<p>Музей у моря · 24 мая</p><p>Совпадают композиция и надписи. Файлы различаются.</p>${link("search?id=4&day=24","Открыть публикацию")}</section></div>`
}
const channelHandles=["@demo_afisha","@demo_north","@demo_museum"]
const mediaOptions=[
 ["photo","Фото","Описание изображений и распознавание надписей"],
 ["video","Видео","Анализ сцен и текста в кадре"],
 ["audio","Аудио","Расшифровка речи и голосовых сообщений"]
]
const sourceMedia=new Map()
function mediaRules(id){
 return sourceMedia.get(id)??{photo:true,video:true,audio:true}
}
function analysisSummary(flags){
 const enabled=mediaOptions.filter(([key])=>flags[key]).map(([,label])=>label.toLowerCase())
 return enabled.length?"Анализ медиа · "+enabled.join(", "):"Анализ медиа выключен"
}
function mediaSettings(flags){
 return `<fieldset class="media-settings"><legend>Анализ медиа моделями</legend>
 ${mediaOptions.map(([key,label,description])=>`<label class="media-option">
 <input id="analyze-${key}" type="checkbox" aria-label="${label}" ${flags[key]?"checked":""} aria-describedby="hint-${key}">
 <span><b>${label}</b><small aria-hidden="true" id="hint-${key}">${description}</small></span></label>`).join("")}
 <p class="meta" id="speech" role="status"></p>
 <div class="note"><b>Поиск похожих фото</b>
 <p>SHA-256, перцептивный хеш (pHash) и визуальный эмбеддинг считаются отдельно, даже если анализ фото выключен. Для эмбеддинга используется отдельная модель.</p></div>
 <small>Файлы сохраняются. Настройки текста и подписей остаются прежними.</small>
 </fieldset>`
}
function readMedia(){
 return Object.fromEntries(mediaOptions.map(([key])=>[key,$("analyze-"+key).checked]))
}
function bindMedia(changed){
 function describe(){
   const {audio,video}=readMedia()
   $("speech").textContent=video&&audio?"Речь из видео тоже расшифровывается.":video?"Видео анализируется без звука.":"Звуковая дорожка видео не обрабатывается."
 }
 main.querySelector(".media-settings").onchange=()=>{describe();changed()}
 describe()
}
function sources(){
 const original=mediaRules(selected)
 main.innerHTML=`<div class="between"><h1>Источники</h1>${link("add","Добавить источник","button primary")}</div>
 <div class="grid"><section class="block"><h2>Каналы</h2>
 ${channels.map((c,i)=>`<div class="item"><div><b>${c}</b><small>${i<3?records.filter(r=>r[0]===i).length+" публикации в примере":"Нет публикаций"}</small></div>
 <div>${i===1?"На паузе":"Новые посты"}<small>${i===1?"История доступна":"Каждые 15 минут"}</small></div>
 <a class="button" aria-label="Правила · ${c}" href="#sources?s=${i}" ${i===selected?'aria-current="true"':""}>Правила</a>
 <small id="policy-${i}" class="policy">${analysisSummary(mediaRules(i))}</small></div>`).join("")}
 <details><summary>Когда сбор недоступен</summary>Если права не подтверждены или канал стал закрытым, сбор приостановлен. Уже полученные данные проходят повторную проверку допуска.</details></section>
 <aside class="block" id="source-settings" tabindex="-1"><h2>${channels[selected]}</h2><p class="meta">${channelHandles[selected]} · Изменения действуют до перезагрузки макета</p>
 ${mediaSettings(original)}
 <button class="primary" id="save-media" disabled>Сохранить настройки анализа</button>
 <small role="status" id="media-state">Применяется к новым постам и импорту истории.</small>
 <a id="open-import" href="#import?s=${selected}">Разовый импорт →</a>
 <h3 class="line">Правила сбора</h3>
 ${choice("poll","Проверять новые записи",["Каждые 15 минут","Каждый час","На паузе"])}
 <label>Исключить фразы<input id="exclude" value="реклама, промокод"></label>
 <label class="check"><input id="forward" type="checkbox" checked>Принимать пересылки</label>
 <label class="check"><input id="pin" type="checkbox">Закреплять все оригиналы</label>
 <button id="preview">Проверить правило</button><p class="note" hidden id="tested"></p></aside></div>`
 bindMedia(()=>{
   const draft=readMedia()
   const dirty=mediaOptions.some(([key])=>draft[key]!==mediaRules(selected)[key])
   $("save-media").disabled=!dirty
   $("open-import").hidden=dirty
   $("media-state").textContent=dirty?"Сохраните изменения перед импортом.":"Выбраны сохранённые настройки."
 })
 $("save-media").onclick=()=>{
   const rules=readMedia()
   sourceMedia.set(selected,rules)
   $("policy-"+selected).textContent=analysisSummary(rules)
   $("save-media").disabled=true
   $("open-import").hidden=false
   $("media-state").textContent="Сохранено в макете для этого канала. Архив не перерабатывается."
 }
 $("poll").selectedIndex=selected===1?2:0
 $("preview").onclick=()=>{
   const samples=["Новая выставка","Реклама каталога","Пересылка из музея"]
   const words=$("exclude").value.toLowerCase().split(",").map(x=>x.trim()).filter(Boolean)
   $("tested").hidden=false
   $("tested").textContent=samples.map((s,i)=>s+" — "+(words.some(w=>s.toLowerCase().includes(w))||i===2&&!$("forward").checked?"исключить":"принять")).join(". ")+". "+($("pin").checked?"Оригиналы защищены.":"Очистка по лимиту.")+" Изменения правил сбора не сохраняются."
 }
}
function add(){
 const id=channels.length
 const handle="@demo_example"+(id===3?"":"_"+(id-2))
 main.innerHTML=`<h1>Новый источник</h1><div class="grid"><div class="block">
 <label>Публичная ссылка или имя<input value="${handle}" readonly></label>
 ${choice("access","Основание для сбора",["Не проверено","Синтетический пример"])}
 ${mediaSettings(mediaRules(id))}
 <div class="actions"><button id="create-source" class="primary" disabled>Добавить в макет</button>${link("sources","Вернуться к источникам","")}</div>
 </div><aside class="block"><h2>Проверка доступа</h2>
 <p class="note" id="status" role="status"></p>
 <p id="new-summary"></p>
 <small>Для примера выберите синтетический источник. Канал и его настройки доступны до перезагрузки страницы. Обращений к Telegram и моделям нет.</small></aside></div>`
 function preview(){
   const allowed=$("access").selectedIndex===1
   $("status").textContent=allowed?"Синтетический пример допускает разметку и поиск похожих фото.":"Сбор и индексация недоступны до проверки прав."
   $("create-source").disabled=!allowed
   $("new-summary").textContent=allowed?analysisSummary(readMedia()):""
 }
 bindMedia(preview)
 $("access").onchange=preview
 $("create-source").onclick=()=>{
   if($("access").selectedIndex!==1||channels.length!==id)return
   channels.push("Демо-канал "+(id-2))
   channelHandles.push(handle)
   sourceMedia.set(id,readMedia())
   location.hash="sources?s="+id
 }
 preview()
}
function channelPicker(onChange){
 const input=$("chan"), list=$("channel-options"), toggle=$("channel-toggle")
 const handles=channelHandles
 const entries=channels.map((name,id)=>({name,id,handle:handles[id]}))
 let saved=entries[selected], pending=false, matches=[], cursor=-1
 const normalize=text=>text.trim().toLowerCase().replaceAll("ё","е")
 function close(){
   list.hidden=true
   input.setAttribute("aria-expanded","false")
   input.removeAttribute("aria-activedescendant")
   cursor=-1
 }
 function commit(entry){
   saved=entry
   pending=false
   input.value=entry.name
   input.dataset.channelId=String(entry.id)
   input.setCustomValidity("")
   $("channel-status").textContent=entry.handle
   close()
   onChange()
 }
 function highlight(index){
   cursor=index
   for(const option of list.children)option.setAttribute("aria-selected","false")
   const option=list.children[cursor]
   if(!option){input.removeAttribute("aria-activedescendant");return}
   option.setAttribute("aria-selected","true")
   input.setAttribute("aria-activedescendant",option.id)
   option.scrollIntoView({block:"nearest"})
 }
 function open(){
   const query=pending?normalize(input.value):""
   matches=entries.filter(item=>normalize(item.name).includes(query)||item.handle.includes(query))
   list.replaceChildren()
   for(const entry of matches){
     const option=document.createElement("li")
     option.id="source-"+entry.id
     option.setAttribute("role","option")
     const handle=document.createElement("small")
     handle.textContent=entry.handle
     option.append(entry.name,handle)
     option.onmousedown=e=>e.preventDefault()
     option.onclick=()=>{input.focus();commit(entry);input.select()}
     list.append(option)
   }
   $("channel-status").textContent=matches.length?"Найдено каналов · "+matches.length:"Ничего не найдено. Измените запрос."
   if(!matches.length){close();return}
   list.hidden=false
   input.setAttribute("aria-expanded","true")
   highlight(pending?0:matches.indexOf(saved))
 }
 input.oninput=()=>{
   pending=true
   delete input.dataset.channelId
   input.setCustomValidity("Выберите канал из списка")
   open()
 }
 input.onfocus=()=>{if(!pending)input.select()}
 input.onclick=()=>{if(!pending)input.select();open()}
 function dismiss(){
   close()
   if(!pending)$("channel-status").textContent=saved.handle
   else if(matches.length)$("channel-status").textContent="Выберите канал из списка."
 }
 input.onblur=dismiss
 toggle.onmousedown=e=>e.preventDefault()
 toggle.onclick=()=>{
   input.focus()
   if(list.hidden)open()
   else dismiss()
 }
 input.onkeydown=e=>{
   if(e.isComposing)return
   if(e.key==="Escape"){
     e.preventDefault()
     commit(saved)
     input.select()
   }else if(e.key==="ArrowDown"||e.key==="ArrowUp"){
     e.preventDefault()
     if(list.hidden)open()
     else highlight((cursor+(e.key==="ArrowDown"?1:-1)+matches.length)%matches.length)
   }else if(e.key==="Enter"&&(!list.hidden||pending)){
     e.preventDefault()
     if(cursor>=0){commit(matches[cursor]);input.select()}
     else open()
   }
 }
 commit(saved)
}
let sampleJob=null
function jobText({id,scope}){
 return channels[id]+" · "+scope+" · МСК · "+channelHandles[id]
}
function imports(){
main.innerHTML=`<h1>Разовый импорт</h1><div class="grid">
<form class="block" id="load"><div class="picker">
<label for="chan">Канал</label>
<div class="picker-field">
<input id="chan" role="combobox" autocomplete="off" aria-autocomplete="list" aria-expanded="false" aria-controls="channel-options" aria-describedby="channel-hint" placeholder="Название или @username" required>
<button id="channel-toggle" type="button" aria-label="Список каналов" tabindex="-1">⌄</button>
<ul id="channel-options" role="listbox" aria-label="Каналы" hidden></ul></div>
<div class="between"><small id="channel-hint">Поиск по названию или @username</small><small id="channel-status" role="status"></small></div></div>
${choice("kind","Какие публикации читать",["Последние по количеству","За период"])}
<div id="amount"><label>Число публикаций<input id="count" type="number" min="1" value="100" required></label></div>
<div class="formgrid" id="dates" hidden><label>С<input type="date" id="from" value="2025-01-01" required></label><label>По включительно<input type="date" id="to" value="2025-01-31" required></label></div>
<p class="meta">Время Москвы. Альбом считается одной публикацией. Уже сохранённые записи учитываются один раз.</p>
<button class="primary">Показать в демо-очереди</button></form>
<aside class="block"><h2>Перед запуском</h2><p class="note" id="review"></p><p id="import-analysis"></p><p>Все вложения · Сжатие после проверки качества. Действует общий лимит WarData.</p><p>История не меняет расписание новых постов. Повторы не создают копий.</p><small>Это пример. Ничего не будет загружено.</small></aside></div>`
function job(){
 const id=$("chan").dataset.channelId
 if(id===undefined)return null
 const date=k=>$(k).value.split("-").reverse().join(".")
 const scope=$("kind").selectedIndex===1?date("from")+" — "+date("to"):"Последние "+$("count").value
 return {id:Number(id),scope,analysis:mediaRules(Number(id))}
}
channelPicker(review)
function review(){
 const period=$("kind").selectedIndex===1
 $("dates").hidden=!period;$("amount").hidden=period;$("count").disabled=period
 $("to").disabled=$("from").disabled=!period
 $("to").min=$("from").value
 const entry=job()
 $("load").querySelector(".primary").disabled=!entry
 $("review").textContent=entry?jobText(entry):"Выберите канал из списка."
 $("import-analysis").textContent=entry?analysisSummary(mediaRules(entry.id))+". Поиск похожих фото включён.":""
}
$("load").oninput=review
$("load").onsubmit=e=>{e.preventDefault();sampleJob=job();location.hash="jobs"}
review()
}
function jobs(){
main.innerHTML=`<div class="between"><h1>Очередь</h1>${link("import","Разовый импорт","button primary")}</div>
<section class="block" style="margin-top:24px"><h2>Приём и обработка</h2>
${sampleJob?'<div class="item"><div id="sample"></div><div>Пример задания<small>Без запуска</small></div><button id="remove">Убрать пример</button></div>':""}
<div class="item"><div><b>Северный архив</b><small>Январь 2025 · История</small></div><div><b id="stage">На паузе</b><small>Прочитано 72 · Новых 54 · Повторных 18</small></div><button id="pause">Продолжить</button></div>
<div class="item"><div><b>Музей у моря</b><small>Видео · Распознавание речи</small></div><div><b class="warn" id="error">Модель недоступна</b><small>Подпись сохранена и доступна в поиске</small></div><button id="retry">Повторить этап</button></div>
<div class="item"><div><b>Городская афиша</b><small>Текст · Разметка</small></div><div>Завершено<small>2 из 2 обработано</small></div>${link("search?source=1&day=0&q=","К записям")}</div></section>`
if(sampleJob){
 const {id,analysis}=sampleJob
 $("sample").textContent=jobText(sampleJob)
 const atStart=document.createElement("small")
 atStart.textContent="При отправке · "+analysisSummary(analysis)
 $("sample").append(atStart)
 if(mediaOptions.some(([key])=>analysis[key]!==mediaRules(id)[key])){
   const current=document.createElement("small")
   current.textContent="Сейчас в канале · "+analysisSummary(mediaRules(id))
   $("sample").append(current)
 }
 $("remove").onclick=()=>{sampleJob=null;jobs()}
}
$("pause").onclick=()=>{let p=$("pause").textContent==="Продолжить";$("stage").textContent=p?"В очереди · Демо":"На паузе";$("pause").textContent=p?"Приостановить":"Продолжить"}
const museum=mediaRules(2)
if(!museum.video||!museum.audio){
 $("retry").hidden=true
 $("error").textContent="Расшифровка выключена в правилах канала"
}
$("retry").onclick=()=>{$("error").textContent="Повтор в очереди · Демо";$("retry").hidden=true}
}
function storage(){
main.innerHTML=`<div class="between"><h1>Хранилище</h1><span class="meta">Сценарий на конец 12 декабря 2026 · МСК</span></div>
<div class="grid"><section class="block">
<div class="between"><div><small>Занято в WarData</small><span class="big">2 400 ГБ</span></div><div><small>Свободно по квоте</small><span class="big" id="free"></span></div></div>
<div id="meter" class="meter"></div><div id="legend" class="legend"></div>
<div class="between"><h2>Прогноз без очистки</h2>${choice("horizon","Горизонт",["До конца года","30 дней","90 дней","365 дней","Своя дата"])}</div>
<label id="custom" hidden>На конец дня<input type="date" id="until" min="2026-12-13" max="2040-12-31" value="2027-06-30"></label>
<div id="forecast" aria-live="polite"></div>
<details><summary>Как посчитан прогноз</summary><p>Занято сейчас + суточный прирост после сжатия × дни + разовый импорт по 20 ГБ в сутки до исчерпания остатка. Резервов нет. Сроки рассчитаны при постоянном потоке и отсутствии будущих удалений. В примере ограничивает квота.</p></details>
</section>
<aside class="block"><h2>Условия хранения</h2>
${field("quota","Общий лимит WarData, ГБ",3000,2400)}
<div class="formgrid">${field("rate","Прирост, ГБ/сут.",5)}${field("extra","История, ГБ",0)}</div>
<small>Тестовый темп за 30 дней. Лимит включает БД, индексы и служебные данные.</small>
<div class="line stack"><h3>Очистка старых файлов</h3><div class="formgrid">${field("high","Запуск при, %",90,2,100)}${field("low","Очистить до, %",80,1,99)}</div>
<p>Первыми уходят старые полные медиа. Тексты, индексы, превью и закреплённые оригиналы остаются.</p><details><summary>Предпросмотр правила</summary><p id="purge"></p><small>Пробный расчёт. Файлы не удаляются, настройки не сохраняются.</small></details></div>
<details id="calculator"><summary>Рассчитать поток каналов</summary>
<div class="formgrid">${field("channels","Каналов",10,1,1000)}${field("posts","Постов на канал в день",100,1)}${field("photo","Фото, МБ",1)}${field("seconds","Ролик, секунд",60)}${field("bitrate","Всего Мбит/с",2.5)}${field("saving","Экономия, %",0,0,99)}</div>
<small>У половины постов фото, у четверти видео. По одному вложению.</small><p class="note" id="volume"></p><button id="use">Взять темп медиа для прогноза</button></details>
</aside></div>`
const n=k=>Number($(k).value)
function calc(){
 const valid=keys=>keys.every(k=>$(k).validity.valid)
 let daily=n("channels")*n("posts")*(.5*n("photo")+.25*n("seconds")*n("bitrate")/8)/1000*(1-n("saving")/100)
 const ok=valid(["channels","posts","photo","seconds","bitrate","saving"])
 $("volume").textContent=ok?num(daily)+" ГБ/сутки · "+num(daily*365)+" ГБ за год только на медиа. Для общего прогноза прибавьте прирост БД и индексов.":"Проверьте параметры потока."
 $("use").disabled=!ok
 $("use").onclick=()=>{$("rate").value=daily.toFixed(5);calc();$("rate").focus()}
 const Q=n("quota"),g=n("rate"),B=n("extra"),lo=n("low")/100,hi=n("high")/100
 const base=Date.UTC(2026,11,12),D=86400000
 const fmt=d=>new Date(base+d*D).toLocaleDateString("ru-RU",{timeZone:"UTC"})
 const H=[19,30,90,365,($("until").valueAsNumber-base)/D][$("horizon").selectedIndex]
 $("custom").hidden=$("horizon").selectedIndex!==4
 if(!valid(["quota","rate","extra","high","low"])||hi<=lo||!H||(!$("custom").hidden&&!$("until").validity.valid)){
 $("forecast").textContent="Проверьте дату и значения. Лимит от 2 400 ГБ, прирост от нуля, порог запуска должен быть выше цели очистки."
 $("free").textContent="—";$("meter").innerHTML=$("legend").innerHTML=$("purge").textContent="";return
 }
 const used=d=>2400+g*d+Math.min(B,20*d)
 const reaches=t=>{
 const left=t-2400
 if(left<=0)return "Сейчас"
 const d=Math.ceil(left<=(g+20)*B/20?left/(g+20):g?(left-B)/g:Infinity)
 return !Number.isFinite(d)?"Роста не хватит":d>36500?"Более 100 лет":fmt(d)+" · "+d+" дн."
 }
 const split=[["Видео",1740,"#076857"],["Фото",330,"#c87735"],["БД и индексы",190,"#496d87"],["Служебные",140,"#8d5d72"],["Свободно",Q-2400,"#dfe3d9"]]
 $("free").textContent=num(Q-2400)+" ГБ"
 $("meter").innerHTML=split.map(([,v,c])=>`<i style="width:${v/Q*100}%;background:${c}"></i>`).join("")
 $("legend").innerHTML=split.map(([key,v,c])=>`<span style="--swatch:${c}">${key} ${num(v)} ГБ</span>`).join("")
 const max=Math.max(Q,used(H))*1.04,min=Math.min(2250,Q*hi*.95)
 const y=v=>172-145*(v-min)/(max-min)
 const future=used(H),end=y(future),bend=Math.min(B/20,H)
 const points=`12,${y(2400)} ${12+566*bend/H},${y(used(bend))} 578,${end}`
 $("forecast").innerHTML=`<div class="pair"><div><small>Начало очистки</small><b class="warn">${reaches(Q*hi)}</b></div><div><small>Исчерпание квоты</small><b>${reaches(Q)}</b></div></div>
 <svg class="chart" viewBox="0 0 600 205" aria-hidden="true">
 <path d="M12 172H578" stroke="#bbc6bb"/>
 <polygon points="12,172 ${points} 578,172" fill="#d9eae1"/>
 <path d="M12 ${y(Q)}H578" stroke="#142d2b" stroke-width="2"/>
 <path d="M12 ${y(Q*hi)}H578" stroke="#a44420" stroke-width="2" stroke-dasharray="6 5"/>
 <polyline points="${points}" fill="none" stroke="#006352" stroke-width="4"/><circle cx="578" cy="${end}" r="6" fill="#006352"/>
 <g font-size="16" fill="#27443f"><text x="12" y="199">12.12.2026</text><text x="578" y="199" text-anchor="end">${fmt(H)}</text></g></svg>
 <div class="legend"><span style="--swatch:#006352">Занято</span><span style="--swatch:#a44420">Очистка · ${num(Q*hi)} ГБ</span><span style="--swatch:#142d2b">Лимит · ${num(Q)} ГБ</span></div>
 <div class="note ${future>Q?"warnbox":""}" style="margin-top:16px">К ${fmt(H)} потребуется <b>${num(future)} ГБ</b> (+${num(future-2400)} ГБ). ${future>Q?"Сверх лимита нужно "+num(future-Q):"Останется "+num(Q-future)} ГБ. С запасом 20% нужна ёмкость ${num(future/.8)} ГБ.</div>`
 $("purge").textContent="При первом достижении порога нужно освободить примерно "+num(Math.max(2400,Q*hi)-Q*lo)+" ГБ. Защита новых файлов — 7 дней. Если кандидатов недостаточно, приём останавливается."
}
main.oninput=calc
calc()
}
let selected=0, readingPosition=null
main.addEventListener("click",event=>{
 if(event.target.closest(".entry")) readingPosition=window.scrollY
})
function render(){
 const [page,query]=location.hash.slice(1).split("?")
 const params=new URLSearchParams(query)
 const requested=Number(params.get("s"))
 selected=Number.isInteger(requested)&&requested>=0&&requested<channels.length?requested:0
 main.oninput=null
 main.className="wrap"
 const view=new Map([["telemetry",telemetry],["storage",storage],["sources",sources],["jobs",jobs],["search",archive],["import",imports],["add",add],["similar",similar]]).get(page)||archive
 const tab=view===archive||view===similar?"search":view===add?"sources":page
 document.querySelectorAll("nav a").forEach(a=>{if(a.hash==="#"+tab)a.setAttribute("aria-current","page");else a.removeAttribute("aria-current")})
 view(params)
 document.title="WarData · "+main.querySelector("h1").textContent
 const restore=view===archive&&!params.has("id")&&readingPosition!==null
 window.scrollTo(0,restore?readingPosition:0)
 if(!params.has("id"))readingPosition=null
 if(view===sources&&params.has("s")&&matchMedia("(max-width:940px)").matches){
   $("source-settings").focus({preventScroll:true})
   $("source-settings").scrollIntoView({block:"start"})
 }else if(location.hash)main.focus({preventScroll:true})
}
window.addEventListener("hashchange",render)
render()
