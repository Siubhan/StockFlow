"""Populate synthetic catalog/users and stock through normal receipt commands."""
import os
from uuid import uuid5,NAMESPACE_URL
import psycopg
from psycopg.rows import dict_row
from .auth import password_hash
from .service import execute

USERS={"dispatcher":"Диспетчер","keeper-a":"Кладовщик А","keeper-b":"Кладовщик Б",
       "supervisor":"Руководитель","counter":"Инвентаризатор","integration":"Интеграционный клиент"}
def seed(url,password):
    with psycopg.connect(url,autocommit=True,row_factory=dict_row) as c:
        with c.transaction():
            c.execute("select pg_advisory_xact_lock(6010732)")
            for code,name in [("A","Центральный склад"),("B","Региональный склад")]:
                c.execute("insert into warehouse(code,name,time_zone) values(%s,%s,'UTC') on conflict(code) do nothing",(code,name))
            warehouses={r["code"]:r["id"] for r in c.execute("select code,id from warehouse")}
            for code,name,expiry in [("BOLT-08","Болт М8",False),("TAPE-50","Скотч 50 мм",False),("GLUE-01","Клей монтажный",True),("BOX-01","Коробка S",False)]:
                c.execute("insert into sku(code,name,unit,expiry_required) values(%s,%s,'шт',%s) on conflict(code) do nothing",(code,name,expiry))
            sku={r["code"]:r["id"] for r in c.execute("select code,id from sku")}
            for w in warehouses.values():
                for code,kind in [("IN","RECEIVING"),("A-01","STORAGE"),("A-02","STORAGE"),("OUT","SHIPPING"),("Q","QUARANTINE")]:
                    c.execute("insert into location(warehouse_id,code,kind) values(%s,%s,%s) on conflict(warehouse_id,code) do nothing",(w,code,kind))
            for login,name in USERS.items():
                if not c.execute("select 1 from actor where login=%s",(login,)).fetchone():
                    c.execute("insert into actor(login,display_name,password_hash) values(%s,%s,%s)",(login,name,password_hash(password)))
            actors={r["login"]:r["id"] for r in c.execute("select login,id from actor")}
            for login,role,whs in [("dispatcher","dispatcher",["A","B"]),("keeper-a","keeper",["A"]),("keeper-b","keeper",["B"]),
                  ("supervisor","supervisor",["A","B"]),("counter","counter",["A","B"]),("integration","integration",["A","B"])]:
                for wh in whs:c.execute("insert into actor_grant values(%s,%s,%s) on conflict do nothing",(actors[login],warehouses[wh],role))
        def action(user,operation,tag,**body):
            return execute(c,actors[user],operation,uuid5(NAMESPACE_URL,"stockflow.seed.v1/"+tag),body)
        for wh,keeper,amount in [("A","keeper-a",100),("B","keeper-b",50)]:
            w=warehouses[wh];ls={r["code"]:r["id"] for r in c.execute("select code,id from location where warehouse_id=%s",(w,))}
            lines=[{"sku_id":sku[k],"quantity":amount if k=="BOLT-08" else 30} for k in ("BOLT-08","TAPE-50","GLUE-01","BOX-01")]
            d=action("dispatcher","create",wh+"/create",kind="RECEIPT",warehouse_id=w,number="SEED-"+wh,lines=lines)["document_id"]
            for row in c.execute("select * from document_line where document_id=%s order by line_no",(d,)).fetchall():
                code=next(k for k,v in sku.items() if v==row["sku_id"])
                tag=f"{wh}/{code}"
                received=action(keeper,"receive",tag+"/receive",document_id=d,line_id=row["id"],location_id=ls["IN"],
                                quantity=row["quantity"],lot_code="DEMO-"+code,expiry_on="2099-12-31" if code=="GLUE-01" else None)["balance_id"]
                action(keeper,"putaway",tag+"/putaway",balance_id=received,target_location_id=ls["A-01"],quantity=row["quantity"])
if __name__=="__main__":
    seed(os.environ["STOCKFLOW_DATABASE_URL"],os.environ["STOCKFLOW_DEMO_PASSWORD"])
