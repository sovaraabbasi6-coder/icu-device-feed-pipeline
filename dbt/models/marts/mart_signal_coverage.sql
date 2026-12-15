-- Readings received versus expected per encounter, hour and signal, over the
-- hours each encounter was monitored for that signal.
with span as (
    select encounter_id, signal, min(observed_hour) as first_hour, max(observed_hour) as last_hour
    from {{ ref('stg_observation') }}
    group by 1, 2
),
hours as (
    select s.encounter_id, s.signal, h as observed_hour
    from span s
    cross join lateral generate_series(s.first_hour, s.last_hour, interval '1 hour') h
),
observed as (
    select encounter_id, signal, observed_hour, count(*) as readings
    from {{ ref('stg_observation') }}
    group by 1, 2, 3
)
select
    h.encounter_id,
    h.signal,
    h.observed_hour,
    coalesce(o.readings, 0) as readings,
    3600 / c.interval_s as expected,
    round(least(coalesce(o.readings, 0)::numeric / (3600 / c.interval_s), 1), 4) as coverage
from hours h
join {{ ref('stg_signal_catalog') }} c using (signal)
left join observed o using (encounter_id, signal, observed_hour)
