select
    file_id,
    interface,
    file_name,
    received_at,
    date_trunc('hour', received_at) as received_hour,
    status,
    replaces_file_id,
    messages,
    readings,
    quarantined,
    duplicates
from {{ source('icu', 'source_file') }}
