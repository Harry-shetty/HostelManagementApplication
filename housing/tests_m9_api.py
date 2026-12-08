from datetime import timedelta
from django.core import mail
from django.test import TestCase, Client, override_settings
from django.urls import reverse
from django.utils import timezone
from django.contrib.auth.models import User

from housing.models import (
    Hostel, Block, Room, Bed, Student, UserProfile,
    AllocationCycle, Application, ApplicationPreference,
    AllocationRun, AllocationRecord, WaitlistEntry, Notification
)
from housing.services.notifications import notify_event


class Phase6M9AndRestApiTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.now = timezone.now()

        self.chief = User.objects.create_superuser('chief_api', 'chief@u.edu', 'pass123')
        UserProfile.objects.create(user=self.chief, role='chief_warden')

        self.dean = User.objects.create_user('dean_api', 'dean@u.edu', 'pass123', is_staff=True)
        UserProfile.objects.create(user=self.dean, role='dean', title='Dean of Student Welfare')

        self.student = Student.objects.create(
            name='API Student', student_id='STU-800001', email='stu800@u.edu',
            phone='+44 7700 900800', eligibility_status='Verified'
        )
        self.stu_user = User.objects.create_user('stu_api', 'stu800@u.edu', 'pass123')
        UserProfile.objects.create(user=self.stu_user, role='student', student_profile=self.student)

        self.hostel = Hostel.objects.create(
            name='API Hostel 1', slug='api-hostel-1', location='North', image_url='https://example.com/h.jpg'
        )
        self.block = Block.objects.create(hostel=self.hostel, name='Block A', code='AH1-A', gender_policy='coed')
        self.room = Room.objects.create(hostel=self.hostel, block=self.block, room_number='A-101', floor_number=1, room_type='Twin', capacity=2)
        self.bed1 = Bed.objects.create(room=self.room, bed_letter='A', status='available')
        self.bed2 = Bed.objects.create(room=self.room, bed_letter='B', status='available')

        self.cycle = AllocationCycle.objects.create(
            cycle_id='CYC-API-01', title='API Cycle',
            window_open=self.now - timedelta(days=3), window_close=self.now + timedelta(days=10),
            status='open', is_active=True
        )
        self.app = Application.objects.create(
            application_id='APP-API-01', student=self.student, cycle=self.cycle, status='submitted'
        )
        ApplicationPreference.objects.create(application=self.app, hostel=self.hostel, room_type='Twin', rank=1)

    def test_m9_weasyprint_pdf_letter_download(self):
        self.client.force_login(self.chief)
        draft = self.client.post(reverse('api-v1-cycle-allocate', args=[self.cycle.cycle_id]))
        run_id = draft.json()['run_id']
        self.client.post(
            reverse('api-v1-draft-publish', args=[run_id]),
            data={'approval_notes': 'Verified constraints'}, content_type='application/json',
        )
        self.client.login(username='stu_api', password='pass123')
        res = self.client.get(reverse('student-letter-pdf'))
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res['Content-Type'], 'application/pdf')
        self.assertTrue(res.content.startswith(b'%PDF-'))

    @override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
    def test_m9_notifications_service_inapp_email_sms(self):
        res = notify_event(
            event_type='final_allocation',
            title='Room Assigned',
            message='You have been assigned to API Hostel 1 · A-101A.',
            recipient_email='stu800@u.edu',
            recipient_phone='+44 7700 900800',
            send_sms=True,
        )
        self.assertEqual(res['in_app']['status'], 'sent')
        self.assertEqual(res['email']['status'], 'sent')
        self.assertIn('sms', res)
        self.assertTrue(Notification.objects.filter(title='Room Assigned').exists())
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('Room Assigned', mail.outbox[0].subject)

    def test_p03_rest_api_full_lifecycle_and_dean_readonly(self):
        # 1. Dean has read-only access to occupancy, reports, waitlist, cycle apps; 403 on mutations
        self.client.login(username='dean_api', password='pass123')
        self.assertEqual(self.client.get(reverse('api-v1-occupancy')).status_code, 200)
        self.assertEqual(self.client.get(reverse('api-v1-waitlist')).status_code, 403)
        self.assertEqual(self.client.get(reverse('api-v1-cycle-applications', args=[self.cycle.cycle_id])).status_code, 403)
        self.assertEqual(self.client.get(reverse('reports')).status_code, 200)

        res_dean_post = self.client.post(
            reverse('api-v1-cycle-allocate', args=[self.cycle.cycle_id]),
            data={'seed': 'DEAN-BLOCKED'},
            content_type='application/json',
        )
        self.assertEqual(res_dean_post.status_code, 403)

        # 2. Chief Warden allocates cycle -> inspects draft -> overrides -> publishes with approval
        self.client.login(username='chief_api', password='pass123')
        res_alloc = self.client.post(
            reverse('api-v1-cycle-allocate', args=[self.cycle.cycle_id]),
            data={'seed': 'API-SEED-77', 'title': 'API Draft Run'},
            content_type='application/json',
        )
        self.assertEqual(res_alloc.status_code, 201)
        run_id = res_alloc.json()['run_id']
        self.assertEqual(res_alloc.json()['allocated_count'], 1)

        res_draft = self.client.get(reverse('api-v1-draft-detail', args=[run_id]))
        self.assertEqual(res_draft.status_code, 200)
        assignments = res_draft.json()['assignments']
        self.assertEqual(len(assignments), 1)
        assignment_id = assignments[0]['id']
        student_client = Client()
        student_client.force_login(self.stu_user)
        student_status_url = reverse('status') + '?fragment=1'
        self.assertContains(student_client.get(student_status_url), 'Under review')
        self.assertNotContains(student_client.get(student_status_url), 'A-101')
        self.assertEqual(student_client.get(reverse('student-letter')).status_code, 404)

        # Override to bed2
        res_ov = self.client.post(
            reverse('api-v1-draft-override', args=[run_id]),
            data={'assignment_id': assignment_id, 'new_bed_id': self.bed2.id, 'reason': 'API override test'},
            content_type='application/json',
        )
        self.assertEqual(res_ov.status_code, 200)
        self.assertIn('A-101B', res_ov.json()['assigned_bed_label'])

        # Publish without approval_notes -> 400
        res_pub_fail = self.client.post(
            reverse('api-v1-draft-publish', args=[run_id]),
            data={'approval_notes': ''},
            content_type='application/json',
        )
        self.assertEqual(res_pub_fail.status_code, 400)

        # Publish with approval_notes -> 200
        res_pub_ok = self.client.post(
            reverse('api-v1-draft-publish', args=[run_id]),
            data={'approval_notes': 'Verified all constraints for API cycle', 'approver_role': 'Chief Warden'},
            content_type='application/json',
        )
        self.assertEqual(res_pub_ok.status_code, 200)
        self.assertEqual(res_pub_ok.json()['status'], 'published')
        self.app.refresh_from_db()
        self.assertEqual(self.app.status, 'allocated')
        student_status = student_client.get(student_status_url)
        self.assertContains(student_status, 'Allocated &amp; Published')
        self.assertContains(student_status, 'API Hostel 1')
        self.assertContains(student_status, 'Bed B')
        self.assertContains(student_client.get(reverse('student-letter')), 'Room A-101 · Bed B')
