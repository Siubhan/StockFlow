"""Generate DOT and render SVG from the selected 001 migration entities."""
from pathlib import Path
import subprocess, html
ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'docs/erd'
TABLES={
'warehouse': ('PK id','UQ code','name, time_zone'),
'sku': ('PK id','UQ code','name, unit, expiry_required'),
'lot': ('PK id','FK sku_id','UQ sku_id + code','expiry_on'),
'actor': ('PK id','UQ login','display_name, password_hash'),
'actor_grant': ('PK/FK actor_id','PK/FK warehouse_id','PK role'),
'document': ('PK id','kind, number, status','FK warehouse_id','FK target_warehouse_id (nullable)','FK created_by, created_at'),
'document_line': ('PK id','FK document_id, sku_id','line_no, quantity','UQ document_id + line_no','UQ document_id + sku_id'),
'location': ('PK id','FK warehouse_id (nullable)','code, kind','FK/UQ transfer_id (nullable)','FK count_document_id (nullable)'),
'receipt_layer': ('PK id','FK receipt_line_id (nullable)','FK lot_id','received_at'),
'stock_balance': ('PK id','FK location_id + layer_id','condition, qty, reserved_qty','UQ location + layer + condition','CHECK 0 ≤ reserved ≤ qty'),
'reservation_allocation': ('PK id','FK document_line_id, balance_id','quantity ≥ 0','UQ line + balance'),
'command': ('PK id','FK actor_id','operation, request_key','request_digest, response','UQ actor + operation + key'),
'stock_operation': ('PK id','FK/UQ command_id','FK document_id (nullable)','FK actor_id','kind, occurred_at, reason'),
'stock_posting': ('PK id','FK operation_id, balance_id','FK document_line_id (nullable)','delta ≠ 0'),
'reservation_event': ('PK id','FK operation_id, allocation_id','delta ≠ 0'),
'document_event': ('PK id','FK document_id, command_id','before_status, after_status','reason, created_at'),
'count_line': ('PK id','FK document_id, balance_id','expected_qty, counted_qty','FK counted_by, counted_at','UQ document + balance')
}
GRAPHS={
'catalog': (['warehouse','location','sku','lot','actor','actor_grant','document','document_line','receipt_layer'],
[('location','warehouse','0..1'),('location','document','0..1 transfer / count'),('lot','sku','1'),
('actor_grant','actor','1'),('actor_grant','warehouse','1'),('document','warehouse','1 source; 0..1 target'),
('document','actor','1'),('document_line','document','1'),('document_line','sku','1'),('receipt_layer','lot','1'),('receipt_layer','document_line','0..1')]),
'inventory': (['location','receipt_layer','stock_balance','document_line','reservation_allocation','stock_operation','stock_posting','reservation_event'],
[('stock_balance','location','1'),('stock_balance','receipt_layer','1'),('reservation_allocation','stock_balance','1'),('reservation_allocation','document_line','1'),
('stock_posting','stock_balance','1'),('stock_posting','stock_operation','1'),('stock_posting','document_line','0..1'),
('reservation_event','stock_operation','1'),('reservation_event','reservation_allocation','1')]),
'operations': (['actor','document','location','command','stock_operation','document_event','count_line','stock_balance'],
[('command','actor','1'),('stock_operation','command','1'),('stock_operation','actor','1'),('stock_operation','document','0..1'),
('document_event','command','1'),('document_event','document','1'),('count_line','document','1'),('count_line','stock_balance','1'),
('count_line','actor','0..1 counter'),('location','document','0..1 count / transfer'),('stock_balance','location','1')])
}
def make(name,nodes,edges):
    lines=['digraph G {','  graph [rankdir=LR, bgcolor="#f8fafc", pad=0.25, nodesep=0.45, ranksep=0.9, fontname="Arial"];',
           '  node [shape=plain, fontname="Arial", fontsize=11];',
           '  edge [color="#64748b", fontname="Arial", fontsize=10, arrowsize=0.72];']
    for n in nodes:
        rows=''.join(f'<TR><TD ALIGN="LEFT" BGCOLOR="#ffffff">{html.escape(r)}</TD></TR>' for r in TABLES[n])
        lines.append('  '+n+' [label=<<TABLE BORDER="1" COLOR="#aabccc" CELLBORDER="0" CELLSPACING="0" CELLPADDING="7">'+
                     f'<TR><TD BGCOLOR="#184567"><FONT COLOR="#ffffff"><B>{n}</B></FONT></TD></TR>'+rows+'</TABLE>>];')
    for s,t,l in edges:
        lines.append(f'  {s} -> {t} [label="{l}"];')
    lines.append('}')
    p=OUT/(name+'.dot');p.write_text('\n'.join(lines)+'\n')
    subprocess.run(['dot','-Tsvg',str(p),'-o',str(p.with_suffix('.svg'))],check=True)
if __name__=='__main__':
    OUT.mkdir(exist_ok=True,parents=True)
    for n,(nodes,edges) in GRAPHS.items():make(n,nodes,edges)
