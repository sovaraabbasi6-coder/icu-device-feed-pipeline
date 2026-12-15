-- Mirrors config/signals.yaml; tests/test_dbt_catalog.py keeps the two in step.
select * from (values
    ('heart_rate', 60),
    ('spo2', 60),
    ('resp_rate', 60),
    ('nibp_systolic', 900),
    ('nibp_diastolic', 900),
    ('temperature', 3600)
) as t (signal, interval_s)
