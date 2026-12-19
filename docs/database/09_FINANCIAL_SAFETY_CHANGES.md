# Financial safety implementation notes (Task follow-up)

**Scope note:** changes are on the active Arena branch `arena/d799d3fa-aams`. The requested `arena/c46383ea-aamn` is not the active session branch and was not checked out or modified.

## Teacher commission

`app/payroll_service.py` is the calculation authority. It selects actual `PaymentAllocation` rows joined to non-void `Payment`, `MonthlyFeeCharge`, `StudentFeeAssignment`, and an enrollment. Unlinked legacy student-level fee assignments are skipped with preview notes. For each fee payment date, attribution first checks an active `offering_teacher_assignments` row for the student's offering and teacher, then the legacy `teacher_assignments` row for that enrollment/teacher. Rate precedence is assignment-level `commission_basis_points` (offering override or legacy enrollment assignment) then the teacher's effective-dated rate. It does not grant commission simply because a teacher is assigned to the student at a different time or course.

Only payment allocation amounts actually collected generate positive commission. A partial payment earns commission only on the allocated amount, not the charge's full expected amount. Void receipts are excluded. Paid refunds generate a negative salary detail line using the original receipt date's attribution/rate and its `refund_allocations`; pending or rejected refunds do not. Salary line uniqueness protects reprocessing. DRAFT may be recalculated; approved/paid/void salaries cannot be overwritten, and adjustments/reversals are explicit.

Currency: fee-side `Decimal AFN` converts exactly to integer pul; salary uses basis points (`10000 = 100%`) and half-up integer formula `(base_pul * rate_bps + 5000) // 10000`. No schema migration was required. Existing historical salary data is not rewritten.

## Period close values

`app/finance_service.py::_compute_close_values` stores both period movements and closing balances in immutable `financial_close_snapshots` and the legacy first-close `financial_closes` row, in a single `SessionLocal.begin()` transaction.

- Period flows (`fee_income`, `refunds`, `other_income`, expenses, salary expense, profit/loss) are scoped to transaction dates inside period boundaries, with corrections posted in the period.
- Cash/bank are closing balances: account opening balance plus confirmed movements through closing date, grouped by account type. A live fee payment without an explicit associated cash/bank movement stops closing, rather than fabricating a balance.
- Receivable as of close: for charges due on/before close, due amount minus discounts recorded by close minus allocations of non-void payments received by close plus paid refund-allocation amounts attributable to those charges by close, floored at zero per charge. Decimal amounts are converted to integer pul before aggregation.
- Payable as of close: unpaid approved expenses (`amount - confirmed OUT movement payments through close`) plus salary liabilities from approved/partially-paid/paid salary records calculated by close for financial periods ending by this close, less confirmed salary payments by close. DRAFT salary proposals are not payables.
- The snapshot's `source_hash` covers its persisted summary value vector. Generation uniqueness prevents duplicate close snapshots; DB triggers prohibit snapshot edits/deletes. Failure inside the transaction leaves the period state unchanged.

Accounting policy still requiring owner confirmation: legacy expenses become payable when status is APPROVED, even if not fully paid; salary liability is included only after salary approval. Reopen/correction behavior follows existing records and triggers.

## Reopen authorization

`reopen_financial_period` already uses `authenticate_administrator` (PBKDF2 hash, lockout), requires a nonblank reason, and in one SQLAlchemy transaction appends `financial_period_reopens`, advances generation, changes CLOSED→OPEN, and writes audit log. DB trigger requires a matching next-generation reopen row; separate triggers protect reopen history and count. Reclose is REVIEW-only and creates the next immutable snapshot.

**SQLite trust boundary limitation:** SQLite triggers cannot validate a password or distinguish an authenticated app process from another process with write access to the `.db` file. The service boundary enforces administrator authentication; OS file permissions and application process control must prevent untrusted direct DB writers. A matching direct SQL insert into the reopen log is not equivalent to password authentication.

## Payment/cash movement consistency and void

New desktop fee payments and AI proposed-payment executions pass an explicit active AFN account into `fee_service.record_payment`, which writes receipt, allocations, inbound `cash_movements` PAYMENT leg, and student audit entry in one DB transaction. `account_id` remains optional at the Python service boundary for legacy integrations/tests; those receipts remain unreconciled and closing refuses to close a period containing a confirmed payment with no movement. Existing receipts are not auto-reconciled.

`fee_service.void_payment` now requires administrator credentials plus a reason. It marks the original receipt void (without deleting it); if it has one matching confirmed PAYMENT movement, it appends a same-account/same-amount `PAYMENT_VOID` movement in the opposite direction, at void time. Both changes and audit are transactional; inconsistent/multiple original movements fail without changing the payment. Repeated void is idempotent. A void in a closed receipt period is blocked by closed-period DB guards until authorized reopen. Full/partial refunds continue to use separate refund/refund-allocation ledgers; they are not receipt voids.

A missing legacy movement remains an unreconciled condition: voiding that receipt does not invent an account or movement. Reconcile only after human verification of the actual account.

## Backup format and staged restore

`app/backup_service.py` writes ZIP **format v2**:

- `data/ams.db` captured with SQLite's online backup API (consistent SQLite image, including committed WAL state), then DB `integrity_check` and `foreign_key_check`.
- Managed roots copied: `photos/`, `audio/`, `teachers/` (including teacher documents). Certificate/guardian media folders are not implemented in this repository; no credentials, caches, application config secrets, or backup archives are copied.
- `manifest.json`: format version, UTC timestamp, schema version, data member, roots, and each file's archive path, byte size, SHA-256.
- Create validates archive CRC, manifest coverage/checksums, referenced photo/document/audio paths, DB integrity and schema upper compatibility before atomically renaming the temporary archive on the destination volume.
- Restore validates before touching live state, extracts only allowed non-symlink paths into a private staging directory, validates referenced media/database/schema, captures live SQLite via online backup, disposes SQLAlchemy engine, swaps DB and roots, then validates the installed DB. If any install/validation fails, the previous DB and roots are restored; if rollback itself fails, recovery files are intentionally retained and their path included in the error.
- Older manifest-less archives with the historical path layout remain accepted after CRC, path, DB integrity and referenced-media validation. Newer schema versions are rejected. Older schema versions are restored as-is; normal application startup migration must upgrade them before use.

Filesystem/Windows limitation: SQLite file replacement and each managed directory replacement cannot be one OS-level atomic transaction. Run restore in a maintenance state with app writers stopped, and verify Windows file-handle behavior in the packaged app. The rollback protocol was tested with an injected media replacement failure; Windows-specific locking and power-loss recovery require target-platform testing.
