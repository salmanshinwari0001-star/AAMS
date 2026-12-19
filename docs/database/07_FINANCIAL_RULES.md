# AAMS — د فیس، معاش او مالي بندښت قواعد (واقعي Schema)

## 1. واحدونه او د rounding اصول

- Legacy fee subsystem (`fee_models.py`): د پیسو کالمونه `Numeric(12,2)` AFN Decimal دي. د محاسبې پر مهال `Decimal` وساتئ؛ binary float مه کاروئ.
- Finance/payroll (`finance_models.py`): `INTEGER *_minor` د افغانۍ pul دی؛ **1 AFN = 100 pul**. د float څخه مه بدلوئ؛ amount باید د دوه اعشاریه AFN سره quantize شي او بیا ×100 integer شي.
- Commission percent د basis points په بڼه دی: `10000 bps = 100%`, `1 bps = 0.01%`.
- د payroll کرښې: `commission_minor = commission_base_minor × rate_bps / 10000`; rounding mode باید د `app/payroll_service.py` implementation سره یو شان وي او په tests کې assert شي.
- **Migration risk:** fee Decimal او finance pul ګډ سیستمونه دي. د reporting لپاره conversion په یوه helper کې متمرکز کړئ؛ په DB کې د یو format بل ته خامه cast مه کوئ.

## 2. Fee receivable او allocation lifecycle

1. Assignment: `student_fee_assignments` کې student، optional enrollment، fee plan، academic year، month range، optional monthly override.
2. Charge: هر assignment/component/year/month یو `monthly_fee_charges` row (`amount_due`, due date). Unique tuple duplicate نه پرېږدي.
3. Adjustment: `fee_adjustments` کې DISCOUNT/WAIVER/CORRECTION، amount ≥0، reason mandatory؛ assignment ته لازمي او charge ته optional لینک.
4. Receipt: `payments` مثبت amount، unique receipt، payment method enum، `is_void` flag. Payment immutable دی؛ delete نه.
5. Allocation: `payment_allocations` د payment یوه برخه د یوې monthly charge لپاره ثبتوي. Amount >0؛ pair unique؛ د جمع allocation نه باید د موجود payment او charge payable/adjusted balance څخه زیاته نه وي (insert trigger/service). Allocation update/delete منع.
6. Period-end receivable (closing balance): د close نېټې پورې due شوي charge لپاره `max(0, amount_due − د close تر نېټې ثبت شوي تخفیف/معافیت − د غیر-void payment ترلاسه شوي allocations + د paid refund هغه allocations چې همدې charge ته بېرته منسوب دي)`. Decimal AFN allocation/discount په pul کې د integer تبدیل څخه وروسته جمع کېږي. Pending/rejected/void refund او void payment دواړه له وصول/تادیې څخه ایستل کېږي.
7. Payment void: `fee_service.void_payment` اصلي receipt، allocation او cash movement نه حذفوي؛ د تړلي confirmed `PAYMENT` movement لپاره په هماغه account/amount کې نوي `PAYMENT_VOID` مخالف جهت حرکت (او reason) ثبتوي. Transaction اټومي او بیا غوښتنه idempotent ده؛ د تړلې مودې payment د SQLite guard له امله void کېدای نه شي تر څو period مجاز ډول reopen نه شي. که پخوانی payment movement نه لري، void به history کې د unreconciled حالت سره ثبت شي، خو movement reversal نه جوړېږي.
8. Refund: که پیسې بېرته ورکول کېږي، `fee_refunds` د اصل payment سره تړل کېږي او `refund_allocations` اصل allocations ته پیسې انتسابوي؛ status PENDING → PAID یا REJECTED/VOID. Payment اصل row حذف/کم نه کړئ.

## 3. د استاد د عاید محاسبه

- اصلي سرچینه `teacher_salaries` (per teacher + financial period، unique) ده؛ `SALARY_RUN` aggregate table نشته.
- Commission basis: payment allocation واقعاً وصول شوې fee amount؛ teacher assignment (offering-level `offering_teacher_assignments` یا legacy `teacher_assignments`) او effective commission rate/override څخه `rate_bps` snapshot.
- `teacher_salary_lines` هرې سرچینې ته د audit لپاره دقیق FK/snapshot لري: payment, allocation, charge, enrollment, offering, assignment. جزئیات immutable کېږي.
- د refund salary adjustment د refund allocation سره paired line دی؛ `line_type=REFUND_ADJUSTMENT` باید `refund_allocation_id NOT NULL` ولري، FEE_RECEIVED باید یې NULL ولري.
- Idempotency: unique partial indices د یو salary/payment/allocation او salary/refund-allocation تکراري line منع کوي.
- Salary gross/fine/adjustment/net په integer pul کې؛ `net_salary_minor = gross_commission_minor - fine_minor + adjustment_minor` (trigger consistency؛ د adjustment sign semantics د `app/payroll_service.py` سره برابر وساتئ).
- `teacher_salary_adjustments` signed nonzero، reason required، approval state workflow؛ `salary_payments` confirmed/void، receipt unique، account FK. Paid rows/figures نه overwrite کېږي.

## 4. مالي ledger او cash

- `financial_accounts` cash/bank account او opening balance ساتي؛ opening >=0. د account movement `cash_movements`: direction `IN|OUT`, amount positive, status `CONFIRMED|VOID`.
- `expenses`: positive amount، category FK، incurred date؛ DRAFT/APPROVED/VOID. `other_income`: positive amount، PENDING/CONFIRMED/VOID. `fee_refunds`: د refund ledger. د fee payment هم finance راپور ته د allocation/receipt سرچینه ده.
- یو عمومي `financial_transactions` table مه جوړوئ، مګر تر څو د ledger/event architecture اړتیا په صراحت تصویب نه شي: موجود data sources خپل lifecycle او FK constraints لري.
- `cash_movements.source_type/source_id` polymorphic دي، source FK نه لري؛ په service layer کې منبع موجودیت، direction/amount او duplicate source leg تایید کړئ.
- د `financial_corrections` amount signed/nonzero دی او ledger enum محدود؛ target polymorphic `target_type/target_id` دی. Reversal د پخوانۍ correction FK او partial uniqueness سره.

## 5. دوره، بندښت او بیا پرانیستل

1. Period: `financial_periods` dates unique، `period_end>=period_start`, statuses OPEN/REVIEW/CLOSED، `reopen_count>=0`.
2. Close: `financial_closes` legacy per-period unique summary؛ `financial_close_snapshots` immutable generation snapshot او source hash. Admin approval FK singleton.
3. Close guard: د `CLOSED` period لپاره اړوند ledger modifications inserts/updates/deletes بندوي؛ service/UI guard یوازینی حفاظت نه دی.
4. Reopen: `financial_period_reopens` append-only؛ period/generation unique او reason non-empty؛ trigger count او generation برابروي.
5. Correction: بندې دورې اصل row بدلولو پر ځای correction/reversal جوړ کړئ؛ `closed_period_id` source context، `posting_period_id` د اصلاح دوره. Signed amount، reason، approver non-empty.
6. Close snapshot د report/reconciliation لپاره دی؛ د snapshot source hash د اړوندو source rows fingerprint دی، نه cryptographic signature ته بدیل.

## 6. د مالي Reconciliation checklist

- [ ] Payment totals = allocations + unallocated balance (د voided payment exclusion واضح).
- [ ] Charge outstanding = charge + net adjustments − net allocations (refunds څنګه outstanding بېرته لوړوې، په policy کې روښانه).
- [ ] Refund allocations ≤ refund amount او د اصلي payment allocation refundable balance نه زیاتې نه وي.
- [ ] Salary line sum = gross commission؛ refund lines/fines/adjustments = net salary consistency.
- [ ] Salary payments sum ≤ net salary؛ PAID یوازې کله چې پاتې = 0.
- [ ] Account opening + confirmed IN − confirmed OUT = ledger balance.
- [ ] Financial close aggregate totals د fee/payroll/expense/refund/income/account ledger له query سره برابر.
- [ ] Closed period ته direct write منع؛ correction/reopen audit history ساتي.

> د دې checklist موارد باید د موجود `tests/test_fee_integrity.py`, `tests/test_payroll_service.py`,
> `tests/test_finance_service.py`, `tests/test_monthly_closing.py`, `tests/test_db_invariants.py`
> له test coverage سره پرتله شي؛ د مستند قواعدو او implementation ترمنځ توپیر د migration task دی.
