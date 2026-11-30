# Nestora — University Student Housing & Allocation System (P03 Track P)

<p align="center">
  <img src="frontend/static/logo.svg" alt="Nestora Logo" width="88" height="88">
</p>

<p align="center">
  <strong>A university-grade student housing management, privacy-preserving roommate compatibility matching, and deterministic quota allocation platform built on Django + PostgreSQL + Celery + Redis.</strong>
</p>

<p align="center">
  <a href="#key-features"><img src="https://img.shields.io/badge/Django-5.x-092E20?style=for-the-badge&logo=django&logoColor=white" alt="Django"></a>
  <a href="#key-features"><img src="https://img.shields.io/badge/Python-3.12%2B-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python"></a>
  <a href="#database-configuration"><img src="https://img.shields.io/badge/PostgreSQL-16-4169E1?style=for-the-badge&logo=postgresql&logoColor=white" alt="PostgreSQL"></a>
  <a href="#key-features"><img src="https://img.shields.io/badge/Celery%20%2B%20Redis-Async%20Engine-DC382D?style=for-the-badge&logo=redis&logoColor=white" alt="Celery + Redis"></a>
  <a href="#live-synchronization--socketio"><img src="https://img.shields.io/badge/Real--Time-Socket.IO-010101?style=for-the-badge&logo=socketdotio&logoColor=white" alt="Socket.IO"></a>
  <a href="#testing-benchmark--quality-assurance"><img src="https://img.shields.io/badge/Tests-50%20Passing-174c3c?style=for-the-badge" alt="Tests Passing"></a>
</p>

---

## Table of Contents

- [Overview](#overview)
- [Key Features (Modules M1–M9)](#key-features-modules-m1m9)
- [System Architecture](#system-architecture)
- [User Roles & 6-Role Access Control](#user-roles--6-role-access-control)
- [P03 REST API v1](#p03-rest-api-v1)
- [Live Synchronization & Socket.IO](#live-synchronization--socketio)
- [Design System & Theme Engine](#design-system--theme-engine)
- [Quick Start Guide](#quick-start-guide)
- [Docker Compose Deployment](#docker-compose-deployment)
- [Database Configuration](#database-configuration)
- [Testing, Benchmark & Quality Assurance](#testing-benchmark--quality-assurance)
- [Directory Structure](#directory-structure)
- [Governance & Documentation](#governance--documentation)
- [License](#license)

---

## Overview

**Nestora** implements the **P03 – Hostel Allocation & Roommate Matching (Track P: Django + PostgreSQL)** specification. It replaces manual forms and spreadsheet rosters with an auditable, deterministic, and privacy-by-design residential housing platform:

1. **Hierarchical Inventory & Bulk Import (M1):** Manage `Hostel → Block → Room → Bed` hierarchies with separate accessibility attributes (`is_accessible`) and atomic CSV bulk imports with row-level error reporting.
2. **Multi-Cycle Configuration & Document Verification (M2):** Configure intake cycles with open/close windows, quota percentages, priority weights, and staff document verification queues.
3. **Rule-Based Eligibility Engine (M3):** Automatically evaluate enrolment status, fee category, programme conditions, document verification, and cycle windows with structured `eligibility_reasons`.
4. **Encrypted Roommate Profiling & Consent Deletion (M4–M5):** Store student lifestyle answers encrypted at rest (Fernet `LIFESTYLE_ENCRYPTION_KEY`), compute 0–100 pairwise compatibility scores without ever exposing raw answers to other students, and support one-click consent withdrawal & permanent deletion.
5. **Deterministic Seeded Allocation Engine on Celery (M6):** Run reproducible (`random.Random(seed)`), zero-hard-constraint-violation allocations asynchronously on Celery + Redis with live progress tracking and per-student `assignment_explanation`.
6. **Drag-to-Reassign Bed Map, Overrides & Auto-Waitlist (M7–M8):** Visually drag assigned students onto vacant beds with mandatory override reasons, hostel-scoped warden permissions, immutable `Override`/`AuditLog` records, and automatic waiting-list promotion on bed vacancy.
7. **Approval-Gated Publication, WeasyPrint PDFs & REST API v1 (M9):** Enforce formal `AllocationApproval` before publication, stream official PDF allocation letters via WeasyPrint, dispatch multi-channel notifications (In-App/Email/SMS), and expose `/api/v1/` endpoints (including P04 occupancy integration).

---

## Key Features (Modules M1–M9)

### Student Portal
- **Unified Main Page (`Find a Hostel` — `/hostels/`):** Combines the active intake cycle hero, application deadline, 5-stage application progress tracker, 4 summary KPIs, and interactive campus hostel discovery with live bed availability.
- **Privacy-Preserving Roommate Matching (`/roommate/`):** Encrypted lifestyle questionnaire; once completed, displays the student's saved questions and answers with per-question **Edit** buttons (pre-filled) and **Withdraw consent & delete data**. Other students only see compatibility scores and high-level themes.
- **6-Step Housing Application Wizard (`/application/`):** Enforces open cycle window (`window_open <= now <= window_close`), roommate quiz prerequisite, ranked hostel & room-type preferences, accessibility flag, preferred roommate, and supporting document upload.
- **Allocation Status & WeasyPrint PDF Letters (`/status/`, `/status/letter/pdf/`):** Track allocation progress, view HTML letters, download official WeasyPrint PDFs, and submit post-allocation room/seater change requests (`/hostel-change/`).
- **Read-Only Campus Bed Map on Profile (`/profile/`):** View campus floor plans and live bed statuses (`Available`, `Occupied`, `Reserved`, `Accessible`, plus `Your Assigned Bed` highlight) with strict PII isolation (other students' identities are never exposed).

### Warden & Administrative Workspace (`/admin-workspace/`)
- **Executive Operations Dashboard:** Live campus occupancy KPIs, quota distribution, exception counts, and activity feed.
- **Inventory CRUD & CSV Bulk Import (`/admin-workspace/inventory/manage/`):** Full CRUD for Hostels, Blocks, Rooms, and Beds plus atomic `bulk_create()` CSV import.
- **Cycles & Eligibility Rules (`/admin-workspace/cycles/`):** Configure application windows, quotas, and structured eligibility rules.
- **Document Verification Queue (`/admin-workspace/documents/`):** Approve or reject uploaded student documents with recorded reasons.
- **Interactive Drag-to-Reassign Bed Map (`/admin-workspace/inventory/`):** Spatial floor-by-floor bed grid with HTML5 drag-and-drop reassignment, mandatory override reason modal, hard-constraint validation, and Socket.IO live sync.
- **Async Allocation Runs & Draft Review (`/admin-workspace/runs/`, `/admin-workspace/draft/`):** Dispatch deterministic Celery runs with seed locks, live progress polling, exception triage, approval-gated publishing, and immutable audit trails (`/admin-workspace/audit/`).

---

## System Architecture

```text
                                 [ Client Browser ]
                                         │
                   ┌─────────────────────┴─────────────────────┐
                   ▼                                           ▼
        [ HTTP / P03 REST API v1 ]                    [ WebSocket Engine ]
          (Django WSGI / Gunicorn)                     (python-socketio)
                   │                                           │
       ┌───────────┴───────────┐                               │
       ▼                       ▼                               ▼
 [ Student App ]        [ Admin Portal ]             [ Real-Time Events ]
 (Hostels, Quiz,        (M1-M9 Consoles,             (Live Bed Map Sync,
  Wizard, Profile)       Bed Map, Runs)               Toast Notifications)
       │                       │                               │
       └───────────┬───────────┘                               │
                   ▼                                           │
         [ Housing Domain Core & Services ] ◄──────────────────┘
         (Models, RBAC, Eligibility, Compatibility,
          Deterministic Engine, Waitlist, Notifications)
                   │                           │
                   ▼                           ▼
      [ PostgreSQL 16 / SQLite3 ]     [ Celery Worker + Redis ]
      (Fernet Encrypted Columns,      (Async 8,000-Bed Allocation
       Unique Constraints, Audit)      & Progress Reporting)
```

---

## User Roles & 6-Role Access Control

Nestora enforces a **6-role RBAC matrix** in `backend/housing/decorators.py` across both HTML views and `/api/v1/` endpoints:

| Role | Code | Username | Password | Scope & Permissions |
| :--- | :--- | :--- | :--- | :--- |
| **Student** | `student` | `student` *(or `STU-204810`)* | `student123` | Student portal only (`/hostels/`, `/roommate/`, `/application/`, `/status/`, `/profile/`). Blocked (`403`) from admin workspace. |
| **Chief Warden** | `chief_warden` | `admin` | `admin123` | Campus-wide draft review, cross-hostel overrides, approval-gated publication, runs, audit logs, and reports. |
| **Hostel Warden** | `warden` | `warden` | `warden123` | Scoped strictly to their `assigned_hostel` (e.g. Boys Hostel 1) for bed map overrides, draft review, and publication. |
| **Hostel Admin** | `hostel_admin` | `hostel_admin` | `hostel123` | Inventory CRUD (Hostels/Blocks/Rooms/Beds), CSV bulk import, cycle configuration, and document verification queue. |
| **Dean** | `dean` | `dean` | `dean123` | **Read-only** access to executive overview, reports/analytics, audit logs, and read-only `/api/v1/` views. Mutating requests return `403`. |
| **System Admin** | `sys_admin` | `sys_admin` | `sysadmin123` | Full platform administration, all modules, and Django Admin (`/django-admin/`). |

All 6 demo accounts are available as **1-click quick-fill pills** on `/login/`.

---

## P03 REST API v1

Mounted under `/api/v1/` (`backend/housing/api_urls.py`):

| Method | Endpoint | Purpose |
| :--- | :--- | :--- |
| `GET` / `POST` | `/api/v1/inventory/hostels/` | List / create hostels |
| `GET` / `POST` | `/api/v1/inventory/blocks/` | List / create blocks |
| `GET` / `POST` | `/api/v1/inventory/rooms/` | List / create rooms |
| `GET` / `POST` | `/api/v1/inventory/beds/` | List / create beds |
| `GET` | `/api/v1/inventory/occupancy/` | Real-time occupancy summary (P04 integration) |
| `GET` / `POST` | `/api/v1/cycles/<cycle_id>/applications/` | List / submit cycle applications |
| `POST` | `/api/v1/cycles/<cycle_id>/allocate/` | Trigger deterministic allocation run |
| `GET` | `/api/v1/drafts/<run_id>/` | Inspect draft run & assignment explanations |
| `POST` | `/api/v1/drafts/<run_id>/override/` | Execute audited manual override (requires reason) |
| `POST` | `/api/v1/drafts/<run_id>/publish/` | Approval-gated publication (fails without approval) |
| `GET` | `/api/v1/waitlist/` | Inspect active waiting-list queue |

---

## Live Synchronization & Socket.IO

- **Real-Time Bed Map Sync:** Bed reassignments and vacancy promotions broadcast immediately across active sessions via `python-socketio`.
- **Global Toast Broadcaster:** Students and staff receive instant notifications for allocation publications, document decisions, and waitlist promotions.
- **Activity Stream:** Live audit feed updates across administrative workspaces.

---

## Design System & Theme Engine

- **Unified Design Layer (`frontend/static/css/design-system.css`):** `Plus Jakarta Sans`, `Inter`, and `JetBrains Mono` with `tabular-nums`, custom motion curves (`--ease-out`, `--ease-in-out`), tactile `:active` feedback, `@media (hover: hover)` gating, and `prefers-reduced-motion` support.
- **Editorial Split-Screen Login (`frontend/templates/housing/login.html`):** Architectural hero paired with a clean sign-in panel and 6-role demo switcher.
- **Light & Dark Mode:** Instant `localStorage`-persisted theme switching without Flash of Unstyled Content (FOUC).

---

## Quick Start Guide

### 1. Prerequisites
- Python 3.12+ (tested through Python 3.14)
- PostgreSQL 16 (or local SQLite for zero-config development)
- Redis 7 (optional locally; Celery runs eagerly in development when `CELERY_TASK_ALWAYS_EAGER=true`)

### 2. Installation & Setup

```bash
git clone https://github.com/Harry-shetty/HostelManagementApplication.git
cd HostelManagementApplication
pip install -r requirements.txt
```

### 3. Migrate & Seed Demo Data

```bash
python3 manage.py migrate
python3 manage.py seed_data
```

### 4. Run Development Server

```bash
python3 manage.py runserver 8000
```

- **Sign In (6-role demo pills):** http://127.0.0.1:8000/login/
- **Student Portal (Find a Hostel):** http://127.0.0.1:8000/hostels/
- **Warden Admin Workspace:** http://127.0.0.1:8000/admin-workspace/
- **Django Admin Site:** http://127.0.0.1:8000/django-admin/

---

## Docker Compose Deployment

Launch the complete production-style stack (`postgres:16-alpine`, `redis:7-alpine`, `web` with Gunicorn + WeasyPrint system libraries, and `celery_worker`):

```bash
docker compose up --build
```

---

## Database Configuration

Nestora supports PostgreSQL (Neon / local / Docker) via `.env` and automatically falls back to SQLite (`db.sqlite3`) when `DATABASE_URL` is unset:

```env
DATABASE_URL=postgresql://user:password@host:5432/nestora?sslmode=require
LIFESTYLE_ENCRYPTION_KEY=<fernet-base64-key>
CELERY_BROKER_URL=redis://localhost:6379/0
CELERY_RESULT_BACKEND=redis://localhost:6379/0
```

---

## Testing, Benchmark & Quality Assurance

Nestora includes **50 automated tests** covering unit tests, M1–M9 integration tests, **Hypothesis property-based invariants**, negative governance tests, PII/encryption isolation tests, and an end-to-end lifecycle test:

```bash
# Run full test suite (fast SQLite mode)
DATABASE_URL= DB_ENGINE=sqlite POSTGRES_DB= DB_NAME= python3 manage.py test

# Run Hypothesis property-based & governance suite
DATABASE_URL= DB_ENGINE=sqlite POSTGRES_DB= DB_NAME= python3 manage.py test housing.tests_engine

# Run the 8,000-bed x 8,000-applicant performance benchmark (verified at ~4.32s)
python3 manage.py benchmark_allocation --beds 8000 --applicants 8000
```

---

## Directory Structure

```text
Django_project/
├── manage.py                              # Root Django CLI entrypoint (adds backend/ to sys.path)
├── requirements.txt                       # Python dependencies (Django, Celery, Redis, WeasyPrint, Hypothesis, Cryptography)
├── Dockerfile                             # Production container image (Python 3.12 + libpango/libcairo)
├── docker-compose.yml                     # PostgreSQL 16 + Redis 7 + Gunicorn Web + Celery Worker
├── README.md                              # Project documentation
├── docs/
│   ├── POLICY_TO_RULE_MAPPING.md          # Policy-to-rule & constraint traceability matrix
│   └── PHASE_IMPLEMENTATION_SUMMARY.md    # Detailed Phase 1–8 code change summary
│
├── backend/
│   ├── nestora/                           # Project config (settings.py, urls.py, celery.py, wsgi.py, asgi.py)
│   ├── student/                           # Student portal (views.py, urls.py, tests.py)
│   ├── admin/                             # Warden & admin workspace (views.py, inventory_cycle_views.py, urls.py, tests.py)
│   └── housing/                           # Core domain & services
│       ├── models.py                      # Hostel, Block, Room, Bed, Application, AllocationRun, Override, AuditLog
│       ├── fields.py                      # Fernet EncryptedTextField / EncryptedCharField
│       ├── decorators.py                  # 6-role RBAC guards
│       ├── api_urls.py / api_views.py     # P03 REST API v1 endpoints
│       ├── tasks.py                       # Celery async allocation tasks
│       ├── sockets.py                     # Socket.IO real-time broadcaster
│       ├── services/
│       │   ├── eligibility.py             # M3 rule-based eligibility evaluator
│       │   ├── compatibility.py           # M5 pairwise compatibility scoring engine
│       │   ├── allocation_engine.py       # M6 deterministic seeded allocation engine
│       │   ├── waitlist.py                # M8 automatic waiting-list promotion
│       │   └── notifications.py           # M9 multi-channel notification dispatcher
│       ├── management/commands/
│       │   ├── seed_data.py               # 6-role + campus inventory seeder
│       │   └── benchmark_allocation.py    # 8,000-bed performance benchmark
│       └── tests_*.py                     # M1–M9, Hypothesis property-based & governance test suites
│
└── frontend/
    ├── templates/
    │   ├── base.html                      # Global shell, navigation & theme engine
    │   ├── housing/                       # Split-screen login, signup, 403 access denied
    │   ├── student/                       # hostels, roommate, application, status, allocation_letter, hostel_change, profile
    │   └── admin_panel/                   # admin_overview, bedmap, inventory_manage, cycles, document_queue, draft_review, runs, reports, audit
    └── static/
        ├── css/style.css                  # Base layout & component styles
        ├── css/design-system.css          # Unified typography, motion & Operate-mode craft layer
        └── js/main.js                     # Theme engine, modals, drawers & Socket.IO client
```

---

## Governance & Documentation

- **[Policy-to-Rule Mapping Specification](docs/POLICY_TO_RULE_MAPPING.md):** Traceability matrix linking institutional policies to `EligibilityRule` types, hard/soft constraints, governance guardrails, and automated tests.
- **[Phase-by-Phase Implementation Summary](docs/PHASE_IMPLEMENTATION_SUMMARY.md):** Complete breakdown of Phases 1–8 across all 55 changed files.

---

## License

Developed for university academic evaluation and hostel administration governance. All rights reserved.
