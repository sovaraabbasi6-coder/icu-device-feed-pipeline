select
    g.encounter_id,
    e.interface,
    e.bed,
    g.signal,
    g.device_id,
    g.gap_start,
    g.gap_end,
    round(extract(epoch from g.gap_end - g.gap_start) / 60, 1) as gap_minutes,
    g.missing_expected
from {{ source('icu', 'gap') }} g
join {{ source('icu', 'encounter') }} e using (encounter_id)
