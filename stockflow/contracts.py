from typing import Annotated, Literal
from pydantic import BaseModel, ConfigDict, Field

ID=Annotated[int,Field(strict=True,ge=1,le=10**12)]
Qty=ID
CountQty=Annotated[int,Field(strict=True,ge=0,le=10**12)]
Name=Annotated[str,Field(min_length=1,max_length=200)]
Reason=Name
Cond=Literal["GOOD","BLOCKED"]
class Strict(BaseModel):
    model_config=ConfigDict(extra="forbid")
class Line(Strict):
    sku_id:ID
    quantity:Qty
class Create(Strict):
    kind:Literal["RECEIPT","ORDER","MOVE","TRANSFER","COUNT"]
    warehouse_id:ID
    target_warehouse_id:ID|None=None
    number:Name
    lines:list[Line]=Field(max_length=100)
class Document(Strict):
    document_id:ID
class DocReason(Document):
    reason:Reason
class Receipt(Document):
    line_id:ID
    quantity:Qty
    location_id:ID
    lot_code:Name
    expiry_on:str|None=Field(None,max_length=10)
    condition:Cond="GOOD"
    reason:str=Field("",max_length=200)
class Putaway(Strict):
    balance_id:ID
    target_location_id:ID
    quantity:Qty
class Move(Document,Putaway):
    line_id:ID
class Pick(Document):
    allocation_id:ID
    target_location_id:ID
    quantity:Qty
class Alloc(Document):
    allocation_id:ID
    quantity:Qty
class TransferReceive(Document,Putaway):pass
class TransferLoss(DocReason):
    balance_id:ID
    quantity:Qty
class CountOpen(Document):
    location_ids:list[ID]=Field(min_length=1,max_length=100)
class CountRecord(Document):
    count_line_id:ID
    quantity:CountQty
class CountAdd(Document):
    location_id:ID
    sku_id:ID
    lot_code:Name
    expiry_on:str|None=Field(None,max_length=10)
    condition:Cond="GOOD"
    quantity:CountQty
class Release(Strict):
    allocation_id:ID
    quantity:Qty
class CountClose(DocReason):
    release_allocations:list[Release]=Field(default_factory=list,max_length=100)
class Block(Putaway):
    reason:Reason
    release_allocations:list[Release]=Field(default_factory=list,max_length=100)
MODELS={
"create":Create,"receive":Receipt,"close_receipt":DocReason,"putaway":Putaway,"reserve":Document,
"pick":Pick,"return":Pick,"ship":Alloc,"cancel":DocReason,"move":Move,"transfer_send":Alloc,
"transfer_receive":TransferReceive,"transfer_loss":TransferLoss,"count_open":CountOpen,"count_record":CountRecord,
"count_add":CountAdd,"count_close":CountClose,"count_cancel":DocReason,"block":Block,"unblock":Block}

# Response models describe observable wire fields; numeric IDs/quantities are
# integer, SQL aggregate numerics in reports are decimal strings.
from datetime import datetime,date
from decimal import Decimal
from typing import Generic,TypeVar
State=Literal["DRAFT","WAITING","RESERVED","PARTIAL","OPEN","IN_TRANSIT","COMPLETED","CANCELLED"]
class Result(BaseModel):
    document_id:int
    status:State
class ReserveResult(Result):reserved:bool
class BalanceResult(BaseModel):balance_id:int
class PickResult(Result):balance_id:int
class TransferResult(Result):transit_balance_id:int
class CountResult(BaseModel):
    document_id:int
    count_line_id:int
RESULTS={a:Result for a in MODELS}
RESULTS.update({a:BalanceResult for a in ("putaway","block","unblock")})
RESULTS.update({"reserve":ReserveResult,"pick":PickResult,"return":PickResult,"transfer_send":TransferResult,
                "count_record":CountResult,"count_add":CountResult})
class Grant(BaseModel):
    warehouse_id:int
    role:str
    code:str
    name:str
class Profile(BaseModel):
    id:int
    login:str
    display_name:str
    grants:list[Grant]
class Warehouse(BaseModel):
    id:int
    code:str
    name:str
class Location(BaseModel):
    id:int
    code:str
    kind:str
    count_document_id:int|None
class SKU(BaseModel):
    id:int
    code:str
    name:str
    unit:str
    expiry_required:bool
class Catalog(BaseModel):
    warehouses:list[Warehouse]
    locations:list[Location]
    skus:list[SKU]
class Stock(BaseModel):
    balance_id:int
    warehouse_id:int|None
    location_id:int
    location_code:str
    location_kind:str
    count_document_id:int|None
    sku_id:int
    sku_code:str
    sku_name:str
    lot_id:int
    lot_code:str
    expiry_on:date|None
    layer_id:int
    received_at:datetime
    condition:Cond
    qty:int
    reserved_qty:int
    on_hand:int
    in_transit:int
    blocked:int
    available:int
class Doc(BaseModel):
    id:int
    kind:str
    number:str
    warehouse_id:int
    target_warehouse_id:int|None
    status:State
    created_by:int
    created_at:datetime
class DocumentListRow(Doc):
    source_code:str
    target_code:str|None
T=TypeVar("T")
class Page(BaseModel,Generic[T]):
    items:list[T]
    has_more:bool
class DetailLine(BaseModel):
    id:int
    document_id:int
    line_no:int
    sku_id:int
    quantity:int
    sku_code:str
    sku_name:str
    received:Decimal
    shipped:Decimal
    moved:Decimal
    sent:Decimal
    transfer_received:Decimal
    loss:Decimal
class Allocation(BaseModel):
    id:int
    document_line_id:int
    quantity:int
    location_code:str
    location_kind:str
    sku_code:str
    lot_code:str
    balance_id:int
    layer_id:int
class CountLine(BaseModel):
    id:int
    counted_qty:int|None
    sku_code:str
    sku_name:str
    lot_code:str
    location_code:str
    condition:Cond
    document_id:int|None=None
    balance_id:int|None=None
    expected_qty:int|None=None
    counted_by:int|None=None
    counted_at:datetime|None=None
    reserved_qty:int|None=None
class Conflict(BaseModel):
    id:int
    quantity:int
    balance_id:int
    reserved_qty:int
    counted_qty:int
    document_id:int
    number:str
class Event(BaseModel):
    before_status:State|None
    after_status:State
    reason:str
    created_at:datetime
class ReservationHistory(BaseModel):
    id:int
    occurred_at:datetime
    kind:str
    delta:int
    sku_code:str
    location_code:str
class BalanceAllocation(BaseModel):
    id:int
    quantity:int
    document_id:int
    number:str
class Detail(BaseModel):
    document:Doc
    lines:list[DetailLine]
    allocations:list[Allocation]
    count_lines:list[CountLine]
    events:list[Event]
    transit:list[Stock]
    count_conflicts:list[Conflict]=Field(default_factory=list)
    reservation_history:list[ReservationHistory]=Field(default_factory=list)
class Journal(BaseModel):
    id:int
    kind:str
    occurred_at:datetime
    reason:str
    executor:str
    delta:int
    location_code:str
    sku_code:str
    lot_code:str
    document_id:int|None
class Reconcile(BaseModel):
    physical:int
    reservation:int
    allocation:int
class Report(BaseModel):
    receipt:Decimal
    shipment:Decimal
    transfer_in:Decimal
    transfer_out:Decimal
    average_daily_on_hand:Decimal
    closing_on_hand:Decimal
