from datetime import timedelta
from django.test import TestCase, Client
from django.urls import reverse
from django.utils import timezone
from django.contrib.auth.models import User

from housing.models import (
    Hostel, Block, Room, Bed, Student, UserProfile,
    AllocationCycle, Application, ApplicationPreference,
    AllocationRun, AllocationRecord, WaitlistEntry, RoommateProfile
)
from housing.services.allocation_engine import run_allocation_engine


class Phase4AllocationEngineTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.now = timezone.now()

        self.admin_user = User.objects.create_superuser('admin_m6', 'admin@m6.edu', 'pass123')
        UserProfile.objects.create(user=self.admin_user, role='chief_warden')

        self.cycle = AllocationCycle.objects.create(
            cycle_id='CYC-M6',
            title='Engine Test Cycle',
            window_open=self.now - timedelta(days=5),
            window_close=self.now + timedelta(days=5),
            status='allocating',
            is_active=True,
            quota_distribution={'Continuing Students': 80, 'Special Accommodations': 20},
            priority_weights={'preference': 0.65, 'compatibility': 0.35},
        )

        self.h_male = Hostel.objects.create(
            name='North Hall', slug='north-hall', location='North', gender_policy='male', image_url='https://example.com/n.jpg'
        )
        self.h_coed = Hostel.objects.create(
            name='Willow Accessible', slug='willow-accessible', location='East', gender_policy='coed', image_url='https://example.com/w.jpg'
        )
        self.b_male = Block.objects.create(hostel=self.h_male, name='Male Block', code='NH-M', gender_policy='male')
        self.b_coed = Block.objects.create(hostel=self.h_coed, name='Coed Block', code='WA-C', gender_policy='coed')

        # 2 non-accessible beds in male block + 1 accessible bed in coed block (3 beds total)
        r_m = Room.objects.create(hostel=self.h_male, block=self.b_male, room_number='N-101', floor_number=1, room_type='Twin', capacity=2, is_accessible=False)
        self.bed_m1 = Bed.objects.create(room=r_m, bed_letter='A', is_accessible=False)
        self.bed_m2 = Bed.objects.create(room=r_m, bed_letter='B', is_accessible=False)

        r_acc = Room.objects.create(hostel=self.h_coed, block=self.b_coed, room_number='W-101', floor_number=1, room_type='Single', capacity=1, is_accessible=True)
        self.bed_acc = Bed.objects.create(room=r_acc, bed_letter='A', is_accessible=True)

        # 4 students:
        # s1: verified, requires accessibility -> MUST get bed_acc
        # s2: verified, female -> CANNOT be placed in male-only block
        # s3: verified, male -> gets bed_m1 or bed_m2
        # s4: ineligible (Pending) -> MUST NOT be assigned a bed
        self.s1 = Student.objects.create(name='Acc Student', student_id='STU-M6-01', eligibility_status='Verified')
        self.s2 = Student.objects.create(name='Female Student', student_id='STU-M6-02', eligibility_status='Verified')
        self.s3 = Student.objects.create(name='Male Student', student_id='STU-M6-03', eligibility_status='Verified')
        self.s4 = Student.objects.create(name='Ineligible Student', student_id='STU-M6-04', eligibility_status='Pending')

        RoommateProfile.objects.create(student=self.s1, consented=True)
        RoommateProfile.objects.create(student=self.s3, consented=True)

        a1 = Application.objects.create(
            application_id='APP-M6-01', student=self.s1, cycle=self.cycle,
            quota='Special Accommodations', accessibility_required=True, status='submitted'
        )
        ApplicationPreference.objects.create(application=a1, hostel=self.h_coed, room_type='Single', rank=1)

        a2 = Application.objects.create(
            application_id='APP-M6-02', student=self.s2, cycle=self.cycle,
            quota='Continuing Students', additional_notes='Gender: Female', status='submitted'
        )
        ApplicationPreference.objects.create(application=a2, hostel=self.h_male, room_type='Twin', rank=1)

        a3 = Application.objects.create(
            application_id='APP-M6-03', student=self.s3, cycle=self.cycle,
            quota='Continuing Students', additional_notes='Gender: Male', status='submitted'
        )
        ApplicationPreference.objects.create(application=a3, hostel=self.h_male, room_type='Twin', rank=1)

        Application.objects.create(
            application_id='APP-M6-04', student=self.s4, cycle=self.cycle,
            quota='Continuing Students', status='submitted'
        )

    def test_m6_hard_constraints_explanations_and_waitlist(self):
        run = AllocationRun.objects.create(run_id='AR-M6-01', cycle=self.cycle, title='Hard Constraint Run', reproducibility_seed='SEED-42')
        res = run_allocation_engine(run_id=run.run_id, cycle_id=self.cycle.cycle_id, seed='SEED-42')

        # s1 -> bed_acc, s3 -> male bed; s2 waitlisted (cannot go to male block & coed bed taken by s1); s4 ineligible
        self.assertEqual(res['allocated_count'], 2)
        self.assertEqual(res['waitlisted_count'], 1)
        self.assertEqual(res['ineligible_count'], 1)

        rec_s1 = AllocationRecord.objects.get(run=run, student=self.s1)
        self.assertEqual(rec_s1.bed, self.bed_acc)
        self.assertTrue(rec_s1.bed.is_accessible)
        self.assertTrue(len(rec_s1.assignment_explanation) > 10)

        rec_s3 = AllocationRecord.objects.get(run=run, student=self.s3)
        self.assertIn(rec_s3.bed, [self.bed_m1, self.bed_m2])
        self.assertTrue(len(rec_s3.assignment_explanation) > 10)

        # Female student s2 was NOT placed in male-only block and was waitlisted
        self.assertFalse(AllocationRecord.objects.filter(run=run, student=self.s2).exists())
        self.assertTrue(WaitlistEntry.objects.filter(student=self.s2, cycle=self.cycle, status='active').exists())

        # Ineligible student s4 was NOT assigned a bed
        self.assertFalse(AllocationRecord.objects.filter(run=run, student=self.s4).exists())

    def test_m6_reproducibility_from_stored_seed(self):
        run1 = AllocationRun.objects.create(run_id='AR-SEED-1', cycle=self.cycle, title='Seed Run 1', reproducibility_seed='DETERMINISTIC-999')
        run2 = AllocationRun.objects.create(run_id='AR-SEED-2', cycle=self.cycle, title='Seed Run 2', reproducibility_seed='DETERMINISTIC-999')

        run_allocation_engine(run_id=run1.run_id, cycle_id=self.cycle.cycle_id, seed='DETERMINISTIC-999')
        run_allocation_engine(run_id=run2.run_id, cycle_id=self.cycle.cycle_id, seed='DETERMINISTIC-999')

        pairs1 = list(AllocationRecord.objects.filter(run=run1).order_by('student__student_id').values_list('student__student_id', 'bed_id'))
        pairs2 = list(AllocationRecord.objects.filter(run=run2).order_by('student__student_id').values_list('student__student_id', 'bed_id'))
        self.assertEqual(pairs1, pairs2)

    def test_m6_celery_task_and_progress_api(self):
        self.client.login(username='admin_m6', password='pass123')
        res = self.client.post(reverse('create-run'), {
            'title': 'Celery Dispatched Draft',
            'seed': 'NST-CELERY1',
            'strategy': 'deterministic_heuristic',
            'cycle_id': self.cycle.cycle_id,
        })
        self.assertEqual(res.status_code, 302)
        run = AllocationRun.objects.get(reproducibility_seed='NST-CELERY1')
        self.assertEqual(run.progress_percent, 100)
        self.assertEqual(run.allocated_count, 2)

        prog_res = self.client.get(reverse('api-run-progress', args=[run.run_id]))
        self.assertEqual(prog_res.status_code, 200)
        data = prog_res.json()
        self.assertEqual(data['progress_percent'], 100)
        self.assertEqual(data['allocated_count'], 2)
        self.assertEqual(data['seed'], 'NST-CELERY1')
