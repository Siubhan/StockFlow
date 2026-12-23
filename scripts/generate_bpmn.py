"""Generate editable, non-executable BPMN and lightweight SVG previews."""
from pathlib import Path
from xml.etree import ElementTree as ET
import textwrap

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "bpmn"
NS = {"bpmn":"http://www.omg.org/spec/BPMN/20100524/MODEL",
      "bpmndi":"http://www.omg.org/spec/BPMN/20100524/DI",
      "dc":"http://www.omg.org/spec/DD/20100524/DC",
      "di":"http://www.omg.org/spec/DD/20100524/DI"}
for p,n in NS.items(): ET.register_namespace(p,n)
def q(p,n): return f"{{{NS[p]}}}{n}"
def sub(e,p,n,**a): return ET.SubElement(e,q(p,n),{k:str(v) for k,v in a.items()})
# Node: id, type, label, lane, column. Edges: predecessor, successor, condition.
P = [
("as-is","AS-IS · гипотеза","Продажи|Склад",[
("start","startEvent","Поступил заказ",0,0),("order","userTask","Передать заявку на склад",0,1),
("check","userTask","Уточнить остаток вручную",1,2),("enough","exclusiveGateway","Товар найден?",1,3),
("pick","userTask","Комплектовать товар",1,4),("ship","userTask","Списать и отгрузить",1,5),("ok","endEvent","Отгружено",1,6),
("wait","endEvent","Ожидание / отказ",0,4)
],[("start","order",""),("order","check",""),("check","enough",""),("enough","pick","Да"),("enough","wait","Нет"),("pick","ship",""),("ship","ok","")]),
("p01-receipt","P01 · Приёмка и размещение","Диспетчер|Кладовщик|StockFlow|Руководитель",[
("start","startEvent","Ожидаемая поставка",0,0),("doc","userTask","Зарегистрировать поставку",0,1),("count","userTask","Зафиксировать факт и партии",1,2),
("validate","serviceTask","Проверить поставку и данные",2,3),("check","exclusiveGateway","Есть расхождение?",2,4),
("approve","userTask","Рассмотреть расхождение",3,5),("decision","exclusiveGateway","Излишек разрешён?",3,6),
("reject","endEvent","Оставить неразрешённый объём",3,7),
("receive","serviceTask","Оприходовать принятое количество",2,7),
("put","userTask","Подтвердить размещение",1,8),("post","serviceTask","Перенести остаток в ячейку",2,9),("end","endEvent","Товар размещён",2,10)
],[("start","doc",""),("doc","count",""),("count","validate",""),("validate","check",""),("check","receive","Нет"),("check","approve","Да"),("approve","decision",""),("decision","receive","Разрешено / недостача"),("decision","reject","Нет"),("receive","put",""),("put","post",""),("post","end","")]),
("p02-order","P02 · Резервирование и отгрузка","Диспетчер|StockFlow|Кладовщик",[
("start","startEvent","Заказ получен",0,0),("register","userTask","Назначить склад",0,1),
("reserve","serviceTask","Атомарный резерв FEFO / FIFO",1,2),("enough","exclusiveGateway","Хватает всех строк?",1,3),
("wait","endEvent","Ожидает наличия",0,4),("pick","userTask","Подтвердить комплектацию",2,4),
("stage","serviceTask","Перенести товар и резерв",1,5),("ok","exclusiveGateway","Готов к отгрузке?",1,6),
("problem","userTask","Разрешить брак / отмену; вернуть товар",0,7),
("problemEnd","endEvent","Ожидание / отменён остаток",0,8),
("ship","userTask","Подтвердить отгрузку",2,7),("post","serviceTask","Списать факт и резерв",1,8),
("full","exclusiveGateway","Отгружено всё?",1,9),("end","endEvent","Исполнен",1,10),("partial","endEvent","Частично отгружен; резерв остатка",2,10)
],[("start","register",""),("register","reserve",""),("reserve","enough",""),("enough","wait","Нет"),("enough","pick","Да"),("pick","stage",""),("stage","ok",""),("ok","problem","Нет"),("problem","problemEnd",""),("ok","ship","Да"),("ship","post",""),("post","full",""),("full","end","Да"),("full","partial","Нет")]),
("p03-movement","P03 · Внутреннее перемещение","Диспетчер|Кладовщик|StockFlow",[
("start","startEvent","Нужно перемещение",0,0),("task","userTask","Создать задание",0,1),
("move","userTask","Подтвердить факт",1,2),("validate","serviceTask","Заблокировать ячейки; проверить запас",2,3),
("valid","exclusiveGateway","Перенос допустим?",2,4),("reject","endEvent","Отклонено без движения",1,5),
("transfer","serviceTask","Дебет и кредит в одной транзакции",2,5),("end","endEvent","Перемещено",2,6)
],[("start","task",""),("task","move",""),("move","validate",""),("validate","valid",""),("valid","reject","Нет"),("valid","transfer","Да"),("transfer","end","")]),
("p04-transfer","P04 · Межскладское перемещение","Диспетчер|Склад-отправитель|StockFlow|Склад-получатель|Руководитель",[
("start","startEvent","Требуется передача",0,0),("create","userTask","Создать документ",0,1),
("reserve","serviceTask","Выделить резерв перемещения",2,2),("valid","exclusiveGateway","Резерв выделен?",2,3),("reject","endEvent","Нет доступного остатка",0,4),
("send","userTask","Подтвердить отправку",1,4),("transit","serviceTask","Списание и товар в пути",2,5),
("receive","userTask","Принять фактический объём",3,6),("partial","serviceTask","Определить остаток в пути",2,7),("all","exclusiveGateway","В пути осталось?",2,8),
("ok","endEvent","Перемещение получено",2,9),("issue","userTask","Решить: ждать, вернуть, списать",4,9),("end","endEvent","Решение зафиксировано",4,10)
],[("start","create",""),("create","reserve",""),("reserve","valid",""),("valid","reject","Нет"),("valid","send","Да"),("send","transit",""),("transit","receive",""),("receive","partial",""),("partial","all",""),("all","ok","Нет"),("all","issue","Да"),("issue","end","")]),
("p05-inventory","P05 · Инвентаризация","Руководитель|StockFlow|Инвентаризатор",[
("start","startEvent","План пересчёта",0,0),("choose","userTask","Открыть пересчёт ячеек",0,1),
("lock","serviceTask","Заблокировать ячейки; снять снимок",1,2),
("count","userTask","Ввести фактические количества",2,3),("diff","serviceTask","Сравнить факт и учёт",1,4),
("equal","exclusiveGateway","Есть разница?",1,5),("approve","userTask","Проверить причину и резервы",0,6),
("decide","exclusiveGateway","Корректировка согласована?",0,7),("cancel","serviceTask","Отменить без изменения остатков",0,8),
("apply","serviceTask","Разрешить конфликт и провести корректировку",1,8),
("unlock","serviceTask","Закрыть пересчёт и снять блокировки",1,9),("end","endEvent","Пересчёт завершён",1,10)
],[("start","choose",""),("choose","lock",""),("lock","count",""),("count","diff",""),("diff","equal",""),("equal","approve","Да"),("equal","unlock","Нет"),("approve","decide",""),("decide","cancel","Отклонена"),("decide","apply","Да"),("apply","unlock",""),("cancel","unlock",""),("unlock","end","")])
]
SV="http://www.w3.org/2000/svg"
def se(e,n,**a): return ET.SubElement(e,n,{k.replace("_","-"):str(v) for k,v in a.items()})
def pos(n):
    _,typ,_,lane,col=n
    w,h=(156,66) if typ.endswith("Task") else ((48,48) if typ=="exclusiveGateway" else (36,36))
    return (235+col*222-w/2,80+lane*154+64-h/2,w,h)
def wrapped(svg,label,x,y,maxlen=22,fill="#22334a",size=13):
    lines=textwrap.wrap(label,maxlen,break_long_words=False,break_on_hyphens=False)
    t=se(svg,"text",x=x,y=y,fill=fill,font_size=size,text_anchor="middle",font_family="Arial, sans-serif")
    for i,line in enumerate(lines):
        se(t,"tspan",x=x,dy=0 if i==0 else size+2).text=line
def draw(filename,title,lanes,nodes,edges):
    lane_names=lanes.split("|"); nd={n[0]:n for n in nodes}
    if len(nd)!=len(nodes): raise ValueError(filename)
    all_in={k:[] for k in nd}; all_out={k:[] for k in nd}
    for i,(a,b,cond) in enumerate(edges):
        assert a in nd and b in nd and nd[a][4]<nd[b][4],(filename,a,b)
        all_out[a].append(b);all_in[b].append(a)
    for k,n in nd.items():
        typ=n[1]
        assert bool(all_in[k])==(typ!="startEvent"),(filename,k)
        assert bool(all_out[k])==(typ!="endEvent"),(filename,k)
        assert len(all_out[k])>1 if typ=="exclusiveGateway" else len(all_out[k])<=1
    defs=ET.Element(q("bpmn","definitions"),id="Definitions_"+filename,targetNamespace="https://stockflow.example/bpmn")
    pr=sub(defs,"bpmn","process",id="Process",name=title,isExecutable="false")
    ls=sub(pr,"bpmn","laneSet",id="LaneSet")
    for i,name in enumerate(lane_names):
        lane=sub(ls,"bpmn","lane",id=f"Lane{i}",name=name)
        for k,_,_,l,_ in nodes:
            if l==i: sub(lane,"bpmn","flowNodeRef").text=k
    for k,typ,label,_,_ in nodes:
        el=sub(pr,"bpmn",typ,id=k,name=label)
        for i,(a,b,c) in enumerate(edges):
            if b==k: sub(el,"bpmn","incoming").text=f"Flow{i}"
            if a==k: sub(el,"bpmn","outgoing").text=f"Flow{i}"
    for i,(a,b,c) in enumerate(edges):
        kw={"id":f"Flow{i}","sourceRef":a,"targetRef":b}
        if c: kw["name"]=c
        sub(pr,"bpmn","sequenceFlow",**kw)
    diagram=sub(defs,"bpmndi","BPMNDiagram",id="Diagram")
    plane=sub(diagram,"bpmndi","BPMNPlane",id="Plane",bpmnElement="Process")
    width=235+max(n[4] for n in nodes)*222+128
    height=80+len(lane_names)*154+12
    svg=ET.Element("svg",xmlns=SV,width=str(width),height=str(height),viewBox=f"0 0 {width} {height}",role="img")
    se(svg,"title").text=title
    se(svg,"rect",width=width,height=height,fill="#f7f9fc")
    se(svg,"text",x=24,y=38,fill="#10243a",font_size=22,font_family="Arial, sans-serif",font_weight=700).text=title
    d=se(svg,"defs");arr=se(d,"marker",id="arrow",markerWidth=10,markerHeight=8,refX=9,refY=4,orient="auto")
    se(arr,"path",d="M0,0 L10,4 L0,8 Z",fill="#45617b")
    for i,name in enumerate(lane_names):
        y=80+i*154
        shape=sub(plane,"bpmndi","BPMNShape",id=f"Lane{i}_di",bpmnElement=f"Lane{i}",isHorizontal="true")
        sub(shape,"dc","Bounds",x=12,y=y,width=width-24,height=154)
        se(svg,"rect",x=12,y=y,width=width-24,height=154,fill="#ffffff" if i%2==0 else "#edf4fa",stroke="#c7d5e0")
        se(svg,"rect",x=12,y=y,width=130,height=154,fill="#e1eaf2",stroke="#c7d5e0")
        wrapped(svg,name,77,y+66,15,size=13)
    # First draw connectors so boxes cover them if necessary. A long cross-column
    # edge travels above its source lane's nodes, then enters the target.
    for i,(a,b,c) in enumerate(edges):
        x,y,w,h=pos(nd[a]);tx,ty,tw,th=pos(nd[b]);x+=w;y+=h/2;ty+=th/2
        if nd[b][4]-nd[a][4]>1:
            turny=80+nd[a][3]*154+12
            sx=x+18;ex=tx-20
            pts=[(x,y),(sx,y),(sx,turny),(ex,turny),(ex,ty),(tx,ty)]
            lx,ly=(sx+ex)/2,turny-4
        elif y==ty:
            pts=[(x,y),(tx,ty)];lx,ly=(x+tx)/2,y-9
        else:
            mid=(x+tx)/2;pts=[(x,y),(mid,y),(mid,ty),(tx,ty)]
            lx,ly=mid+28,(y+ty)/2-5
        e=sub(plane,"bpmndi","BPMNEdge",id=f"Flow{i}_di",bpmnElement=f"Flow{i}")
        for px,py in pts:sub(e,"di","waypoint",x=px,y=py)
        if c:
            lab=sub(e,"bpmndi","BPMNLabel")
            sub(lab,"dc","Bounds",x=lx-70,y=ly-10,width=140,height=20)
        se(svg,"polyline",points=" ".join(f"{px},{py}" for px,py in pts),fill="none",stroke="#45617b",stroke_width=1.6,marker_end="url(#arrow)")
        if c: wrapped(svg,c,lx,ly,24,fill="#173c60",size=11)
    for k,typ,label,_,_ in nodes:
        x,y,w,h=pos(nd[k]);s=sub(plane,"bpmndi","BPMNShape",id=k+"_di",bpmnElement=k)
        sub(s,"dc","Bounds",x=x,y=y,width=w,height=h)
        if not typ.endswith("Task"):
            lab=sub(s,"bpmndi","BPMNLabel")
            sub(lab,"dc","Bounds",x=x+w/2-84,y=y+h+7,width=168,height=42)
        if typ.endswith("Task"):
            fill="#e1f1fc" if typ=="serviceTask" else "#ffffff"
            se(svg,"rect",x=x,y=y,width=w,height=h,rx=8,fill=fill,stroke="#457295",stroke_width=1.6)
            lines=textwrap.wrap(label,20,break_long_words=False)
            wrapped(svg,label,x+w/2,y+h/2-(len(lines)-1)*7+4,20,size=12)
        elif typ=="exclusiveGateway":
            cx=x+w/2;cy=y+h/2
            se(svg,"polygon",points=f"{cx},{y} {x+w},{cy} {cx},{y+h} {x},{cy}",fill="#fff1d2",stroke="#a57929",stroke_width=1.7)
            se(svg,"path",d=f"M{cx-8},{cy-8} L{cx+8},{cy+8} M{cx+8},{cy-8} L{cx-8},{cy+8}",stroke="#a57929",stroke_width=2)
            wrapped(svg,label,cx,y+h+16,24,size=11)
        else:
            se(svg,"circle",cx=x+w/2,cy=y+h/2,r=w/2,fill="#e8f5ee",stroke="#378260",stroke_width=3 if typ=="endEvent" else 1.8)
            wrapped(svg,label,x+w/2,y+h+16,23,size=11)
    ET.indent(defs,space="  ");ET.ElementTree(defs).write(OUT/(filename+".bpmn"),encoding="utf-8",xml_declaration=True)
    ET.indent(svg,space="  ");ET.ElementTree(svg).write(OUT/(filename+".svg"),encoding="utf-8",xml_declaration=True)
if __name__=="__main__":
    OUT.mkdir(parents=True,exist_ok=True)
    for p in P:draw(*p)
    print(f"{len(P)} BPMN + SVG")
