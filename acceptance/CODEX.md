# Scheduled worker acceptance

Run the offline suite with a configured Playwright module. All test inputs are synthetic.

| Concern | Evidence |
| --- | --- |
| Provisioning, disjoint IDs, old schema and migration | test_install_layout, test_schema_incremental, test_legacy_binding, test_upgrade |
| Queues of 1, 5, 10, 11, 50 and 100 | test_queue_sizes checks discovery and assignment only |
| Offline production, ownership, deadlines and drafts | test_direct_without_github, test_overlap, test_deadline, test_parallel_merge |
| Interruption and content recovery | test_interrupted_translation, test_delta_recovery, test_missing_checkpoint, test_corruption |
| Ambiguous writes and throttling | test_batch_projection_lost_ack, test_backoff and existing upload/registration crash tests in test_cycle.py |
| A4, partial output, views and central receipts | test_a4_and_cache, test_partial, test_views, test_registrar |

Before a production rollout, use a dedicated authorized test folder. Install twice and compare every ID. Verify the signed-in model and two independent role sessions, source links, Persian print pages, Google quota behavior, schedule readback, overlap prevention and recovery on the original disk. Record actual complete deliveries over seven days and count partial and blocked versions separately. Never publish account evidence in this repository.

## Native connector coverage

Run `python -B -m unittest discover -s tests -p test_native.py -v` in a fresh native-only environment. Synthetic observations cover selection, scope, handover, lost local files, partial and complete delivery, mapping, monitor mode, identity conflicts, adoption, aliases and throughput. The partial translation test launches real Chromium. No connector call, live role or automation is represented by the fixtures.
