"""Transactional StockFlow commands on PostgreSQL.

Every writer follows the same lock order: warehouse(s), then document(s).
A warehouse row is a deliberately coarse mutex for this first iteration:
reservations, count freezes and movements see the same consistent availability.
"""
from datetime import date
import hashlib
import json
from uuid import UUID
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg import Connection

class DomainError(Exception):
    def __init__(self, message, status=409):
        super().__init__(message)
        self.status = status

def need(ok, message, status=409):
    if not ok:
        raise DomainError(message, status)

def positive(value):
    need(type(value) is int and 0 < value <= 10**12, "Количество или идентификатор некорректны", 422)
    return value

def small_text(value, label, maxlen=200):
    need(isinstance(value, str) and 0 < len(value.strip()) <= maxlen, f"Некорректно: {label}", 422)
    return value.strip()

def one(c, sql, args=(), message="Объект не найден"):
    row = c.execute(sql,args).fetchone()
    need(row is not None, message, 404)
    return row

def permission(c, actor, wh, roles):
    need(c.execute("select 1 from actor_grant where actor_id=%s and warehouse_id=%s and role=any(%s)",
                   (actor,wh,list(roles))).fetchone(), "Недостаточно прав на складе", 403)

def lock_warehouses(c, warehouses):
    ids=sorted(set(w for w in warehouses if w is not None))
    found=c.execute("select id from warehouse where id=any(%s) order by id for update",(ids,)).fetchall()
    need(len(found)==len(ids),"Склад не найден",404)

def get_doc(c, doc_id, actor, roles, kind=None, target=False):
    # First lookup determines immutable source/target, then acquire globally
    # ordered warehouse locks before the document lock.
    initial=one(c,"select * from document where id=%s",(positive(doc_id),))
    wh=initial["target_warehouse_id"] if target else initial["warehouse_id"]
    need(wh is not None,"Документ не имеет склада назначения")
    permission(c,actor,wh,roles)
    lock_warehouses(c,[initial["warehouse_id"],initial["target_warehouse_id"]])
    d=one(c,"select * from document where id=%s for update",(doc_id,))
    permission(c,actor,wh,roles)
    if kind: need(d["kind"] in kind,"Неподходящий вид документа")
    return d

def open_doc(d, *states):
    need(d["status"] in states,"Операция недоступна в текущем статусе")

def loc(c, location_id, wh=None, kinds=None, allow_count=None):
    l=one(c,"select * from location where id=%s for update",(positive(location_id),))
    if wh is not None: need(l["warehouse_id"]==wh,"Ячейка другого склада")
    if kinds: need(l["kind"] in kinds,"Неподходящая зона хранения")
    need(l["count_document_id"] is None or l["count_document_id"]==allow_count,
         "Ячейка заблокирована инвентаризацией")
    return l

def line(c,d,line_id):
    return one(c,"select * from document_line where document_id=%s and id=%s",(d["id"],positive(line_id)),
               "Строка не принадлежит документу")

def lines(c,d):
    return c.execute("select * from document_line where document_id=%s order by line_no",(d["id"],)).fetchall()

def transition(c,d,cmd,status,reason=""):
    prev=d["status"]
    if prev!=status or reason:
        c.execute("update document set status=%s where id=%s",(status,d["id"]))
        c.execute("insert into document_event(document_id,command_id,before_status,after_status,reason) values(%s,%s,%s,%s,%s)",
                  (d["id"],cmd,prev,status,reason))
        d["status"]=status
    return {"document_id":d["id"],"status":d["status"]}

def op(c,cmd,actor,kind,document=None,reason=""):
    return one(c,"insert into stock_operation(command_id,document_id,actor_id,kind,reason) values(%s,%s,%s,%s,%s) returning id",
               (cmd,document,actor,kind,reason))["id"]

def balance(c,location_id,layer_id,condition):
    return one(c,"""insert into stock_balance(location_id,layer_id,condition) values(%s,%s,%s)
          on conflict(location_id,layer_id,condition) do update set condition=excluded.condition returning id""",
          (location_id,layer_id,condition))["id"]

def position(c,balance_id):
    return one(c,"select * from stock_position where balance_id=%s",(positive(balance_id),))

def post(c,operation,balance_id,delta,line_id=None):
    need(delta!=0,"Нулевое движение запрещено")
    row=c.execute("""update stock_balance set qty=qty+%s where id=%s
                     and qty+%s>=reserved_qty returning id""",(delta,balance_id,delta)).fetchone()
    need(row,"Недостаточно свободного остатка")
    c.execute("insert into stock_posting(operation_id,balance_id,document_line_id,delta) values(%s,%s,%s,%s)",
              (operation,balance_id,line_id,delta))

def allocate(c,operation,line_id,balance_id,delta):
    need(delta!=0,"Нулевой резерв")
    r=c.execute("""update stock_balance set reserved_qty=reserved_qty+%s where id=%s and condition='GOOD'
       and reserved_qty+%s between 0 and qty returning id""",(delta,balance_id,delta)).fetchone()
    need(r,"Недостаточно свободного остатка / резерв уже снят")
    # INSERT ... ON CONFLICT cannot insert a negative quantity even if the row
    # exists: CHECK is evaluated before conflict update. Handle debit separately.
    if delta>0:
        a=one(c,"""insert into reservation_allocation(document_line_id,balance_id,quantity)
           values(%s,%s,%s) on conflict(document_line_id,balance_id) do update
           set quantity=reservation_allocation.quantity+excluded.quantity returning id""",(line_id,balance_id,delta))
    else:
        a=c.execute("""update reservation_allocation set quantity=quantity+%s where document_line_id=%s
               and balance_id=%s and quantity+%s>=0 returning id""",(delta,line_id,balance_id,delta)).fetchone()
        need(a,"Резерв уже снят")
    c.execute("insert into reservation_event(operation_id,allocation_id,delta) values(%s,%s,%s)",(operation,a["id"],delta))

def allocation(c,d,allocation_id):
    return one(c,"""select a.*,b.location_id,b.layer_id,dl.sku_id from reservation_allocation a
          join document_line dl on dl.id=a.document_line_id join stock_balance b on b.id=a.balance_id
          where a.id=%s and dl.document_id=%s""",(positive(allocation_id),d["id"]),"Резерв не принадлежит документу")

def total(c,line_id,kind,sign=1):
    return c.execute("""select coalesce(sum(abs(p.delta)),0)::bigint n from stock_posting p
         join stock_operation o on o.id=p.operation_id
         where p.document_line_id=%s and o.kind=%s and p.delta * %s>0""",
         (line_id,kind,sign)).fetchone()["n"]

def allocated(c,line_id):
    return c.execute("select coalesce(sum(quantity),0)::bigint n from reservation_allocation where document_line_id=%s",(line_id,)).fetchone()["n"]

def expired(c,p):
    return p["expiry_on"] is not None and c.execute(
        "select (current_timestamp at time zone time_zone)::date d from warehouse where id=%s",
        (p["warehouse_id"],)).fetchone()["d"] > p["expiry_on"]

def create(c,cmd,actor,b):
    kind=b["kind"]; wh=positive(b["warehouse_id"]); target=b.get("target_warehouse_id")
    need(kind in {"RECEIPT","ORDER","MOVE","TRANSFER","COUNT"},"Вид документа недоступен",422)
    roles={"COUNT":("dispatcher","supervisor"),"RECEIPT":("dispatcher","integration"),"ORDER":("dispatcher","integration"),
           "MOVE":("dispatcher",),"TRANSFER":("dispatcher",)}[kind]
    permission(c,actor,wh,roles)
    if kind=="TRANSFER": need(target is not None and positive(target)!=wh,"Нужен другой склад",422)
    else: need(target is None,"Склад назначения только у перемещения",422)
    lock_warehouses(c,[wh,target])
    number=small_text(b["number"],"номер")
    items=b["lines"]
    need(isinstance(items,list) and len(items)<=100 and (bool(items) or kind=="COUNT"),"Нужны строки документа",422)
    need(kind!="COUNT" or not items,"Строки пересчёта создаются при открытии",422)
    seen=set()
    for row in items:
        sku=positive(row["sku_id"]); positive(row["quantity"])
        need(sku not in seen,"Объедините одинаковые товары в одну строку",422);seen.add(sku)
        one(c,"select id from sku where id=%s",(sku,),"Товар не найден")
    d=c.execute("""insert into document(kind,number,warehouse_id,target_warehouse_id,created_by)
       values(%s,%s,%s,%s,%s) on conflict(kind,warehouse_id,number) do nothing returning *""",
       (kind,number,wh,target,actor)).fetchone()
    need(d,"Документ с таким номером уже существует")
    for n,row in enumerate(items,1):
        c.execute("insert into document_line(document_id,line_no,sku_id,quantity) values(%s,%s,%s,%s)",
                  (d["id"],n,row["sku_id"],row["quantity"]))
    if kind=="TRANSFER":
        c.execute("insert into location(code,kind,transfer_id) values(%s,'TRANSIT',%s)",(f"T-{d['id']}",d["id"]))
    c.execute("insert into document_event(document_id,command_id,after_status) values(%s,%s,'DRAFT')",(d["id"],cmd))
    return {"document_id":d["id"],"status":"DRAFT"}

def receive(c,cmd,actor,b):
    d=get_doc(c,b["document_id"],actor,("keeper","supervisor"),("RECEIPT",))
    open_doc(d,"DRAFT","PARTIAL")
    ln=line(c,d,b["line_id"]);q=positive(b["quantity"])
    prev=total(c,ln["id"],"RECEIVE")
    reason=b.get("reason","")
    if prev+q>ln["quantity"]:
        permission(c,actor,d["warehouse_id"],("supervisor",))
        small_text(reason,"согласование излишка")
    condition=b.get("condition","GOOD")
    need(condition in ("GOOD","BLOCKED"),"Некорректное состояние",422)
    l=loc(c,b["location_id"],d["warehouse_id"],("RECEIVING",) if condition=="GOOD" else ("RECEIVING","QUARANTINE"))
    s=one(c,"select * from sku where id=%s",(ln["sku_id"],))
    code=small_text(b["lot_code"],"партия")
    try:
        expiry=date.fromisoformat(b["expiry_on"]) if b.get("expiry_on") else None
    except (ValueError,TypeError):
        raise DomainError("Некорректный срок",422)
    need(not s["expiry_required"] or expiry is not None,"Для товара нужен срок годности",422)
    p=c.execute("""insert into lot(sku_id,code,expiry_on) values(%s,%s,%s)
           on conflict(sku_id,code) do nothing returning *""",(s["id"],code,expiry)).fetchone()
    if not p:p=one(c,"select * from lot where sku_id=%s and code=%s",(s["id"],code))
    need(p["expiry_on"]==expiry,"У существующей партии другой срок годности")
    layer=one(c,"insert into receipt_layer(receipt_line_id,lot_id) values(%s,%s) returning id",(ln["id"],p["id"]))["id"]
    bid=balance(c,l["id"],layer,condition)
    o=op(c,cmd,actor,"RECEIVE",d["id"],reason);post(c,o,bid,q,ln["id"])
    complete=all(total(c,x["id"],"RECEIVE")>=x["quantity"] for x in lines(c,d))
    return {**transition(c,d,cmd,"COMPLETED" if complete else "PARTIAL",reason),"balance_id":bid}

def close_receipt(c,cmd,actor,b):
    d=get_doc(c,b["document_id"],actor,("supervisor",),("RECEIPT",))
    open_doc(d,"DRAFT","PARTIAL");reason=small_text(b["reason"],"причина недостачи")
    return transition(c,d,cmd,"COMPLETED",reason)

def putaway(c,cmd,actor,b):
    # Read source to identify its warehouse, then lock and recheck all facts.
    bid=positive(b["balance_id"]);initial=position(c,bid);wh=initial["warehouse_id"]
    need(wh is not None,"Товар в пути нельзя размещать")
    permission(c,actor,wh,("keeper",));lock_warehouses(c,[wh]);p=position(c,bid)
    src=loc(c,p["location_id"],wh,("RECEIVING",))
    dst=loc(c,b["target_location_id"],wh,("STORAGE",) if p["condition"]=="GOOD" else ("QUARANTINE",))
    q=positive(b["quantity"]);need(q<=p["qty"]-p["reserved_qty"],"Недостаточно товара для размещения")
    did=c.execute("select dl.document_id from receipt_layer r left join document_line dl on dl.id=r.receipt_line_id where r.id=%s",(p["layer_id"],)).fetchone()["document_id"]
    dest=balance(c,dst["id"],p["layer_id"],p["condition"])
    o=op(c,cmd,actor,"PUTAWAY",did);post(c,o,bid,-q);post(c,o,dest,q)
    return {"balance_id":dest}

def reserve(c,cmd,actor,b):
    d=get_doc(c,b["document_id"],actor,("dispatcher",),("ORDER","TRANSFER"))
    open_doc(d,"DRAFT","WAITING","PARTIAL","IN_TRANSIT")
    # All storage locations are protected by warehouse mutex; invariant
    # checks use fresh projection after acquiring it, not stale previews.
    done_kind="SHIP" if d["kind"]=="ORDER" else "TRANSFER_SEND"
    plan=[]
    for ln in lines(c,d):
        remaining=ln["quantity"]-total(c,ln["id"],done_kind,-1)-allocated(c,ln["id"])
        need(remaining>=0,"Несогласованный резерв")
        candidates=c.execute("""select balance_id,available from stock_position where warehouse_id=%s
             and sku_id=%s and condition='GOOD' and qty>0 and location_kind='STORAGE'
             and count_document_id is null and available>0 order by expiry_on nulls last, received_at, balance_id""",
             (d["warehouse_id"],ln["sku_id"])).fetchall()
        for p in candidates:
            if remaining<=0:break
            take=min(remaining,p["available"])
            if take: plan.append((ln["id"],p["balance_id"],take));remaining-=take
        if remaining:
            return {**transition(c,d,cmd,"WAITING" if d["kind"]=="ORDER" or d["status"]!="IN_TRANSIT" else "IN_TRANSIT",
                 "Недостаточно свободного товара"),"reserved":False}
    if plan:
        o=op(c,cmd,actor,"RESERVE",d["id"])
        for lid,bid,q in plan:allocate(c,o,lid,bid,q)
    state=("PARTIAL" if d["kind"]=="ORDER" and any(total(c,l["id"],"SHIP",-1)>0 for l in lines(c,d)) else
           "IN_TRANSIT" if d["kind"]=="TRANSFER" and any(total(c,l["id"],"TRANSFER_SEND",-1)>0 for l in lines(c,d)) else "RESERVED")
    return {**transition(c,d,cmd,state),"reserved":True}

def pick_or_return(c,cmd,actor,b,returning=False):
    d=get_doc(c,b["document_id"],actor,("keeper",),("ORDER",))
    open_doc(d,"RESERVED","PARTIAL","WAITING")
    a=allocation(c,d,b["allocation_id"]);q=positive(b["quantity"])
    need(q<=a["quantity"],"Недостаточно зарезервированного товара")
    p=position(c,a["balance_id"])
    src=loc(c,p["location_id"],d["warehouse_id"],("SHIPPING",) if returning else ("STORAGE",))
    dst=loc(c,b["target_location_id"],d["warehouse_id"],("STORAGE",) if returning else ("SHIPPING",))
    need(returning or not expired(c,p),"Срок годности истёк")
    outid=balance(c,dst["id"],p["layer_id"],"GOOD")
    o=op(c,cmd,actor,"RETURN" if returning else "PICK",d["id"])
    allocate(c,o,a["document_line_id"],a["balance_id"],-q)
    post(c,o,a["balance_id"],-q,a["document_line_id"]);post(c,o,outid,q,a["document_line_id"])
    allocate(c,o,a["document_line_id"],outid,q)
    return {"document_id":d["id"],"balance_id":outid,"status":d["status"]}

def ship(c,cmd,actor,b):
    d=get_doc(c,b["document_id"],actor,("keeper",),("ORDER",))
    open_doc(d,"RESERVED","PARTIAL","WAITING")
    a=allocation(c,d,b["allocation_id"]);q=positive(b["quantity"]);need(q<=a["quantity"],"Превышен резерв")
    p=position(c,a["balance_id"]);loc(c,p["location_id"],d["warehouse_id"],("SHIPPING",));need(not expired(c,p),"Срок годности истёк")
    o=op(c,cmd,actor,"SHIP",d["id"]);allocate(c,o,a["document_line_id"],a["balance_id"],-q)
    post(c,o,a["balance_id"],-q,a["document_line_id"])
    ls=lines(c,d);complete=all(total(c,l["id"],"SHIP",-1)==l["quantity"] for l in ls)
    return transition(c,d,cmd,"COMPLETED" if complete else "PARTIAL")

def cancel(c,cmd,actor,b):
    d=get_doc(c,b["document_id"],actor,("dispatcher","supervisor"),("RECEIPT","ORDER","TRANSFER","MOVE"))
    open_doc(d,"DRAFT","WAITING","RESERVED","PARTIAL")
    if d["kind"]=="RECEIPT":need(not any(total(c,l["id"],"RECEIVE") for l in lines(c,d)),"Поставка уже принята; закройте с расхождением")
    if d["kind"]=="MOVE":need(not any(total(c,l["id"],"MOVE") for l in lines(c,d)),"Перемещение уже проведено")
    if d["kind"]=="TRANSFER":need(not any(total(c,l["id"],"TRANSFER_SEND",-1) for l in lines(c,d)),"Товар отправлен")
    allocations=c.execute("""select a.*,b.location_id,l.kind from reservation_allocation a join document_line dl on dl.id=a.document_line_id
       join stock_balance b on b.id=a.balance_id join location l on l.id=b.location_id
       where dl.document_id=%s and a.quantity>0 order by a.id""",(d["id"],)).fetchall()
    reason=small_text(b["reason"],"причина отмены")
    if allocations:
        for a in allocations:
            loc(c,a["location_id"],d["warehouse_id"])
            need(a["kind"]!="SHIPPING","Сначала верните собранный товар в ячейку хранения")
        o=op(c,cmd,actor,"RELEASE",d["id"],reason)
        for a in allocations:allocate(c,o,a["document_line_id"],a["balance_id"],-a["quantity"])
    return transition(c,d,cmd,"CANCELLED",reason)

def move(c,cmd,actor,b):
    d=get_doc(c,b["document_id"],actor,("keeper",),("MOVE",));open_doc(d,"DRAFT","PARTIAL")
    ln=line(c,d,b["line_id"]);p=position(c,b["balance_id"]);q=positive(b["quantity"])
    loc(c,p["location_id"],d["warehouse_id"],("STORAGE","QUARANTINE"))
    dst=loc(c,b["target_location_id"],d["warehouse_id"],("STORAGE",) if p["condition"]=="GOOD" else ("QUARANTINE",))
    need(dst["id"]!=p["location_id"] and p["sku_id"]==ln["sku_id"],"Неподходящий остаток или назначение")
    need(q<=p["qty"]-p["reserved_qty"] and total(c,ln["id"],"MOVE")+q<=ln["quantity"],"Превышен доступный/плановый объём")
    out=balance(c,dst["id"],p["layer_id"],p["condition"]);o=op(c,cmd,actor,"MOVE",d["id"])
    post(c,o,p["balance_id"],-q,ln["id"]);post(c,o,out,q,ln["id"])
    done=all(total(c,l["id"],"MOVE")==l["quantity"] for l in lines(c,d))
    return transition(c,d,cmd,"COMPLETED" if done else "PARTIAL")

def transfer_send(c,cmd,actor,b):
    d=get_doc(c,b["document_id"],actor,("keeper",),("TRANSFER",))
    open_doc(d,"RESERVED","IN_TRANSIT")
    a=allocation(c,d,b["allocation_id"]);q=positive(b["quantity"]);need(q<=a["quantity"],"Превышен резерв")
    p=position(c,a["balance_id"]);loc(c,p["location_id"],d["warehouse_id"],("STORAGE",));need(not expired(c,p),"Срок годности истёк")
    dest=one(c,"select id from location where kind='TRANSIT' and transfer_id=%s",(d["id"],))
    out=balance(c,dest["id"],p["layer_id"],"GOOD");o=op(c,cmd,actor,"TRANSFER_SEND",d["id"])
    allocate(c,o,a["document_line_id"],a["balance_id"],-q)
    post(c,o,a["balance_id"],-q,a["document_line_id"]);post(c,o,out,q,a["document_line_id"])
    return {**transition(c,d,cmd,"IN_TRANSIT"),"transit_balance_id":out}

def transfer_receive_or_loss(c,cmd,actor,b,loss=False):
    d=get_doc(c,b["document_id"],actor,("supervisor",) if loss else ("keeper",),("TRANSFER",),target=True)
    open_doc(d,"IN_TRANSIT");p=position(c,b["balance_id"]);q=positive(b["quantity"])
    l=loc(c,p["location_id"],kinds=("TRANSIT",))
    need(l["transfer_id"]==d["id"] and q<=p["qty"],"Товар не принадлежит перемещению или объём превышен")
    ln=one(c,"select * from document_line where document_id=%s and sku_id=%s",(d["id"],p["sku_id"]))
    reason=small_text(b["reason"],"причина недостачи") if loss else ""
    if not loss:
        dst=loc(c,b["target_location_id"],d["target_warehouse_id"],("RECEIVING",))
        out=balance(c,dst["id"],p["layer_id"],p["condition"])
    o=op(c,cmd,actor,"TRANSFER_LOSS" if loss else "TRANSFER_RECEIVE",d["id"],reason)
    post(c,o,p["balance_id"],-q,ln["id"])
    if not loss:post(c,o,out,q,ln["id"])
    complete=all(total(c,z["id"],"TRANSFER_RECEIVE",-1)+total(c,z["id"],"TRANSFER_LOSS",-1)==z["quantity"] for z in lines(c,d))
    return transition(c,d,cmd,"COMPLETED" if complete else "IN_TRANSIT",reason)

def count_open(c,cmd,actor,b):
    d=get_doc(c,b["document_id"],actor,("dispatcher","supervisor"),("COUNT",));open_doc(d,"DRAFT")
    ids=sorted(set(positive(i) for i in b["location_ids"]));need(bool(ids),"Выберите ячейки",422)
    for lid in ids:
        l=loc(c,lid,d["warehouse_id"]);need(l["kind"]!="TRANSIT","Товар в пути не пересчитывается")
        c.execute("update location set count_document_id=%s where id=%s",(d["id"],lid))
        c.execute("insert into count_line(document_id,balance_id,expected_qty) select %s,id,qty from stock_balance where location_id=%s and qty>0",
                  (d["id"],lid))
    op(c,cmd,actor,"COUNT_OPEN",d["id"])
    return transition(c,d,cmd,"OPEN")

def count_record(c,cmd,actor,b):
    d=get_doc(c,b["document_id"],actor,("counter",),("COUNT",));open_doc(d,"OPEN")
    q=b["quantity"];need(type(q) is int and 0<=q<=10**12,"Некорректное количество",422)
    row=c.execute("""update count_line set counted_qty=%s,counted_by=%s,counted_at=now()
      where document_id=%s and id=%s and (counted_by is null or counted_by=%s) returning id""",(q,actor,d["id"],positive(b["count_line_id"]),actor)).fetchone()
    need(row,"Строка пересчёта не найдена",404)
    return {"document_id":d["id"],"count_line_id":row["id"]}

def count_add(c,cmd,actor,b):
    # A previously unrecorded amount: use an existing sku and lot or create a
    # zero balance with a new observed lot. Count approval posts any surplus.
    d=get_doc(c,b["document_id"],actor,("counter",),("COUNT",));open_doc(d,"OPEN")
    l=loc(c,b["location_id"],d["warehouse_id"],allow_count=d["id"])
    need(l["count_document_id"]==d["id"],"Ячейка не входит в пересчёт")
    sku=one(c,"select * from sku where id=%s",(positive(b["sku_id"]),))
    q=b["quantity"];need(type(q) is int and 0<=q<=10**12,"Некорректное количество",422)
    code=small_text(b["lot_code"],"партия")
    try: expiry=date.fromisoformat(b["expiry_on"]) if b.get("expiry_on") else None
    except (ValueError,TypeError):raise DomainError("Некорректный срок",422)
    need(not sku["expiry_required"] or expiry is not None,"Для товара нужен срок годности",422)
    p=c.execute("insert into lot(sku_id,code,expiry_on) values(%s,%s,%s) on conflict(sku_id,code) do nothing returning *",
                (sku["id"],code,expiry)).fetchone()
    if not p:p=one(c,"select * from lot where sku_id=%s and code=%s",(sku["id"],code))
    need(p["expiry_on"]==expiry,"У существующей партии другой срок годности")
    cond=b.get("condition","GOOD")
    need(cond in ("GOOD","BLOCKED"),"Некорректное состояние",422)
    need(not c.execute("""select 1 from stock_balance b join receipt_layer r on r.id=b.layer_id
        where b.location_id=%s and r.lot_id=%s and b.condition=%s and (b.qty>0 OR EXISTS
          (SELECT 1 FROM count_line cl WHERE cl.document_id=%s AND cl.balance_id=b.id))""",
        (l["id"],p["id"],cond,d["id"])).fetchone(),"Партия уже учтена: внесите факт в существующую строку")
    lid=one(c,"insert into receipt_layer(lot_id) values(%s) returning id",(p["id"],))["id"]
    bid=balance(c,l["id"],lid,cond)
    cid=one(c,"""insert into count_line(document_id,balance_id,expected_qty,counted_qty,counted_by,counted_at)
      values(%s,%s,0,%s,%s,now()) returning id""",(d["id"],bid,q,actor))["id"]
    return {"document_id":d["id"],"count_line_id":cid}
def count_close(c,cmd,actor,b,cancelled=False):
    d=get_doc(c,b["document_id"],actor,("supervisor",),("COUNT",));open_doc(d,"OPEN")
    reason=small_text(b["reason"],"причина решения")
    cls=c.execute("""select cl.*,b.location_id,b.qty,b.reserved_qty from count_line cl
           join stock_balance b on b.id=cl.balance_id where cl.document_id=%s order by cl.id""",(d["id"],)).fetchall()
    if not cancelled:
        need(all(r["counted_qty"] is not None and r["counted_by"]!=actor for r in cls),"Пересчёт не заполнен или выполнен этим руководителем")
    o=op(c,cmd,actor,"COUNT_CANCEL" if cancelled else "COUNT_ADJUST",d["id"],reason)
    if not cancelled:
        deficits={r["balance_id"]:r["reserved_qty"]-r["counted_qty"] for r in cls if r["counted_qty"]<r["reserved_qty"]}
        released={}
        affected={}
        seen=set()
        for item in b.get("release_allocations",[]):
            aid=positive(item["allocation_id"]);q=positive(item["quantity"])
            need(aid not in seen,"Повтор выделения",422);seen.add(aid)
            a=one(c,"""select a.*,dl.document_id from reservation_allocation a join document_line dl
                 on dl.id=a.document_line_id where a.id=%s""",(aid,))
            bid=a["balance_id"]
            need(bid in deficits and q<=a["quantity"],"Выделение не относится к недостаче")
            released[bid]=released.get(bid,0)+q
            need(released[bid]<=deficits[bid],"Снимается больше резерва, чем недостача")
            allocate(c,o,a["document_line_id"],bid,-q)
            affected[a["document_id"]]=True
        need(released==deficits,"Факт ниже резерва: укажите, какие выделения снять")
        for did in sorted(affected):
            affected_doc=one(c,"select * from document where id=%s for update",(did,))
            if affected_doc["kind"]=="TRANSFER" and any(total(c,z["id"],"TRANSFER_SEND",-1) for z in lines(c,affected_doc)):
                state="IN_TRANSIT"
            else:state="WAITING"
            transition(c,affected_doc,cmd,state,"Недостача при инвентаризации: "+reason)
        for r in cls:
            need(r["qty"]==r["expected_qty"],"Остаток изменён после открытия пересчёта")
            delta=r["counted_qty"]-r["expected_qty"]
            if delta:post(c,o,r["balance_id"],delta)
    c.execute("update location set count_document_id=null where count_document_id=%s",(d["id"],))
    return transition(c,d,cmd,"CANCELLED" if cancelled else "COMPLETED",reason)

def block(c,cmd,actor,b,unblock=False):
    p=position(c,b["balance_id"]);wh=p["warehouse_id"];need(wh is not None,"Товар в пути")
    permission(c,actor,wh,("supervisor",));lock_warehouses(c,[wh]);p=position(c,b["balance_id"])
    loc(c,p["location_id"],wh,("STORAGE","QUARANTINE","RECEIVING") if unblock else ("STORAGE","QUARANTINE","RECEIVING","SHIPPING"))
    q=positive(b["quantity"]);reason=small_text(b["reason"],"причина изменения состояния")
    need(p["condition"]==("BLOCKED" if unblock else "GOOD") and q<=p["qty"],"Недостаточно количества")
    if unblock:need(not expired(c,p),"Партия просрочена")
    dst=loc(c,b["target_location_id"],wh,("STORAGE","RECEIVING") if unblock else ("QUARANTINE",))
    out=balance(c,dst["id"],p["layer_id"],"GOOD" if unblock else "BLOCKED")
    o=op(c,cmd,actor,"UNBLOCK" if unblock else "BLOCK",None,reason)
    deficit=max(0,q-(p["qty"]-p["reserved_qty"]))
    released=0;affected=set();seen=set()
    for item in b.get("release_allocations",[]):
        aid=positive(item["allocation_id"]);amount=positive(item["quantity"])
        need(aid not in seen,"Повтор выделения",422);seen.add(aid)
        a=one(c,"""select a.*,dl.document_id from reservation_allocation a join document_line dl
           on dl.id=a.document_line_id where a.id=%s""",(aid,))
        need(a["balance_id"]==p["balance_id"] and amount<=a["quantity"],"Выделение не относится к остатку")
        released+=amount;need(released<=deficit,"Снимается больше резерва, чем требуется")
        allocate(c,o,a["document_line_id"],p["balance_id"],-amount);affected.add(a["document_id"])
    need(released==deficit,"Укажите конфликтующие резервы, которые нужно освободить")
    for did in sorted(affected):
        doc=one(c,"select * from document where id=%s for update",(did,))
        state="IN_TRANSIT" if doc["kind"]=="TRANSFER" and any(total(c,z["id"],"TRANSFER_SEND",-1) for z in lines(c,doc)) else "WAITING"
        transition(c,doc,cmd,state,"Блокировка товара: "+reason)
    post(c,o,p["balance_id"],-q);post(c,o,out,q)
    return {"balance_id":out}

ACTIONS={
 "create":create,"receive":receive,"close_receipt":close_receipt,"putaway":putaway,"reserve":reserve,
 "pick":pick_or_return,"return":lambda c,m,a,b:pick_or_return(c,m,a,b,True),"ship":ship,"cancel":cancel,
 "move":move,"transfer_send":transfer_send,"transfer_receive":transfer_receive_or_loss,
 "transfer_loss":lambda c,m,a,b:transfer_receive_or_loss(c,m,a,b,True),
 "count_open":count_open,"count_record":count_record,"count_add":count_add,"count_close":count_close,
 "count_cancel":lambda c,m,a,b:count_close(c,m,a,b,True),
 "block":block,"unblock":lambda c,m,a,b:block(c,m,a,b,True),
}

def execute(conn:Connection, actor:int, action:str, key:UUID, body:dict):
    """Call using a clean connection; commit/rollback is owned here."""
    need(action in ACTIONS,"Неизвестная операция",404)
    need(isinstance(body,dict),"Нужен объект запроса",422)
    raw=json.dumps(body,sort_keys=True,ensure_ascii=False,separators=(",",":"),allow_nan=False)
    digest=hashlib.sha256(raw.encode()).hexdigest()
    with conn.transaction(),conn.cursor(row_factory=dict_row) as c:
        inserted=c.execute("""insert into command(actor_id,operation,request_key,request_digest)
            values(%s,%s,%s,%s) on conflict(actor_id,operation,request_key) do nothing returning id""",
            (actor,action,key,digest)).fetchone()
        if inserted is None:
            saved=one(c,"select request_digest,response from command where actor_id=%s and operation=%s and request_key=%s",(actor,action,key))
            need(saved["request_digest"]==digest,"Ключ уже использован для другого запроса")
            return saved["response"]
        try: result=ACTIONS[action](c,inserted["id"],actor,body)
        except (KeyError,TypeError) as e:
            raise DomainError("Некорректные поля запроса",422) from e
        c.execute("update command set response=%s where id=%s",(Jsonb(result),inserted["id"]))
        return result
