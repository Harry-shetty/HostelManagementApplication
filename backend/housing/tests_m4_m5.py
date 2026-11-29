import json
from datetime import timedelta
from django.db import connection
from django.test import TestCase, Client
from django.urls import reverse
from django.utils import timezone
from django.contrib.auth.models import User

from housing.models import (
    Hostel, Student, UserProfile, AllocationCycle, Application,
    ApplicationPreference, RoommateProfile, RoommateSuggestion, AuditLog
)
from housing.services.compatibility import compute_pairwise_compatibility, recompute_suggestions_for_student


class Phase3ModulesM4M5Tests(TestCase):
    def setUp(self):
        self.client = Client()
        self.now = timezone.now()

        self.h1 = Hostel.objects.create(
            name='Boys Hostel 1', slug='boys-hostel-1', location='North', image_url='https://example.com/1.jpg'
        )
        self.h2 = Hostel.objects.create(
            name='Boys Hostel 2', slug='boys-hostel-2', location='Central', image_url='https://example.com/2.jpg'
        )
        self.cycle = AllocationCycle.objects.create(
            cycle_id='CYC-M4M5',
            title='Active Cycle',
            window_open=self.now - timedelta(days=2),
            window_close=self.now + timedelta(days=10),
            status='open',
            is_active=True,
            priority_weights={
                'compatibility_weights': {
                    'sleep_schedule': 0.30,
                    'cleanliness': 0.25,
                    'noise_level': 0.20,
                    'study_habits': 0.10,
                    'visitor_habits': 0.10,
                    'interests': 0.05,
                }
            }
        )

        self.stu_a = Student.objects.create(name='Alice Chen', student_id='STU-600001', email='alice@u.edu')
        self.stu_b = Student.objects.create(name='Bob Patel', student_id='STU-600002', email='bob@u.edu')
        self.user_a = User.objects.create_user('alice', 'alice@u.edu', 'pass123')
        UserProfile.objects.create(user=self.user_a, role='student', student_profile=self.stu_a)

    def test_m5_lifestyle_fields_encrypted_at_rest(self):
        secret_interest = 'ULTRA_PRIVATE_HABIT_TOKEN_99'
        rp = RoommateProfile.objects.create(
            student=self.stu_a,
            sleep_schedule='Before 10 PM',
            cleanliness='Very tidy',
            noise_level='Silent study only',
            study_habits='Library / silent desk',
            visitor_habits='No overnight guests',
            interests=secret_interest,
            consented=True,
        )

        # Verify raw DB column stores Fernet ciphertext, never plaintext
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT sleep_schedule, cleanliness, noise_level, study_habits, visitor_habits, interests "
                "FROM housing_roommateprofile WHERE id = %s",
                [rp.id]
            )
            raw_row = cursor.fetchone()

        for col_val in raw_row:
            self.assertTrue(col_val.startswith('enc:v1:'), f"Expected encrypted ciphertext, got: {col_val}")
        self.assertNotIn(secret_interest, raw_row[5])
        self.assertNotIn('Before 10 PM', raw_row[0])

        # Verify ORM decrypts transparently
        rp_reloaded = RoommateProfile.objects.get(pk=rp.id)
        self.assertEqual(rp_reloaded.sleep_schedule, 'Before 10 PM')
        self.assertEqual(rp_reloaded.interests, secret_interest)

    def test_m5_pairwise_scoring_privacy_and_consent_withdrawal(self):
        RoommateProfile.objects.create(
            student=self.stu_a,
            sleep_schedule='10 PM – 12 AM',
            cleanliness='Very tidy',
            noise_level='Very quiet',
            study_habits='Quiet in-room study',
            visitor_habits='No overnight guests',
            interests='Robotics · Chess',
            consented=True,
        )
        RoommateProfile.objects.create(
            student=self.stu_b,
            sleep_schedule='10 PM – 12 AM',
            cleanliness='Very tidy',
            noise_level='Very quiet',
            study_habits='Quiet in-room study',
            visitor_habits='No overnight guests',
            interests='PRIVATE_BOB_SECRET_XYZ · Chess',
            consented=True,
        )

        suggestions = recompute_suggestions_for_student(self.stu_a, cycle=self.cycle)
        self.assertEqual(len(suggestions), 1)
        self.assertGreaterEqual(suggestions[0].compatibility_score, 90)
        self.assertTrue(suggestions[0].is_best_match)

        # Ensure raw answers of stu_b are NEVER leaked in student A's roommate page
        self.client.login(username='alice', password='pass123')
        res = self.client.get(reverse('roommate'))
        self.assertEqual(res.status_code, 200)
        self.assertNotContains(res, 'PRIVATE_BOB_SECRET_XYZ')

        # Withdraw consent & permanently delete data
        res_del = self.client.post(
            reverse('withdraw-roommate-consent'),
            HTTP_ACCEPT='application/json',
        )
        self.assertEqual(res_del.status_code, 200)
        self.assertTrue(res_del.json()['deleted'])
        self.assertFalse(RoommateProfile.objects.filter(student=self.stu_a).exists())
        self.assertFalse(RoommateSuggestion.objects.filter(target_student=self.stu_a).exists())
        self.assertTrue(AuditLog.objects.filter(entity_type='RoommateProfile', entity_id='STU-600001').exists())

    def test_m4_ranked_hostels_room_types_and_preferred_roommate(self):
        RoommateProfile.objects.create(student=self.stu_a, consented=True, is_active=True)
        self.client.login(username='alice', password='pass123')

        res = self.client.post(reverse('submit-application'), {
            'first_name': 'Alice',
            'last_name': 'Chen',
            'room_pref': 'Single room',
            'hostel_preferences': json.dumps(['Boys Hostel 1', 'Boys Hostel 2']),
            'room_type_preferences': json.dumps(['Single', 'Ensuite']),
            'preferred_roommate_id': 'STU-600002',
        })
        self.assertEqual(res.status_code, 200)
        app = Application.objects.get(student=self.stu_a, cycle=self.cycle)
        self.assertEqual(app.preferred_roommate, self.stu_b)

        prefs = list(ApplicationPreference.objects.filter(application=app).order_by('rank'))
        self.assertEqual(len(prefs), 2)
        self.assertEqual(prefs[0].hostel, self.h1)
        self.assertEqual(prefs[0].room_type, 'Single')
        self.assertEqual(prefs[1].hostel, self.h2)
        self.assertEqual(prefs[1].room_type, 'Ensuite')
