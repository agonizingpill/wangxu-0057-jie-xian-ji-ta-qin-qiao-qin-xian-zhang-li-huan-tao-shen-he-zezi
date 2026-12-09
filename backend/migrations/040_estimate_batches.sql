-- 040：近期读数窗口、估值回查凭据与可续跑的估算批次
-- 回南天期间台架读数整体漂移：估值必须绑定一段确定的读数时间窗，
-- 批次按单检查点落库，重试/续跑复用同批且不重复出估值。

ALTER TABLE bench_histories ADD COLUMN IF NOT EXISTS measured_at timestamptz NOT NULL DEFAULT now();
CREATE INDEX IF NOT EXISTS bench_histories_bridge_measured_idx
    ON bench_histories(bridge_type, measured_at DESC, code);

-- 每张换套单的估值是不可变快照：记录实际取用的时间窗、样本编号与被剔除的异常读数
ALTER TABLE fit_predictions ADD COLUMN IF NOT EXISTS window_start timestamptz;
ALTER TABLE fit_predictions ADD COLUMN IF NOT EXISTS window_end timestamptz;
ALTER TABLE fit_predictions ADD COLUMN IF NOT EXISTS window_codes text[] NOT NULL DEFAULT '{}';
ALTER TABLE fit_predictions ADD COLUMN IF NOT EXISTS excluded_codes text[] NOT NULL DEFAULT '{}';
ALTER TABLE fit_predictions ADD COLUMN IF NOT EXISTS model_version text NOT NULL DEFAULT 'pls-recent-robust-v1';
ALTER TABLE fit_predictions ADD COLUMN IF NOT EXISTS batch_id bigint;

-- 一张单最多一张估值单，重试同一批也只能复用已落库的快照
CREATE UNIQUE INDEX IF NOT EXISTS fit_predictions_order_uidx ON fit_predictions(order_code);

CREATE TABLE IF NOT EXISTS estimate_batches (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    kind text NOT NULL DEFAULT 'fit_string_set',
    scope jsonb NOT NULL DEFAULT '{}'::jsonb,
    policy jsonb NOT NULL DEFAULT '{}'::jsonb,
    status text NOT NULL DEFAULT 'queued'
        CHECK (status IN ('queued','running','interrupted','succeeded','failed')),
    total integer NOT NULL DEFAULT 0 CHECK (total >= 0),
    elapsed_ms double precision,
    error text,
    created_by text,
    created_at timestamptz NOT NULL DEFAULT now(),
    started_at timestamptz,
    finished_at timestamptz
);

CREATE TABLE IF NOT EXISTS estimate_batch_items (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    batch_id bigint NOT NULL REFERENCES estimate_batches(id) ON DELETE CASCADE,
    order_code text NOT NULL REFERENCES work_orders(code),
    status text NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending','succeeded','failed')),
    prediction_id bigint REFERENCES fit_predictions(id),
    error text,
    attempts integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (batch_id, order_code)
);
CREATE INDEX IF NOT EXISTS estimate_batch_items_batch_status_idx
    ON estimate_batch_items(batch_id, status);
CREATE INDEX IF NOT EXISTS estimate_batch_items_order_idx
    ON estimate_batch_items(order_code);

ALTER TABLE fit_predictions
    ADD CONSTRAINT fit_predictions_batch_fk
    FOREIGN KEY (batch_id) REFERENCES estimate_batches(id);
