from django.test import TestCase, Client
from django.urls import reverse
from django.contrib.auth.models import User
from housing.models import Hostel, Student, UserProfile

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

    def test_student_letter_view(self):
        self.client.login(username='student', password='student123')
        res = self.client.get(reverse('student-letter'))
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'Official Accommodation Allocation Letter')
        self.assertContains(res, 'Amara')

    def test_student_room_change_request(self):
        from housing.models import RoomChangeRequest
        self.client.login(username='student', password='student123')
        res = self.client.post(reverse('student-room-change'), {
            'reason_category': 'medical',
            'preferred_hostel': 'Willow Hall',
            'details': 'Need ground-floor accommodation due to leg injury'
        })
        self.assertEqual(res.status_code, 302)
        self.assertTrue(RoomChangeRequest.objects.filter(
            student=self.student_obj,
            preferred_hostel='Willow Hall',
            reason_category='medical'
        ).exists())

    def test_student_profile_readonly_bedmap_hides_other_student_pii(self):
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
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'id="student-bedmap"')
        self.assertContains(res, 'Read-only view')
        self.assertContains(res, 'C-101')
        # Privacy check: never leak other students' names or IDs
        self.assertNotContains(res, 'Private Neighbour')
        self.assertNotContains(res, 'STU-999999')
        # View-only check: no reassignment modal or override controls
        self.assertNotContains(res, 'openReassignModal')
