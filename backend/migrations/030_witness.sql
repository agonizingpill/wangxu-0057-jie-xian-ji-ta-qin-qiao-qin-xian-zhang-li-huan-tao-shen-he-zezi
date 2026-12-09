CREATE TABLE instrument_tunes(
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, order_code text NOT NULL REFERENCES work_orders(code),
    tuning_tag text NOT NULL UNIQUE, tension real NOT NULL CHECK(tension>0),
    action real NOT NULL CHECK(action>0), by_tech text NOT NULL
);
CREATE TABLE loan_clearances(
    order_code text PRIMARY KEY REFERENCES work_orders(code),
    note text NOT NULL UNIQUE, prediction bigint NOT NULL REFERENCES fit_predictions(id),
    tune bigint NOT NULL REFERENCES instrument_tunes(id), witnessed_by text NOT NULL,
    signed_at timestamptz NOT NULL DEFAULT now()
);
