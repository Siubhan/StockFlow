"use strict";
const $=s=>document.querySelector(s), content=$("#content");
let auth=null,profile=null,warehouse=null,catalog=null,tab="documents",selectedDoc=null,stockOffset=0,docOffset=0,journalOffset=0,stockSearch="",docKind="",docStatus="",revision=0,pending=null,busy=false;
const kinds={RECEIPT:"Поставка",ORDER:"Заказ",MOVE:"Перемещение",TRANSFER:"Межскладское",COUNT:"Инвентаризация"};
const states={DRAFT:"Черновик",WAITING:"Ожидает запаса",RESERVED:"Зарезервировано",PARTIAL:"Частично",OPEN:"Открыто",IN_TRANSIT:"В пути",COMPLETED:"Завершено",CANCELLED:"Отменено"};
const zones={RECEIVING:"Приёмка",STORAGE:"Хранение",SHIPPING:"Отгрузка",QUARANTINE:"Карантин",TRANSIT:"В пути"};
const roles={dispatcher:"Диспетчер",keeper:"Кладовщик",counter:"Инвентаризатор",supervisor:"Руководитель",integration:"Интеграция"};
const actions={receive:"Принять товар",close_receipt:"Закрыть с недостачей",putaway:"Разместить",reserve:"Зарезервировать",pick:"Комплектовать",return:"Вернуть в хранение",ship:"Отгрузить",cancel:"Отменить остаток",move:"Переместить",transfer_send:"Отправить",transfer_receive:"Принять перемещение",transfer_loss:"Списать недостачу",count_open:"Открыть пересчёт",count_record:"Ввести факт",count_add:"Добавить неучтённый товар",count_close:"Утвердить пересчёт",count_cancel:"Отменить пересчёт",block:"Заблокировать товар",unblock:"Разблокировать товар"};
const $el=(tag,cls="",value="")=>{const e=document.createElement(tag);if(cls)e.className=cls;if(value!==""&&value!=null)e.textContent=String(value);return e;};
function add(parent,...children){parent.append(...children);return parent;}
function button(text,fn,cls=""){const b=$el("button",cls,text);b.type="button";b.addEventListener("click",fn);return b;}
function textInput(label,name,value="",type="text"){const l=$el("label","",label),i=$el("input");i.name=name;i.setAttribute("aria-label",label);i.type=type;i.value=value;i.required=true;return add(l,i);}
function numberInput(label,name,value=1,min=1){const l=textInput(label,name,value,"number");const i=l.querySelector("input");i.min=min;i.step=1;i.max=1e12;return l;}
function selectInput(label,name,opts,value="",multiple=false){const l=$el("label","",label),s=$el("select");s.name=name;s.setAttribute("aria-label",label);s.multiple=multiple;s.required=true;for(const [v,t] of opts){const o=$el("option","",t);o.value=String(v);s.append(o);}if(value!=="")s.value=String(value);return add(l,s);}
function fieldset(...nodes){return add($el("div","fields"),...nodes);}
function section(title,cls=""){return add($el("section","section "+cls),$el("h3","",title));}
function status(s){return $el("span","badge "+(s==="COMPLETED"?"success":["WAITING","IN_TRANSIT","PARTIAL"].includes(s)?"warn":""),states[s]||s);}
function cell(val){const td=$el("td");if(val instanceof Node)td.append(val);else td.textContent=val??"—";return td;}
function table(headers,rows,mobile=false){if(!rows.length)return $el("div","no-data","Нет записей");const t=$el("table",mobile?"mobile-records":""),h=$el("thead"),tr=$el("tr");headers.forEach(x=>tr.append($el("th","",x)));h.append(tr);t.append(h);const b=$el("tbody");for(const row of rows){const r=$el("tr");row.forEach((x,i)=>{const td=cell(x);td.dataset.label=headers[i];r.append(td);});b.append(r);}t.append(b);return add($el("div","table-wrap"),t);}
function msg(message,kind="",login=false){const n=$(login?"#loginNotice":"#notice");n.replaceChildren();if(message)n.append($el("div","notice "+kind,message));}
function permitted(...r){return profile?.grants.some(g=>g.warehouse_id===warehouse&&r.includes(g.role));}
function locationOpts(...kind){return catalog.locations.filter(l=>!kind.length||kind.includes(l.kind)).map(l=>[l.id,l.code+" · "+zones[l.kind]+(l.count_document_id?" · пересчёт":"")]);}
function skuOpts(){return catalog.skus.map(s=>[s.id,`${s.code} · ${s.name}`]);}
function dateStr(s){return new Date(s).toLocaleString("ru-RU",{dateStyle:"short",timeStyle:"short"});}
async function api(path,options={}){
 const headers={...(options.headers||{}),Authorization:auth||""};
 let r;try{r=await fetch(path,{...options,headers});}catch(e){const err=new Error("Связь потеряна. Повторите операцию с теми же данными.");err.unknown=true;throw err;}
 let data;try{data=await r.json();}catch(e){const err=new Error("Некорректный ответ сервера");err.unknown=r.status>=500;throw err;}
 if(!r.ok){const detail=Array.isArray(data.detail)?data.detail.map(d=>d.loc?.slice(-1)[0]+": "+d.msg).join("; "):data.detail;const err=new Error(detail||"Ошибка "+r.status);err.unknown=r.status>=500;throw err;}
 return data;
}
async function request(action,body,form,after){
 if(busy)return;const encoded=JSON.stringify(body),signature=action+"\n"+encoded;
 if(pending&&pending.signature!==signature){msg("Сначала повторите предыдущую неподтверждённую операцию без изменения полей.","error");return;}
 if(!pending)pending={signature,key:crypto.randomUUID()};
 busy=true;form.querySelectorAll("button,input,select").forEach(i=>i.disabled=true);msg("");
 try{const r=await api("/api/commands/"+action,{method:"POST",headers:{"Content-Type":"application/json","Idempotency-Key":pending.key},body:encoded});pending=null;msg(r.reserved===false?"Запас недостаточен. Документ ожидает наличия.":"Операция проведена.","ok");await after(r);}
 catch(e){if(!e.unknown)pending=null;msg(e.message,"error");if(e.unknown)$("#notice .notice").append(" ",button("Повторить запрос",()=>request(action,body,form,after),"quiet"));}
 finally{busy=false;form.querySelectorAll("button,input,select").forEach(i=>i.disabled=false);}
}
function pager(offset,limit,hasMore,update){const e=$el("div","page"),prev=button("←",()=>update(Math.max(0,offset-limit))),next=button("→",()=>update(offset+limit));prev.disabled=offset===0;next.disabled=!hasMore;return add(e,prev,$el("span","muted","Стр. "+(offset/limit+1)),next);}
function selectTab(name){tab=name;selectedDoc=null;revision++;render();}
async function loadCatalog(){catalog=await api("/api/catalog?warehouse_id="+warehouse);}
function updateHeader(){
 const s=$("#warehouse");s.replaceChildren();const whs=new Map(profile.grants.map(g=>[g.warehouse_id,g.code+" · "+g.name]));
 for(const [id,t] of whs){const o=$el("option","",t);o.value=id;s.append(o);}if(!whs.has(warehouse))warehouse=whs.keys().next().value;s.value=warehouse;
 const roleText=profile.grants.filter(g=>g.warehouse_id===warehouse).map(g=>roles[g.role]||g.role).join(", ");$("#who").textContent=profile.display_name===roleText?roleText:profile.display_name+" · "+roleText;
 const tabs=[["stock",permitted("dispatcher","keeper","supervisor","integration")],["documents",true],["journal",permitted("dispatcher","keeper","supervisor","integration")],["report",permitted("dispatcher","supervisor")]];
 for(const [name,visible] of tabs){const b=$(`[data-tab="${name}"]`);b.hidden=!visible;if(!visible&&tab===name)tab="documents";}
}
$("#loginForm").addEventListener("submit",async e=>{
 e.preventDefault();const f=new FormData(e.target);auth="Basic "+btoa(f.get("login")+":"+f.get("password"));msg("","",true);
 try{profile=await api("/api/me");if(!profile.grants.length)throw Error("Нет доступных складов");warehouse=null;tab="documents";updateHeader();await loadCatalog();$("#loginPanel").hidden=true;$("#workspace").hidden=false;$("#account").hidden=false;e.target.password.value="";await render();}
 catch(err){auth=null;profile=null;msg(err.message,"error",true);}
});
$("#logout").onclick=()=>{auth=null;profile=null;catalog=null;pending=null;revision++;$("#loginPanel").hidden=false;$("#workspace").hidden=true;$("#account").hidden=true;content.replaceChildren();};
$("#warehouse").onchange=async e=>{if(pending){msg("Сначала повторите неподтверждённую операцию.","error");e.target.value=warehouse;return;}warehouse=Number(e.target.value);selectedDoc=null;stockOffset=docOffset=journalOffset=0;updateHeader();try{await loadCatalog();render();}catch(err){msg(err.message,"error");}};
$("#nav").addEventListener("click",e=>{const b=e.target.closest("[data-tab]");if(b){if(pending){msg("Сначала повторите неподтверждённую операцию.","error");return;}selectTab(b.dataset.tab);}});
async function render(){
 const token=++revision;for(const b of $("#nav").querySelectorAll("button"))b.classList.toggle("active",b.dataset.tab===tab);
 try {
   if(tab==="stock")await showStock(token);
   else if(tab==="documents")await showDocs(token);
   else if(tab==="journal")await showJournal(token);
   else showReport();
 }catch(e){if(token===revision)msg(e.message,"error");}
}
async function showStock(token){
 const data=await api(`/api/stock?warehouse_id=${warehouse}&offset=${stockOffset}&limit=50&search=${encodeURIComponent(stockSearch)}`);if(token!==revision)return;
 const page=section("Остатки по ячейкам");const bar=$el("div","toolbar"),search=$el("input");search.placeholder="Товар или ячейка";search.value=stockSearch;search.setAttribute("aria-label","Поиск остатков");
 add(bar,search,button("Найти",()=>{stockSearch=search.value;stockOffset=0;render();}));search.addEventListener("keydown",e=>{if(e.key==="Enter"){stockSearch=search.value;stockOffset=0;render();}});page.append(bar);
 const operationBox=$el("div","action-area");const rows=data.items.map(p=>[add($el("div"),$el("strong","",p.sku_code),$el("div","muted",p.sku_name)),p.lot_code,p.location_code+" · "+zones[p.location_kind],p.expiry_on||"—",p.on_hand,p.reserved_qty,p.available,p.blocked,
   permitted("keeper","supervisor")?button("Действия",()=>showStockAction(p,operationBox),"quiet"):""]);
 page.append(table(["Товар","Партия","Ячейка","Годен до","Остаток","Резерв","Доступно","Блок",""],rows,true),pager(stockOffset,50,data.has_more,v=>{stockOffset=v;render();}),operationBox);
 content.replaceChildren(page);
}
function showStockAction(p,box){
 box.replaceChildren($el("h3","",p.sku_code+" · "+p.location_code));
 const opts=[];
 if(permitted("keeper")&&p.location_kind==="RECEIVING")opts.push(["putaway",actions.putaway]);
 if(permitted("supervisor")&&p.condition==="GOOD")opts.push(["block",actions.block]);
 if(permitted("supervisor")&&p.condition==="BLOCKED")opts.push(["unblock",actions.unblock]);
 if(!opts.length){box.append($el("p","muted","Нет доступных действий для этой позиции"));return;}
 const picker=selectInput("Операция","action",opts),stage=$el("div");box.append(picker,stage);
 let generation=0;const build=async()=>{const version=++generation,a=picker.querySelector("select").value,f=$el("form","");const dest=a==="putaway"?(p.condition==="GOOD"?["STORAGE"]:["QUARANTINE"]):a==="block"?["QUARANTINE"]:["STORAGE","RECEIVING"];
 const fields=[selectInput("Куда","target_location_id",locationOpts(...dest)),numberInput("Количество","quantity",Math.max(1,p.qty-p.reserved_qty))];
 if(a!=="putaway")fields.push(textInput("Причина","reason"));
 if(a==="block"&&p.reserved_qty>0){try{const al=await api("/api/stock/"+p.balance_id+"/allocations");if(version!==generation)return;
   for(const z of al)fields.push(numberInput("Снять резерв "+z.number+" (до "+z.quantity+")","release_"+z.id,0,0));}
   catch(e){msg(e.message,"error");return;}}
 f.append(fieldset(...fields),add($el("div","form-actions"),$el("button","primary","Провести")));
 f.onsubmit=e=>{e.preventDefault();const v=values(f);const body={balance_id:p.balance_id,target_location_id:Number(v.target_location_id),quantity:Number(v.quantity),...(v.reason?{reason:v.reason}:{})};
 if(a==="block")body.release_allocations=Object.entries(v).filter(([k,val])=>k.startsWith("release_")&&Number(val)>0).map(([k,val])=>({allocation_id:Number(k.slice(8)),quantity:Number(val)}));
 request(a,body,f,render);};stage.replaceChildren(f);};
 picker.querySelector("select").onchange=build;build();
}
function values(form){return Object.fromEntries(new FormData(form));}
async function showDocs(token){
 const data=await api(`/api/documents?warehouse_id=${warehouse}&offset=${docOffset}&limit=30`+(docKind?"&kind="+docKind:"")+(docStatus?"&status="+docStatus:""));if(token!==revision)return;
 const grid=$el("div","grid-2"),left=section("Документы"),right=section("Карточка документа"),filter=fieldset(selectInput("Тип","kind",[["","Все"],...Object.entries(kinds)],docKind),selectInput("Статус","status",[["","Все"],...Object.entries(states)],docStatus));
 filter.querySelector('[name="kind"]').onchange=e=>{docKind=e.target.value;docOffset=0;render();};filter.querySelector('[name="status"]').onchange=e=>{docStatus=e.target.value;docOffset=0;render();};
 left.append(filter,table(["Номер / тип","Статус","Склад"],data.items.map(d=>[add($el("div"),button(d.number,()=>{selectedDoc=d.id;render();},"link"),$el("div","muted",kinds[d.kind])),status(d.status),d.source_code+(d.target_code?" → "+d.target_code:"")])),pager(docOffset,30,data.has_more,v=>{docOffset=v;render();}));
 if(permitted("dispatcher","integration","supervisor"))left.append(createForm());
 grid.append(left,right);content.replaceChildren(grid);
 if(!selectedDoc){right.append($el("p","muted","Выберите документ из списка."));return;}
 const detail=await api("/api/documents/"+selectedDoc);if(token!==revision)return;
 right.replaceChildren();renderDetail(detail,right);
}
function createForm(){
 const wrap=$el("div","action-area");wrap.append($el("h3","","Новый документ"));const f=$el("form");let typeOpts=[];
 if(permitted("dispatcher","integration"))typeOpts.push(["RECEIPT","Поставка"],["ORDER","Заказ"]);
 if(permitted("dispatcher"))typeOpts.push(["MOVE","Перемещение"],["TRANSFER","Межскладское"]);
 if(permitted("dispatcher","supervisor"))typeOpts.push(["COUNT","Инвентаризация"]);
 const k=selectInput("Тип","kind",typeOpts),target=selectInput("Склад назначения","target_warehouse_id",catalog.warehouses.filter(w=>w.id!==warehouse).map(w=>[w.id,w.code+" · "+w.name]));
 const top=fieldset(k,textInput("Номер","number","SF-"+Date.now().toString().slice(-7)),target),lineBox=$el("div"),addLine=button("＋ Строка",()=>lineRow());
 const lineRow=()=>{const line=$el("div","line-row"),sku=selectInput("Товар","sku_id",skuOpts()),qty=numberInput("Кол-во","quantity",1),remove=button("×",()=>{if(lineBox.children.length>1)line.remove();});line.append(sku,qty,remove);lineBox.append(line);};
 lineRow();f.append(top,lineBox,add($el("div","form-actions"),addLine,$el("button","primary","Создать")));
 const toggle=()=>{const type=k.querySelector("select").value;target.hidden=type!=="TRANSFER";target.querySelector("select").disabled=target.hidden;lineBox.hidden=type==="COUNT";addLine.hidden=lineBox.hidden;lineBox.querySelectorAll("select,input").forEach(i=>i.disabled=lineBox.hidden);};k.querySelector("select").onchange=toggle;toggle();
 f.onsubmit=e=>{e.preventDefault();const v=values(f);const lines=v.kind==="COUNT"?[]:[...lineBox.children].map(row=>({sku_id:Number(row.querySelector('[name="sku_id"]').value),quantity:Number(row.querySelector('[name="quantity"]').value)}));
 const body={kind:v.kind,warehouse_id:warehouse,number:v.number,lines};if(v.kind==="TRANSFER")body.target_warehouse_id=Number(v.target_warehouse_id);
 request("create",body,f,async r=>{selectedDoc=r.document_id;docOffset=0;await render();});};
 return add(wrap,f);
}
function renderDetail(x,right){
 const d=x.document,k=d.kind;right.append(add($el("div","toolbar"),$el("h2","",d.number),status(d.status)),$el("p","muted",kinds[k]+" · "+dateStr(d.created_at)));
 if(x.lines.length)right.append(table(["Товар","План","Факт"],x.lines.map(l=>[l.sku_code+" · "+l.sku_name,l.quantity,k==="RECEIPT"?l.received:k==="ORDER"?l.shipped:k==="MOVE"?l.moved:`Отпр. ${l.sent} / принято ${l.transfer_received} / потери ${l.loss}`])));
 if(x.allocations.length)right.append($el("h3","","Активный резерв"),table(["Партия / товар","Ячейка","Резерв"],x.allocations.map(a=>[a.sku_code+" · "+a.lot_code,a.location_code,a.quantity])));
 if(x.transit.length)right.append($el("h3","","Товар в пути"),table(["Товар","Партия","Кол-во"],x.transit.map(p=>[p.sku_code,p.lot_code,p.qty])));
 if(x.count_lines.length)right.append($el("h3","","Пересчёт"),table(["Товар / ячейка",...(permitted("supervisor","dispatcher")?["Учёт"]:[]),"Факт"],x.count_lines.map(c=>[c.sku_code+" · "+c.lot_code+" · "+c.location_code,...(permitted("supervisor","dispatcher")?[c.expected_qty??"—"]:[]),c.counted_qty??"—"])));
 const ops=[];
 if(!["COMPLETED","CANCELLED"].includes(d.status)){
 if(k==="RECEIPT"){if(permitted("keeper","supervisor"))ops.push("receive");if(permitted("supervisor"))ops.push("close_receipt");if(permitted("dispatcher","supervisor"))ops.push("cancel");}
 if(k==="ORDER"){if(permitted("dispatcher")&&["DRAFT","WAITING","PARTIAL"].includes(d.status))ops.push("reserve");if(permitted("keeper")){if(x.allocations.some(a=>a.location_kind==="STORAGE"))ops.push("pick");if(x.allocations.some(a=>a.location_kind==="SHIPPING"))ops.push("ship","return");}if(permitted("dispatcher","supervisor"))ops.push("cancel");}
 if(k==="MOVE"&&permitted("keeper"))ops.push("move");
 if(k==="TRANSFER"){if(warehouse===d.warehouse_id&&permitted("dispatcher")){if(["DRAFT","WAITING","IN_TRANSIT"].includes(d.status))ops.push("reserve");if(d.status!=="IN_TRANSIT")ops.push("cancel");}if(warehouse===d.warehouse_id&&permitted("keeper")&&x.allocations.length)ops.push("transfer_send");if(warehouse===d.target_warehouse_id&&x.transit.length){if(permitted("keeper"))ops.push("transfer_receive");if(permitted("supervisor"))ops.push("transfer_loss");}}
 if(k==="COUNT"){if(d.status==="DRAFT"&&permitted("dispatcher","supervisor"))ops.push("count_open");if(d.status==="OPEN"&&permitted("counter"))ops.push("count_record","count_add");if(d.status==="OPEN"&&permitted("supervisor"))ops.push("count_close","count_cancel");}
 }
 if(ops.length){const actionBox=$el("div","action-area"),picker=selectInput("Операция","action",ops.map(a=>[a,actions[a]])),stage=$el("div");actionBox.append(picker,stage);right.append(actionBox);let version=0;const change=async()=>{const id=++version;try{const f=await actionForm(picker.querySelector("select").value,x);if(id===version)stage.replaceChildren(f);}catch(e){msg(e.message,"error");}};picker.querySelector("select").onchange=change;change();}
 if(x.reservation_history?.length)right.append($el("h3","","История резервов"),table(["Время","Товар / ячейка","Изменение"],x.reservation_history.map(z=>[dateStr(z.occurred_at),z.sku_code+" · "+z.location_code,z.delta>0?"+"+z.delta:z.delta])));
 if(x.events.length)right.append($el("h3","","История статусов"),table(["Время","Статус / причина"],x.events.map(z=>[dateStr(z.created_at),add($el("div"),status(z.after_status),$el("div","muted",z.reason))])));
}
async function actionForm(a,x){
 const d=x.document,fields=[],f=$el("form"),addField=(e)=>{fields.push(e);return e;};
 const line=()=>addField(selectInput("Строка товара","line_id",x.lines.map(l=>[l.id,l.sku_code+" · "+l.sku_name])));
 const qty=(n=1,min=1)=>addField(numberInput("Количество","quantity",n,min));
 const target=(...z)=>addField(selectInput("Ячейка назначения","target_location_id",locationOpts(...z)));
 const reason=()=>addField(textInput("Причина","reason"));
 const lot=()=>{addField(textInput("Партия","lot_code",""));const expiry=textInput("Годен до","expiry_on","","date");expiry.querySelector("input").required=false;addField(expiry);addField(selectInput("Состояние","condition",[["GOOD","Годный"],["BLOCKED","Блокировка"]]));};
 if(a==="receive"){line();qty();addField(selectInput("Ячейка приёмки","location_id",locationOpts("RECEIVING","QUARANTINE")));lot();const r=textInput("Причина излишка (если есть)","reason");r.querySelector("input").required=false;addField(r);}
 if(["close_receipt","cancel","count_cancel"].includes(a))reason();
 if(["pick","return","ship","transfer_send"].includes(a)){const eligible=x.allocations.filter(z=>a==="pick"||a==="transfer_send"?z.location_kind==="STORAGE":z.location_kind==="SHIPPING");addField(selectInput("Резерв","allocation_id",eligible.map(z=>[z.id,z.sku_code+" · "+z.lot_code+" · "+z.location_code+" · "+z.quantity])));qty(eligible[0]?.quantity||1);if(a==="pick")target("SHIPPING");if(a==="return")target("STORAGE");}
 if(a==="move"){line();const data=await api("/api/stock?warehouse_id="+warehouse+"&limit=200");addField(selectInput("Исходный остаток","balance_id",data.items.filter(s=>s.location_kind==="STORAGE"||s.location_kind==="QUARANTINE").map(s=>[s.balance_id,s.sku_code+" · "+s.location_code+" · "+(s.qty-s.reserved_qty)])));target("STORAGE","QUARANTINE");qty();}
 if(["transfer_receive","transfer_loss"].includes(a)){addField(selectInput("Товар в пути","balance_id",x.transit.map(t=>[t.balance_id,t.sku_code+" · "+t.qty])));qty(x.transit[0]?.qty||1);if(a==="transfer_receive")target("RECEIVING");else reason();}
 if(a==="count_open")addField(selectInput("Ячейки (Ctrl / Shift для нескольких)","location_ids",locationOpts(),null,true));
 if(a==="count_record"){addField(selectInput("Строка пересчёта","count_line_id",x.count_lines.map(c=>[c.id,c.sku_code+" · "+c.lot_code+" · "+c.location_code])));qty(0,0);}
 if(a==="count_add"){addField(selectInput("Ячейка","location_id",catalog.locations.filter(l=>l.count_document_id===d.id).map(l=>[l.id,l.code])));addField(selectInput("Товар","sku_id",skuOpts()));lot();qty(0,0);}
 if(a==="count_close"){reason();for(const c of x.count_conflicts||[])addField(numberInput(`Снять резерв ${c.number} (до ${c.quantity}; недостача ${c.reserved_qty-c.counted_qty})`,"release_"+c.id,0,0));}
 if(fields.length)f.append(fieldset(...fields));f.append(add($el("div","form-actions"),$el("button","primary",actions[a])));
 f.onsubmit=e=>{e.preventDefault();const v=values(f),b={document_id:d.id};for(const [key,val] of Object.entries(v)){if(key.startsWith("release_"))continue;if(key==="location_ids")b[key]=[...f.querySelector('[name="location_ids"]').selectedOptions].map(o=>Number(o.value));else if(key==="quantity"||key.endsWith("_id"))b[key]=Number(val);else if(key==="expiry_on")b[key]=val||null;else b[key]=val;}
 if(a==="count_close")b.release_allocations=Object.entries(v).filter(([k,val])=>k.startsWith("release_")&&Number(val)>0).map(([k,val])=>({allocation_id:Number(k.slice(8)),quantity:Number(val)}));
 request(a,b,f,async()=>{await loadCatalog();await render();});};return f;
}
async function showJournal(token){
 const data=await api(`/api/journal?warehouse_id=${warehouse}&offset=${journalOffset}&limit=50`);if(token!==revision)return;
 const page=section("Физические движения");page.append(table(["Время","Операция","Товар","Ячейка","Количество","Исполнитель"],data.items.map(p=>[dateStr(p.occurred_at),p.kind,p.sku_code+" · "+p.lot_code,p.location_code,p.delta>0?"+"+p.delta:p.delta,p.executor])),pager(journalOffset,50,data.has_more,v=>{journalOffset=v;render();}));content.replaceChildren(page);
}
function showReport(){
 const page=section("Движение товара за период"),f=$el("form"),today=new Date().toISOString().slice(0,10),start=new Date(Date.now()-6*864e5).toISOString().slice(0,10),result=$el("div");
 f.append(fieldset(selectInput("Товар","sku_id",skuOpts()),textInput("Дата с","date_from",start,"date"),textInput("Дата по","date_to",today,"date")),add($el("div","form-actions"),$el("button","primary","Сформировать")));page.append(f,result);
 f.onsubmit=async e=>{e.preventDefault();try{const r=await api("/api/report?"+new URLSearchParams({...values(f),warehouse_id:warehouse}));const grid=$el("div","counts");for(const [key,label] of Object.entries({receipt:"Принято",shipment:"Отгружено",transfer_in:"Входящие перемещения",transfer_out:"Исходящие перемещения",average_daily_on_hand:"Средний остаток на конец дня",closing_on_hand:"Остаток на конец периода"}))grid.append(add($el("div","metric"),$el("strong","",r[key]),$el("span","",label)));result.replaceChildren(grid);}catch(err){msg(err.message,"error");}};
 if(permitted("supervisor"))page.append(add($el("div","action-area"),button("Сверить журнал и остатки",async()=>{try{const r=await api("/api/reconcile?warehouse_id="+warehouse);const n=r.physical+r.reservation+r.allocation;msg(n===0?"Расхождений в проекциях нет.":"Расхождения: "+n,n?"error":"ok");}catch(e){msg(e.message,"error");}})));
 content.replaceChildren(page);
}
