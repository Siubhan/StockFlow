from pathlib import Path
from datetime import date,timedelta
from typing import Annotated
from uuid import UUID
import os
import psycopg
from psycopg.rows import dict_row
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.responses import FileResponse, JSONResponse
from .auth import verify_password,DUMMY
from .contracts import (MODELS,RESULTS,Profile,Catalog,Stock,Page,DocumentListRow,Detail,Journal,Reconcile,Report,BalanceAllocation)
from .service import execute,DomainError
from . import __version__

WEB=Path(__file__).parent/"web"
class RequestProtection:
    def __init__(self,app):self.app=app
    async def __call__(self,scope,receive,send):
        if scope["type"]!="http":return await self.app(scope,receive,send)
        hdr=dict(scope.get("headers",[]))
        if scope["method"] in {"POST","PUT","PATCH","DELETE"}:
            origin=hdr.get(b"origin")
            expected=scope["scheme"].encode()+b"://"+hdr.get(b"host",b"")
            if origin and origin!=expected:
                return await JSONResponse({"detail":"Недопустимый источник запроса"},status_code=403)(scope,receive,send)
            leng=hdr.get(b"content-length")
            if leng and (not leng.isdigit() or int(leng)>131072):
                return await JSONResponse({"detail":"Слишком большой запрос"},status_code=413)(scope,receive,send)
            data=bytearray()
            while True:
                msg=await receive()
                if msg["type"]=="http.disconnect":return
                data.extend(msg.get("body",b""))
                if len(data)>131072:
                    return await JSONResponse({"detail":"Слишком большой запрос"},status_code=413)(scope,receive,send)
                if not msg.get("more_body",False):break
            sent=False
            original=receive
            async def replay():
                nonlocal sent
                if not sent:
                    sent=True
                    return {"type":"http.request","body":bytes(data),"more_body":False}
                return await original()
            receive=replay
        async def secured(msg):
            if msg["type"]=="http.response.start":
                msg["headers"]=list(msg.get("headers",[]))+[
                  (b"cache-control",b"no-store"),(b"x-content-type-options",b"nosniff"),(b"referrer-policy",b"no-referrer"),
                  (b"content-security-policy",b"default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'")]
            await send(msg)
        return await self.app(scope,receive,secured)

def create_app(database_url=None):
    url=database_url or os.environ.get("STOCKFLOW_DATABASE_URL")
    app=FastAPI(title="StockFlow API",version=__version__,docs_url=None,redoc_url=None,openapi_url=None)
    basic=HTTPBasic(auto_error=False)
    def db():
        if not url:raise HTTPException(503,"База не настроена")
        return psycopg.connect(url,autocommit=True,row_factory=dict_row,connect_timeout=5)
    def auth(creds:Annotated[HTTPBasicCredentials|None,Depends(basic)]):
        if not creds or len(creds.username)>100 or len(creds.password)>256:raise HTTPException(401,"Требуется вход")
        with db() as c:
            user=c.execute("select id,login,display_name,password_hash from actor where login=%s",(creds.username,)).fetchone()
            valid=verify_password(creds.password,user["password_hash"] if user else DUMMY)
            if not user or not valid:raise HTTPException(401,"Неверный логин или пароль")
            grants=c.execute("select g.warehouse_id,g.role,w.code,w.name from actor_grant g join warehouse w on w.id=g.warehouse_id where actor_id=%s order by w.id,role",(user["id"],)).fetchall()
            return {"id":user["id"],"login":user["login"],"display_name":user["display_name"],"grants":grants}
    def allowed(user,wh,roles=None):
        rows=[g for g in user["grants"] if g["warehouse_id"]==wh and (roles is None or g["role"] in roles)]
        if not rows:raise HTTPException(403,"Недостаточно прав на складе")
        return rows
    def allowed_docs(user,d):
        grants=[g for g in user["grants"] if g["warehouse_id"] in (d["warehouse_id"],d["target_warehouse_id"])
               and (g["role"]!="counter" or d["kind"]=="COUNT")]
        if not grants:raise HTTPException(404,"Документ не найден")
        return grants
    unrestricted=("dispatcher","keeper","supervisor","integration")
    app.add_middleware(RequestProtection)
    @app.exception_handler(DomainError)
    def domain_error(req,e):return JSONResponse({"detail":str(e)},status_code=e.status)
    @app.exception_handler(psycopg.Error)
    def database_error(req,e):return JSONResponse({"detail":"Операция не проведена. Повторите запрос с тем же ключом."},status_code=503)
    @app.get("/healthz")
    def health():
        with db() as c:c.execute("select 1")
        return {"ok":True,"version":__version__}
    @app.get("/api/me",response_model=Profile)
    def me(user=Depends(auth)):return user
    @app.get("/api/catalog",response_model=Catalog)
    def catalog(warehouse_id:int,user=Depends(auth)):
        allowed(user,warehouse_id)
        with db() as c:
            return {"warehouses":c.execute("select id,code,name from warehouse order by code").fetchall(),
                   "locations":c.execute("select id,code,kind,count_document_id from location where warehouse_id=%s order by code",(warehouse_id,)).fetchall(),
                   "skus":c.execute("select id,code,name,unit,expiry_required from sku order by code limit 1000").fetchall()}
    @app.get("/api/stock",response_model=Page[Stock])
    def stock(warehouse_id:int, search:str=Query("",max_length=100), offset:int=Query(0,ge=0), limit:int=Query(100,ge=1,le=200),user=Depends(auth)):
        allowed(user,warehouse_id,unrestricted)
        term="%"+search+"%"
        with db() as c:
            rows=c.execute("""select * from stock_position where warehouse_id=%s and qty>0
                and (sku_code ilike %s or sku_name ilike %s or location_code ilike %s)
                order by sku_code,location_code,expiry_on,received_at,balance_id offset %s limit %s""",(warehouse_id,term,term,term,offset,limit+1)).fetchall()
            return {"items":rows[:limit],"has_more":len(rows)>limit}
    @app.get("/api/stock/{balance_id}/allocations",response_model=list[BalanceAllocation])
    def balance_allocations(balance_id:int,user=Depends(auth)):
        with db() as c:
            p=c.execute("select warehouse_id from stock_position where balance_id=%s",(balance_id,)).fetchone()
            if not p:raise HTTPException(404,"Остаток не найден")
            allowed(user,p["warehouse_id"],("supervisor",))
            return c.execute("""select a.id,a.quantity,dl.document_id,d.number from reservation_allocation a join document_line dl on dl.id=a.document_line_id
               join document d on d.id=dl.document_id where a.balance_id=%s and a.quantity>0 order by a.id""",(balance_id,)).fetchall()
    @app.get("/api/documents",response_model=Page[DocumentListRow])
    def documents(warehouse_id:int,kind:str|None=None,status:str|None=None,offset:int=Query(0,ge=0),limit:int=Query(50,ge=1,le=100),user=Depends(auth)):
        roles=allowed(user,warehouse_id)
        if all(r["role"]=="counter" for r in roles):kind="COUNT"
        with db() as c:
            rows=c.execute("""select d.*,w.code source_code,t.code target_code from document d join warehouse w on w.id=d.warehouse_id
               left join warehouse t on t.id=d.target_warehouse_id
               where (d.warehouse_id=%s or d.target_warehouse_id=%s) and (%s::text is null or d.kind=%s)
                 and (%s::text is null or d.status=%s) order by d.created_at desc,d.id desc offset %s limit %s""",
                (warehouse_id,warehouse_id,kind,kind,status,status,offset,limit+1)).fetchall()
            return {"items":rows[:limit],"has_more":len(rows)>limit}
    @app.get("/api/documents/{document_id}",response_model=Detail,response_model_exclude_unset=True)
    def detail(document_id:int,user=Depends(auth)):
        with db() as c:
            d=c.execute("select * from document where id=%s",(document_id,)).fetchone()
            if not d:raise HTTPException(404,"Документ не найден")
            grants=allowed_docs(user,d)
            blind=all(g["role"]=="counter" for g in grants)
            ls=c.execute("""select dl.*,s.code sku_code,s.name sku_name,
              coalesce(x.received,0) received,coalesce(x.shipped,0) shipped,coalesce(x.moved,0) moved,
              coalesce(x.sent,0) sent,coalesce(x.transfer_received,0) transfer_received,coalesce(x.loss,0) loss
              from document_line dl join sku s on s.id=dl.sku_id
              left join lateral (select
                sum(p.delta) filter(where o.kind='RECEIVE' and p.delta>0) received,
                sum(-p.delta) filter(where o.kind='SHIP' and p.delta<0) shipped,
                sum(p.delta) filter(where o.kind='MOVE' and p.delta>0) moved,
                sum(-p.delta) filter(where o.kind='TRANSFER_SEND' and p.delta<0) sent,
                sum(-p.delta) filter(where o.kind='TRANSFER_RECEIVE' and p.delta<0) transfer_received,
                sum(-p.delta) filter(where o.kind='TRANSFER_LOSS' and p.delta<0) loss
                from stock_posting p join stock_operation o on o.id=p.operation_id where p.document_line_id=dl.id) x on true
              where dl.document_id=%s order by line_no""",(document_id,)).fetchall()
            if blind:
                cl=c.execute("""select cl.id,cl.counted_qty,sp.sku_code,sp.sku_name,sp.lot_code,sp.location_code,sp.condition
                 from count_line cl join stock_position sp on sp.balance_id=cl.balance_id where cl.document_id=%s order by cl.id""",(document_id,)).fetchall()
                return {"document":d,"lines":[],"allocations":[],"count_lines":cl,"events":[],"transit":[]}
            al=c.execute("""select a.id,a.document_line_id,a.quantity,sp.location_code,sp.location_kind,sp.sku_code,sp.lot_code,
              sp.balance_id,sp.layer_id from reservation_allocation a join document_line dl on dl.id=a.document_line_id
              join stock_position sp on sp.balance_id=a.balance_id where dl.document_id=%s and a.quantity>0 order by a.id""",(document_id,)).fetchall()
            cl=c.execute("""select cl.*,sp.sku_code,sp.sku_name,sp.lot_code,sp.location_code,sp.condition,sp.reserved_qty
              from count_line cl join stock_position sp on sp.balance_id=cl.balance_id where cl.document_id=%s order by cl.id""",(document_id,)).fetchall()
            transit=c.execute("""select sp.* from stock_position sp join location l on l.id=sp.location_id where l.transfer_id=%s and sp.qty>0""",
                              (document_id,)).fetchall()
            events=c.execute("select before_status,after_status,reason,created_at from document_event where document_id=%s order by id desc limit 100",(document_id,)).fetchall()
            conflicts=[]
            if any(g["role"]=="supervisor" for g in grants) and d["kind"]=="COUNT":
                conflicts=c.execute("""select a.id,a.quantity,cl.balance_id,cl.reserved_qty,cl.counted_qty,dl.document_id,doc.number
                    from (select cl.*,b.reserved_qty from count_line cl join stock_balance b on b.id=cl.balance_id
                      where cl.document_id=%s and cl.counted_qty<b.reserved_qty) cl
                    join reservation_allocation a on a.balance_id=cl.balance_id and a.quantity>0
                    join document_line dl on dl.id=a.document_line_id join document doc on doc.id=dl.document_id
                    order by cl.balance_id,a.id""",(document_id,)).fetchall()
            rh=c.execute("""select e.id,o.occurred_at,o.kind,e.delta,sp.sku_code,sp.location_code
                from reservation_event e join stock_operation o on o.id=e.operation_id
                 join reservation_allocation a on a.id=e.allocation_id join document_line dl on dl.id=a.document_line_id
                 join stock_position sp on sp.balance_id=a.balance_id
                where dl.document_id=%s order by e.id desc limit 100""",(document_id,)).fetchall()
            return {"document":d,"lines":ls,"allocations":al,"count_lines":cl,"events":events,"transit":transit,"count_conflicts":conflicts,"reservation_history":rh}
    @app.get("/api/journal",response_model=Page[Journal])
    def journal(warehouse_id:int,offset:int=Query(0,ge=0),limit:int=Query(50,ge=1,le=100),user=Depends(auth)):
        allowed(user,warehouse_id,unrestricted)
        with db() as c:
            rows=c.execute("""select p.id,o.kind,o.occurred_at,o.reason,a.display_name executor,p.delta,
               sp.location_code,sp.sku_code,sp.lot_code,o.document_id
               from stock_posting p join stock_operation o on o.id=p.operation_id join actor a on a.id=o.actor_id
               join stock_position sp on sp.balance_id=p.balance_id where sp.warehouse_id=%s
               order by p.id desc offset %s limit %s""",(warehouse_id,offset,limit+1)).fetchall()
            return {"items":rows[:limit],"has_more":len(rows)>limit}
    @app.get("/api/reconcile",response_model=Reconcile)
    def reconcile(warehouse_id:int,user=Depends(auth)):
        allowed(user,warehouse_id,("supervisor",))
        with db() as c:
            return c.execute("""select
             (select count(*) from physical_discrepancy v join stock_position p on p.balance_id=v.balance_id where p.warehouse_id=%s) physical,
             (select count(*) from reservation_discrepancy v join stock_position p on p.balance_id=v.balance_id where p.warehouse_id=%s) reservation,
             (select count(*) from allocation_discrepancy v join reservation_allocation a on a.id=v.allocation_id
                 join stock_position p on p.balance_id=a.balance_id where p.warehouse_id=%s) allocation""",(warehouse_id,warehouse_id,warehouse_id)).fetchone()
    @app.get("/api/report",response_model=Report)
    def report(warehouse_id:int,sku_id:int,date_from:date,date_to:date,user=Depends(auth)):
        allowed(user,warehouse_id,("dispatcher","supervisor"))
        if date_to<date_from or (date_to-date_from).days>90:raise HTTPException(422,"Период до 91 дня")
        with db() as c:
            return c.execute("""with w as (select time_zone from warehouse where id=%s),
               movement as (
                  select (o.occurred_at at time zone w.time_zone)::date AS day_key,p.delta,o.kind
                  from stock_posting p join stock_operation o on o.id=p.operation_id
                   join stock_position sp on sp.balance_id=p.balance_id cross join w
                  where sp.warehouse_id=%s and sp.sku_id=%s
                    and o.occurred_at < ((%s::date+1)::timestamp at time zone w.time_zone)
               ), days as (select generate_series(%s::date,%s::date,interval '1 day')::date AS day_key),
               opening as (select coalesce(sum(delta),0) quantity from movement where day_key<%s),
               daily as (select day_key,sum(delta) net,
                  coalesce(sum(delta) filter(where kind='RECEIVE' and delta>0),0) receipt,
                  coalesce(sum(-delta) filter(where kind='SHIP' and delta<0),0) shipment,
                  coalesce(sum(delta) filter(where kind='TRANSFER_RECEIVE' and delta>0),0) transfer_in,
                  coalesce(sum(-delta) filter(where kind='TRANSFER_SEND' and delta<0),0) transfer_out
                  from movement where day_key>=%s group by day_key),
               running as (select days.day_key,opening.quantity+sum(coalesce(daily.net,0)) over(order by days.day_key) closing,
                  coalesce(receipt,0) receipt,coalesce(shipment,0) shipment,coalesce(transfer_in,0) transfer_in,coalesce(transfer_out,0) transfer_out
                  from days cross join opening left join daily on daily.day_key=days.day_key)
               select sum(receipt) receipt,sum(shipment) shipment,sum(transfer_in) transfer_in,sum(transfer_out) transfer_out,
                  round(avg(closing),2) average_daily_on_hand,(array_agg(closing order by day_key desc))[1] closing_on_hand from running""",
               (warehouse_id,warehouse_id,sku_id,date_to,date_from,date_to,date_from,date_from)).fetchone()
    def handler(action,model):
        def command(body, key:Annotated[UUID,Header(alias="Idempotency-Key")],user=Depends(auth)):
            with db() as c:return execute(c,user["id"],action,key,body.model_dump(mode="json"))
        command.__annotations__["body"]=model
        command.__name__=action
        return command
    for action,model in MODELS.items():
        app.post("/api/commands/"+action,operation_id=action,tags=["commands"],response_model=RESULTS[action],responses={401:{"description":"Нет авторизации"},403:{"description":"Нет прав"},409:{"description":"Бизнес-конфликт"},503:{"description":"Операция не подтверждена"}})(handler(action,model))
    @app.get("/",include_in_schema=False)
    def index():return FileResponse(WEB/"index.html",media_type="text/html")
    @app.get("/assets/{name}",include_in_schema=False)
    def asset(name:str):
        if name not in {"app.js","style.css"}:raise HTTPException(404)
        return FileResponse(WEB/name)
    return app
