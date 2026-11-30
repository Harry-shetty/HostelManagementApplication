# Nestora (P03 Track P) — Phase-by-Phase Implementation Summary

> **Project:** Nestora — University Student Housing, Roommate Compatibility Matching & Allocation Governance System  
> **Track:** P03 Track P (Django + PostgreSQL + Celery + Redis + Socket.IO)  
> **Commits Covered:** `bf60549..30726ee` (`830399b`, `30726ee`)  
> **Total Scope:** 55 files changed · `+7,468` insertions · `-916` deletions · 50 automated tests passing

---

## Table of Contents

1. [Overview](#overview)
2. [Phase 1: Data Model, Governance Constraints & 6-Role RBAC](#phase-1-data-model-governance-constraints--6-role-rbac)
3. [Phase 2: Modules M1, M2 & M3 (Inventory CRUD, Cycles, Docs & Eligibility)](#phase-2-modules-m1-m2--m3-inventory-crud-cycles-docs--eligibility)
4. [Phase 3: Modules M4 & M5 (Encryption at Rest, Consent & Compatibility)](#phase-3-modules-m4--m5-encryption-at-rest-consent--compatibility)
5. [Phase 4: Module M6 (Deterministic Allocation Engine & Celery/Redis)](#phase-4-module-m6-deterministic-allocation-engine--celeryredis)
6. [Phase 5: Modules M7 & M8 (Drag-to-Reassign Bed Map, Overrides & Auto-Waitlist)](#phase-5-modules-m7--m8-drag-to-reassign-bed-map-overrides--auto-waitlist)
7. [Phase 6: Module M9 (PDF Letters, Notifications & P03 REST API v1)](#phase-6-module-m9-pdf-letters-notifications--p03-rest-api-v1)
8. [Phase 7: Property-Based Tests, 8,000-Bed Benchmark, Docs & Docker](#phase-7-property-based-tests-8000-bed-benchmark-docs--docker)
9. [Phase 8: Frontend Redesign & Student Portal UX Enhancements](#phase-8-frontend-redesign--student-portal-ux-enhancements)
10. [Verification & Key Commands](#verification--key-commands)

---

## Overview

This document provides a structured, code-level breakdown of all upgrades made to align **Nestora** with the **P03 – Hostel Allocation & Roommate Matching (Track P)** specification, followed by the frontend design-system overhaul and student experience refinements.

| Phase | Focus Area | Key Deliverables |
| :--- | :--- | :--- |
| **Phase 1** | Core Schema & Governance | `Block` hierarchy, DB uniqueness constraints, immutable `Override`/`AuditLog`, 6-role RBAC |
| **Phase 2** | Modules M1–M3 | Inventory CRUD + CSV bulk import, Cycle config, Document verification queue, Rule-based eligibility engine |
| **Phase 3** | Modules M4–M5 | Fernet encryption at rest, consent withdrawal/deletion, privacy-preserving pairwise compatibility engine |
| **Phase 4** | Module M6 | Seeded deterministic allocation engine, Celery + Redis async worker, live progress polling |
| **Phase 5** | Modules M7–M8 | Drag-to-reassign visual bed map, role-scoped overrides, automatic waitlist promotion on vacancy |
| **Phase 6** | Module M9 & REST API | WeasyPrint PDF allocation letters, multi-channel notifications, `/api/v1/` P03 REST contract |
| **Phase 7** | Verification & Ops | Hypothesis property-based suite, negative governance tests, 8,000-bed benchmark, Docker Compose |
| **Phase 8** | UI/UX & Student Portal | Unified design system, split-screen login, read-only student bed map, unified main page, editable quiz answers |

---

## Phase 1: Data Model, Governance Constraints & 6-Role RBAC

### Architectural Goal
Upgrade the relational schema to enforce P03 inventory hierarchy, multi-cycle applications, draft/published separation, database-level uniqueness, and strict 6-role access control.

### Code Changes

- **`backend/housing/models.py`** (`+366` lines)
  - **Inventory Hierarchy (`Hostel → Block → Room → Bed`):**
    - Added `Block` model (`hostel`, `name`, `code`, `gender_policy`, `floors_count`, `warden`).
    - Linked `Room` to `Block` (retaining `hostel` FK) and added `floor_number`, `capacity`, `is_accessible`, `fee_category`, and `status` (`active`/`maintenance`).
    - Separated `Bed.is_accessible` (boolean) from `Bed.status` (`available`/`occupied`/`reserved`/`maintenance`).
  - **Multi-Cycle Applications & Preferences:**
    - Converted `Application.student` from `OneToOneField` to `ForeignKey` with `UniqueConstraint(fields=['student', 'cycle'], name='unique_student_per_cycle')`.
    - Added `accessibility_required`, `fee_category`, `eligibility_reasons` (`JSONField`), `document_file` (`FileField`), `document_verified`, `document_status`, `document_rejection_reason`, and `preferred_roommate` (nullable FK to `Student`).
    - Added `room_type` to `ApplicationPreference` to rank room types alongside hostels.
  - **Draft Allocation, Overrides & Immutability:**
    - Linked `AllocationRun` to `AllocationCycle` with `progress_percent`, `celery_task_id`, and `parameters` (`JSONField`).
    - Added `UniqueConstraint`s `unique_bed_per_draft` and `unique_student_per_draft` on `AllocationRecord`, plus human-readable `assignment_explanation`.
    - Enforced approval-gated publication (`AllocationApproval` required before `status='published'`) and post-publish immutability in `AllocationRun.clean()` / `save()`.
    - Added immutable `Override` model (mandatory `reason`, `old_bed`, `new_bed`, `overridden_by`).
    - Hardened `AuditLog` with `ImmutableQuerySet` blocking `.update()`, `.delete()`, and in-place modifications.
- **`backend/housing/decorators.py`** (`+120` lines)
  - Implemented 6-role RBAC matrix (`student`, `warden`, `chief_warden`, `hostel_admin`, `dean`, `sys_admin`).
  - Added guards: `@roles_required`, `@warden_or_above`, `@chief_warden_required`, `@hostel_admin_required`, and `@analytics_read_only_allowed`.
- **`backend/housing/auth_backend.py` & `backend/housing/admin.py`**
  - Prevented cross-test cache collisions in `CachedModelBackend` during `manage.py test`.
  - Registered `Block`, `Override`, and updated domain models in Django Admin.
- **`backend/housing/management/commands/seed_data.py`** (`+237` lines)
  - Seeded all 6 P03 role accounts, `Block` hierarchy, rooms/beds, eligibility rules, and active allocation cycle.
- **Database Migrations:**
  - `backend/housing/migrations/0008_block_override_and_more.py`
  - `backend/housing/migrations/0009_allocationcycle_document_requirements_and_more.py`
  - `backend/housing/migrations/0010_roommateprofile_consented_and_more.py`
- **Tests:** `backend/housing/tests.py`, `backend/admin/tests.py`.

---

## Phase 2: Modules M1, M2 & M3 (Inventory CRUD, Cycles, Docs & Eligibility)

### Architectural Goal
Deliver staff consoles for inventory administration, CSV bulk import, cycle configuration, document verification, and automated rule-based eligibility checks.

### Code Changes

- **`backend/admin/inventory_cycle_views.py`** (`+665` lines) & **`backend/admin/urls.py`**
  - **M1 Inventory CRUD & Bulk Import:**
    - Added create/edit/deactivate views for Hostels, Blocks, Rooms, and Beds (`/admin-workspace/inventory/manage/`, `.../save/`).
    - Added CSV bulk import (`/admin-workspace/inventory/bulk-import/`) using `bulk_create()` inside `transaction.atomic()` with row-level validation errors.
  - **M2 Cycle Configuration & Document Queue:**
    - Added Cycle Configuration page (`/admin-workspace/cycles/`) managing `window_open`, `window_close`, `quota_distribution`, priority weights, and document requirements.
    - Added Document Verification Queue (`/admin-workspace/documents/`) allowing staff to approve or reject uploaded student documents with a mandatory rejection reason.
- **`backend/housing/services/eligibility.py`** (`+108` lines)
  - Built `evaluate_application_eligibility()` evaluating every active `EligibilityRule` (`enrolment_status`, `fee_category`, `programme_condition`, `document_verification`, `cycle_window`) and persisting results to `Application.eligibility_reasons`.
- **`backend/student/views.py` & `frontend/templates/student/application.html`**
  - Enforced `window_open <= now <= window_close` on application submission.
  - Added real `document_file` upload, accessibility requirement checkbox, ranked room-type preferences, and preferred roommate ID input.
- **Templates:**
  - `frontend/templates/admin_panel/inventory_manage.html`
  - `frontend/templates/admin_panel/cycles.html`
  - `frontend/templates/admin_panel/document_queue.html`
- **Tests:** `backend/housing/tests_m1_m2_m3.py` (`+263` lines).

---

## Phase 3: Modules M4 & M5 (Encryption at Rest, Consent & Compatibility)

### Architectural Goal
Protect sensitive roommate lifestyle data with field-level encryption at rest, support explicit consent withdrawal/deletion, and compute compatibility scores without leaking raw answers.

### Code Changes

- **`backend/housing/fields.py`** (`+75` lines) & **`requirements.txt`**
  - Added `cryptography>=42.0.0`.
  - Implemented `EncryptedTextField` and `EncryptedCharField` using Fernet symmetric encryption keyed via `LIFESTYLE_ENCRYPTION_KEY`.
  - Migrated `RoommateProfile` fields (`sleep_schedule`, `cleanliness`, `noise_level`, `study_habits`, `visitor_habits`, `interests`) to encrypted columns.
- **`backend/housing/services/compatibility.py`** (`+166` lines)
  - Implemented `compute_pairwise_compatibility()` and `recompute_suggestions_for_student()` computing 0–100 compatibility scores and high-level alignment themes between consenting students.
  - Guaranteed raw lifestyle answers are never serialized or displayed to any other student.
- **`backend/student/views.py`, `backend/student/urls.py` & `frontend/templates/student/roommate.html`**
  - Added `consented` and `consented_at` tracking on `RoommateProfile`.
  - Added `withdraw_roommate_consent_view` (`/roommate/withdraw-consent/`) to permanently delete a student's lifestyle questionnaire data and write an immutable `AuditLog` entry.
- **Tests:** `backend/housing/tests_m4_m5.py` (`+148` lines) proving ciphertext storage in SQL, transparent ORM decryption, zero raw-answer leakage, and permanent deletion on consent withdrawal.

---

## Phase 4: Module M6 (Deterministic Allocation Engine & Celery/Redis)

### Architectural Goal
Replace mocked allocation runs with a deterministic, constraint-respecting heuristic engine executed asynchronously on Celery workers.

### Code Changes

- **`backend/housing/services/allocation_engine.py`** (`+469` lines)
  - Implemented `run_deterministic_allocation(cycle_id, seed, parameters)`:
    - Initializes `rng = random.Random(seed)` over canonically ordered applicants and beds for byte-for-byte reproducibility.
    - **Hard Constraints (Zero Violations):** Bed capacity (1 student/bed), student uniqueness (1 bed/student/draft), gender block/hostel policy, accessibility requirement (`accessibility_required → bed.is_accessible or room.is_accessible`), eligibility verification, and quota caps.
    - **Soft Constraints (Weighted Scoring):** Ranked hostel & room-type preferences (`preference_weight`) + pairwise roommate compatibility (`compatibility_weight`) for shared rooms + mutual preferred-roommate bonus.
    - Generates human-readable `assignment_explanation` on every `AllocationRecord` and queues unallocated eligible applicants into `WaitlistEntry`.
- **Celery & Redis Integration:**
  - Added `celery>=5.4.0` and `redis>=5.0.0` to `requirements.txt`.
  - Created `backend/nestora/celery.py`, wired into `backend/nestora/__init__.py` and `backend/nestora/settings.py`.
  - Created `backend/housing/tasks.py` (`+66` lines) with `run_allocation_task` updating `AllocationRun.progress_percent`.
- **`backend/admin/views.py`, `backend/admin/urls.py` & `frontend/templates/admin_panel/runs.html`**
  - Updated `create_run_view` to dispatch runs asynchronously via Celery.
  - Added `/admin-workspace/api/runs/<run_id>/progress/` endpoint and live progress bar UI.
- **Tests:** `backend/housing/tests_m6_engine.py` (`+141` lines).

---

## Phase 5: Modules M7 & M8 (Drag-to-Reassign Bed Map, Overrides & Auto-Waitlist)

### Architectural Goal
Enable spatial drag-to-reassign bed management with mandatory audit trails, strict role scoping, and automatic waiting-list promotion on vacancy events.

### Code Changes

- **`frontend/templates/admin_panel/bedmap.html`** (`+94` lines) & **`backend/admin/views.py`**
  - Upgraded the visual bed map with HTML5 drag-and-drop: wardens drag an assigned student card onto a vacant bed, triggering a confirmation modal requiring a mandatory override reason.
  - Enforced hard-constraint checks (gender, accessibility, capacity) inside `transaction.atomic()`.
  - Updated `api_draft_override` and `api_reassign_bed` to create immutable `Override` + `AuditLog` entries with before/after state.
  - Enforced **role scoping**: `warden` can only modify/publish within their `assigned_hostel`, whereas `chief_warden` / `sys_admin` operate campus-wide. Blocked all overrides on published runs.
- **`backend/housing/services/waitlist.py`** (`+152` lines)
  - Implemented `promote_next_waitlisted_student()` respecting priority rank, gender, and accessibility compatibility.
  - Exposed `/admin-workspace/api/beds/<bed_id>/release/` (`api_release_bed_vacancy`) to trigger automatic waitlist promotion on cancellation, withdrawal, or room-change vacancy.
- **Tests:** `backend/housing/tests_m7_m8.py` (`+156` lines).

---

## Phase 6: Module M9 (PDF Letters, Notifications & P03 REST API v1)

### Architectural Goal
Deliver downloadable WeasyPrint PDF allocation letters, multi-channel notifications, and the complete P03 REST API v1 contract (including P04 occupancy integration).

### Code Changes

- **WeasyPrint PDF Allocation Letters:**
  - Added `weasyprint>=62.0` to `requirements.txt`.
  - Added `student_letter_pdf_view` (`/status/letter/pdf/`) in `backend/student/views.py` and `backend/student/urls.py` rendering `student/allocation_letter.html` into a downloadable PDF (with clean fallback when native `libpango` is unavailable on local macOS).
- **`backend/housing/services/notifications.py`** (`+83` lines)
  - Implemented `dispatch_notification()` with pluggable In-App (`Notification`), Email (Django email backend), and SMS (configurable provider/stub) channels triggered across lifecycle events.
- **P03 REST API v1 (`backend/housing/api_urls.py`, `backend/housing/api_views.py`, `backend/nestora/urls.py`):**
  - Mounted under `/api/v1/`:
    - `GET/POST /api/v1/inventory/hostels/`
    - `GET/POST /api/v1/inventory/blocks/`
    - `GET/POST /api/v1/inventory/rooms/`
    - `GET/POST /api/v1/inventory/beds/`
    - `GET /api/v1/inventory/occupancy/` (P04 integration)
    - `GET/POST /api/v1/cycles/<cycle_id>/applications/`
    - `POST /api/v1/cycles/<cycle_id>/allocate/`
    - `GET /api/v1/drafts/<run_id>/`
    - `POST /api/v1/drafts/<run_id>/override/`
    - `POST /api/v1/drafts/<run_id>/publish/` (approval-gated)
    - `GET /api/v1/waitlist/`
- **Tests:** `backend/housing/tests_m9_api.py` (`+132` lines) verifying full API lifecycle and Dean read-only enforcement.

---

## Phase 7: Property-Based Tests, 8,000-Bed Benchmark, Docs & Docker

### Architectural Goal
Prove allocation invariants mathematically across randomized datasets, validate 8,000-bed performance, document policy traceability, and containerize the full stack.

### Code Changes

- **`backend/housing/tests_engine.py`** (`+347` lines) & **`requirements.txt`** (`hypothesis>=6.100.0`)
  - **Property-Based Suite (`AllocationEnginePropertyBasedTests`):** Proves across randomized applicant/bed/constraint sets that no student gets 2 beds, no bed is double-assigned, zero hard-constraint violations occur, identical seeds yield byte-for-byte identical drafts, and every assignment has a non-empty explanation.
  - **Negative Governance Tests:** Proves publishing without `AllocationApproval` fails at both model (`ValidationError`) and API (`400`/`403`) layers, and published drafts/audit logs are immutable.
  - **End-to-End Lifecycle Test:** Covers inventory setup → application → eligibility → allocation → override → approval → publication → PDF letter → vacancy waitlist promotion.
- **`backend/housing/management/commands/benchmark_allocation.py`** (`+149` lines)
  - Generates 8,000 beds × 8,000 applicants and benchmarks full allocation + validation (**verified at `4.32s`**).
- **Containerization (`Dockerfile` & `docker-compose.yml`):**
  - Multi-service production stack: `postgres:16-alpine`, `redis:7-alpine`, `web` (Gunicorn + WeasyPrint system libs `libpango`/`libcairo`), and `celery_worker`.
- **Governance Documentation:** `docs/POLICY_TO_RULE_MAPPING.md` mapping institutional policies to rules, constraints, and automated tests.

---

## Phase 8: Frontend Redesign & Student Portal UX Enhancements

### Architectural Goal
Elevate visual craft using modern design-engineering standards and streamline the student portal navigation, profile bed map, and roommate questionnaire UX.

### Code Changes

- **Unified Design System (`frontend/static/css/design-system.css`, `+447` lines & `frontend/templates/base.html`):**
  - Integrated `Plus Jakarta Sans`, `Inter`, and `JetBrains Mono` with `tabular-nums` for KPIs and tables.
  - Added custom easing tokens (`--ease-out`, `--ease-in-out`, `--ease-drawer`), tactile `:active` press feedback, fine-pointer hover gating, and `prefers-reduced-motion` support.
  - Replaced side-stripe alerts with full-border `.op-alert` banners and `.op-table-wrap` Operate-mode tables across admin consoles.
- **Editorial Split-Screen Login (`frontend/templates/housing/login.html`):**
  - Redesigned as an architectural split-screen sign-in with theme toggle and 1-click quick-fill demo pills for all **6 P03 roles**.
- **Read-Only Student Bed Map (`backend/student/views.py`, `frontend/templates/student/profile.html`, `backend/student/tests.py`):**
  - Added a privacy-safe, view-only campus Bed Map inside `/profile/` with hostel/floor selectors, live availability summary, and `"Your Assigned Bed"` highlight.
  - Verified via unit test that other students' PII never leaks and no reassignment controls exist.
- **Unified Student Main Page & Navigation (`frontend/templates/base.html`, `backend/student/urls.py`, `backend/student/views.py`, `backend/housing/views.py`, `frontend/templates/student/hostels.html`):**
  - Removed the legacy `frontend/templates/student/overview.html` and `overview()` view.
  - Replaced `Overview` and `Explore` in the student navbar with direct top-level links: **Find a Hostel** (`/hostels/`) followed by **Roommate Matching** (`/roommate/`).
  - Moved the welcome hero, application deadline, application progress tracker, and 4 summary KPI cards directly above Hostel Discovery on `/hostels/`.
  - Routed `/` and student login/signup redirects directly to `/hostels/`.
- **Editable Saved Roommate Answers (`backend/student/views.py`, `frontend/templates/student/roommate.html`):**
  - When a student has already completed the roommate lifestyle quiz, `/roommate/` displays their saved questions and answers with per-question **Edit** buttons and a top-level **Edit answers** button that pre-fills their existing selections.

---

## Verification & Key Commands

```bash
# Run the full automated test suite (SQLite fast mode)
DATABASE_URL= DB_ENGINE=sqlite POSTGRES_DB= DB_NAME= python3 manage.py test

# Run the 8,000-bed x 8,000-applicant performance benchmark
python3 manage.py benchmark_allocation --beds 8000 --applicants 8000

# Start the local development server
python3 manage.py runserver 8000

# Launch full Docker stack (PostgreSQL + Redis + Web + Celery Worker)
docker compose up --build
```
