-- Readings from files currently in force.
select
    o.encounter_id,
    o.signal,
    o.value,
    o.unit,
    o.observed_at,
    date_trunc('hour', o.observed_at) as observed_hour,
    o.device_id,
    o.file_id,
    f.interface,
    o.clock_shift_s,
    o.time_flag,
    o.quality
from {{ source('icu', 'observation') }} o
join {{ source('icu', 'source_file') }} f using (file_id)
where f.status = 'active'
