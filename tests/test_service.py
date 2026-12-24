from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4
import os
import psycopg
from psycopg import sql
from psycopg.rows import dict_row
import pytest
from stockflow.service import execute, DomainError

URL=os.environ.get("STOCKFLOW_TEST_DATABASE_URL")
SCHEMA_SQL=Path(__file__).resolve().parents[1]/"db/migrations/001_initial.sql"

@pytest.fixture
def db():
    if not URL: pytest.fail("Set STOCKFLOW_TEST_DATABASE_URL to an isolated test database")
    schema="sf_test_"+uuid4().hex
    with psycopg.connect(URL,autocommit=True) as admin:
        admin.execute(sql.SQL("create schema {}").format(sql.Identifier(schema)))
    def connect():
        return psycopg.connect(URL,autocommit=True,options=f"-c search_path={schema}",row_factory=dict_row)
    connect.dsn=psycopg.conninfo.make_conninfo(URL,options=f"-c search_path={schema}")
    try:
        with connect() as c:
            c.execute(SCHEMA_SQL.read_text())
            c.execute("insert into warehouse(code,name,time_zone) values ('A','Склад А','UTC'),('B','Склад Б','UTC')")
            c.execute("insert into sku(code,name,unit,expiry_required) values ('X','Болт','шт',false),('Y','Клей','шт',true)")
            c.execute("""insert into actor(login,display_name,password_hash)
                values ('dispatcher','Диспетчер','test'),('keeper','Кладовщик А','test'),
                ('receiver','Кладовщик Б','test'),('super','Руководитель','test'),('counter','Инвентаризатор','test'),
                ('other','Без прав','test')""")
            c.execute("""insert into actor_grant values (1,1,'dispatcher'),(1,2,'dispatcher'),(2,1,'keeper'),
               (3,2,'keeper'),(4,1,'supervisor'),(4,2,'supervisor'),(5,1,'counter'),(4,1,'counter')""")
            c.execute("""insert into location(warehouse_id,code,kind) values
                (1,'IN','RECEIVING'),(1,'A01','STORAGE'),(1,'OUT','SHIPPING'),(1,'Q','QUARANTINE'),
                (1,'A02','STORAGE'),(2,'IN','RECEIVING'),(2,'B01','STORAGE'),(2,'OUT','SHIPPING')""")
        yield connect
    finally:
        with psycopg.connect(URL,autocommit=True) as admin:
            admin.execute(sql.SQL("drop schema {} cascade").format(sql.Identifier(schema)))

def do(db,actor,action,key=None,**body):
    with db() as c:return execute(c,actor,action,key or uuid4(),body)
def query(db,q,args=()):
    with db() as c:return c.execute(q,args).fetchall()
def scalar(db,q,args=()):
    return next(iter(query(db,q,args)[0].values()))
def doc(db,kind,qty=10,sku=1,number=None,**kw):
    return do(db,1,"create",kind=kind,warehouse_id=1,number=number or str(uuid4()),
              lines=[] if kind=="COUNT" else [{"sku_id":sku,"quantity":qty}],**kw)["document_id"]
def line(db,d):return scalar(db,"select id from document_line where document_id=%s",(d,))
def receive(db,qty=10,sku=1,lot="STD",expiry=None,storage=2,planned=None):
    d=doc(db,"RECEIPT",planned or qty,sku)
    r=do(db,2,"receive",document_id=d,line_id=line(db,d),location_id=1,quantity=qty,lot_code=lot,expiry_on=expiry)
    result=do(db,2,"putaway",balance_id=r["balance_id"],target_location_id=storage,quantity=qty)
    return d,result["balance_id"]
def reserve(db,d):return do(db,1,"reserve",document_id=d)
def alloc(db,d):
    return query(db,"""select a.* from reservation_allocation a join document_line l on l.id=a.document_line_id
        where l.document_id=%s and a.quantity>0 order by a.id""",(d,))
def all_consistent(db):
    for name in ("physical_discrepancy","reservation_discrepancy","allocation_discrepancy"):
        assert scalar(db,"select count(*) from "+name)==0

def test_full_order_and_partial_shipment(db):
    _,bid=receive(db,10)
    d=doc(db,"ORDER",7)
    assert reserve(db,d)["reserved"]
    a=alloc(db,d)[0]
    assert scalar(db,"select available from stock_position where balance_id=%s",(bid,))==3
    r=do(db,2,"pick",document_id=d,allocation_id=a["id"],target_location_id=3,quantity=7)
    assert scalar(db,"select sum(on_hand) from stock_position")==10
    a=alloc(db,d)[0];assert a["balance_id"]==r["balance_id"]
    assert do(db,2,"ship",document_id=d,allocation_id=a["id"],quantity=4)["status"]=="PARTIAL"
    assert scalar(db,"select sum(on_hand) from stock_position")==6
    assert do(db,2,"ship",document_id=d,allocation_id=a["id"],quantity=3)["status"]=="COMPLETED"
    assert scalar(db,"select sum(on_hand) from stock_position")==3
    all_consistent(db)

def test_twenty_concurrent_reservations_cannot_oversell(db):
    receive(db,10)
    orders=[doc(db,"ORDER",1) for _ in range(20)]
    with ThreadPoolExecutor(max_workers=20) as pool:
        results=list(pool.map(lambda d:reserve(db,d),orders))
    assert sum(r["reserved"] for r in results)==10
    assert scalar(db,"select sum(reserved_qty) from stock_balance")==10
    assert scalar(db,"select sum(available) from stock_position")==0
    all_consistent(db)

def test_two_seven_unit_orders(db):
    receive(db,10);orders=[doc(db,"ORDER",7),doc(db,"ORDER",7)]
    with ThreadPoolExecutor(2) as ex: results=list(ex.map(lambda d:reserve(db,d),orders))
    assert sum(r["reserved"] for r in results)==1
    assert scalar(db,"select sum(reserved_qty) from stock_balance")==7

def test_all_or_nothing_multiline(db):
    receive(db,10)
    d=do(db,1,"create",kind="ORDER",warehouse_id=1,number="multi",lines=[{"sku_id":1,"quantity":2},{"sku_id":2,"quantity":1}])["document_id"]
    assert not reserve(db,d)["reserved"]
    assert not alloc(db,d)
    assert scalar(db,"select sum(reserved_qty) from stock_balance")==0

def test_idempotent_concurrent_request_and_conflict(db):
    d=doc(db,"RECEIPT",10);key=uuid4()
    body=dict(document_id=d,line_id=line(db,d),location_id=1,quantity=10,lot_code="STD")
    with ThreadPoolExecutor(2) as ex: results=list(ex.map(lambda _:do(db,2,"receive",key,**body),range(2)))
    assert results[0]==results[1]
    assert scalar(db,"select sum(qty) from stock_balance")==10
    with pytest.raises(DomainError,match="Ключ"): do(db,2,"receive",key,**{**body,"quantity":9})
    all_consistent(db)

def test_fefo_and_fifo_excludes_expired(db):
    receive(db,3,2,"FAR","2099-12-30")
    _,near=receive(db,4,2,"NEAR","2099-01-01")
    _,expired=receive(db,8,2,"OLD","2000-01-01")
    d=doc(db,"ORDER",4,2);assert reserve(db,d)["reserved"]
    assert alloc(db,d)[0]["balance_id"]==near
    assert scalar(db,"select available from stock_position where balance_id=%s",(expired,))==0
    _,old=receive(db,2);receive(db,2)
    d=doc(db,"ORDER",2);reserve(db,d)
    assert alloc(db,d)[0]["balance_id"]==old

def test_return_before_cancellation(db):
    receive(db,10);d=doc(db,"ORDER",7);reserve(db,d)
    a=alloc(db,d)[0]
    do(db,2,"pick",document_id=d,allocation_id=a["id"],target_location_id=3,quantity=7)
    with pytest.raises(DomainError,match="верните"):do(db,1,"cancel",document_id=d,reason="Отмена")
    a=alloc(db,d)[0]
    do(db,2,"return",document_id=d,allocation_id=a["id"],target_location_id=2,quantity=7)
    assert do(db,1,"cancel",document_id=d,reason="Отмена")["status"]=="CANCELLED"
    assert scalar(db,"select sum(available) from stock_position")==10
    all_consistent(db)

def test_internal_movement_only_free_and_same_layer(db):
    _,bid=receive(db,10);d=doc(db,"ORDER",7);reserve(db,d)
    move=doc(db,"MOVE",3)
    with pytest.raises(DomainError):do(db,2,"move",document_id=move,line_id=line(db,move),balance_id=bid,target_location_id=5,quantity=4)
    assert do(db,2,"move",document_id=move,line_id=line(db,move),balance_id=bid,target_location_id=5,quantity=3)["status"]=="COMPLETED"
    assert scalar(db,"select count(distinct layer_id) from stock_balance where qty>0")==1
    assert scalar(db,"select sum(qty) from stock_balance")==10
    all_consistent(db)

def test_transfer_partial_and_loss(db):
    receive(db,10);d=doc(db,"TRANSFER",10,target_warehouse_id=2);reserve(db,d)
    a=alloc(db,d)[0]
    transit=do(db,2,"transfer_send",document_id=d,allocation_id=a["id"],quantity=10)["transit_balance_id"]
    assert scalar(db,"select sum(in_transit) from stock_position")==10
    assert scalar(db,"select sum(on_hand) from stock_position")==0
    with pytest.raises(DomainError) as err:do(db,2,"transfer_receive",document_id=d,balance_id=transit,quantity=8,target_location_id=6)
    assert err.value.status==403
    assert do(db,3,"transfer_receive",document_id=d,balance_id=transit,quantity=8,target_location_id=6)["status"]=="IN_TRANSIT"
    assert scalar(db,"select sum(in_transit) from stock_position")==2
    assert do(db,4,"transfer_loss",document_id=d,balance_id=transit,quantity=2,reason="Недостача")["status"]=="COMPLETED"
    assert scalar(db,"select sum(on_hand) from stock_position")==8
    all_consistent(db)

def test_count_freeze_roles_and_reconcile_reservation(db):
    _,bid=receive(db,10);d=doc(db,"ORDER",9);reserve(db,d)
    count=doc(db,"COUNT")
    do(db,1,"count_open",document_id=count,location_ids=[2])
    other=doc(db,"ORDER",1);assert not reserve(db,other)["reserved"]
    a=alloc(db,d)[0]
    with pytest.raises(DomainError,match="инвентаризацией"):do(db,2,"pick",document_id=d,allocation_id=a["id"],target_location_id=3,quantity=1)
    cl=scalar(db,"select id from count_line where document_id=%s",(count,))
    do(db,5,"count_record",document_id=count,count_line_id=cl,quantity=8)
    with pytest.raises(DomainError,match="резерва"):do(db,4,"count_close",document_id=count,reason="Недостача")
    assert do(db,4,"count_close",document_id=count,reason="Недостача",release_allocations=[{"allocation_id":a["id"],"quantity":1}])["status"]=="COMPLETED"
    assert scalar(db,"select qty from stock_balance where id=%s",(bid,))==8
    assert alloc(db,d)[0]["quantity"]==8
    assert scalar(db,"select status from document where id=%s",(d,))=="WAITING"
    all_consistent(db)

def test_count_cannot_approve_own_count(db):
    receive(db);d=doc(db,"COUNT");do(db,1,"count_open",document_id=d,location_ids=[2])
    cl=scalar(db,"select id from count_line where document_id=%s",(d,))
    do(db,4,"count_record",document_id=d,count_line_id=cl,quantity=10)
    with pytest.raises(DomainError):do(db,4,"count_close",document_id=d,reason="Сверка")
    assert do(db,4,"count_cancel",document_id=d,reason="Повтор")["status"]=="CANCELLED"

def test_count_unrecorded_surplus(db):
    d=doc(db,"COUNT");do(db,1,"count_open",document_id=d,location_ids=[2])
    do(db,5,"count_add",document_id=d,location_id=2,sku_id=1,lot_code="NEW",quantity=3)
    with pytest.raises(DomainError,match="уже учтена"):do(db,5,"count_add",document_id=d,location_id=2,sku_id=1,lot_code="NEW",quantity=3)
    assert do(db,4,"count_close",document_id=d,reason="Излишек")["status"]=="COMPLETED"
    assert scalar(db,"select sum(qty) from stock_balance")==3
    all_consistent(db)

def test_block_and_unblock(db):
    _,bid=receive(db)
    b=do(db,4,"block",balance_id=bid,target_location_id=4,quantity=3,reason="Проверка")["balance_id"]
    assert scalar(db,"select sum(available) from stock_position")==7
    do(db,4,"unblock",balance_id=b,target_location_id=2,quantity=3,reason="Годен")
    assert scalar(db,"select sum(available) from stock_position")==10
    all_consistent(db)

def test_bad_role_and_invalid_data(db):
    d=doc(db,"RECEIPT")
    with pytest.raises(DomainError) as er:do(db,6,"receive",document_id=d,line_id=line(db,d),location_id=1,quantity=1,lot_code="STD")
    assert er.value.status==403
    with pytest.raises(DomainError) as er:do(db,2,"receive",document_id=d,line_id=line(db,d),location_id=1,quantity=-1,lot_code="STD")
    assert er.value.status==422
    assert scalar(db,"select count(*) from stock_balance")==0

def test_rollback_after_projection_change(db):
    d=doc(db,"RECEIPT")
    with db() as c:
        c.execute("""create function fail_post() returns trigger language plpgsql as $$begin raise exception 'test failure';end$$;
        create trigger fail_post before insert on stock_posting for each row execute function fail_post()""")
    key=uuid4();b=dict(document_id=d,line_id=line(db,d),location_id=1,quantity=10,lot_code="STD")
    with pytest.raises(psycopg.Error):do(db,2,"receive",key,**b)
    assert scalar(db,"select count(*) from stock_balance")==0
    assert scalar(db,"select count(*) from command where request_key=%s",(key,))==0
    with db() as c:c.execute("drop trigger fail_post on stock_posting")
    do(db,2,"receive",key,**b)
    all_consistent(db)

def test_physical_journal_append_only_and_sql_check(db):
    _,bid=receive(db)
    with db() as c:
        with pytest.raises(psycopg.Error):c.execute("delete from stock_posting")
        with pytest.raises(psycopg.Error):c.execute("update stock_balance set qty=-1 where id=%s",(bid,))
    assert scalar(db,"select sum(qty) from stock_balance")==10
    all_consistent(db)

def test_block_reserved_requires_explicit_resolution(db):
    _,bid=receive(db,10);d=doc(db,"ORDER",9);reserve(db,d)
    a=alloc(db,d)[0]
    with pytest.raises(DomainError,match="конфликтующие"):
        do(db,4,"block",balance_id=bid,target_location_id=4,quantity=3,reason="Брак")
    do(db,4,"block",balance_id=bid,target_location_id=4,quantity=3,reason="Брак",
       release_allocations=[{"allocation_id":a["id"],"quantity":2}])
    assert alloc(db,d)[0]["quantity"]==7
    assert scalar(db,"select sum(blocked) from stock_position")==3
    assert scalar(db,"select status from document where id=%s",(d,))=="WAITING"
    all_consistent(db)

def test_partial_receipt_close_with_shortage(db):
    d,bid=receive(db,qty=7,planned=10)
    assert scalar(db,"select status from document where id=%s",(d,))=="PARTIAL"
    assert do(db,4,"close_receipt",document_id=d,reason="Недостача 3")["status"]=="COMPLETED"
    assert scalar(db,"select sum(qty) from stock_balance")==7
    all_consistent(db)

def test_excess_requires_supervisor_and_reason(db):
    d=doc(db,"RECEIPT",10)
    payload=dict(document_id=d,line_id=line(db,d),location_id=1,quantity=11,lot_code="STD")
    with pytest.raises(DomainError) as err:do(db,2,"receive",**payload)
    assert err.value.status==403
    with pytest.raises(DomainError):do(db,4,"receive",**payload)
    assert do(db,4,"receive",**payload,reason="Разрешён излишек")["status"]=="COMPLETED"
    assert scalar(db,"select sum(qty) from stock_balance")==11
    all_consistent(db)
