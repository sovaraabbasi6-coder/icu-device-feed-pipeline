create schema if not exists icu;

create table if not exists icu.source_file (
    file_id          bigserial   primary key,
    interface        text        not null,
    file_name        text        not null,
    sha256           text        not null unique,
    received_at      timestamptz not null,
    replaces_file_id bigint      references icu.source_file,
    status           text        not null check (status in ('active', 'superseded', 'held', 'rejected')),
    messages         int         not null default 0,
    readings         int         not null default 0,
    quarantined      int         not null default 0,
    duplicates       int         not null default 0,
    review           jsonb,
    loaded_at        timestamptz not null default now()
);

create table if not exists icu.encounter (
    encounter_id text        primary key,
    mrn_token    text        not null,
    bed          text,
    interface    text        not null,
    first_seen   timestamptz not null,
    last_seen    timestamptz not null
);

-- Observations are range-partitioned by time (monthly) and hash-partitioned by
-- encounter inside each month, so a cohort extract for a few encounters over a
-- few days touches a handful of small partitions.
create table if not exists icu.observation (
    encounter_id   text          not null,
    signal         text          not null,
    value          numeric(10,3) not null,
    unit           text          not null,
    observed_at    timestamptz   not null,
    device_time    text          not null,     -- as sent, for audit
    device_id      text          not null,
    file_id        bigint        not null,
    control_id     text          not null,
    clock_shift_s  int           not null default 0,
    time_flag      text,
    quality        text          not null check (quality in ('ok', 'implausible')),
    primary key (encounter_id, signal, device_id, observed_at, file_id)
) partition by range (observed_at);

create index if not exists observation_file_idx on icu.observation (file_id);

create table if not exists icu.quarantine (
    quarantine_id bigserial   primary key,
    file_id       bigint      not null references icu.source_file,
    control_id    text,
    segment       int,
    reason        text        not null,
    raw           text        not null,
    created_at    timestamptz not null default now(),
    reviewed_at   timestamptz
);

create table if not exists icu.reading_conflict (
    encounter_id text        not null,
    signal       text        not null,
    device_id    text        not null,
    observed_at  timestamptz not null,
    kept_value   numeric     not null,
    other_value  numeric     not null,
    file_id      bigint      not null,
    created_at   timestamptz not null default now()
);

create table if not exists icu.gap (
    encounter_id     text        not null,
    signal           text        not null,
    device_id        text        not null,
    gap_start        timestamptz not null,
    gap_end          timestamptz not null,
    missing_expected int         not null,
    primary key (encounter_id, signal, device_id, gap_start)
);

-- Only readings from files that are currently in force.
create or replace view icu.v_observation_current as
select o.*
from icu.observation o
join icu.source_file f using (file_id)
where f.status = 'active';

create or replace function icu.ensure_month_partition(ts timestamptz) returns text
language plpgsql as $$
declare
    start_month date := date_trunc('month', ts at time zone 'UTC')::date;
    part text := format('observation_%s', to_char(start_month, 'YYYYMM'));
    i int;
begin
    if to_regclass('icu.' || part) is null then
        execute format(
            'create table icu.%I partition of icu.observation for values from (%L) to (%L) partition by hash (encounter_id)',
            part, start_month::timestamp at time zone 'UTC', (start_month + interval '1 month')::timestamp at time zone 'UTC');
        for i in 0..3 loop
            execute format('create table icu.%I partition of icu.%I for values with (modulus 4, remainder %s)',
                           part || '_h' || i, part, i);
        end loop;
    end if;
    return part;
end $$;
