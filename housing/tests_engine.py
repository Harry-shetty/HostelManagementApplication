import json
from collections import Counter
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import TestCase, Client
from django.urls import reverse
from django.utils import timezone
from django.contrib.auth.models import User
from hypothesis import given, settings as h_settings, strategies as st
from hypothesis.extra.django import TestCase as HypothesisTestCase

from housing.models import (
    AllocationApproval, AllocationCycle, AllocationRecord, AllocationRun,
    Application, ApplicationPreference, AuditLog, Bed, Block, EligibilityRule,
    Hostel, Override, Room, RoommateProfile, Student, WaitlistEntry, UserProfile,
)
from housing.services.allocation_engine import (
    _gender_compatible, _infer_applicant_gender, _infer_bed_gender_policy,
    run_allocation_engine,
)


class AllocationEnginePropertyBasedTests(HypothesisTestCase):
    """
    P03 Property-Based Test Suite (Hypothesis):
    Proves across randomized applicant/bed/constraint datasets that:
      1. No student is ever assigned two beds in the same draft.
      2. No bed is ever double-assigned in the same draft.
      3. Zero hard-constraint violations occur (capacity, gender, accessibility, eligibility).
      4. Re-running with the same stored seed produces byte-for-byte identical assignments.
      5. Every assignment carries a non-empty assignment_explanation.
    """

    @h_settings(max_examples=12, deadline=None)
    @given(
        seed_text=st.text(alphabet='ABCDEF0123456789', min_size=4, max_size=10),
        num_beds=st.integers(min_value=2, max_value=14),
        applicants_spec=st.lists(
            st.tuples(
                st.booleans(),  # verified_eligible
                st.booleans(),  # accessibility_required
                st.sampled_from(['male', 'female', 'coed']),  # gender
            ),
            min_size=2,
            max_size=16,
        ),
        bed_specs=st.lists(
            st.tuples(
                st.booleans(),  # is_accessible
                st.sampled_from(['male', 'female', 'coed']),  # block gender_policy
            ),
            min_size=2,
            max_size=14,
        ),
    )
    def test_property_zero_violations_and_seed_reproducibility(
        self, seed_text, num_beds, applicants_spec, bed_specs
    ):
        # Clean isolated state per Hypothesis example
        WaitlistEntry.objects.all().delete()
        Override.objects.all().delete()
        AllocationRecord.objects.all().delete()
        AllocationRun.objects.all().delete()
        ApplicationPreference.objects.all().delete()
        Application.objects.all().delete()
        EligibilityRule.objects.all().delete()
        AllocationCycle.objects.all().delete()
        Bed.objects.all().delete()
        Room.objects.all().delete()
        Block.objects.all().delete()
        Hostel.objects.all().delete()
        Student.objects.all().delete()

        now = timezone.now()
        cycle = AllocationCycle.objects.create(
            cycle_id='CYC-PROP',
            title='Property Cycle',
            window_open=now - timedelta(days=2),
            window_close=now + timedelta(days=5),
            status='allocating',
            is_active=True,
        )

        hostels = {}
        blocks = {}
        for policy in ('male', 'female', 'coed'):
            h = Hostel.objects.create(
                name=f'Prop Hostel {policy}',
                slug=f'prop-hostel-{policy}',
                location='Campus',
                gender_policy=policy,
                image_url='https://example.com/h.jpg',
            )
            b = Block.objects.create(
                hostel=h, name=f'Block {policy}', code=f'P-{policy[0].upper()}', gender_policy=policy
            )
            hostels[policy] = h
            blocks[policy] = b

        # Create randomized beds
        actual_bed_specs = bed_specs[:num_beds]
        for idx, (is_acc, policy) in enumerate(actual_bed_specs):
            room = Room.objects.create(
                hostel=hostels[policy],
                block=blocks[policy],
                room_number=f'R-{idx + 100}',
                floor_number=1,
                room_type='Single',
                capacity=1,
                is_accessible=is_acc,
                status='active',
            )
            Bed.objects.create(room=room, bed_letter='A', status='available', is_accessible=is_acc)

        # Create randomized applicants
        for idx, (is_elig, needs_acc, gender) in enumerate(applicants_spec):
            stu = Student.objects.create(
                name=f'Prop Student {idx}',
                student_id=f'PROP-{idx:04d}',
                eligibility_status='Verified' if is_elig else 'Pending',
            )
            notes = f'Gender: {gender.capitalize()}' if gender != 'coed' else ''
            app = Application.objects.create(
                application_id=f'APP-P-{idx:04d}',
                student=stu,
                cycle=cycle,
                accessibility_required=needs_acc,
                additional_notes=notes,
                status='submitted',
            )
            ApplicationPreference.objects.create(
                application=app, hostel=hostels[gender], room_type='Single', rank=1
            )

        # Run 1
        run1 = AllocationRun.objects.create(
            run_id='AR-PROP-1', cycle=cycle, title='Prop Run 1', reproducibility_seed=seed_text
        )
        run_allocation_engine(run_id=run1.run_id, cycle_id=cycle.cycle_id, seed=seed_text)

        recs1 = list(
            AllocationRecord.objects.filter(run=run1)
            .select_related('student', 'bed__room__block', 'bed__room__hostel')
            .order_by('student__student_id')
        )

        # Invariant 1 & 2: No duplicate student, no duplicate bed
        stu_ids = [r.student_id for r in recs1]
        bed_ids = [r.bed_id for r in recs1]
        self.assertEqual(len(stu_ids), len(set(stu_ids)), "Duplicate student assignment detected!")
        self.assertEqual(len(bed_ids), len(set(bed_ids)), "Double-assigned bed detected!")

        # Invariant 3 & 5: Zero hard-constraint violations + non-empty explanation
        for r in recs1:
            self.assertIsNotNone(r.bed)
            self.assertTrue(bool(r.assignment_explanation and r.assignment_explanation.strip()))
            self.assertEqual(r.student.eligibility_status, 'Verified')
            app = Application.objects.get(student=r.student, cycle=cycle)
            if app.accessibility_required:
                self.assertTrue(
                    r.bed.is_accessible or r.bed.room.is_accessible,
                    "Accessibility hard constraint violated!",
                )
            self.assertTrue(
                _gender_compatible(_infer_applicant_gender(r.student, app), _infer_bed_gender_policy(r.bed)),
                "Gender policy hard constraint violated!",
            )

        # Invariant 4: Re-running with identical seed produces byte-for-byte identical assignments
        run2 = AllocationRun.objects.create(
            run_id='AR-PROP-2', cycle=cycle, title='Prop Run 2', reproducibility_seed=seed_text
        )
        run_allocation_engine(run_id=run2.run_id, cycle_id=cycle.cycle_id, seed=seed_text)
        pairs1 = [(r.student.student_id, r.bed_id) for r in recs1]
        pairs2 = list(
            AllocationRecord.objects.filter(run=run2)
            .order_by('student__student_id')
            .values_list('student__student_id', 'bed_id')
        )
        self.assertEqual(pairs1, pairs2, "Reproducibility from stored seed failed!")


class NegativeGovernanceAndE2ELifecycleTests(TestCase):
    """
    P03 Negative Governance, Security & Full End-to-End Lifecycle Tests.
    """

    def setUp(self):
        self.client = Client()
        self.now = timezone.now()

        self.chief = User.objects.create_superuser('chief_e2e', 'chief@e2e.edu', 'pass123')
        UserProfile.objects.create(user=self.chief, role='chief_warden', title='Chief Warden')

        self.student = Student.objects.create(
            name='E2E Student', student_id='STU-E2E-01', email='e2e@u.edu',
            programme='Computer Science', year='Year 2', eligibility_status='Verified'
        )
        self.stu_user = User.objects.create_user('stu_e2e', 'e2e@u.edu', 'pass123')
        UserProfile.objects.create(user=self.stu_user, role='student', student_profile=self.student)

        self.hostel = Hostel.objects.create(
            name='E2E Hall', slug='e2e-hall', location='Central', gender_policy='coed',
            image_url='https://example.com/e2e.jpg'
        )
        self.block = Block.objects.create(hostel=self.hostel, name='Block 1', code='E2E-1', gender_policy='coed')
        self.room = Room.objects.create(
            hostel=self.hostel, block=self.block, room_number='E-101', floor_number=1,
            room_type='Twin', capacity=2, is_accessible=True
        )
        self.bed_a = Bed.objects.create(room=self.room, bed_letter='A', status='available', is_accessible=True)
        self.bed_b = Bed.objects.create(room=self.room, bed_letter='B', status='available', is_accessible=True)

        self.cycle = AllocationCycle.objects.create(
            cycle_id='CYC-E2E', title='E2E Cycle',
            window_open=self.now - timedelta(days=2), window_close=self.now + timedelta(days=5),
            status='open', is_active=True,
        )
        EligibilityRule.objects.create(
            code='E2E-DOC',
            name='Verified Supporting Document',
            rule_type='document_verification',
            condition_json={'require_verified': True},
            failure_message='Supporting document must be uploaded and verified.',
            description='Doc rule',
            is_mandatory=True,
            is_active=True,
        )

    def test_negative_publish_without_approval_and_published_immutability(self):
        run = AllocationRun.objects.create(run_id='AR-NEG-01', cycle=self.cycle, title='Neg Test', status='draft')
        rec = AllocationRecord.objects.create(run=run, student=self.student, bed=self.bed_a)

        # Model layer rejects publish without AllocationApproval
        run.status = 'published'
        with self.assertRaises(ValidationError):
            run.save()

        # API layer rejects publish without approval_notes
        self.client.login(username='chief_e2e', password='pass123')
        res_api_fail = self.client.post(
            reverse('api-v1-draft-publish', args=[run.run_id]),
            data={'approval_notes': ''},
            content_type='application/json',
        )
        self.assertEqual(res_api_fail.status_code, 400)

        # Approve & publish -> then override MUST fail at both model & API layers
        res_api_ok = self.client.post(
            reverse('api-v1-draft-publish', args=[run.run_id]),
            data={'approval_notes': 'Signed off by Chief Warden'},
            content_type='application/json',
        )
        self.assertEqual(res_api_ok.status_code, 200)

        res_ov_pub = self.client.post(
            reverse('api-v1-draft-override', args=[run.run_id]),
            data={'assignment_id': rec.id, 'new_bed_id': self.bed_b.id, 'reason': 'Illegal edit'},
            content_type='application/json',
        )
        self.assertEqual(res_ov_pub.status_code, 400)

    def test_end_to_end_full_allocation_lifecycle(self):
        # 1. Student completes encrypted lifestyle questionnaire
        self.client.login(username='stu_e2e', password='pass123')
        secret_token = 'SECRET_LIFESTYLE_E2E_777'
        self.client.post(reverse('submit-roommate-quiz'), {
            'sleep_schedule': '10 PM – 12 AM',
            'cleanliness': 'Very tidy',
            'noise_level': 'Very quiet',
            'interests': secret_token,
            'consent': 'on',
        })
        # Verify encryption at rest
        with connection.cursor() as cur:
            cur.execute("SELECT interests FROM housing_roommateprofile WHERE student_id = %s", [self.student.id])
            raw_val = cur.fetchone()[0]
        self.assertTrue(raw_val.startswith('enc:v1:'))
        self.assertNotIn(secret_token, raw_val)

        # 2. Student applies -> fails eligibility rule (document not verified yet) with clear reason
        res_apply = self.client.post(reverse('submit-application'), {
            'first_name': 'E2E',
            'last_name': 'Student',
            'room_pref': 'Twin room',
            'hostel_preferences': json.dumps(['E2E Hall']),
            'room_type_preferences': json.dumps(['Twin']),
            'document_file': SimpleUploadedFile('id.pdf', b'%PDF-1.4 id', content_type='application/pdf'),
        })
        self.assertEqual(res_apply.status_code, 200)
        apply_data = res_apply.json()
        self.assertFalse(apply_data['is_eligible'])
        self.assertIn('Supporting document must be uploaded and verified.', apply_data['eligibility_reasons'])

        app = Application.objects.get(student=self.student, cycle=self.cycle)

        # 3. Staff approves document in verification queue -> eligibility now passes
        self.client.login(username='chief_e2e', password='pass123')
        self.client.post(reverse('admin-documents'), {
            'application_id': app.id,
            'decision': 'approve',
            'reason': 'Verified student ID',
        })
        app.refresh_from_db()
        self.assertTrue(app.document_verified)
        self.assertEqual(app.eligibility_reasons, [])

        # 4. Allocation engine runs for cycle via API
        res_alloc = self.client.post(
            reverse('api-v1-cycle-allocate', args=[self.cycle.cycle_id]),
            data={'seed': 'E2E-SEED-1', 'title': 'E2E Allocation Draft'},
            content_type='application/json',
        )
        self.assertEqual(res_alloc.status_code, 201)
        run_id = res_alloc.json()['run_id']
        self.assertEqual(res_alloc.json()['allocated_count'], 1)

        rec = AllocationRecord.objects.get(run__run_id=run_id, student=self.student)
        target_bed = self.bed_b if rec.bed_id == self.bed_a.id else self.bed_a

        # 5. Warden overrides with mandatory reason
        res_ov = self.client.post(
            reverse('api-v1-draft-override', args=[run_id]),
            data={'assignment_id': rec.id, 'new_bed_id': target_bed.id, 'reason': 'Window desk preference'},
            content_type='application/json',
        )
        self.assertEqual(res_ov.status_code, 200)
        self.assertTrue(Override.objects.filter(assignment=rec, reason='Window desk preference').exists())

        # 6. Warden approves & publishes via web workflow (creates AllocationLetter)
        res_pub = self.client.post(
            reverse('publish-run', args=[run_id]),
            {'approver_role': 'Chief Warden', 'approval_notes': 'E2E Verified & Approved'},
        )
        self.assertEqual(res_pub.status_code, 302)
        self.assertEqual(AllocationRun.objects.get(run_id=run_id).status, 'published')

        # 7. Student views published status and downloads PDF allocation letter
        self.client.login(username='stu_e2e', password='pass123')
        res_status = self.client.get(reverse('status'))
        self.assertEqual(res_status.status_code, 200)
        res_pdf = self.client.get(reverse('student-letter-pdf'))
        self.assertEqual(res_pdf.status_code, 200)
        self.assertEqual(res_pdf['Content-Type'], 'application/pdf')
        self.assertTrue(res_pdf.content.startswith(b'%PDF-'))
