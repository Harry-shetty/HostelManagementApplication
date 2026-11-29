# Policy-to-Rule Mapping Specification (P03 – Nestora)

This document maps university residential housing policies to their exact database schema, automated validation rules, allocation constraints, governance guardrails, and automated test coverage in **Nestora (Track P: Django + PostgreSQL)**.

---

## 1. Eligibility Policies (Module M3)

| Policy Code | University Policy Statement | `EligibilityRule.rule_type` | Evaluation Logic (`eligibility.py`) | Student Feedback & Correction |
|---|---|---|---|---|
| `ELIG-ENROL` | Applicant must hold active, verified enrolment status. | `enrolment_status` | Checks `student.eligibility_status` against `condition_json['allowed_statuses']`. | Persisted on `Application.eligibility_reasons`; displayed in Application Wizard. |
| `ELIG-FEE` | Applicant must belong to an approved residential fee category. | `fee_category` | Checks `application.fee_category` against `allowed_categories` / `excluded_categories`. | Clear failure reason displayed; student/bursary can correct and resubmit. |
| `ELIG-PROG` | Programme or year-of-study housing eligibility conditions. | `programme_condition` | Matches `student.programme` and `student.year` against `allowed_programmes` / `allowed_years`. | Structured reason persisted on `Application.eligibility_reasons`. |
| `ELIG-DOC` | Required supporting documents must be uploaded and staff-verified. | `document_verification` | Checks `application.document_verified == True` and rejects if `document_status == 'rejected'`. | Rejection reason shown to student with re-upload control in Step 5. |
| `ELIG-WIN` | Submissions are only accepted while the active cycle window is open. | `cycle_window` | Enforces `cycle.window_open <= now <= cycle.window_close` on both submission view and rule check. | Submission blocked with HTTP 400 and explicit window timestamps. |

---

## 2. Hard Constraints (Module M6 – Zero Violations Permitted)

| Hard Constraint | Enforcement Layer | Verification |
|---|---|---|
| **Bed Capacity (1 student per bed)** | Engine in-memory lock + PostgreSQL `UniqueConstraint(fields=['run', 'bed'], name='unique_bed_per_draft')` on `AllocationRecord`. | Hypothesis property-based suite (`tests_engine.py`) + `test_unique_bed_per_draft_constraint`. |
| **Student Uniqueness (1 bed per student per draft)** | Engine lock + PostgreSQL `UniqueConstraint(fields=['run', 'student'], name='unique_student_per_draft')`. | Hypothesis property-based suite + `test_unique_student_per_draft_constraint`. |
| **Accessibility Requirement** | Applicants with `accessibility_required=True` are prioritized first and restricted strictly to beds where `bed.is_accessible or room.is_accessible`. | `tests_engine.py`, `tests_m6_engine.py`, and drag-drop validation in `api_reassign_bed`. |
| **Gender Block / Hostel Policy** | `_gender_compatible()` validates applicant gender against `Block.gender_policy` and `Hostel.gender_policy` (co-ed permits all). | Hypothesis property-based suite + `tests_m6_engine.py`. |
| **Quota Caps** | Cycle `quota_distribution` percentages compute deterministic caps per quota category; overflow applicants route to `WaitlistEntry`. | `allocation_engine.py` + `tests_m6_engine.py`. |

---

## 3. Soft Constraints & Deterministic Tie-Breaking

- **Ranked Preferences (`preference_weight`, default `0.65`):** Scores 1st/2nd/3rd hostel choices and room-type preference matches from `ApplicationPreference`.
- **Pairwise Roommate Compatibility (`compatibility_weight`, default `0.35`):** Evaluates consenting encrypted `RoommateProfile`s via `compute_pairwise_compatibility()` (0–100 scale) when assigning shared rooms, plus a bonus for mutual `preferred_roommate`.
- **Reproducibility:** All tie-breaks use `random.Random(seed)` over canonically ordered applicants and beds; storing `AllocationRun.reproducibility_seed` guarantees byte-for-byte identical draft regeneration.

---

## 4. Governance, Privacy & Role Separation

| Governance Rule | Implementation | Negative Test Proof |
|---|---|---|
| **Draft / Published Separation** | `AllocationRun.clean()` and `save()` raise `ValidationError` if `status='published'` without an `AllocationApproval` row; API returns HTTP 400. | `test_negative_publish_without_approval_and_published_immutability` |
| **Published Draft Immutability** | Published `AllocationRun` and its `AllocationRecord` rows reject `.save()`, `.delete()`, bulk `.update()`, and all overrides. | `test_governance_cannot_publish_without_approval_and_immutability` |
| **Mandatory Override Reason** | `Override.clean()`/`save()` and override APIs reject blank reasons and persist `old_bed`, `new_bed`, `reason`, `overridden_by`, and an immutable `AuditLog`. | `test_m7_override_creates_override_record_enforces_scope_and_blocks_published` |
| **Immutable Audit Trail** | `AuditLog` blocks `.save()` updates, `.delete()`, and `QuerySet.update()`/`delete()`. | `test_governance_cannot_publish_without_approval_and_immutability` |
| **Encrypted Lifestyle Data & Consent Deletion** | `RoommateProfile` fields use Fernet `EncryptedTextField` (`LIFESTYLE_ENCRYPTION_KEY`); raw answers never leak to other students and are permanently deletable via `/roommate/withdraw-consent/`. | `test_m5_lifestyle_fields_encrypted_at_rest`, `test_m5_pairwise_scoring_privacy_and_consent_withdrawal` |
| **6-Role RBAC** | `student`, `warden` (hostel-scoped), `chief_warden`, `hostel_admin`, `dean` (read-only analytics), `sys_admin`. | `test_six_role_rbac_dean_read_only`, `test_p03_rest_api_full_lifecycle_and_dean_readonly` |
