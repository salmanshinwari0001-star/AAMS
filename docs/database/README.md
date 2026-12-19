# AAMS Database ERD Documentation

Start here: [`01_ERD_OVERVIEW.md`](01_ERD_OVERVIEW.md).

- [Complete ERD — Mermaid](02_COMPLETE_ERD.mmd)
- [Entity data dictionary](03_ENTITY_DATA_DICTIONARY.md)
- [Relationship/cardinality matrix](04_RELATIONSHIP_MATRIX.md)
- [Business scenarios](05_BUSINESS_SCENARIOS.md)
- [Constraints and triggers](06_DATABASE_CONSTRAINTS.md)
- [Finance and payroll rules](07_FINANCIAL_RULES.md)
- [Migration plan](08_MIGRATION_PLAN.md)
- [Financial safety changes and implementation rules](09_FINANCIAL_SAFETY_CHANGES.md)

**Verified implementation scope:** 57 declarative SQLAlchemy tables, schema version 10.
Exam, student-result/certificate, generic audit, and backup metadata records are not
implemented. Do not read proposal-only sections as active migrations or schema.

Render Mermaid using the GitHub preview or Mermaid Live Editor. The ERD source is
kept as text to remain diffable and easy to regenerate.
