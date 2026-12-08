from django.test import TestCase, Client, override_settings
from django.urls import reverse
from django.contrib.auth.models import User
from housing.models import Hostel, Student, Application, AllocationRun, AllocationRecord, UserProfile

class AuthenticationAndRoleSeparationTests(TestCase):
    def setUp(self):
        self.client = Client()

        # Create Hostel
        self.hostel = Hostel.objects.create(
            name='Cedar House',
            slug='cedar-house',
            location='North Campus',
            price_per_semester=1850,
            beds_available=18,
            total_beds=60,
            image_url='https://example.com/cedar.jpg',
            tags=['Wi-Fi', 'Study rooms']
        )

        # Create Student model
        self.student_obj = Student.objects.create(
            name='Amara Mensah',
            student_id='STU-204810',
            email='amara.m@campus.edu',
            programme='Computer Science',
            year='Year 2'
        )

        self.app = Application.objects.create(
            application_id='NST-25-10482',
            student=self.student_obj,
            status='under_review'
        )

        # Create Student User Account
        self.student_user = User.objects.create_user(
            username='student',
            password='student123',
            email='amara.m@campus.edu'
        )
        UserProfile.objects.create(
            user=self.student_user,
            role='student',
            student_profile=self.student_obj,
            title='Computer Science · Year 2'
        )

        # Create Admin / Warden User Account
        self.admin_user = User.objects.create_superuser(
            username='admin',
            password='admin123',
            email='admin@campus.edu',
            first_name='Dr. Sarah',
            last_name='Moore'
        )
        UserProfile.objects.create(
            user=self.admin_user,
            role='admin',
            title='Head Warden'
        )

        # Create Allocation Run & Record
        self.run = AllocationRun.objects.create(
            run_id='AR-2025-04',
            title='Main allocation',
            status='draft'
        )
        self.record = AllocationRecord.objects.create(
            run=self.run,
            student=self.student_obj,
            assigned_bed_label='Cedar · C-214A',
            status='exception'
        )

    def test_unauthenticated_access_redirects_to_login(self):
        # Protected student portal
        res = self.client.get(reverse('overview'))
        self.assertEqual(res.status_code, 302)
        self.assertIn(reverse('login'), res.url)

        # Protected admin workspace
        res_admin = self.client.get(reverse('admin-overview'))
        self.assertEqual(res_admin.status_code, 302)
        self.assertIn(reverse('login'), res_admin.url)

    def test_login_flow(self):
        # GET login page
        res = self.client.get(reverse('login'))
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'Sign in to Nestora')

        # Invalid credentials
        res_fail = self.client.post(reverse('login'), {'username': 'student', 'password': 'wrongpassword'})
        self.assertEqual(res_fail.status_code, 200)
        self.assertContains(res_fail, 'Invalid credentials')

        # Successful student login
        res_success = self.client.post(reverse('login'), {'username': 'student', 'password': 'student123'}, follow=True)
        self.assertEqual(res_success.status_code, 200)
        self.assertContains(res_success, 'Student housing')

    def test_student_role_permissions(self):
        self.client.login(username='student', password='student123')

        # Allowed student routes
        self.assertEqual(self.client.get(reverse('overview')).status_code, 200)
        self.assertEqual(self.client.get(reverse('hostels')).status_code, 200)
        self.assertEqual(self.client.get(reverse('roommate')).status_code, 200)
        self.assertEqual(self.client.get(reverse('application')).status_code, 200)
        self.assertEqual(self.client.get(reverse('status')).status_code, 200)

        # Restricted admin routes -> 403 Forbidden
        res_admin_ov = self.client.get(reverse('admin-overview'))
        self.assertEqual(res_admin_ov.status_code, 403)
        self.assertContains(res_admin_ov, 'Administrator Access Required', status_code=403)

        self.assertEqual(self.client.get(reverse('bedmap')).status_code, 403)
        self.assertEqual(self.client.get(reverse('draft')).status_code, 403)
        self.assertEqual(self.client.get(reverse('runs')).status_code, 403)

    @override_settings(DEMO_QUICK_LOGIN=True)
    def test_demo_quick_login_uses_seeded_roles(self):
        warden = User.objects.create_user(username='warden', password='warden123', is_staff=True)
        UserProfile.objects.create(user=warden, role='warden', assigned_hostel=self.hostel)
        login_url = reverse('login')
        page = self.client.get(login_url)
        self.assertContains(page, 'name="demo_account"', count=3)
        self.assertNotContains(page, 'warden123')
        self.assertEqual(self.client.post(login_url, {'demo_account': 'dean'}).status_code, 404)

        for username, destination, forbidden in (
            ('admin', 'admin-overview', 'student-profile'),
            ('warden', 'admin-overview', 'inventory-manage'),
            ('student', 'hostels', 'admin-overview'),
        ):
            with self.subTest(username=username):
                client = Client()
                response = client.post(login_url, {'demo_account': username})
                self.assertRedirects(response, reverse(destination), fetch_redirect_response=False)
                self.assertEqual(str(client.session['_auth_user_id']), str(User.objects.get(username=username).pk))
                self.assertEqual(client.get(reverse(forbidden)).status_code, 403)

    @override_settings(DEMO_QUICK_LOGIN=False)
    def test_demo_quick_login_requires_opt_in(self):
        login_url = reverse('login')
        self.assertNotContains(self.client.get(login_url), 'name="demo_account"')
        self.assertEqual(self.client.post(login_url, {'demo_account': 'admin'}).status_code, 404)

    def test_admin_role_permissions(self):
        self.client.login(username='admin', password='admin123')

        # Allowed admin routes
        self.assertEqual(self.client.get(reverse('admin-overview')).status_code, 200)
        self.assertEqual(self.client.get(reverse('bedmap')).status_code, 200)
        self.assertEqual(self.client.get(reverse('draft')).status_code, 200)
        self.assertEqual(self.client.get(reverse('runs')).status_code, 200)

        self.assertEqual(self.client.get(reverse('overview')).status_code, 403)

    def test_logout_flow(self):
        self.client.login(username='student', password='student123')
        res = self.client.get(reverse('logout'))
        self.assertEqual(res.status_code, 302)
        self.assertIn(reverse('login'), res.url)

        # Verify logged out
        res_after = self.client.get(reverse('overview'))
        self.assertEqual(res_after.status_code, 302)

    def test_unique_bed_per_draft_constraint(self):
        from django.db import IntegrityError
        from housing.models import Block, Room, Bed
        block = Block.objects.create(hostel=self.hostel, name='North Block', code='NB-1')
        room = Room.objects.create(hostel=self.hostel, block=block, room_number='C-101', floor_number=1, capacity=2)
        bed = Bed.objects.create(room=room, bed_letter='A', status='available', is_accessible=True)
        student2 = Student.objects.create(
            name='Test Student 2',
            student_id='STU-999999'
        )
        run = AllocationRun.objects.create(run_id='AR-TEST-01', title='Constraint Test')
        AllocationRecord.objects.create(
            run=run,
            student=self.student_obj,
            bed=bed,
        )
        # UniqueConstraint prevents double-assignment of the same bed within a draft
        with self.assertRaises(IntegrityError):
            AllocationRecord.objects.create(
                run=run,
                student=student2,
                bed=bed,
            )

    def test_unique_student_per_draft_constraint(self):
        from django.db import IntegrityError
        from housing.models import Room, Bed
        room = Room.objects.create(hostel=self.hostel, room_number='C-102', floor_number=1)
        bed1 = Bed.objects.create(room=room, bed_letter='A')
        bed2 = Bed.objects.create(room=room, bed_letter='B')
        run = AllocationRun.objects.create(run_id='AR-TEST-02', title='Student Uniqueness Test')
        AllocationRecord.objects.create(run=run, student=self.student_obj, bed=bed1)
        # UniqueConstraint prevents assigning two beds to the same student within a draft
        with self.assertRaises(IntegrityError):
            AllocationRecord.objects.create(run=run, student=self.student_obj, bed=bed2)

    def test_unique_student_per_cycle_and_multi_cycle(self):
        from django.db import IntegrityError
        from django.utils import timezone
        from datetime import timedelta
        from housing.models import AllocationCycle
        now = timezone.now()
        c1 = AllocationCycle.objects.create(cycle_id='CYC-T1', title='Cycle 1', window_open=now, window_close=now + timedelta(days=10))
        c2 = AllocationCycle.objects.create(cycle_id='CYC-T2', title='Cycle 2', window_open=now, window_close=now + timedelta(days=20))
        Application.objects.create(application_id='APP-C1', student=self.student_obj, cycle=c1)
        # Student can apply in a second cycle
        app2 = Application.objects.create(application_id='APP-C2', student=self.student_obj, cycle=c2)
        self.assertEqual(app2.cycle, c2)
        # Duplicate application in the same cycle is blocked at DB level
        with self.assertRaises(IntegrityError):
            Application.objects.create(application_id='APP-C1-DUP', student=self.student_obj, cycle=c1)

    def test_governance_cannot_publish_without_approval_and_immutability(self):
        from django.core.exceptions import ValidationError
        from housing.models import AllocationApproval, Override, AuditLog
        run = AllocationRun.objects.create(run_id='AR-GOV-01', title='Gov Test', status='draft')
        rec = AllocationRecord.objects.create(run=run, student=self.student_obj, assigned_bed_label='Cedar · C-214A')

        # Negative test: publishing without AllocationApproval MUST fail
        run.status = 'published'
        with self.assertRaises(ValidationError):
            run.save()

        # Reload draft, create approval, then publish succeeds
        run.refresh_from_db()
        AllocationApproval.objects.create(run=run, approved_by='Chief Warden', approver_role='Chief Warden', is_published=True)
        run.status = 'published'
        run.save()

        # Immutability: published run and its records cannot be edited or deleted
        run.title = 'Tampered Title'
        with self.assertRaises(ValidationError):
            run.save()
        with self.assertRaises(ValidationError):
            run.delete()

        rec.assigned_bed_label = 'Tampered Bed'
        with self.assertRaises(ValidationError):
            rec.save()
        with self.assertRaises(ValidationError):
            rec.delete()

        # Override requires non-empty reason and cannot target a published run
        with self.assertRaises(ValidationError):
            Override.objects.create(assignment=rec, reason='   ')
        with self.assertRaises(ValidationError):
            Override.objects.create(assignment=rec, reason='Valid reason on published run')

        # AuditLog immutability: cannot update or delete
        log = AuditLog.objects.create(action='Test audit event', actor='System', entity_type='AllocationRun', entity_id='AR-GOV-01')
        log.action = 'Tampered'
        with self.assertRaises(ValidationError):
            log.save()
        with self.assertRaises(ValidationError):
            log.delete()

    def test_six_role_rbac_dean_read_only(self):
        dean_user = User.objects.create_user(username='dean_test', password='dean123', is_staff=True)
        UserProfile.objects.create(user=dean_user, role='dean', title='Dean of Student Welfare')
        self.client.login(username='dean_test', password='dean123')

        # Dean can read analytics/admin overview
        self.assertEqual(self.client.get(reverse('reports')).status_code, 200)
        # Dean is forbidden from mutating POST endpoints
        self.assertEqual(self.client.post(reverse('create-run'), {'title': 'Blocked'}).status_code, 403)

    def test_socketio_broadcasting(self):
        from housing.sockets import sio, broadcast_bed_update, broadcast_allocation_override, broadcast_notification
        self.assertIsNotNone(sio)
        # Verify broadcasting helpers execute without exceptions
        broadcast_bed_update(bed_label="Cedar House · C-101A", status="occupied", student_name="Test Student")
        broadcast_allocation_override(student_name="Test Student", new_bed="Cedar House · C-102B")
        broadcast_notification(title="Test", message="Real-time test message", level="info")

    def test_socketio_wsgi_endpoint(self):
        import io
        from nestora.wsgi import application
        environ = {
            'REQUEST_METHOD': 'GET',
            'PATH_INFO': '/socket.io/',
            'QUERY_STRING': 'EIO=4&transport=polling',
            'SERVER_NAME': 'localhost',
            'SERVER_PORT': '8000',
            'wsgi.version': (1, 0),
            'wsgi.url_scheme': 'http',
            'wsgi.input': io.BytesIO(b''),
            'wsgi.errors': io.StringIO(),
            'wsgi.multithread': True,
            'wsgi.multiprocess': False,
            'wsgi.run_once': False,
        }
        status_headers = []
        def start_response(status, headers):
            status_headers.append((status, headers))
        response = application(environ, start_response)
        self.assertTrue(len(status_headers) > 0)
        self.assertTrue(status_headers[0][0].startswith('200'))
        content = b''.join(response)
        self.assertIn(b'"sid":', content)
