# Interrupted AI evaluation recovery

The PostgreSQL limiter remains fail-closed. A database reservation has an independent cooperative timeout covering connection establishment, transaction execution and commit. A failed or uncertain reservation is not automatically retried or refunded; the model is not invoked without successful admission. The controller still has its overall admission deadline.

The evaluation runner records the exception type, structured deferral reason, and a retry hint when available. It checks the live knowledge snapshot before evaluation, after each successful case, and after the segment. The ordered verified prefix is checkpointed atomically. A knowledge mismatch disqualifies the run from reuse; a transient verification outage can leave a verified prefix available for recovery.

## Run and resume

Use `--include-replies --include-evidence`, the reviewed snapshot and its hash, a stable source revision, and a private new output path. Use `--limit 3` to create an initial prefix. Resume using `--all --resume-from PREVIOUS_REPORT --output NEW_REPORT` with the same revisions, snapshot, pause and execution settings. The runner validates the source fingerprint (application and evaluation Python files, pyproject and lock file), dataset, knowledge, settings and ordered case identities before any AI workflow runs. The original report is not overwritten. Resume history includes the previous report hash and any attempts that were not reused.

An older report without the verified-prefix metadata cannot be resumed. An unverified routing or execution failure other than a deferral is not silently retried. Verified routing misses are retained. An interrupted successful case with no durable verification may be repeated and its earlier answer remains in history. A resumed report measures the completed case set, not first-attempt operational reliability or an independent repeat of the experiment. Inspect resume history and preserve the original artifacts when reporting reliability.

The source and report hashes identify local content, not authenticated provenance. Provider-side model revisions, credentials, provider project usage and transient knowledge changes between observations are not fully controlled. Do not edit code, configuration or knowledge during a run. This mechanism does not prove factual answer quality; use the existing human-reviewed quality gate after the complete run.

Keep the Gmail poller stopped while evaluating. Do not bypass the limiter, delete quota reservations or raise the provider budget to overcome an infrastructure outage. If quota storage repeatedly times out, investigate the asynchronous database connection and network before considering timeout tuning or pooling.
