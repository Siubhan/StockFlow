"""Start the Windows/Linux loopback prototype in a dedicated local PG cluster."""
import argparse
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
from urllib.parse import quote

REPO=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(REPO))
import psycopg
from psycopg import sql
from stockflow.migrate import migrate
from stockflow.seed import seed,USERS
import uvicorn

def free(port):
    with socket.socket() as s:
        try:s.bind(("127.0.0.1",port));return True
        except OSError:return False

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--pg-bin",required=True,type=Path)
    parser.add_argument("--db-port",type=int,default=55473)
    parser.add_argument("--web-port",type=int,default=8803)
    args=parser.parse_args()
    base=(Path(os.environ["LOCALAPPDATA"]) if os.name=="nt" else Path.home()/".local/share")/"StockFlow"
    base.mkdir(parents=True,exist_ok=True)
    data=base/"pg";config=base/"secrets.json";marker=base/"stockflow-cluster-owner"
    ext=".exe" if os.name=="nt" else ""
    init=args.pg_bin/("initdb"+ext);ctl=args.pg_bin/("pg_ctl"+ext)
    for f in (init,ctl):
        if not f.is_file():raise SystemExit("Не найден "+str(f))
    if not free(args.web_port):raise SystemExit("HTTP-порт занят; остановите предыдущий запуск.")
    if data.exists() and any(data.iterdir()) and (not marker.exists() or not config.exists()):
        raise SystemExit("Каталог занят неизвестной БД. Никаких изменений не выполнено.")
    if config.exists():
        cfg=json.loads(config.read_text(encoding="utf-8"))
        if not all(k in cfg for k in ("database_password","demo_password")):raise SystemExit("Некорректный локальный конфиг")
    else:
        cfg={"database_password":secrets.token_hex(24),"demo_password":secrets.token_urlsafe(16)}
        fd=os.open(config,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        with os.fdopen(fd,"w",encoding="utf-8") as f:json.dump(cfg,f,indent=2)
    if not (data/"PG_VERSION").exists():
        if data.exists() and any(data.iterdir()):raise SystemExit("Незавершённый initdb: проверьте каталог вручную.")
        if not free(args.db_port):raise SystemExit("Порт отдельной БД StockFlow занят.")
        fd,pw=tempfile.mkstemp(dir=base,text=True)
        try:
            with os.fdopen(fd,"w",encoding="utf-8") as f:f.write(cfg["database_password"]+"\n")
            subprocess.run([str(init),"-D",str(data),"-U","stockflow","--auth=scram-sha-256","--encoding=UTF8","--locale=C",f"--pwfile={pw}"],check=True)
            marker.write_text("StockFlow local database v1",encoding="utf-8")
        finally:Path(pw).unlink(missing_ok=True)
    if not marker.exists():raise SystemExit("Нет метки принадлежащего StockFlow кластера.")
    status=subprocess.run([str(ctl),"status","-D",str(data)],capture_output=True).returncode
    started=False
    try:
        if status==3:
            if not free(args.db_port):raise SystemExit("Порт отдельной БД StockFlow занят.")
            opts=f"-h 127.0.0.1 -p {args.db_port}"
            if os.name!="nt":opts+=" -k ''"
            subprocess.run([str(ctl),"start","-D",str(data),"-l",str(base/"postgres.log"),"-o",opts,"-w"],check=True)
            started=True
        elif status!=0:raise SystemExit("Непредвиденный статус pg_ctl; см. postgres.log")
        root=f"postgresql://stockflow:{quote(cfg['database_password'],safe='')}@127.0.0.1:{args.db_port}/"
        with psycopg.connect(root+"postgres",autocommit=True) as conn:
            actual=Path(conn.execute("show data_directory").fetchone()[0]).resolve()
            if actual!=data.resolve():raise SystemExit("На порту обнаружен другой кластер; остановка.")
            if not conn.execute("select 1 from pg_database where datname='stockflow'").fetchone():
                conn.execute(sql.SQL("create database {}").format(sql.Identifier("stockflow")))
        url=root+"stockflow";migrate(url);seed(url,cfg["demo_password"])
        print("\nStockFlow: http://127.0.0.1:"+str(args.web_port))
        print("Учётные записи демо: "+", ".join(USERS))
        print("Локальный демо-пароль: "+cfg["demo_password"])
        print("Для остановки нажмите Ctrl+C. Службы PostgreSQL системы не изменяются.",flush=True)
        from stockflow.app import create_app
        uvicorn.run(create_app(url),host="127.0.0.1",port=args.web_port,access_log=False)
    finally:
        if started:subprocess.run([str(ctl),"stop","-D",str(data),"-m","fast","-w"],check=False)
if __name__=="__main__":main()
