-- Hourly summary of plausible readings, the grain most cohort studies use.
select
    encounter_id,
    observed_hour,
    signal,
    count(*) as readings,
    min(value) as min_value,
    max(value) as max_value,
    round(avg(value), 3) as mean_value,
    round(percentile_cont(0.5) within group (order by value)::numeric, 3) as median_value
from {{ ref('stg_observation') }}
where quality = 'ok'
group by 1, 2, 3
