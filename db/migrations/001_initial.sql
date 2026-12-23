-- StockFlow 0.1. PostgreSQL 16+. Apply once, inside a transaction.
CREATE TABLE warehouse (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    code text NOT NULL UNIQUE CHECK (code <> ''),
    name text NOT NULL,
    time_zone text NOT NULL DEFAULT 'UTC'
);
CREATE TABLE sku (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    code text NOT NULL UNIQUE CHECK (code <> ''),
    name text NOT NULL,
    unit text NOT NULL CHECK (unit <> ''),
    expiry_required boolean NOT NULL DEFAULT false
);
CREATE TABLE lot (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    sku_id bigint NOT NULL REFERENCES sku,
    code text NOT NULL CHECK (code <> ''),
    expiry_on date,
    UNIQUE (sku_id, code)
);
CREATE TABLE actor (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    login text NOT NULL UNIQUE,
    display_name text NOT NULL,
    -- Roles are scoped to a warehouse. Integration identities are separate.
    password_hash text NOT NULL
);
CREATE TABLE actor_grant (
    actor_id bigint NOT NULL REFERENCES actor,
    warehouse_id bigint NOT NULL REFERENCES warehouse,
    role text NOT NULL CHECK (role IN ('dispatcher','keeper','counter','supervisor','integration')),
    PRIMARY KEY (actor_id, warehouse_id, role)
);
CREATE TABLE document (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    kind text NOT NULL CHECK (kind IN ('RECEIPT','ORDER','MOVE','TRANSFER','COUNT','ADJUSTMENT')),
    number text NOT NULL CHECK (number <> ''),
    warehouse_id bigint NOT NULL REFERENCES warehouse,
    target_warehouse_id bigint REFERENCES warehouse,
    status text NOT NULL DEFAULT 'DRAFT' CHECK (status IN
        ('DRAFT','WAITING','RESERVED','PARTIAL','OPEN','IN_TRANSIT','COMPLETED','CANCELLED')),
    created_by bigint NOT NULL REFERENCES actor,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (kind, warehouse_id, number),
    CHECK ((kind='TRANSFER' AND target_warehouse_id IS NOT NULL AND target_warehouse_id <> warehouse_id)
        OR (kind <> 'TRANSFER' AND target_warehouse_id IS NULL))
);
CREATE TABLE document_line (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    document_id bigint NOT NULL REFERENCES document,
    line_no integer NOT NULL CHECK (line_no > 0),
    sku_id bigint NOT NULL REFERENCES sku,
    quantity bigint NOT NULL CHECK (quantity > 0),
    UNIQUE(document_id, line_no),
    UNIQUE(document_id, sku_id)
);
CREATE TABLE location (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    warehouse_id bigint REFERENCES warehouse,
    code text NOT NULL CHECK (code <> ''),
    kind text NOT NULL CHECK (kind IN ('RECEIVING','STORAGE','SHIPPING','QUARANTINE','TRANSIT')),
    transfer_id bigint UNIQUE REFERENCES document,
    count_document_id bigint REFERENCES document,
    UNIQUE (warehouse_id, code),
    CHECK ((kind='TRANSIT' AND warehouse_id IS NULL AND transfer_id IS NOT NULL AND count_document_id IS NULL)
        OR (kind <> 'TRANSIT' AND warehouse_id IS NOT NULL AND transfer_id IS NULL))
);
CREATE TABLE receipt_layer (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    receipt_line_id bigint REFERENCES document_line,
    lot_id bigint NOT NULL REFERENCES lot,
    received_at timestamptz NOT NULL DEFAULT now()
);

-- Projection of physical postings + reservation allocation balances.
-- Balance rows never need to be removed, even at qty=0.
CREATE TABLE stock_balance (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    location_id bigint NOT NULL REFERENCES location,
    layer_id bigint NOT NULL REFERENCES receipt_layer,
    condition text NOT NULL CHECK (condition IN ('GOOD','BLOCKED')),
    qty bigint NOT NULL DEFAULT 0 CHECK (qty >= 0),
    reserved_qty bigint NOT NULL DEFAULT 0 CHECK (reserved_qty >= 0 AND reserved_qty <= qty),
    UNIQUE (location_id, layer_id, condition),
    CHECK (condition='GOOD' OR reserved_qty=0)
);
CREATE TABLE reservation_allocation (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    document_line_id bigint NOT NULL REFERENCES document_line,
    balance_id bigint NOT NULL REFERENCES stock_balance,
    -- A zero balance is the history of a completed/released allocation.
    quantity bigint NOT NULL CHECK (quantity >= 0),
    UNIQUE(document_line_id, balance_id)
);

-- Every successful mutating command has one row. On retry it returns the exact
-- stored response; a different digest for the same key is a conflict.
CREATE TABLE command (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    actor_id bigint NOT NULL REFERENCES actor,
    operation text NOT NULL,
    request_key uuid NOT NULL,
    request_digest text NOT NULL CHECK (length(request_digest)=64),
    response jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (actor_id, operation, request_key)
);
CREATE TABLE stock_operation (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    command_id bigint NOT NULL UNIQUE REFERENCES command,
    document_id bigint REFERENCES document,
    actor_id bigint NOT NULL REFERENCES actor,
    kind text NOT NULL CHECK (kind IN
       ('RECEIVE','PUTAWAY','RESERVE','PICK','SHIP','RELEASE','MOVE','TRANSFER_SEND','TRANSFER_RECEIVE',
        'TRANSFER_LOSS','COUNT_OPEN','COUNT_ADJUST','COUNT_CANCEL','BLOCK','UNBLOCK','RETURN','OPENING')),
    occurred_at timestamptz NOT NULL DEFAULT now(),
    reason text NOT NULL DEFAULT ''
);
CREATE TABLE stock_posting (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    operation_id bigint NOT NULL REFERENCES stock_operation,
    balance_id bigint NOT NULL REFERENCES stock_balance,
    document_line_id bigint REFERENCES document_line,
    delta bigint NOT NULL CHECK (delta <> 0)
);
CREATE TABLE reservation_event (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    operation_id bigint NOT NULL REFERENCES stock_operation,
    allocation_id bigint NOT NULL REFERENCES reservation_allocation,
    delta bigint NOT NULL CHECK (delta <> 0)
);
CREATE TABLE document_event (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    document_id bigint NOT NULL REFERENCES document,
    command_id bigint NOT NULL REFERENCES command,
    before_status text,
    after_status text NOT NULL,
    reason text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL DEFAULT now()
);
-- Count snapshots are immutable once opened; counted_qty and counter are
-- entered by a separate actor before approval. Missing balance is represented
-- by creating an empty balance in the same locked location.
CREATE TABLE count_line (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    document_id bigint NOT NULL REFERENCES document,
    balance_id bigint NOT NULL REFERENCES stock_balance,
    expected_qty bigint NOT NULL CHECK (expected_qty >= 0),
    counted_qty bigint CHECK (counted_qty >= 0),
    counted_by bigint REFERENCES actor,
    counted_at timestamptz,
    UNIQUE(document_id, balance_id),
    CHECK ((counted_qty IS NULL AND counted_by IS NULL AND counted_at IS NULL)
        OR (counted_qty IS NOT NULL AND counted_by IS NOT NULL AND counted_at IS NOT NULL))
);

CREATE INDEX location_warehouse_kind_idx ON location(warehouse_id, kind, id);
CREATE INDEX lot_sku_expiry_idx ON lot(sku_id, expiry_on, id);
CREATE INDEX layer_lot_received_idx ON receipt_layer(lot_id, received_at, id);
CREATE INDEX balance_layer_location_available_idx ON stock_balance(layer_id, location_id)
    INCLUDE(qty, reserved_qty) WHERE condition='GOOD' AND qty>0;
CREATE INDEX allocation_active_balance_idx ON reservation_allocation(balance_id) INCLUDE(quantity)
    WHERE quantity>0;
CREATE INDEX document_warehouse_status_idx ON document(warehouse_id,status,created_at DESC,id DESC);
CREATE INDEX document_target_status_idx ON document(target_warehouse_id,status,id) WHERE target_warehouse_id IS NOT NULL;
CREATE INDEX posting_balance_idx ON stock_posting(balance_id,id);
CREATE INDEX posting_line_idx ON stock_posting(document_line_id,operation_id) WHERE document_line_id IS NOT NULL;
CREATE INDEX reservation_event_alloc_idx ON reservation_event(allocation_id,id);
CREATE INDEX operation_date_idx ON stock_operation(occurred_at,id);
CREATE INDEX document_event_doc_idx ON document_event(document_id,id);

CREATE VIEW stock_position AS
SELECT b.id AS balance_id, l.warehouse_id, l.id AS location_id, l.code AS location_code,
       l.kind AS location_kind, l.count_document_id, p.sku_id, s.code AS sku_code, s.name AS sku_name,
       p.id AS lot_id, p.code AS lot_code, p.expiry_on, r.id AS layer_id, r.received_at,
       b.condition, b.qty, b.reserved_qty,
       CASE WHEN l.kind <> 'TRANSIT' THEN b.qty ELSE 0 END AS on_hand,
       CASE WHEN l.kind = 'TRANSIT' THEN b.qty ELSE 0 END AS in_transit,
       CASE WHEN b.condition = 'BLOCKED' THEN b.qty ELSE 0 END AS blocked,
       CASE WHEN l.kind='STORAGE' AND b.condition='GOOD' AND l.count_document_id IS NULL
              AND (p.expiry_on IS NULL OR p.expiry_on >= (CURRENT_TIMESTAMP AT TIME ZONE w.time_zone)::date)
            THEN b.qty-b.reserved_qty ELSE 0 END AS available
FROM stock_balance b JOIN location l ON l.id=b.location_id
JOIN receipt_layer r ON r.id=b.layer_id JOIN lot p ON p.id=r.lot_id
JOIN sku s ON s.id=p.sku_id LEFT JOIN warehouse w ON w.id=l.warehouse_id;

-- These views use one statement snapshot: unfinished concurrent transactions
-- are not bogus discrepancies. Do not query each projection in separate requests.
CREATE VIEW physical_discrepancy AS
SELECT b.id balance_id,b.qty,coalesce(p.qty,0) journal_qty
FROM stock_balance b
LEFT JOIN (SELECT balance_id,sum(delta) qty FROM stock_posting GROUP BY balance_id) p ON p.balance_id=b.id
WHERE b.qty<>coalesce(p.qty,0);
CREATE VIEW reservation_discrepancy AS
SELECT b.id balance_id,b.reserved_qty,coalesce(a.qty,0) allocation_qty
FROM stock_balance b
LEFT JOIN (SELECT balance_id,sum(quantity) qty FROM reservation_allocation GROUP BY balance_id) a ON a.balance_id=b.id
WHERE b.reserved_qty<>coalesce(a.qty,0);
CREATE VIEW allocation_discrepancy AS
SELECT a.id allocation_id,a.quantity,coalesce(e.qty,0) journal_qty
FROM reservation_allocation a
LEFT JOIN (SELECT allocation_id,sum(delta) qty FROM reservation_event GROUP BY allocation_id) e ON e.allocation_id=a.id
WHERE a.quantity<>coalesce(e.qty,0);

-- Append-only history at the database layer for normal application sessions.
CREATE FUNCTION reject_history_edit() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Проведённая история неизменяема' USING ERRCODE='55000';
END
$$;
CREATE TRIGGER stock_posting_append_only BEFORE UPDATE OR DELETE ON stock_posting
FOR EACH ROW EXECUTE FUNCTION reject_history_edit();
CREATE TRIGGER stock_operation_append_only BEFORE UPDATE OR DELETE ON stock_operation
FOR EACH ROW EXECUTE FUNCTION reject_history_edit();
CREATE TRIGGER reservation_event_append_only BEFORE UPDATE OR DELETE ON reservation_event
FOR EACH ROW EXECUTE FUNCTION reject_history_edit();
CREATE TRIGGER document_event_append_only BEFORE UPDATE OR DELETE ON document_event
FOR EACH ROW EXECUTE FUNCTION reject_history_edit();
