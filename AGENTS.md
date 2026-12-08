# Nestora - Student Housing & Allocation System

Modular Django web application for university student housing management, roommate matching, and allocation governance with dedicated role separation.

## Development Server

Start the Django development server:

```bash
python3 manage.py runserver 8000
```

- Login: `http://127.0.0.1:8000/login/`
- Student Portal: `http://127.0.0.1:8000/`
- Warden Admin Workspace: `http://127.0.0.1:8000/admin-workspace/`
- Django Admin: `http://127.0.0.1:8000/django-admin/`
- Real-Time Live Sync: Socket.IO enabled at `/socket.io/`

## Project Structure

```text
Nestora/
??? manage.py
??? nestora/                 # Django and Celery configuration
??? housing/                 # Models, migrations, allocation, authentication, API
?   ??? templates/housing/
??? student/                 # Student portal
?   ??? templates/student/
??? admin_portal/            # Warden and admin workspace
?   ??? templates/admin_panel/
??? templates/               # Shared base template
??? static/                  # Shared styles, scripts, and images
```

## User Roles & Credentials

- **Student Account:**
  - Username: `student` (or `STU-204810`)
  - Password: `student123`
  - Access: Student portal only (`/`, `/hostels/`, `/roommate/`, `/application/`, `/status/`).
  - Restricted from admin routes (displays 403 Access Denied).

- **Warden Administrator:**
  - Username: `admin`
  - Password: `admin123`
  - Access: Full Warden Admin workspace (`/admin-workspace/`, `/inventory/`, `/draft/`, `/runs/`) & Django Admin (`/django-admin/`).

## Database & Testing

```bash
# Seed initial demo data (PostgreSQL / SQLite)
python3 manage.py seed_data

# Run tests across all apps
python3 manage.py test
```
