from django.db import models
from django.core.exceptions import ValidationError
from django.utils import timezone
from django.contrib.auth.models import User
from .fields import EncryptedTextField


class ImmutableQuerySet(models.QuerySet):
    """QuerySet that prevents bulk update/delete on immutable governance records."""
    def update(self, **kwargs):
        raise ValidationError(f"{self.model.__name__} records are immutable and cannot be bulk-updated.")

    def delete(self):
        raise ValidationError(f"{self.model.__name__} records are immutable and cannot be bulk-deleted.")


class AllocationRunQuerySet(models.QuerySet):
    """QuerySet that protects published AllocationRuns from bulk mutation/deletion."""
    def update(self, **kwargs):
        if self.filter(status='published').exists():
            raise ValidationError("Published allocation runs are immutable and cannot be modified.")
        if kwargs.get('status') == 'published':
            for run in self:
                if not AllocationApproval.objects.filter(run_id=run.pk).exists():
                    raise ValidationError(
                        f"AllocationRun {run.run_id} cannot be published without a recorded AllocationApproval."
                    )
        return super().update(**kwargs)

    def delete(self):
        if self.filter(status='published').exists():
            raise ValidationError("Published allocation runs are immutable and cannot be deleted.")
        return super().delete()


class AllocationRecordQuerySet(models.QuerySet):
    """QuerySet that protects AllocationRecords belonging to published runs."""
    def update(self, **kwargs):
        if self.filter(run__status='published').exists():
            raise ValidationError("Allocation assignments belonging to a published run are immutable.")
        return super().update(**kwargs)

    def delete(self):
        if self.filter(run__status='published').exists():
            raise ValidationError("Allocation assignments belonging to a published run are immutable.")
        return super().delete()


class UserProfile(models.Model):
    ROLE_CHOICES = [
        ('student', 'Student'),
        ('warden', 'Warden'),
        ('chief_warden', 'Chief Warden'),
        ('hostel_admin', 'Hostel Administrator'),
        ('dean', 'Dean of Student Welfare'),
        ('sys_admin', 'System Administrator'),
    ]
    ADMIN_ROLES = ('warden', 'chief_warden', 'hostel_admin', 'dean', 'sys_admin', 'admin')
    MUTATING_ADMIN_ROLES = ('warden', 'chief_warden', 'hostel_admin', 'sys_admin', 'admin')

    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='profile')
    role = models.CharField(max_length=20, choices=ROLE_CHOICES, default='student')
    student_profile = models.OneToOneField(
        'Student', on_delete=models.SET_NULL, null=True, blank=True, related_name='user_profile'
    )
    assigned_hostel = models.ForeignKey(
        'Hostel', on_delete=models.SET_NULL, null=True, blank=True, related_name='assigned_wardens'
    )
    title = models.CharField(max_length=100, blank=True)
    phone = models.CharField(max_length=30, blank=True, default='+44 20 7946 0912')
    department = models.CharField(max_length=120, blank=True, default='Residential Services & Student Housing')
    office_location = models.CharField(max_length=120, blank=True, default='Warden Central Office, North Quad, Suite 102')

    def is_student(self):
        return self.role == 'student'

    def is_warden(self):
        return self.role == 'warden'

    def is_chief_warden(self):
        return self.role == 'chief_warden'

    def is_hostel_admin(self):
        return self.role == 'hostel_admin'

    def is_dean(self):
        return self.role == 'dean'

    def is_sys_admin(self):
        return self.role == 'sys_admin' or self.user.is_superuser

    def is_admin(self):
        return self.role in self.ADMIN_ROLES or self.user.is_staff or self.user.is_superuser

    def can_mutate(self):
        if self.role == 'dean':
            return False
        return self.role in self.MUTATING_ADMIN_ROLES or self.user.is_staff or self.user.is_superuser

    def __str__(self):
        return f"{self.user.username} ({self.get_role_display()})"


class Hostel(models.Model):
    GENDER_POLICY_CHOICES = [
        ('male', 'Male'),
        ('female', 'Female'),
        ('coed', 'Co-Ed'),
    ]
    name = models.CharField(max_length=100)
    slug = models.SlugField(unique=True)
    location = models.CharField(max_length=200)
    gender_policy = models.CharField(max_length=20, choices=GENDER_POLICY_CHOICES, default='coed')
    price_per_semester = models.IntegerField(default=1800)
    beds_available = models.IntegerField(default=10)
    total_beds = models.IntegerField(default=60)
    occupancy_percent = models.IntegerField(default=75)
    image_url = models.URLField(max_length=500)
    room_summary = models.CharField(max_length=150, default='Single & twin rooms')
    tags = models.JSONField(default=list)  # e.g. ['Wi-Fi', 'Study rooms', 'Laundry']
    is_active = models.BooleanField(default=True)

    def __str__(self):
        return self.name

    @property
    def formatted_price(self):
        return f"₹{self.price_per_semester:,}"


class Block(models.Model):
    GENDER_POLICY_CHOICES = [
        ('male', 'Male'),
        ('female', 'Female'),
        ('coed', 'Co-Ed'),
    ]
    hostel = models.ForeignKey(Hostel, on_delete=models.CASCADE, related_name='blocks')
    name = models.CharField(max_length=100)
    code = models.CharField(max_length=20)
    gender_policy = models.CharField(max_length=20, choices=GENDER_POLICY_CHOICES, default='coed')
    floors_count = models.PositiveSmallIntegerField(default=3)
    warden = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name='managed_blocks'
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['hostel', 'code']
        constraints = [
            models.UniqueConstraint(
                fields=['hostel', 'code'],
                name='unique_block_code_per_hostel'
            )
        ]

    def __str__(self):
        return f"{self.hostel.name} · {self.name} ({self.code})"


class Student(models.Model):
    name = models.CharField(max_length=100)
    student_id = models.CharField(max_length=30, unique=True)
    email = models.EmailField(blank=True)
    programme = models.CharField(max_length=100, default='Computer Science')
    year = models.CharField(max_length=30, default='Year 2')
    avatar_initials = models.CharField(max_length=5, blank=True)
    avatar_color = models.CharField(max_length=20, default='green')
    phone = models.CharField(max_length=30, blank=True, default='+44 7700 900142')
    emergency_contact = models.CharField(max_length=150, blank=True, default='Kofi Mensah · +44 7700 900981 (Parent)')
    bio = models.TextField(
        blank=True,
        default='Second-year CS student interested in software engineering. Quiet during weeknights, prefer clean and friendly shared living.'
    )
    eligibility_status = models.CharField(
        max_length=20,
        choices=[('Verified', 'Verified'), ('Review', 'Review'), ('Pending', 'Pending')],
        default='Verified'
    )

    def save(self, *args, **kwargs):
        if not self.avatar_initials and self.name:
            parts = self.name.split()
            self.avatar_initials = ''.join(p[0].upper() for p in parts[:2])
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.name} ({self.student_id})"


class Room(models.Model):
    ROOM_STATUS_CHOICES = [
        ('active', 'Active'),
        ('maintenance', 'Maintenance'),
    ]
    ROOM_TYPE_CHOICES = [
        ('Single', 'Single room'),
        ('Twin', 'Twin room'),
        ('Triple', 'Triple room'),
    ]
    hostel = models.ForeignKey(Hostel, on_delete=models.CASCADE, related_name='rooms')
    block = models.ForeignKey(Block, on_delete=models.SET_NULL, null=True, blank=True, related_name='rooms')
    room_number = models.CharField(max_length=20)  # e.g. C-201, C-214
    floor = models.CharField(max_length=20, default='Floor 2')
    floor_number = models.PositiveSmallIntegerField(default=2)
    wing = models.CharField(max_length=50, default='North wing')
    gender = models.CharField(max_length=20, default='Female')
    access_type = models.CharField(max_length=30, default='Standard')
    is_accessible = models.BooleanField(default=False)
    room_type = models.CharField(max_length=20, choices=ROOM_TYPE_CHOICES, default='Twin')
    capacity = models.PositiveSmallIntegerField(default=2)
    fee_category = models.CharField(max_length=60, default='Standard')
    status = models.CharField(max_length=20, choices=ROOM_STATUS_CHOICES, default='active')

    class Meta:
        ordering = ['room_number']

    def save(self, *args, **kwargs):
        if self.block_id and not self.hostel_id:
            self.hostel = self.block.hostel
        if self.is_accessible and self.access_type == 'Standard':
            self.access_type = 'Accessible'
        elif self.access_type == 'Accessible' and not self.is_accessible:
            self.is_accessible = True
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.hostel.name} · {self.room_number}"


class Bed(models.Model):
    BED_STATUS_CHOICES = [
        ('available', 'Available'),
        ('occupied', 'Occupied'),
        ('reserved', 'Reserved'),
        ('maintenance', 'Maintenance'),
    ]
    room = models.ForeignKey(Room, on_delete=models.CASCADE, related_name='beds')
    bed_letter = models.CharField(max_length=5)  # A, B, C
    status = models.CharField(max_length=20, choices=BED_STATUS_CHOICES, default='available')
    is_accessible = models.BooleanField(default=False)
    assigned_student = models.ForeignKey(
        Student, on_delete=models.SET_NULL, null=True, blank=True, related_name='assigned_beds'
    )
    notes = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ['room', 'bed_letter']

    def __str__(self):
        return f"{self.room.room_number}{self.bed_letter} ({self.status})"


class AllocationCycle(models.Model):
    @classmethod
    def open_at(cls, moment):
        return cls.objects.filter(
            is_active=True, status='open', window_open__lte=moment, window_close__gte=moment,
        ).order_by('-window_open', '-pk')

    CYCLE_STATUS_CHOICES = [
        ('open', 'Application Window Open'),
        ('allocating', 'Draft Engine Allocating'),
        ('review', 'Warden Review'),
        ('published', 'Allocations Published'),
        ('closed', 'Cycle Closed'),
    ]
    cycle_id = models.CharField(max_length=40, unique=True)
    title = models.CharField(max_length=150)
    academic_year = models.CharField(max_length=20, default='2025/26')
    window_open = models.DateTimeField()
    window_close = models.DateTimeField()
    status = models.CharField(max_length=30, choices=CYCLE_STATUS_CHOICES, default='open')
    is_active = models.BooleanField(default=True)
    description = models.TextField(blank=True)
    quota_distribution = models.JSONField(default=dict)
    priority_weights = models.JSONField(default=dict, blank=True)
    document_requirements = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    def __str__(self):
        return f"{self.cycle_id} - {self.title} ({self.get_status_display()})"


class EligibilityRule(models.Model):
    RULE_TYPE_CHOICES = [
        ('enrolment_status', 'Enrolment Status'),
        ('fee_category', 'Fee Category'),
        ('programme_condition', 'Programme Condition'),
        ('document_verification', 'Document Verification'),
        ('cycle_window', 'Cycle Window'),
        ('custom', 'Custom Policy'),
    ]
    code = models.CharField(max_length=30, unique=True)
    name = models.CharField(max_length=120)
    category = models.CharField(max_length=50, default='General Policy')
    rule_type = models.CharField(max_length=40, choices=RULE_TYPE_CHOICES, default='custom')
    condition_json = models.JSONField(default=dict, blank=True)
    failure_message = models.CharField(max_length=255, blank=True, default='')
    description = models.TextField()
    is_mandatory = models.BooleanField(default=True)
    is_active = models.BooleanField(default=True)

    def __str__(self):
        return f"[{self.code}] {self.name}"


class Application(models.Model):
    application_id = models.CharField(max_length=30, unique=True, default='NST-25-10482')
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name='applications')
    cycle = models.ForeignKey(AllocationCycle, on_delete=models.SET_NULL, null=True, blank=True, related_name='applications')
    academic_year = models.CharField(max_length=20, default='2025/26')
    quota = models.CharField(max_length=60, default='Continuing Students')
    fee_category = models.CharField(max_length=60, default='Standard')
    accessibility_required = models.BooleanField(default=False)
    eligibility_reasons = models.JSONField(default=list, blank=True)
    document_file = models.FileField(upload_to='application_documents/', null=True, blank=True)
    document_verified = models.BooleanField(default=False)
    document_status = models.CharField(
        max_length=20,
        choices=[('pending', 'Pending Review'), ('approved', 'Approved'), ('rejected', 'Rejected')],
        default='pending'
    )
    document_review_reason = models.TextField(blank=True, default='')
    preferred_roommate = models.ForeignKey(
        Student, on_delete=models.SET_NULL, null=True, blank=True, related_name='roommate_preferred_by'
    )
    status = models.CharField(
        max_length=30,
        choices=[
            ('in_progress', 'In progress'),
            ('submitted', 'Submitted'),
            ('under_review', 'Under review'),
            ('allocated', 'Allocated'),
            ('waitlisted', 'Waitlisted')
        ],
        default='under_review'
    )
    progress_percentage = models.IntegerField(default=60)
    current_step = models.IntegerField(default=3)
    room_type_preference = models.CharField(max_length=30, default='Single room')
    additional_notes = models.TextField(blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    submitted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['student', 'cycle'],
                name='unique_student_per_cycle'
            )
        ]

    def __str__(self):
        return f"{self.application_id} - {self.student.name}"


class ApplicationPreference(models.Model):
    ROOM_TYPE_CHOICES = [
        ('Single', 'Single room'),
        ('Twin', 'Twin room'),
        ('Triple', 'Triple room'),
        ('Ensuite', 'Ensuite room'),
        ('Studio', 'Studio room'),
    ]
    application = models.ForeignKey(Application, on_delete=models.CASCADE, related_name='preferences')
    hostel = models.ForeignKey(Hostel, on_delete=models.CASCADE, null=True, blank=True)
    room_type = models.CharField(max_length=30, choices=ROOM_TYPE_CHOICES, blank=True, default='')
    rank = models.PositiveSmallIntegerField(default=1)

    class Meta:
        ordering = ['rank']
        unique_together = ('application', 'rank')

    def __str__(self):
        target = self.hostel.name if self.hostel else (self.room_type or 'Unspecified')
        if self.hostel and self.room_type:
            target = f"{self.hostel.name} ({self.room_type})"
        return f"#{self.rank} {target} for {self.application.application_id}"


class RoommateProfile(models.Model):
    student = models.OneToOneField(Student, on_delete=models.CASCADE, related_name='roommate_profile')
    sleep_schedule = EncryptedTextField(default='10 PM – 12 AM')
    cleanliness = EncryptedTextField(default='Generally tidy')
    noise_level = EncryptedTextField(default='Low background noise')
    study_habits = EncryptedTextField(default='Quiet in-room study')
    visitor_habits = EncryptedTextField(default='Occasional daytime visitors')
    interests = EncryptedTextField(default='Photography · Cooking · Afrobeats')
    consented = models.BooleanField(default=True)
    consented_at = models.DateTimeField(null=True, blank=True, default=timezone.now)
    is_active = models.BooleanField(default=True)

    def __str__(self):
        return f"Roommate Profile for {self.student.name}"


class RoommateSuggestion(models.Model):
    target_student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name='roommate_suggestions')
    suggested_student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name='suggested_as_roommate')
    compatibility_score = models.IntegerField(default=85)
    align_items = models.JSONField(default=list)
    difference = models.CharField(max_length=100, default='Different social pace')
    is_best_match = models.BooleanField(default=False)
    is_saved = models.BooleanField(default=False)

    class Meta:
        ordering = ['-compatibility_score']

    def __str__(self):
        return f"{self.target_student.name} + {self.suggested_student.name} ({self.compatibility_score}%)"


class AllocationRun(models.Model):
    run_id = models.CharField(max_length=30, unique=True, default='AR-2025-04')
    cycle = models.ForeignKey(
        AllocationCycle, on_delete=models.SET_NULL, null=True, blank=True, related_name='allocation_runs'
    )
    title = models.CharField(max_length=100, default='Main allocation')
    status = models.CharField(
        max_length=30,
        choices=[
            ('draft', 'Draft v4'),
            ('review', 'Draft review'),
            ('approved', 'Warden approved'),
            ('published', 'Published')
        ],
        default='draft'
    )
    reproducibility_seed = models.CharField(max_length=40, default='NST-7F3A29')
    progress_percent = models.PositiveSmallIntegerField(default=0)
    celery_task_id = models.CharField(max_length=100, blank=True, default='')
    parameters = models.JSONField(default=dict, blank=True)
    allocated_count = models.IntegerField(default=1942)
    top_preference_percent = models.DecimalField(max_digits=5, decimal_places=1, default=78.4)
    waitlisted_count = models.IntegerField(default=162)
    exceptions_count = models.IntegerField(default=8)
    validation_status = models.CharField(max_length=30, default='Passed')
    created_at = models.DateTimeField(default=timezone.now)

    objects = AllocationRunQuerySet.as_manager()

    def clean(self):
        if self.pk:
            existing = AllocationRun.objects.filter(pk=self.pk).values('status').first()
            if existing and existing['status'] == 'published':
                raise ValidationError("Published allocation runs are immutable and cannot be modified.")

        if self.status == 'published':
            if not self.pk or not AllocationApproval.objects.filter(run_id=self.pk).exists():
                raise ValidationError(
                    "Governance violation: an AllocationRun cannot be published without a recorded AllocationApproval."
                )

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.status == 'published':
            raise ValidationError("Published allocation runs are immutable and cannot be deleted.")
        return super().delete(*args, **kwargs)

    def __str__(self):
        return f"{self.run_id} ({self.status})"


class AllocationRecord(models.Model):
    run = models.ForeignKey(AllocationRun, on_delete=models.CASCADE, related_name='records')
    student = models.ForeignKey(Student, on_delete=models.CASCADE)
    bed = models.ForeignKey(Bed, on_delete=models.SET_NULL, null=True, blank=True, related_name='allocation_records')
    assigned_bed_label = models.CharField(max_length=60, default='Cedar · C-214A')
    preference_matched = models.CharField(max_length=30, default='1st choice')
    eligibility_status = models.CharField(max_length=20, default='Verified')
    status = models.CharField(
        max_length=20,
        choices=[('clear', 'Clear'), ('exception', 'Exception')],
        default='clear'
    )
    override_reason = models.TextField(blank=True, null=True)
    assignment_explanation = models.TextField(
        blank=True,
        default='Matched 1st preference; room accessibility & quota conditions satisfied.'
    )
    is_overridden = models.BooleanField(default=False)

    objects = AllocationRecordQuerySet.as_manager()

    class Meta:
        ordering = ['id']
        constraints = [
            models.UniqueConstraint(
                fields=['run', 'bed'],
                name='unique_bed_per_draft'
            ),
            models.UniqueConstraint(
                fields=['run', 'student'],
                name='unique_student_per_draft'
            ),
        ]

    def clean(self):
        if self.run_id:
            run_status = AllocationRun.objects.filter(pk=self.run_id).values_list('status', flat=True).first()
            if run_status == 'published':
                raise ValidationError("Allocation assignments belonging to a published run are immutable.")

    def save(self, *args, **kwargs):
        self.clean()
        if self.bed_id and (not self.assigned_bed_label or self.assigned_bed_label == 'Cedar · C-214A'):
            self.assigned_bed_label = f"{self.bed.room.hostel.name} · {self.bed.room.room_number}{self.bed.bed_letter}"
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.run_id:
            run_status = AllocationRun.objects.filter(pk=self.run_id).values_list('status', flat=True).first()
            if run_status == 'published':
                raise ValidationError("Allocation assignments belonging to a published run cannot be deleted.")
        return super().delete(*args, **kwargs)

    def __str__(self):
        return f"{self.student.name} -> {self.assigned_bed_label} [{self.status}]"


class Override(models.Model):
    assignment = models.ForeignKey(AllocationRecord, on_delete=models.CASCADE, related_name='overrides')
    old_bed = models.ForeignKey(Bed, on_delete=models.SET_NULL, null=True, blank=True, related_name='overrides_from')
    new_bed = models.ForeignKey(Bed, on_delete=models.SET_NULL, null=True, blank=True, related_name='overrides_to')
    reason = models.TextField()
    overridden_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name='allocation_overrides'
    )
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ['-created_at']

    def clean(self):
        if not self.reason or not self.reason.strip():
            raise ValidationError("An override must include a mandatory non-empty reason.")
        if self.assignment_id:
            run_status = AllocationRecord.objects.filter(pk=self.assignment_id).values_list(
                'run__status', flat=True
            ).first()
            if run_status == 'published':
                raise ValidationError("Cannot create an override for an assignment in a published run.")

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"Override #{self.id} on {self.assignment} by {self.overridden_by}"


class AuditLog(models.Model):
    action = models.CharField(max_length=250)
    actor = models.CharField(max_length=100, default='System')
    entity_type = models.CharField(max_length=60, blank=True, default='')
    entity_id = models.CharField(max_length=60, blank=True, default='')
    before_state = models.JSONField(default=dict, blank=True)
    after_state = models.JSONField(default=dict, blank=True)
    timestamp = models.DateTimeField(default=timezone.now)
    digest = models.CharField(max_length=64, blank=True, default='')

    objects = ImmutableQuerySet.as_manager()

    class Meta:
        ordering = ['-timestamp']

    def save(self, *args, **kwargs):
        if self.pk and AuditLog.objects.filter(pk=self.pk).exists():
            raise ValidationError("AuditLog entries are immutable and cannot be modified.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("AuditLog entries are immutable and cannot be deleted.")

    def __str__(self):
        return f"{self.action} by {self.actor}"


class Notification(models.Model):
    title = models.CharField(max_length=150)
    detail = models.CharField(max_length=100, default='Today, 10:42 AM')
    icon = models.CharField(max_length=30, default='bell')
    is_cream = models.BooleanField(default=False)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return self.title


class AllocationApproval(models.Model):
    run = models.OneToOneField(AllocationRun, on_delete=models.CASCADE, related_name='approval')
    approved_by = models.CharField(max_length=120)
    approver_role = models.CharField(max_length=80, default='Head Warden')
    approval_notes = models.TextField(
        default='All quota constraints, medical accommodations, and exceptions verified in compliance with university housing policy v3.2.'
    )
    approved_at = models.DateTimeField(default=timezone.now)
    is_published = models.BooleanField(default=False)
    published_at = models.DateTimeField(null=True, blank=True)
    digital_signature = models.CharField(max_length=64, blank=True)

    def __str__(self):
        return f"Approval for {self.run.run_id} by {self.approved_by}"


class AllocationLetter(models.Model):
    letter_id = models.CharField(max_length=40, unique=True)
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name='allocation_letters')
    run = models.ForeignKey(AllocationRun, on_delete=models.CASCADE, related_name='letters', null=True, blank=True)
    hostel_name = models.CharField(max_length=100)
    room_number = models.CharField(max_length=20)
    bed_letter = models.CharField(max_length=5)
    room_type = models.CharField(max_length=50, default='Single room')
    fee_category = models.CharField(max_length=80, default='Standard University Residential')
    academic_year = models.CharField(max_length=20, default='2025/26')
    move_in_date = models.CharField(max_length=50, default='20 October 2025')
    generated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ['-generated_at']

    def __str__(self):
        return f"{self.letter_id} - {self.student.name} ({self.hostel_name} {self.room_number}{self.bed_letter})"


class RoomChangeRequest(models.Model):
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name='room_change_requests')
    current_bed_label = models.CharField(max_length=60)
    preferred_hostel = models.CharField(max_length=100)
    reason_category = models.CharField(max_length=50, choices=[
        ('medical', 'Medical or Accessibility'),
        ('academic', 'Academic / Proximity to Dept'),
        ('compatibility', 'Roommate Compatibility'),
        ('financial', 'Financial / Room Type Change'),
        ('other', 'Other Personal Reason')
    ], default='academic')
    details = models.TextField()
    status = models.CharField(max_length=30, choices=[
        ('pending', 'Pending Warden Review'),
        ('approved', 'Approved'),
        ('declined', 'Declined')
    ], default='pending')
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"Change Request #{self.id} for {self.student.name} ({self.status})"


class WaitlistEntry(models.Model):
    STATUS_CHOICES = [
        ('active', 'Next in Line'),
        ('offered', 'Offer Pending'),
        ('promoted', 'Promoted & Allocated'),
        ('expired', 'Offer Expired'),
        ('withdrawn', 'Withdrawn'),
    ]
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name='waitlist_entries')
    cycle = models.ForeignKey(AllocationCycle, on_delete=models.SET_NULL, null=True, blank=True, related_name='waitlist_entries')
    tier = models.IntegerField(default=2)  # 1: Medical / Hardship, 2: Distance Priority, 3: Late / Postgrad
    tier_label = models.CharField(max_length=80, default='Tier 2 · Distance Priority')
    position = models.PositiveIntegerField(default=1)
    priority_points = models.IntegerField(default=75)
    preferred_hostels = models.CharField(max_length=150, default='Cedar House, Willow Hall')
    room_type_preference = models.CharField(max_length=50, default='Single room')
    status = models.CharField(max_length=30, choices=STATUS_CHOICES, default='active')
    offer_bed_label = models.CharField(max_length=60, blank=True, null=True)
    offer_expires_at = models.DateTimeField(null=True, blank=True)
    notes = models.CharField(max_length=250, blank=True)
    queued_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ['position', 'queued_at']

    def __str__(self):
        return f"#{self.position} {self.student.name} ({self.tier_label}) - {self.get_status_display()}"
