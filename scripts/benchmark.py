"""Reproducible benchmark; creates and drops only a randomly named schema.
Use a dedicated test database, never an operational database.
"""
from pathlib import Path
import argparse, json, os, platform, statistics, time, threading
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4
import psycopg
from psycopg import sql
from psycopg.rows import dict_row
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from stockflow.service import execute
ROOT=Path(__file__).resolve().parents[1]
CANDIDATE="""select balance_id,available from stock_position where warehouse_id=%s and sku_id=%s
 and condition='GOOD' and qty>0 and location_kind='STORAGE' and count_document_id is null and available>0
 order by expiry_on nulls last,received_at,balance_id"""
HISTORY="select id,delta from stock_posting where balance_id=%s order by id"
# 10 warehouses x 10 addresses; 5k products x 20 receipt layers = 100k balance rows;
# each balance contains ten entries, so the journal actually agrees with the projection.
SEED="""
INSERT INTO warehouse(code,name) SELECT 'W'||g,'Warehouse '||g FROM generate_series(1,10) g;
INSERT INTO sku(code,name,unit) SELECT 'SKU'||g,'Product '||g,'pc' FROM generate_series(1,5000) g;
INSERT INTO lot(sku_id,code) SELECT id,'LOT'||id FROM sku;
INSERT INTO location(warehouse_id,code,kind)
 SELECT w.id,'L'||g,'STORAGE' FROM warehouse w CROSS JOIN generate_series(1,10) g ORDER BY w.id,g;
INSERT INTO actor(login,display_name,password_hash) VALUES ('bench','Benchmark','not a login');
INSERT INTO actor_grant SELECT 1,id,'dispatcher' FROM warehouse;
INSERT INTO receipt_layer(lot_id,received_at)
 SELECT ((g-1)%5000)+1, CURRENT_TIMESTAMP-interval '20 days' FROM generate_series(1,100000) g;
INSERT INTO stock_balance(location_id,layer_id,condition,qty)
 SELECT ((id-1)/10000)*10+((id-1)%10)+1,id,'GOOD',10 FROM receipt_layer ORDER BY id;
INSERT INTO command(actor_id,operation,request_key,request_digest,response)
 SELECT 1,'OPENING',md5('benchmark'||g)::uuid,repeat('0',64),'{}'::jsonb FROM generate_series(1,10) g;
INSERT INTO stock_operation(command_id,actor_id,kind) SELECT id,1,'OPENING' FROM command;
INSERT INTO stock_posting(operation_id,balance_id,delta)
 SELECT (b.id-1)/10000+1,b.id,1 FROM stock_balance b CROSS JOIN generate_series(1,10);
ANALYZE;
"""
def percentile(values,p):return sorted(values)[max(0,min(len(values)-1,int((len(values)-1)*p+.999999)))]
def stats(values):return {"count":len(values),"median_ms":round(statistics.median(values),3),"p95_ms":round(percentile(values,.95),3),"max_ms":round(max(values),3)}
def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args();url=os.environ["STOCKFLOW_TEST_DATABASE_URL"];schema="sf_bench_"+uuid4().hex;args.output.mkdir(parents=True,exist_ok=True)
    def connect(label="stockflow-bench-control"):return psycopg.connect(url,autocommit=True,options=f"-c search_path={schema}",row_factory=dict_row,application_name=label)
    with psycopg.connect(url,autocommit=True) as a:a.execute(sql.SQL("create schema {}").format(sql.Identifier(schema)))
    try:
        with connect() as c:
            c.execute((ROOT/"db/migrations/001_initial.sql").read_text())
            started=time.perf_counter();c.execute(SEED);print("Dataset constructed",round(time.perf_counter()-started,1),"s",flush=True)
            sizes=c.execute("""select (select count(*) from warehouse) warehouses,(select count(*) from sku) skus,
               (select count(*) from stock_balance) balances,(select count(*) from stock_posting) postings""").fetchone()
            version=c.execute("show server_version").fetchone()["server_version"]
            assert c.execute("select count(*) n from physical_discrepancy").fetchone()["n"]==0
            report={"postgresql":version,"platform":platform.platform(),"logical_cpus":os.cpu_count(),"dataset":sizes,
                    "notes":"Local synthetic data, warm cache; each measured client reuses one PostgreSQL connection. Time includes server execution and client round trip, not HTTP/auth."}
            def explain(q,params):
                c.execute(q,params).fetchall()
                rows=c.execute("explain (analyze,buffers,format text) "+q,params).fetchall()
                return "\n".join(next(iter(r.values())) for r in rows)+"\n"
            for name,q,par,idx in [("reservation_lookup",CANDIDATE,(5,2500),"balance_layer_location_available_idx"),("posting_history",HISTORY,(55555,),"posting_balance_idx")]:
                after=explain(q,par)
                with c.transaction(force_rollback=True):
                    c.execute(sql.SQL("drop index {}").format(sql.Identifier(idx)))
                    before=explain(q,par)
                # Dropped index restored at block exit.
                (args.output/(name+"-with-index.txt")).write_text(after)
                (args.output/(name+"-without-index.txt")).write_text(before)
                report[name]={"with_index":after.splitlines()[-1],"without_index":before.splitlines()[-1],"index":idx}
            # Targeted microbenchmark: isolate extra index maintenance on an
            # INCLUDE column (not a valid business command, rolled back).
            write_query="explain (analyze,buffers,wal,format text) update stock_balance set reserved_qty=reserved_qty+1 where id between 1000 and 1999"
            def write_plan(drop=False):
                with c.transaction(force_rollback=True):
                    if drop:c.execute("drop index balance_layer_location_available_idx")
                    rows=c.execute(write_query).fetchall()
                    return "\n".join(next(iter(r.values())) for r in rows)+"\n"
            with_index=write_plan();without_index=write_plan(True)
            (args.output/"reservation_update-with-index.txt").write_text(with_index)
            (args.output/"reservation_update-without-index.txt").write_text(without_index)
            report["reservation_update"]={"with_index":with_index.splitlines()[-1],"without_index":without_index.splitlines()[-1],
                 "index_bytes":c.execute("select pg_relation_size('balance_layer_location_available_idx') n").fetchone()["n"],
                 "note":"1000 rows, synthetic update rolled back; single plans, order/cache/heap version effects remain."}
            # Precreate 100 five-line orders distributed across warehouses.
            orders=[]
            for i in range(100):
                wh=i%10+1;skus=[i*5+j+1 for j in range(5)]
                x=execute(c,1,"create",uuid4(),{"kind":"ORDER","warehouse_id":wh,"number":f"BENCH-{i}",
                    "lines":[{"sku_id":sku,"quantity":1} for sku in skus]})
                orders.append(x["document_id"])
        def reads(i):
            with connect("stockflow-bench-reader") as c:
                out=[]
                for j in range(10):
                    st=time.perf_counter();c.execute(CANDIDATE,(i%10+1,i*10+j+1)).fetchall();out.append((time.perf_counter()-st)*1000)
                return out
        def reserves(group):
            with connect("stockflow-bench-writer") as c:
                out=[]
                for d in group:
                    st=time.perf_counter();r=execute(c,1,"reserve",uuid4(),{"document_id":d});out.append((time.perf_counter()-st)*1000)
                    assert r["reserved"]
                return out
        with ThreadPoolExecutor(20) as pool:
            report["read"]=stats([v for row in pool.map(reads,range(20)) for v in row])
            stop=threading.Event();samples={"polls":0,"active_client_samples":0,"lock_wait_samples":0}
            def monitor():
                with connect("stockflow-bench-monitor") as c:
                    while not stop.is_set():
                        r=c.execute("""select count(*) filter(where state='active') active,
                         count(*) filter(where state='active' and wait_event_type='Lock') waiting
                         from pg_stat_activity where application_name='stockflow-bench-writer'""").fetchone()
                        samples["polls"]+=1;samples["active_client_samples"]+=r["active"];samples["lock_wait_samples"]+=r["waiting"]
                        stop.wait(.01)
            observer=threading.Thread(target=monitor);observer.start()
            try:report["reserve"]=stats([v for row in pool.map(reserves,[orders[i::20] for i in range(20)]) for v in row])
            finally:stop.set();observer.join()
            report["lock_wait_sample"]=samples|{"approximate_share_percent":round(100*samples["lock_wait_samples"]/max(samples["active_client_samples"],1),2)}
        with connect() as c:
            report["reconciliation"]={name:c.execute("select count(*) n from "+name).fetchone()["n"] for name in
                                     ("physical_discrepancy","reservation_discrepancy","allocation_discrepancy")}
        (args.output/"results.json").write_text(json.dumps(report,indent=2,ensure_ascii=False)+"\n")
        print(json.dumps(report,indent=2))
    finally:
        with psycopg.connect(url,autocommit=True) as a:a.execute(sql.SQL("drop schema {} cascade").format(sql.Identifier(schema)))
if __name__=="__main__":main()
