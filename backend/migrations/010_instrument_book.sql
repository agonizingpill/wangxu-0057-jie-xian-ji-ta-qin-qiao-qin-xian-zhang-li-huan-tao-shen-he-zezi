CREATE TABLE instruments(
    code text PRIMARY KEY, scale_mm int NOT NULL CHECK(scale_mm BETWEEN 500 AND 750),
    bridge_type text NOT NULL CHECK(bridge_type IN('fixed','floating')),
    baseline_action real NOT NULL CHECK(baseline_action BETWEEN .5 AND 6)
);
CREATE TABLE sets(
    code text PRIMARY KEY, package_ref text UNIQUE NOT NULL,
    gauge_index real NOT NULL CHECK(gauge_index BETWEEN 5 AND 25), alloy_index real NOT NULL CHECK(alloy_index BETWEEN 0 AND 1),
    bridge_type text NOT NULL CHECK(bridge_type IN('fixed','floating')),
    state text NOT NULL DEFAULT 'sealed' CHECK(state IN('sealed','reserved','installed'))
);
CREATE TABLE bench_histories(
    code text PRIMARY KEY, bridge_type text NOT NULL CHECK(bridge_type IN('fixed','floating')),
    scale_mm int NOT NULL, gauge_index real NOT NULL, alloy_index real NOT NULL, baseline_action real NOT NULL,
    tension real NOT NULL CHECK(tension>0), action real NOT NULL CHECK(action>0)
);
