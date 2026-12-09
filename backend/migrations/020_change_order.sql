CREATE TABLE work_orders(
    code text PRIMARY KEY, instrument text NOT NULL REFERENCES instruments(code), kit text NOT NULL REFERENCES sets(code),
    order_owner text NOT NULL, state text NOT NULL DEFAULT 'planned' CHECK(state IN('planned','installed','signed','aborted'))
);
CREATE UNIQUE INDEX one_active_kit ON work_orders(kit) WHERE state IN('planned','installed','signed');
CREATE UNIQUE INDEX one_open_instrument ON work_orders(instrument) WHERE state IN('planned','installed');
CREATE TABLE fit_predictions(
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, order_code text NOT NULL REFERENCES work_orders(code),
    prediction jsonb NOT NULL, corpus_hash char(64) NOT NULL
);
