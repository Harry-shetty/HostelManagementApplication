from datetime import timedelta
from django.test import TestCase, Client
from django.urls import reverse
from django.utils import timezone
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile

from housing.models import (
    Hostel, Block, Room, Bed, Student, UserProfile,
    AllocationCycle, EligibilityRule, Application, RoommateProfile
)
from housing.services.eligibility import evaluate_application_eligibility


class Phase2ModulesM1M2M3Tests(TestCase):
    def setUp(self):
        self.client = Client()
        self.now = timezone.now()

        self.hostel = Hostel.objects.create(
            name='Boys Hostel 1',
            slug='boys-hostel-1',
            location='North Campus',
            gender_policy='male',
            price_per_semester=18500,
            total_beds=60,
            beds_available=20,
            image_url='https://example.com/bh1.jpg',
        )
        self.block = Block.objects.create(
            hostel=self.hostel,
            name='North Wing',
            code='BH1-N',
            gender_policy='male',
            floors_count=3,
        )

        # Hostel Admin user
        self.hostel_admin = User.objects.create_user('hadmin', 'hadmin@nestora.edu', 'pass123', is_staff=True)
        UserProfile.objects.create(user=self.hostel_admin, role='hostel_admin', title='Hostel Administrator')

        # Student user
        self.student = Student.objects.create(
            name='Test Applicant',
            student_id='STU-500001',
            email='applicant@nestora.edu',
            programme='Computer Science',
            year='Year 2',
            eligibility_status='Verified',
        )
        RoommateProfile.objects.create(student=self.student, is_active=True)
        self.student_user = User.objects.create_user('stu500', 'applicant@nestora.edu', 'pass123')
        UserProfile.objects.create(user=self.student_user, role='student', student_profile=self.student)

    # --- M1: Inventory CRUD & CSV Bulk Import ---
    def test_m1_inventory_crud_and_deactivate(self):
        self.client.login(username='hadmin', password='pass123')
        res = self.client.get(reverse('inventory-manage'))
        self.assertEqual(res.status_code, 200)

        # Create Hostel
        self.client.post(reverse('inventory-hostel-save'), {
            'name': 'Girls Hostel 1',
            'location': 'South Quad',
            'gender_policy': 'female',
            'price_per_semester': '19000',
            'total_beds': '80',
        })
        gh1 = Hostel.objects.get(name='Girls Hostel 1')
        self.assertTrue(gh1.is_active)

        # Deactivate Hostel
        self.client.post(reverse('inventory-hostel-save'), {
            'hostel_id': gh1.id,
            'action': 'deactivate',
        })
        gh1.refresh_from_db()
        self.assertFalse(gh1.is_active)

        # Create Room & Bed with accessibility
        self.client.post(reverse('inventory-room-save'), {
            'hostel_id': self.hostel.id,
            'block_id': self.block.id,
            'room_number': 'C-301',
            'floor_number': '3',
            'room_type': 'Single',
            'is_accessible': 'true',
            'fee_category': 'Accessible',
        })
        room = Room.objects.get(room_number='C-301')
        self.assertTrue(room.is_accessible)
        self.assertEqual(room.block, self.block)

        self.client.post(reverse('inventory-bed-save'), {
            'room_id': room.id,
            'bed_letter': 'A',
            'is_accessible': 'true',
            'status': 'available',
        })
        bed = Bed.objects.get(room=room, bed_letter='A')
        self.assertTrue(bed.is_accessible)
        self.assertEqual(bed.status, 'available')

    def test_m1_csv_bulk_import_success_and_row_validation_errors(self):
        self.client.login(username='hadmin', password='pass123')

        # 1. Invalid CSV -> atomic rollback + row-level errors
        bad_csv = (
            "hostel_slug,block_code,room_number,floor_number,room_type,capacity,is_accessible,fee_category,bed_letters\n"
            "unknown-hostel,BH1-N,C-501,1,Single,1,false,Standard,A\n"
            "boys-hostel-1,BH1-N,C-502,abc,InvalidType,2,true,Standard,\"A,B\"\n"
        ).encode('utf-8')
        res_bad = self.client.post(
            reverse('inventory-bulk-import'),
            {'csv_file': SimpleUploadedFile('bad.csv', bad_csv, content_type='text/csv')},
            HTTP_ACCEPT='application/json',
        )
        self.assertEqual(res_bad.status_code, 400)
        data_bad = res_bad.json()
        self.assertFalse(data_bad['success'])
        self.assertEqual(len(data_bad['errors']), 2)
        self.assertFalse(Room.objects.filter(room_number='C-501').exists())

        # 2. Valid CSV -> bulk_create rooms & beds atomically
        good_csv = (
            "hostel_slug,block_code,room_number,floor_number,room_type,capacity,is_accessible,fee_category,bed_letters\n"
            "boys-hostel-1,BH1-N,C-501,5,Single,1,true,Accessible,A\n"
            "boys-hostel-1,BH1-N,C-502,5,Twin,2,false,Standard,\"A,B\"\n"
        ).encode('utf-8')
        res_good = self.client.post(
            reverse('inventory-bulk-import'),
            {'csv_file': SimpleUploadedFile('good.csv', good_csv, content_type='text/csv')},
            HTTP_ACCEPT='application/json',
        )
        self.assertEqual(res_good.status_code, 200)
        data_good = res_good.json()
        self.assertTrue(data_good['success'])
        self.assertEqual(data_good['created_rooms'], 2)
        self.assertEqual(data_good['created_beds'], 3)
        self.assertTrue(Bed.objects.get(room__room_number='C-501', bed_letter='A').is_accessible)

    # --- M2: Cycle Window Enforcement & Document Verification Queue ---
    def test_m2_cycle_window_enforcement_and_document_queue(self):
        # Closed cycle rejects student application submission
        closed_cycle = AllocationCycle.objects.create(
            cycle_id='CYC-CLOSED',
            title='Closed Cycle',
            window_open=self.now - timedelta(days=20),
            window_close=self.now - timedelta(days=5),
            status='closed',
            is_active=True,
        )
        self.client.login(username='stu500', password='pass123')
        res_closed = self.client.post(reverse('submit-application'), {
            'first_name': 'Test',
            'last_name': 'Applicant',
            'room_pref': 'Single room',
        })
        self.assertEqual(res_closed.status_code, 400)
        self.assertIn('closed', res_closed.json()['message'].lower())

        # Open cycle allows submission with document upload
        closed_cycle.window_close = self.now + timedelta(days=10)
        closed_cycle.status = 'open'
        closed_cycle.save()

        doc = SimpleUploadedFile('id_card.pdf', b'%PDF-1.4 fake content', content_type='application/pdf')
        res_open = self.client.post(reverse('submit-application'), {
            'first_name': 'Test',
            'last_name': 'Applicant',
            'room_pref': 'Single room',
            'fee_category': 'Standard',
            'document_file': doc,
        })
        self.assertEqual(res_open.status_code, 200)
        app = Application.objects.get(student=self.student, cycle=closed_cycle)
        self.assertTrue(bool(app.document_file))
        self.assertEqual(app.document_status, 'pending')
        owner_document = self.client.get(reverse('application-document', args=[app.pk]))
        self.assertEqual(owner_document.status_code, 200)
        owner_document.close()
        self.assertEqual(self.client.get(app.document_file.url).status_code, 404)

        # Admin rejects document with reason, then approves
        self.client.login(username='hadmin', password='pass123')
        self.client.post(reverse('admin-documents'), {
            'application_id': app.id,
            'decision': 'reject',
            'reason': 'Blurry student ID scan',
        })
        app.refresh_from_db()
        self.assertEqual(app.document_status, 'rejected')
        self.assertFalse(app.document_verified)
        self.assertEqual(app.document_review_reason, 'Blurry student ID scan')

        self.client.post(reverse('admin-documents'), {
            'application_id': app.id,
            'decision': 'approve',
            'reason': 'Clear ID verified',
        })
        app.refresh_from_db()
        self.assertEqual(app.document_status, 'approved')
        self.assertTrue(app.document_verified)

    # --- M3: Rule-Based Eligibility Engine ---
    def test_m3_rule_based_eligibility_engine(self):
        cycle = AllocationCycle.objects.create(
            cycle_id='CYC-M3',
            title='M3 Cycle',
            window_open=self.now - timedelta(days=2),
            window_close=self.now + timedelta(days=5),
            status='open',
            is_active=True,
        )
        EligibilityRule.objects.create(
            code='R-ENROL',
            name='Verified Enrolment',
            rule_type='enrolment_status',
            condition_json={'allowed_statuses': ['Verified']},
            failure_message='Enrolment status must be Verified.',
            description='Enrolment check',
            is_mandatory=True,
            is_active=True,
        )
        EligibilityRule.objects.create(
            code='R-FEE',
            name='Approved Fee Category',
            rule_type='fee_category',
            condition_json={'allowed_categories': ['Standard', 'Scholarship']},
            failure_message='Fee category is not eligible for residential allocation.',
            description='Fee category check',
            is_mandatory=True,
            is_active=True,
        )
        EligibilityRule.objects.create(
            code='R-DOC',
            name='Verified Documents',
            rule_type='document_verification',
            condition_json={'require_verified': True},
            failure_message='Supporting documents must be verified by staff.',
            description='Doc check',
            is_mandatory=True,
            is_active=True,
        )

        # Failing case: fee_category invalid & document not verified
        app = Application.objects.create(
            application_id='APP-M3-01',
            student=self.student,
            cycle=cycle,
            fee_category='Suspended',
            document_verified=False,
        )
        is_eligible, reasons = evaluate_application_eligibility(app, now=self.now, persist=True)
        self.assertFalse(is_eligible)
        self.assertEqual(len(reasons), 2)
        app.refresh_from_db()
        self.assertEqual(app.eligibility_reasons, reasons)

        # Correct & re-evaluate -> passes!
        app.fee_category = 'Standard'
        app.document_verified = True
        app.document_status = 'approved'
        app.save()
        is_eligible_after, reasons_after = evaluate_application_eligibility(app, now=self.now, persist=True)
        self.assertTrue(is_eligible_after)
        self.assertEqual(reasons_after, [])
