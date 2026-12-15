-- No reading may be in force twice.
select encounter_id, signal, device_id, observed_at, count(*)
from {{ ref('stg_observation') }}
group by 1, 2, 3, 4
having count(*) > 1
