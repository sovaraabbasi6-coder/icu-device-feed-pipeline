-- A corrected file and the file it replaced are never both in force.
select n.file_id
from {{ ref('stg_source_file') }} n
join {{ ref('stg_source_file') }} o on o.file_id = n.replaces_file_id
where n.status = 'active' and o.status = 'active'
