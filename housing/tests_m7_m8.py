from datetime import timedelta
from django.test import TestCase, Client
from django.urls import reverse
from django.utils import timezone
from django.contrib.auth.models import User

from housing.models import (
    Hostel, Block, Room, Bed, Student, UserProfile,
    AllocationCycle, Application, AllocationRun, AllocationRecord,
    AllocationApproval, Override, WaitlistEntry, AuditLog
)
from housing.services.waitlist import release_bed_and_promote


class Phase5ModulesM7M8Tests(TestCase):
    def setUp(self):
        self.client = Client()
        self.now = timezone.now()

        self.h1 = Hostel.objects.create(
            name='Hostel Alpha', slug='hostel-alpha', location='North', gender_policy='coed', image_url='https://example.com/a.jpg'
        )
        self.h2 = Hostel.objects.create(
            name='Hostel Beta', slug='hostel-beta', location='South', gender_policy='male', image_url='https://example.com/b.jpg'
        )
        self.b1 = Block.objects.create(hostel=self.h1, name='Alpha Block', code='HA-1', gender_policy='coed')
        self.b2 = Block.objects.create(hostel=self.h2, name='Beta Male Block', code='HB-1', gender_policy='male')

        self.r1 = Room.objects.create(hostel=self.h1, block=self.b1, room_number='A-101', floor_number=1, room_type='Single', is_accessible=True)
        self.bed_a1 = Bed.objects.create(room=self.r1, bed_letter='A', status='occupied', is_accessible=True)

        self.r2 = Room.objects.create(hostel=self.h1, block=self.b1, room_number='A-102', floor_number=1, room_type='Single', is_accessible=False)
        self.bed_a2 = Bed.objects.create(room=self.r2, bed_letter='A', status='available', is_accessible=False)

        self.r3 = Room.objects.create(hostel=self.h2, block=self.b2, room_number='B-201', floor_number=2, room_type='Twin', is_accessible=False)
        self.bed_b1 = Bed.objects.create(room=self.r3, bed_letter='A', status='available', is_accessible=False)

        self.student = Student.objects.create(name='Access Student', student_id='STU-700001', eligibility_status='Verified')
        self.bed_a1.assigned_student = self.student
        self.bed_a1.save()

        self.cycle = AllocationCycle.objects.create(
            cycle_id='CYC-M7', title='M7 Cycle',
            window_open=self.now - timedelta(days=5), window_close=self.now + timedelta(days=5),
            is_active=True
        )
        self.app = Application.objects.create(
            application_id='APP-M7-1', student=self.student, cycle=self.cycle,
            accessibility_required=True, status='submitted'
        )

        self.run = AllocationRun.objects.create(run_id='AR-M7-01', cycle=self.cycle, title='M7 Draft', status='draft')
        self.rec = AllocationRecord.objects.create(
            run=self.run, student=self.student, bed=self.bed_a1,
            assigned_bed_label='Hostel Alpha · A-101A', status='exception'
        )

        # Warden scoped ONLY to Hostel Alpha
        self.warden = User.objects.create_user('warden_a', 'wa@u.edu', 'pass123', is_staff=True)
        UserProfile.objects.create(user=self.warden, role='warden', assigned_hostel=self.h1)

        # Chief Warden (cross-hostel)
        self.chief = User.objects.create_superuser('chief_w', 'cw@u.edu', 'pass123')
        UserProfile.objects.create(user=self.chief, role='chief_warden')

    def test_m7_override_creates_override_record_enforces_scope_and_blocks_published(self):
        # 1. Warden cannot override into Hostel Beta (outside assigned_hostel) -> 403
        self.client.login(username='warden_a', password='pass123')
        res_scope = self.client.post(
            reverse('api-draft-override'),
            data={'record_id': self.rec.id, 'new_bed': 'Hostel Beta · B-201A', 'reason': 'Cross-hostel move'},
            content_type='application/json',
        )
        self.assertEqual(res_scope.status_code, 403)

        # 2. Missing mandatory reason -> 400
        res_no_reason = self.client.post(
            reverse('api-draft-override'),
            data={'record_id': self.rec.id, 'new_bed': 'Hostel Alpha · A-102A', 'reason': '   '},
            content_type='application/json',
        )
        self.assertEqual(res_no_reason.status_code, 400)

        # Accessibility is enforced for the review form as well as drag and drop.
        rejected = self.client.post(
            reverse('api-draft-override'),
            data={'record_id': self.rec.id, 'new_bed': 'Hostel Alpha · A-102A', 'reason': 'Floor swap'},
            content_type='application/json',
        )
        self.assertEqual(rejected.status_code, 400)
        self.assertIn('Accessibility', rejected.json()['error'])
        self.bed_a2.is_accessible = True
        self.bed_a2.save(update_fields=['is_accessible'])

        # Valid override inside the assigned hostel records the reason and bed change.
        res_ok = self.client.post(
            reverse('api-draft-override'),
            data={'record_id': self.rec.id, 'new_bed': 'Hostel Alpha · A-102A', 'reason': 'Approved floor swap'},
            content_type='application/json',
        )
        self.assertEqual(res_ok.status_code, 200)
        ov = Override.objects.get(assignment=self.rec)
        self.assertEqual(ov.old_bed, self.bed_a1)
        self.assertEqual(ov.new_bed, self.bed_a2)
        self.assertEqual(ov.reason, 'Approved floor swap')
        self.assertEqual(ov.overridden_by, self.warden)
        self.assertTrue(AuditLog.objects.filter(entity_type='Override', entity_id=str(ov.id)).exists())

        # 4. Published run blocks all overrides
        AllocationApproval.objects.create(run=self.run, approved_by='Chief Warden', is_published=True)
        self.run.status = 'published'
        self.run.save()
        res_pub = self.client.post(
            reverse('api-draft-override'),
            data={'record_id': self.rec.id, 'new_bed': 'Hostel Alpha · A-101A', 'reason': 'Post-publish tamper'},
            content_type='application/json',
        )
        self.assertEqual(res_pub.status_code, 400)

    def test_m7_drag_drop_reassign_validates_accessibility_constraint(self):
        self.client.login(username='chief_w', password='pass123')
        # Moving accessibility_required student to non-accessible bed A-102A -> blocked (400)!
        res = self.client.post(
            reverse('api-bedmap-reassign'),
            data={
                'student_id': self.student.student_id,
                'from_bed': 'Hostel Alpha · A-101A',
                'target_bed': 'Hostel Alpha · A-102A',
                'reason': 'Drag drop test',
                'drag_drop': True,
                'run_id': self.run.run_id,
                'constraint_checked': True,
            },
            content_type='application/json',
        )
        self.assertEqual(res.status_code, 400)
        self.assertIn('Accessibility', res.json()['error'])

    def test_m8_automatic_waitlist_promotion_on_bed_vacancy(self):
        # Two waitlisted students:
        # w1 (Tier 1, needs accessibility) vs w2 (Tier 2, standard)
        s_w1 = Student.objects.create(name='Waitlist Acc', student_id='STU-700010', eligibility_status='Verified')
        s_w2 = Student.objects.create(name='Waitlist Std', student_id='STU-700011', eligibility_status='Verified')
        Application.objects.create(application_id='APP-W1', student=s_w1, cycle=self.cycle, accessibility_required=True)
        Application.objects.create(application_id='APP-W2', student=s_w2, cycle=self.cycle, accessibility_required=False)

        e1 = WaitlistEntry.objects.create(
            student=s_w1, cycle=self.cycle, tier=1, position=1, priority_points=98,
            room_type_preference='Single room', status='active'
        )
        WaitlistEntry.objects.create(
            student=s_w2, cycle=self.cycle, tier=2, position=2, priority_points=80,
            room_type_preference='Single room', status='active'
        )

        # Vacating accessible bed_a1 MUST automatically promote Tier 1 accessible candidate e1!
        promoted = release_bed_and_promote(self.bed_a1, actor_name='Chief Warden', reason='Student withdrew')
        self.assertIsNotNone(promoted)
        self.assertEqual(promoted.id, e1.id)
        e1.refresh_from_db()
        self.assertEqual(e1.status, 'offered')
        self.assertIn('A-101A', e1.offer_bed_label)
        self.assertIsNotNone(e1.offer_expires_at)

        self.bed_a1.refresh_from_db()
        self.assertEqual(self.bed_a1.status, 'reserved')
        self.assertTrue(AuditLog.objects.filter(entity_type='WaitlistEntry', entity_id=str(e1.id)).exists())
