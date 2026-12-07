-- Reconcile the 2026-11-21 interrupted backfill after confirming no active task remains.
UPDATE metadata.ingestion_run
SET status = 'FAILED',
    ended_at = COALESCE(ended_at, now()),
    error_message = 'ingestion SIGTERM; closed by reconciliation',
    updated_at = now()
WHERE run_id = 'manual__2026-11-21_full_12m_backfill__batch'
  AND status = 'RUNNING';

UPDATE metadata.batch_run
SET status = 'FAILED',
    ended_at = COALESCE(ended_at, now()),
    error_message = 'ingestion SIGTERM; closed by reconciliation',
    updated_at = now()
WHERE run_id = 'manual__2026-11-21_full_12m_backfill__batch'
  AND status = 'RUNNING';
