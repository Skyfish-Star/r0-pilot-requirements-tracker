# code-reviewer, round 2

Work item: WI-0001 Pilot requirements tracker  Phase: 4 Coding
Reviewed: the round 1 file and its four Resolutions; `src/tracker/restore_gate.py`; `src/imgworker/server.py` (the child and `_report_failure`); every `nosec` marker under `src/`; the gate tests in `tests/test_ops_units.py` (lines 250-335); `test_a_failing_job_logs_the_exception_class_only_and_still_replies_decode_failed` in `tests/test_imgworker_server.py`; and the round 1 entries and Tool results in `build-report.md`. I did not re-read the rest of the source or the tests that were not part of a round 1 finding. I did not run CI. I only checked that the report cites run 45687913071 on c9fcc18.

Verdict: approve

- CR-001 holds. The gate now returns 503 with the generic text and no restore marker for any non-database error from `restore_detector.check()` or `ledger.reconcile_on_start()`. It logs one ERROR line, and `_retry` makes it try the same check again at the next request. Tests cover both checks, the single ERROR record and the gate opening once the check passes.
- CR-002 holds. The child writes only the exception class name to stderr, on both the job-failure path and the outer failure path. The test asserts the class name appears and the request bytes do not. It runs only in CI, because it needs fork.
- CR-003 holds. The B108 marker is now `# nosec B108` alone. Every other `nosec` carries only a test ID. The report records 0 warnings.
- CR-004 holds. INC-09 Deviation 6 names TC-109 as the phase 5 e2e case for the drag handler.

Each finding row starts with its ID. The author fills in the last column for every
finding: `fixed: <what changed>`, `rejected: <reason>` or `disputed: <both positions>`.

| ID | Severity | Finding | Evidence | Requested change | Resolution |
| --- | --- | --- | --- | --- | --- |
