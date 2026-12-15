-- Per interface and hour of receipt: volume, quarantine and duplicate rates, corrections.
select
    interface,
    received_hour,
    count(*) as files,
    count(*) filter (where replaces_file_id is not null) as corrections,
    count(*) filter (where status = 'held') as held_corrections,
    sum(messages) as messages,
    sum(readings) as readings,
    sum(quarantined) as quarantined,
    sum(duplicates) as duplicates,
    round(sum(quarantined)::numeric / nullif(sum(readings) + sum(quarantined), 0), 5) as quarantine_rate
from {{ ref('stg_source_file') }}
group by 1, 2
