# Nestora — Complete Project & Django Study Guide (Viva & Interview Prep)

> **Purpose:** Master every architectural decision, Django concept, module (M1–M9), database constraint, security control, and performance optimization in **Nestora** so you can answer any technical or viva question with confidence.

---

## Table of Contents

1. [1-Minute Elevator Pitch](#1-1-minute-elevator-pitch)
2. [Django Request-Response Lifecycle in Nestora](#2-django-request-response-lifecycle-in-nestora)
3. [Project Structure: Project vs. Apps vs. Folders](#3-project-structure-project-vs-apps-vs-folders)
4. [Core Django Concepts Used in Nestora](#4-core-django-concepts-used-in-nestora)
5. [Database Design & Integrity Constraints](#5-database-design--integrity-constraints)
6. [Security, Privacy & 6-Role RBAC](#6-security-privacy--6-role-rbac)
7. [End-to-End Walkthrough of Modules M1–M9](#7-end-to-end-walkthrough-of-modules-m1m9)
8. [Performance & Real-Time Architecture](#8-performance--real-time-architecture)
9. [Testing Strategy (Unit, Governance, Property-Based & Benchmark)](#9-testing-strategy-unit-governance-property-based--benchmark)
10. [Top 25 Viva / Interview Questions & Model Answers](#10-top-25-viva--interview-questions--model-answers)

---

## 1. 1-Minute Elevator Pitch

**Nestora** is a full-stack **Django + PostgreSQL + Celery + Redis + Socket.IO** university student housing and allocation governance system built for the **P03 Track P** specification.

It replaces manual spreadsheets with:
- A 4-level campus inventory (`Hostel → Block → Room → Bed`) with atomic CSV bulk import.
- Multi-cycle student applications with window enforcement, document verification, and rule-based eligibility checks.
- **Privacy-by-design roommate matching** where lifestyle answers are encrypted at rest with Fernet symmetric encryption and raw answers are never shared with other students.
- A **deterministic, seeded allocation engine** running asynchronously on **Celery + Redis** with zero hard-constraint violations, human-readable explanations, and reproducible seeds.
- An **interactive drag-to-reassign Bed Map** with mandatory override reasons, immutable audit logs, approval-gated publication, automatic waiting-list promotion, WeasyPrint PDF allocation letters, and a `/api/v1/` REST API.

---

## 2. Django Request-Response Lifecycle in Nestora

When a user opens a URL like `http://127.0.0.1:8000/admin-workspace/inventory/`:

```text
Browser Request
   │
   ▼
1. WSGI / Socket.IO Gateway (backend/nestora/wsgi.py)
   - Routes /socket.io/ to python-socketio; everything else to Django.
   │
   ▼
2. Middleware Stack (backend/nestora/settings.py -> MIDDLEWARE)
   - GZipMiddleware (compresses responses)
   - SecurityMiddleware
   - SessionMiddleware (signed_cookies)
   - CommonMiddleware
   - CsrfViewMiddleware (protects POST/PUT/DELETE forms)
   - AuthenticationMiddleware (loads request.user via CachedModelBackend)
   - MessageMiddleware
   │
   ▼
3. URL Dispatcher (backend/nestora/urls.py -> admin/urls.py / student/urls.py / housing/api_urls.py)
   - Matches URL pattern to the exact Python view function.
   │
   ▼
4. RBAC Decorator (backend/housing/decorators.py)
   - Checks authentication + 6-role permission matrix (e.g., @admin_required, @hostel_admin_required).
   - Rejects unauthorized roles with HTTP 403.
   │
   ▼
5. View Function + Domain Services (backend/*/views.py + backend/housing/services/*)
   - Reads/writes data via Django ORM (PostgreSQL / SQLite) or LocMemCache.
   - Calls pure Python services (eligibility, compatibility, allocation_engine, waitlist, notifications).
   │
   ▼
6. Signals & Real-Time Broadcast (backend/housing/signals.py + sockets.py)
   - On DB writes, post_save/post_delete signals sync Hostel counters and clear stale data caches.
   - Socket.IO pushes live updates (bed_updated, new_activity, allocations_published) to browsers.
   │
   ▼
7. Response (HTML Template from frontend/templates/ OR JsonResponse / PDF stream)
```

---

## 3. Project Structure: Project vs. Apps vs. Folders

- **Django Project (`backend/nestora/`):** Global configuration — `settings.py`, root `urls.py`, `celery.py`, `wsgi.py`, `asgi.py`. There is **1** Django project.
- **Custom Django Apps (3):**
  1. **`housing`** — Shared domain core: all database models (`models.py`), encrypted fields (`fields.py`), RBAC decorators (`decorators.py`), auth backend (`auth_backend.py`), signals (`signals.py`), Celery tasks (`tasks.py`), Socket.IO (`sockets.py`), REST API v1 (`api_urls.py`, `api_views.py`), management commands (`seed_data`, `benchmark_allocation`), and business services (`services/`).
  2. **`student`** — Student portal views & URLs (`/hostels/`, `/roommate/`, `/application/`, `/status/`, `/hostel-change/`, `/profile/`).
  3. **`admin`** (`label='admin_portal'` so it doesn't collide with Django's built-in `django.contrib.admin`) — Warden & admin workspace (`/admin-workspace/*`).
- **`backend/` & `frontend/`:** Just organizational folders (NOT apps). `manage.py` and `settings.py` add `backend/` to `sys.path` and point `TEMPLATES['DIRS']` and `STATICFILES_DIRS` to `frontend/`.

---

## 4. Core Django Concepts Used in Nestora

| Django Concept | What It Is | How Nestora Uses It |
| :--- | :--- | :--- |
| **MVT (Model-View-Template)** | Django's architecture: Model (data/DB), View (controller/logic), Template (HTML UI). | `housing/models.py` (M) + `student/views.py` & `admin/views.py` (V) + `frontend/templates/` (T). |
| **ORM & QuerySets** | Write Python instead of raw SQL; QuerySets are lazy (evaluated only when iterated/sliced/counted). | `Bed.objects.filter(status='available').select_related('room__hostel')` |
| **`select_related` vs `prefetch_related`** | `select_related` does an SQL `JOIN` (for `ForeignKey`/`OneToOne`). `prefetch_related` does 2 queries and joins in Python (for reverse FKs / `ManyToMany`). | `Room.objects.prefetch_related('beds__assigned_student')` prevents N+1 queries on Bed Map. |
| **Migrations** | Version-controlled schema changes generated by `makemigrations` and applied by `migrate`. | `backend/housing/migrations/0001` through `0010`. |
| **`transaction.atomic()`** | All-or-nothing DB transaction; rolls back completely if any step raises an exception. | Used in CSV bulk import, drag-to-reassign bed swaps, allocation runs, and waitlist promotion. |
| **`bulk_create()`** | Inserts hundreds/thousands of rows in 1 SQL query instead of 1 query per row. | Used in M1 CSV bulk import and the 8,000-bed allocation engine/benchmark. |
| **Custom Model Fields** | Subclass `models.TextField` with `get_prep_value` (encrypt before DB write) & `from_db_value` (decrypt on read). | `EncryptedTextField` in `backend/housing/fields.py` (Fernet encryption). |
| **Signals (`post_save`, `post_delete`)** | Decoupled hooks triggered automatically when a model is saved or deleted. | `backend/housing/signals.py` recalculates `Hostel` occupancy & clears stale caches. |
| **Custom Auth Backend** | Controls how Django authenticates & loads `request.user`. | `CachedModelBackend` caches `User + UserProfile + Student` in memory to avoid repeated DB hits. |
| **Decorators** | Functions wrapping view functions to enforce cross-cutting rules. | `@student_required`, `@admin_required`, `@hostel_admin_required`, `@require_POST`. |
| **CSRF Protection** | Prevents Cross-Site Request Forgery via cryptographic tokens (`{% csrf_token %}` / `X-CSRFToken`). | Enforced on all mutating `POST` forms and AJAX endpoints. |
| **Signed Cookie Sessions** | Stores cryptographically signed session data in browser cookies (no DB session table hit). | `SESSION_ENGINE = 'django.contrib.sessions.backends.signed_cookies'`. |
| **Management Commands** | Custom CLI commands run via `python3 manage.py <command>`. | `seed_data` and `benchmark_allocation`. |
| **Custom Template Tags** | Reusable Python helpers callable inside HTML templates. | `{% load housing_tags %}` -> `{% icon 'bed' 16 %}`, `{% logo_icon 32 %}`. |

---

## 5. Database Design & Integrity Constraints

### Inventory Hierarchy (`Hostel → Block → Room → Bed`)
- **`Hostel`:** Campus building (`name`, `slug`, `location`, `price_per_semester`, `gender_policy`, `image_url`, `is_active`).
- **`Block`:** Wing/tower inside a hostel (`code`, `gender_policy`, `floors_count`, `warden` FK).
- **`Room`:** Belongs to `Hostel` and `Block` (`room_number`, `floor`, `floor_number`, `room_type`, `capacity`, `is_accessible`, `fee_category`, `status`).
- **`Bed`:** Belongs to `Room` (`bed_letter`, `status`: `available`/`occupied`/`reserved`/`maintenance`, `is_accessible` boolean kept **separate** from `status` so an accessible bed doesn't lose its accessibility attribute when occupied!).

### Key Database Constraints (Enforced at PostgreSQL Schema Level)
1. **`unique_student_per_cycle`** on `Application(student, cycle)` — A student can apply across multiple academic cycles (ForeignKey, not OneToOne), but at most **once per cycle**.
2. **`unique_bed_per_draft`** on `AllocationRecord(run, bed)` — Physically impossible to double-book the same bed in one draft run.
3. **`unique_student_per_draft`** on `AllocationRecord(run, student)` — Physically impossible to assign 2 beds to the same student in one draft run.
4. **Approval-Gated Publication (`AllocationRun.clean()` / `save()`)** — Raises `ValidationError` if anyone tries to set `status='published'` without a signed `AllocationApproval` row.
5. **Immutability Guards** — Published `AllocationRun`s, their `AllocationRecord`s, `Override`s, and `AuditLog`s reject updates, deletes, and bulk `QuerySet.update()`/`delete()` via custom `ImmutableQuerySet`.

---

## 6. Security, Privacy & 6-Role RBAC

### 6-Role Permission Matrix (`backend/housing/decorators.py`)
| Role | Code | What They Can Do | What Is Blocked (`403`) |
| :--- | :--- | :--- | :--- |
| **Student** | `student` | Student portal (`/hostels/`, `/roommate/`, `/application/`, `/status/`, `/profile/` + read-only bed map) | All `/admin-workspace/*` routes |
| **Hostel Warden** | `warden` | Bed map, draft review, overrides & publishing **scoped only to their `assigned_hostel`** | Other hostels, inventory CRUD, cycles |
| **Chief Warden** | `chief_warden` | Campus-wide draft review, cross-hostel overrides, approval & publish all, reports, audit | Low-level system config |
| **Hostel Admin** | `hostel_admin` | M1 Inventory CRUD & CSV import, M2 Cycles & Document Queue | Cross-hostel warden approvals |
| **Dean** | `dean` | **Read-only (`GET`)** access to overview, reports, audit logs, and `/api/v1/` analytics | Every `POST`/`PUT`/`DELETE` mutation (`403`) |
| **System Admin** | `sys_admin` | Full platform access + Django Admin (`/django-admin/`) | None |

### Privacy-by-Design (M4–M5)
- **Encryption at Rest:** `RoommateProfile` lifestyle fields (`sleep_schedule`, `cleanliness`, `noise_level`, `study_habits`, `visitor_habits`, `interests`) use `EncryptedTextField` (Fernet AES-128-CBC + HMAC-SHA256 via `LIFESTYLE_ENCRYPTION_KEY`). Inspecting raw SQL shows only ciphertext (`gAAAAAB...`).
- **Zero Raw-Answer Leakage:** Other students only see aggregate compatibility percentages (0–100) and high-level themes (e.g. `"Quiet study style"`).
- **Right to Erasure:** Students can click **Withdraw consent & delete data** (`/roommate/withdraw-consent/`) to permanently delete their `RoommateProfile` and suggestions while logging an immutable audit record.
- **Student Bed Map Privacy:** On `/profile/#student-bedmap`, students see bed availability and `"Your Assigned Bed"` — other students' names and IDs are never serialized.

---

## 7. End-to-End Walkthrough of Modules M1–M9

- **M1 (Inventory CRUD & Bulk Import):** `/admin-workspace/inventory/manage/` lets Hostel Admins manage Hostels, Blocks, Rooms, and Beds, and bulk-upload rooms/beds via CSV (`bulk_create()` inside `transaction.atomic()` with row-level error reporting).
- **M2 (Cycles & Document Queue):** `/admin-workspace/cycles/` configures open/close timestamps, quota splits, and scoring weights. `/admin-workspace/documents/` lets staff approve or reject uploaded student documents with a mandatory rejection reason.
- **M3 (Rule-Based Eligibility Engine):** `backend/housing/services/eligibility.py` evaluates every active `EligibilityRule` (`enrolment_status`, `fee_category`, `programme_condition`, `document_verification`, `cycle_window`) and saves structured reasons on `Application.eligibility_reasons`.
- **M4–M5 (Encrypted Roommate Matching):** `backend/housing/services/compatibility.py` scores consenting students (0–100) using cycle weights; students can view & edit their own saved answers or withdraw consent anytime.
- **M6 (Deterministic Allocation Engine + Celery):** `backend/housing/services/allocation_engine.py` uses `random.Random(seed)` over canonically sorted applicants and beds:
  1. Filters eligible applicants and prioritizes `accessibility_required=True` first.
  2. Enforces **hard constraints** (0 violations): bed capacity, student uniqueness, gender block/hostel policy, accessibility match, eligibility, and quota caps.
  3. Maximizes **soft score**: weighted ranked hostel/room-type preferences + pairwise roommate compatibility + mutual preferred-roommate bonus.
  4. Writes human-readable `assignment_explanation` on every `AllocationRecord` and queues overflow into `WaitlistEntry`.
  5. Dispatched asynchronously via Celery (`backend/housing/tasks.py`) with Redis broker and live progress polling (`/admin-workspace/api/runs/<id>/progress/`).
- **M7 (Visual Bed Map & Audited Overrides):** `/admin-workspace/inventory/` supports switching across all 8 hostels, zoom controls (`−`, `100%`, `+`, `Fit`), and HTML5 drag-to-reassign with mandatory override reason, constraint validation, hostel scoping, and immutable `Override` + `AuditLog` entries.
- **M8 (Auto-Waitlist Promotion):** `backend/housing/services/waitlist.py` automatically promotes the highest-priority compatible waitlisted student (matching gender & accessibility) when a bed becomes vacant (`/admin-workspace/api/beds/<id>/release/`).
- **M9 (Approval-Gated Publication, PDFs, Notifications & REST API v1):** Publishing requires `AllocationApproval`, generates WeasyPrint PDF letters (`/status/letter/pdf/`), dispatches multi-channel notifications (`notifications.py`: In-App, Email, SMS stub), and exposes `/api/v1/` JSON endpoints.

---

## 8. Performance & Real-Time Architecture

- **Eliminating N+1 Queries:**
  - Replaced per-hostel `Bed.aggregate()` loops in `admin_overview` and `reports_view` with single `Bed.objects.values('room__hostel_id').annotate(...)` `GROUP BY` queries.
  - Avoided `.order_by()` on `prefetch_related` relations (which bypasses prefetch cache and fires 1 query per parent!) by sorting in Python (`sorted(r.beds.all(), key=...)`).
- **Targeted Cache Invalidation:**
  - `LocMemCache` caches hot read snapshots (`admin_overview_live_snapshot`, `admin_reports_snapshot`, `all_hostels_list`, `bedmap_hostel_inventory_<id>`).
  - `housing/signals.py` clears only data keys (`cache.delete_many(...)`) on DB writes, preserving `cached_auth_user_*` in `CachedModelBackend`.
- **Real-Time Live Sync:** `python-socketio` wraps WSGI (`socketio.WSGIApp`) to broadcast `bed_updated`, `new_activity`, and `allocations_published` events to open browser sessions.
- **Asset Optimization:** Hostel photos resized to `900px` JPEG (~142–194 KB each, ~83% smaller) with `loading="lazy" decoding="async"`.

---

## 9. Testing Strategy (Unit, Governance, Property-Based & Benchmark)

Nestora has **51 automated tests** across 9 test files (`DATABASE_URL= DB_ENGINE=sqlite python3 manage.py test`):
1. **Unit & Portal Tests (`student/tests.py`, `admin/tests.py`, `housing/tests.py`):** Auth, 6-role RBAC, live overview API, student read-only bed map PII isolation, room changes.
2. **Module Integration Tests (`tests_m1_m2_m3.py`, `tests_m4_m5.py`, `tests_m6_engine.py`, `tests_m7_m8.py`, `tests_m9_api.py`):** Every M1–M9 workflow end-to-end.
3. **Property-Based Tests (`tests_engine.py` using `hypothesis`):** Generates randomized sets of applicants, beds, genders, and accessibility flags and proves mathematically:
   - Zero double-assigned beds, zero double-assigned students.
   - Zero hard-constraint violations.
   - Byte-for-byte identical output when re-run with the same `seed`.
   - Non-empty `assignment_explanation` on every record.
4. **Negative Governance Tests (`tests_engine.py`):** Proves publishing without approval fails at both model and API layers, published runs cannot be edited/overridden, and encrypted lifestyle answers never leak.
5. **Performance Benchmark (`benchmark_allocation.py`):** Allocates **8,000 beds × 8,000 applicants** and verifies all invariants in **~4.32 seconds**.

---

## 10. Top 25 Viva / Interview Questions & Model Answers

1. **Q: Why did you choose Django for Nestora?**
   - **A:** Django provides batteries-included security (CSRF, PBKDF2 password hashing, SQL injection protection via ORM), declarative schema migrations with PostgreSQL constraints, built-in admin, and clean separation of concerns via MVT and modular apps.
2. **Q: What is the difference between a Django project and a Django app?**
   - **A:** A project (`nestora`) is the overall configuration (settings, root URLs, database, WSGI/Celery). An app (`housing`, `student`, `admin`) is a cohesive functional module plugged into `INSTALLED_APPS`.
3. **Q: Why is `admin` app configured with `label='admin_portal'`?**
   - **A:** Django already has a built-in app labeled `admin` (`django.contrib.admin`). Giving our custom warden app `label = 'admin_portal'` prevents an `ImproperlyConfigured` duplicate app-label conflict.
4. **Q: How do you prevent two students from being assigned the same bed?**
   - **A:** At two layers: (1) the allocation engine tracks assigned beds in memory and executes inside `transaction.atomic()`, and (2) PostgreSQL enforces `UniqueConstraint(fields=['run', 'bed'], name='unique_bed_per_draft')` at the database level.
5. **Q: Why did you change `Application.student` from `OneToOneField` to `ForeignKey`?**
   - **A:** A student lives on campus for multiple academic years/cycles. `ForeignKey` + `UniqueConstraint(fields=['student', 'cycle'])` allows multi-cycle history while still preventing duplicate applications in the same cycle.
6. **Q: Why is `Bed.is_accessible` a separate boolean instead of a choice inside `Bed.status`?**
   - **A:** Because accessibility is a permanent physical property of the bed, whereas `status` (`available`/`occupied`/`reserved`/`maintenance`) changes over time. Mixing them would lose accessibility metadata whenever a bed becomes occupied.
7. **Q: How does your allocation engine guarantee reproducibility?**
   - **A:** Every `AllocationRun` stores a `reproducibility_seed`. The engine sorts applicants and beds deterministically by ID and uses a local `random.Random(seed)` instance for tie-breaking — never global `random` — so re-running with the same seed and dataset produces byte-for-byte identical assignments.
8. **Q: Why use Celery + Redis instead of running allocation inside the Django HTTP request?**
   - **A:** Allocating thousands of students takes several seconds and would block WSGI web workers or time out HTTP requests. Celery offloads the run to a background worker via Redis while the UI polls `/admin-workspace/api/runs/<id>/progress/`.
9. **Q: How are roommate lifestyle answers protected at rest?**
   - **A:** Using a custom Django field (`EncryptedTextField` in `housing/fields.py`) powered by `cryptography.fernet.Fernet` and an environment key `LIFESTYLE_ENCRYPTION_KEY`. Data is encrypted in `get_prep_value()` before hitting PostgreSQL and decrypted transparently in `from_db_value()`.
10. **Q: How do you prove raw lifestyle answers never leak to other students?**
    - **A:** `compatibility.py` only computes aggregate scores (0–100) and generic theme labels, and `tests_m4_m5.py` inserts a unique secret token in Student B's profile and asserts `assertNotContains(response, secret)` on Student A's `/roommate/` response.
11. **Q: How is `AuditLog` made immutable?**
    - **A:** `AuditLog.save()` raises `ValidationError` if `self.pk` already exists, `AuditLog.delete()` raises `ValidationError`, and a custom `ImmutableQuerySet` manager blocks bulk `.update()` and `.delete()`.
12. **Q: How do you prevent publishing an unapproved allocation draft?**
    - **A:** `AllocationRun.clean()` and `save()` verify that an `AllocationApproval` record exists before allowing `status='published'`, and the publish API returns HTTP `400`/`403` without approval. Both paths are verified by negative tests.
13. **Q: How does role-based access control (RBAC) work across your 6 roles?**
    - **A:** `housing/decorators.py` defines `role_required(*allowed_roles, read_only_roles=())`. `dean` is passed in `read_only_roles` so `GET` succeeds while `POST`/`PUT`/`DELETE` return `403`. `warden` views additionally check `profile.assigned_hostel` to enforce hostel scoping.
14. **Q: What is an N+1 query problem, and how did you fix it in Nestora?**
    - **A:** Running 1 query to fetch N parent rows (e.g. 8 hostels or 24 rooms) and then 1 query inside a loop for each row (N+1 total). We fixed it using `GROUP BY` `.values(...).annotate(...)` in `admin_overview`/`reports_view`, `prefetch_related('beds')`, and sorting prefetched collections in Python instead of calling `.order_by()`.
15. **Q: What is the difference between `select_related` and `prefetch_related`?**
    - **A:** `select_related` performs a single SQL `INNER/LEFT JOIN` (for `ForeignKey` / `OneToOneField`). `prefetch_related` runs a separate `WHERE id IN (...)` query and joins in Python (for reverse `ForeignKey` / `ManyToManyField`).
16. **Q: Why does calling `.order_by()` on a prefetched queryset cause an N+1 bug?**
    - **A:** Calling any new queryset method like `.order_by()` creates a *new* unevaluated QuerySet that discards the prefetched in-memory cache and hits the database again on every loop iteration.
17. **Q: How do Django signals keep your modules synced?**
    - **A:** `housing/signals.py` listens to `post_save` and `post_delete` on `Bed` to recompute `Hostel.total_beds`, `beds_available`, and `occupancy_percent`, and clears specific data cache keys on any domain write without evicting `cached_auth_user_*`.
18. **Q: Why use `signed_cookies` for sessions and `CachedModelBackend` for auth?**
    - **A:** With a remote cloud PostgreSQL database (Neon), hitting the DB on every request for session lookup and user/profile loading adds hundreds of milliseconds. Signed cookies + in-memory user caching (`select_related('profile__student_profile')`) eliminate those round-trips.
19. **Q: How does `transaction.atomic()` protect bed reassignments and CSV imports?**
    - **A:** In a bed swap (freeing old bed, occupying new bed, updating `AllocationRecord`, creating `Override` + `AuditLog`), if any validation or DB error occurs mid-way, `transaction.atomic()` rolls back all changes so the database is never left half-updated.
20. **Q: How does automatic waiting-list promotion (M8) work?**
    - **A:** When a bed becomes vacant (`/admin-workspace/api/beds/<id>/release/`), `promote_next_waitlisted_student()` finds the highest-priority active `WaitlistEntry` compatible with the bed's gender and accessibility requirements, offers/assigns the bed atomically, sends a notification, and logs an audit entry.
21. **Q: How does real-time sync work without refreshing the browser?**
    - **A:** `python-socketio` is mounted in `wsgi.py` at `/socket.io/`. When a warden reassigns a bed or publishes a run, the backend emits `bed_updated` / `new_activity` / `allocations_published`, and connected clients update their DOM or re-fetch `/admin-workspace/api/overview/live/`.
22. **Q: What is property-based testing (`hypothesis`) and why use it on the allocation engine?**
    - **A:** Instead of hand-writing 2–3 fixed test cases, Hypothesis generates dozens of randomized edge-case datasets (varying capacities, genders, accessibility flags) and verifies that core mathematical invariants (no double-booking, zero constraint violations, seed determinism) hold for **all** of them.
23. **Q: How are PDF allocation letters generated?**
    - **A:** `student_letter_pdf_view` renders `student/allocation_letter.html` into HTML and passes it to **WeasyPrint** (with `libpango`/`libcairo` installed in `Dockerfile`) to stream a downloadable PDF, while keeping a clean fallback when native libraries aren't installed locally.
24. **Q: How does Docker Compose run Nestora in production?**
    - **A:** `docker-compose.yml` orchestrates 4 containers: `db` (`postgres:16-alpine`), `redis` (`redis:7-alpine`), `web` (Gunicorn serving Django WSGI + WeasyPrint libs), and `celery_worker` processing async allocation runs.
25. **Q: What happens if `DATABASE_URL` is not set?**
    - **A:** `settings.py` checks `DB_ENGINE` and `DATABASE_URL`; if neither is set, it gracefully falls back to local `db.sqlite3` so developers and CI/test suites can run with zero external database setup.
