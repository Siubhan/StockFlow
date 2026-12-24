from uuid import uuid4
import pytest
from fastapi.testclient import TestClient
from stockflow.app import create_app
from stockflow.auth import password_hash
from test_service import db,doc,receive,line,do

@pytest.fixture
def client(db):
    with db() as c:c.execute("update actor set password_hash=%s",(password_hash("secret"),))
    with TestClient(create_app(db.dsn)) as client:yield client
def post(client,user,action,body,key=None):
    return client.post("/api/commands/"+action,json=body,headers={"Idempotency-Key":str(key or uuid4())},auth=(user,"secret"))
def test_auth_and_guard(client):
    assert client.get("/healthz").json()["ok"]
    assert client.get("/api/stock",params={"warehouse_id":1}).status_code==401
    assert client.get("/api/stock",params={"warehouse_id":1},auth=("receiver","secret")).status_code==403
    assert client.get("/api/stock",params={"warehouse_id":1},auth=("counter","secret")).status_code==403
    assert client.get("/api/me",auth=("keeper","secret")).json()["login"]=="keeper"
def test_command_contract_and_idempotency(client):
    b={"kind":"ORDER","warehouse_id":1,"number":"API001","lines":[{"sku_id":1,"quantity":7}]}
    key=uuid4()
    r=post(client,"dispatcher","create",b,key)
    assert r.status_code==200,r.text
    assert post(client,"dispatcher","create",b,key).json()==r.json()
    assert post(client,"dispatcher","create",{**b,"number":"different"},key).status_code==409
    assert post(client,"dispatcher","create",{**b,"lines":[{"sku_id":1,"quantity":"7"}]}).status_code==422
    assert post(client,"dispatcher","create",{**b,"unknown":1}).status_code==422
    assert post(client,"keeper","create",{**b,"number":"K"}).status_code==403
def test_blind_count_and_reconcile(client,db):
    receive(db)
    d=doc(db,"COUNT");do(db,1,"count_open",document_id=d,location_ids=[2])
    r=client.get(f"/api/documents/{d}",auth=("counter","secret"))
    assert r.status_code==200,r.text
    assert len(r.json()["count_lines"])==1
    assert "expected_qty" not in r.json()["count_lines"][0]
    assert client.get(f"/api/documents/{d}",auth=("receiver","secret")).status_code==404
    assert client.get("/api/reconcile",params={"warehouse_id":1},auth=("keeper","secret")).status_code==403
    assert client.get("/api/reconcile",params={"warehouse_id":1},auth=("super","secret")).json()=={"physical":0,"reservation":0,"allocation":0}
def test_origin_and_body_limit(client):
    assert client.post("/api/commands/create",json={},headers={"Origin":"https://other.invalid"}).status_code==403
    assert client.post("/api/commands/create",content="x"*131073).status_code==413
def test_all_command_models_present():
    from stockflow.contracts import MODELS
    from stockflow.service import ACTIONS
    schema=create_app().openapi()
    assert MODELS.keys()==ACTIONS.keys()
    for a in ACTIONS:
        assert schema["paths"]["/api/commands/"+a]["post"]["requestBody"]["required"]

def test_report_distinguishes_movement_from_sales(client,db):
    from datetime import datetime,timezone
    _,b=receive(db,10)
    d=doc(db,"MOVE",3)
    do(db,2,"move",document_id=d,line_id=line(db,d),balance_id=b,target_location_id=5,quantity=3)
    today=datetime.now(timezone.utc).date().isoformat()
    r=client.get("/api/report",params={"warehouse_id":1,"sku_id":1,"date_from":today,"date_to":today},auth=("dispatcher","secret"))
    assert r.status_code==200,r.text
    assert float(r.json()["receipt"])==10 and float(r.json()["shipment"])==0
    assert float(r.json()["closing_on_hand"])==10

def test_static_openapi_matches_runtime():
    import json
    from pathlib import Path
    assert json.loads((Path(__file__).resolve().parents[1]/"docs/api/openapi.json").read_text())==create_app().openapi()

def test_document_pagination_and_scope(client,db):
    a=doc(db,"ORDER");b=doc(db,"ORDER");doc(db,"RECEIPT")
    base={"warehouse_id":1,"kind":"ORDER","status":"DRAFT","limit":1}
    r=client.get("/api/documents",params=base,auth=("dispatcher","secret")).json()
    assert r["has_more"] and len(r["items"])==1
    s=client.get("/api/documents",params={**base,"offset":1},auth=("dispatcher","secret")).json()
    assert not s["has_more"] and {r["items"][0]["id"],s["items"][0]["id"]}=={a,b}
    assert client.get("/api/documents",params=base,auth=("receiver","secret")).status_code==403

def test_detect_projection_discrepancy(client,db):
    _,bid=receive(db,10)
    # Inject drift in the isolated test schema, not via a product API.
    with db() as c:c.execute("update stock_balance set qty=qty+1 where id=%s",(bid,))
    assert client.get("/api/reconcile",params={"warehouse_id":1},auth=("super","secret")).json()["physical"]==1
