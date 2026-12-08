from django.test import TestCase, Client
from django.urls import reverse
from django.contrib.auth.models import User
from housing.models import AllocationLetter, AllocationRecord, AllocationRun, Bed, Hostel, Room, Student, UserProfile
from housing.services.publication import publish_allocation

class StudentAppTests(TestCase):
    def setUp(self):
        self.client = Client()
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
        self.student_obj = Student.objects.create(
            name='Amara Mensah',
            student_id='STU-204810',
            email='amara.m@campus.edu',
            programme='Computer Science',
            year='Year 2'
        )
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

    def test_unauthenticated_redirect(self):
        res = self.client.get(reverse('overview'))
        self.assertEqual(res.status_code, 302)
        self.assertIn(reverse('login'), res.url)

    def test_student_routes_authenticated(self):
        self.client.login(username='student', password='student123')
        
        routes = ['overview', 'hostels', 'roommate', 'application', 'status']
        for r in routes:
            res = self.client.get(reverse(r))
            self.assertEqual(res.status_code, 200, f"Route {r} failed")

    def test_api_hostels(self):
        res = self.client.get(reverse('api-hostels'))
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertIn('hostels', data)
        self.assertTrue(len(data['hostels']) > 0)

    def test_student_profile_update(self):
        self.client.login(username='student', password='student123')
        res = self.client.get(reverse('student-profile'))
        self.assertEqual(res.status_code, 200)

        post_res = self.client.post(reverse('student-profile'), {
            'name': 'Amara K. Mensah',
            'email': 'amara.new@campus.edu',
            'phone': '+44 7700 900555',
            'programme': 'Data Science',
            'year': 'Year 3',
            'emergency_contact': 'Kofi Mensah · +44 7700 900981',
            'bio': 'Updated bio description.'
        })
        self.assertEqual(post_res.status_code, 200)
        self.student_obj.refresh_from_db()
        self.assertEqual(self.student_obj.name, 'Amara K. Mensah')
        self.assertEqual(self.student_obj.programme, 'Data Science')

        post_res = self.client.post(reverse('student-profile'), {
            'name': 'Amara K. Mensah',
            'email': 'amara.new@campus.edu',
            'phone': '',
        })
        self.assertContains(post_res, 'Profile saved.')
        self.student_obj.refresh_from_db()
        self.assertEqual(self.student_obj.phone, '')
        self.assertEqual(self.student_obj.programme, 'Data Science')
        self.assertEqual(self.student_obj.bio, 'Updated bio description.')

        password_response = self.client.post(reverse('student-profile'), {
            'current_password': 'student123',
            'new_password': 'new-student-password',
            'confirm_password': 'new-student-password',
        })
        self.assertContains(password_response, 'Password updated.')
        self.student_user.refresh_from_db()
        self.assertTrue(self.student_user.check_password('new-student-password'))
        self.assertEqual(self.client.get(reverse('student-profile')).status_code, 200)

    def test_student_letter_view(self):
        self.client.login(username='student', password='student123')
        draft = self._draft_assignment()
        AllocationLetter.objects.create(
            letter_id='DRAFT-LETTER', student=self.student_obj, run=draft,
            hostel_name='Draft-only Hostel', room_number='D-105', bed_letter='B',
        )
        self.assertNotContains(self.client.get(reverse('status')), 'Draft-only Hostel')
        self.assertEqual(self.client.get(reverse('student-letter')).status_code, 404)
        self.assertEqual(self.client.get(reverse('student-letter-pdf')).status_code, 404)
        self.assertEqual(AllocationLetter.objects.count(), 1)

        self._publish(draft)
        res = self.client.get(reverse('student-letter'))
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'Official Accommodation Allocation Letter')
        self.assertContains(res, 'Amara')
        self.assertContains(res, 'Room C-101')
        self.assertContains(res, '20 January 2027')
        self.assertContains(res, 'Warden Lee')

        other_user = User.objects.create_user(username='unlinked')
        self.client.force_login(other_user)
        self.assertEqual(self.client.get(reverse('student-letter')).status_code, 403)
        self.assertEqual(self.client.get(reverse('status') + '?fragment=1').status_code, 403)

    def _draft_assignment(self):
        room = Room.objects.create(hostel=self.hostel, room_number='C-101', room_type='Twin')
        bed = Bed.objects.create(room=room, bed_letter='B')
        run = AllocationRun.objects.create()
        AllocationRecord.objects.create(run=run, student=self.student_obj, bed=bed)
        return run

    def _publish(self, run):
        approver = User.objects.create_user(username='warden', first_name='Warden', last_name='Lee')
        UserProfile.objects.create(user=approver, role='warden', assigned_hostel=self.hostel)
        publish_allocation(
            run, user=approver, notes='Verified constraints', role='Warden', move_in_date='2027-01-20',
        )

    def test_student_room_change_request(self):
        from housing.models import RoomChangeRequest
        self._publish(self._draft_assignment())
        self.client.login(username='student', password='student123')
        res = self.client.post(reverse('student-room-change'), {
            'reason_category': 'medical',
            'preferred_hostel': 'Cedar House',
            'details': 'Need ground-floor accommodation due to leg injury'
        })
        self.assertEqual(res.status_code, 302)
        self.assertTrue(RoomChangeRequest.objects.filter(
            student=self.student_obj,
            preferred_hostel='Cedar House',
            reason_category='medical',
            current_bed_label='Cedar House · C-101B',
        ).exists())
        self.assertContains(self.client.get(reverse('hostel-change')), 'Pending Warden Review')
        self.assertEqual(self.client.post('/hostel-change/submit/').status_code, 404)

        change = RoomChangeRequest.objects.get(student=self.student_obj)
        self.client.force_login(User.objects.get(username='warden'))
        self.assertContains(self.client.get(reverse('admin-room-changes')), 'C-101B')
        self.client.post(reverse('admin-room-changes'), {
            'request_id': change.pk, 'decision': 'approved', 'reason': 'Documented accommodation need',
        })
        change.refresh_from_db()
        self.assertEqual(change.status, 'approved')
        self.client.force_login(self.student_user)
        self.assertContains(self.client.get(reverse('status')), 'Approved')

    def test_student_cannot_access_staff_application_lists(self):
        self.client.force_login(self.student_user)
        self.assertEqual(self.client.get(reverse('admin-applications')).status_code, 403)
        self.assertEqual(self.client.get(reverse('admin-waiting-list')).status_code, 403)
        self.assertEqual(self.client.get('/applications/').status_code, 404)
        self.assertEqual(self.client.get('/waiting/').status_code, 404)

    def test_bed_map_is_separate_from_profile_and_hides_other_student_pii(self):
        from housing.models import Room, Bed
        other_student = Student.objects.create(
            name='Private Neighbour',
            student_id='STU-999999',
            email='private@campus.edu',
            programme='Physics',
            year='Year 2',
        )
        room = Room.objects.create(
            hostel=self.hostel,
            room_number='C-101',
            floor='Floor 1',
            floor_number=1,
            wing='North wing',
            gender='Female',
            room_type='Twin',
        )
        Bed.objects.create(
            room=room,
            bed_letter='A',
            status='occupied',
            assigned_student=self.student_obj,
        )
        Bed.objects.create(
            room=room,
            bed_letter='B',
            status='occupied',
            assigned_student=other_student,
        )
        self.client.login(username='student', password='student123')
        res = self.client.get(reverse('student-profile'))
        self.assertContains(res, 'Contact details')
        self.assertNotContains(res, 'Hostel bed map')
        self.assertNotContains(res, 'C-101')

        res = self.client.get(reverse('hostel-rooms', args=[self.hostel.slug]))
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'Bed availability')
        self.assertContains(res, 'C-101')
        # Privacy check: never leak other students' names or IDs
        self.assertNotContains(res, 'Private Neighbour')
        self.assertNotContains(res, 'STU-999999')
        # View-only check: no reassignment modal or override controls
        self.assertNotContains(res, 'openReassignModal')
