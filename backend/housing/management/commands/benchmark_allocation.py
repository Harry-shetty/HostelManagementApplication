import time
from datetime import timedelta
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from housing.models import (
    AllocationCycle, AllocationRecord, AllocationRun, Application,
    ApplicationPreference, Bed, Block, Hostel, Room, Student, WaitlistEntry,
)
from housing.services.allocation_engine import run_allocation_engine


class Command(BaseCommand):
    help = 'Benchmarks the deterministic allocation engine with 8,000 applicants against 8,000 beds (< 10 min SLA).'

    def add_arguments(self, parser):
        parser.add_argument('--count', type=int, default=8000, help='Number of applicants and beds (default: 8000)')
        parser.add_argument('--seed', type=str, default='BENCH-8K-SEED', help='Deterministic reproducibility seed')

    def handle(self, *args, **options):
        count = options['count']
        seed = options['seed']
        self.stdout.write(f"Preparing P03 scale benchmark: {count:,} applicants vs {count:,} beds (seed={seed})...")

        t_setup_start = time.perf_counter()
        now = timezone.now()

        # Run inside an atomic block that rolls back at the end so live DB is never polluted
        try:
            with transaction.atomic():
                cycle = AllocationCycle.objects.create(
                    cycle_id=f'BENCH-{int(now.timestamp())}',
                    title=f'Benchmark {count}x{count}',
                    window_open=now - timedelta(days=5),
                    window_close=now + timedelta(days=5),
                    status='allocating',
                    is_active=False,
                )

                hostels = Hostel.objects.bulk_create([
                    Hostel(
                        name=f'Bench Hostel {i}',
                        slug=f'bench-hostel-{i}-{int(now.timestamp())}',
                        location=f'Quad {i}',
                        gender_policy='coed',
                        total_beds=count // 8,
                        beds_available=count // 8,
                        image_url='https://example.com/bench.jpg',
                    )
                    for i in range(1, 9)
                ])
                blocks = Block.objects.bulk_create([
                    Block(hostel=h, name='Main Block', code=f'BM-{i}', gender_policy='coed', floors_count=5)
                    for i, h in enumerate(hostels, start=1)
                ])

                rooms_to_create = []
                rooms_needed = (count + 1) // 2
                for r_idx in range(rooms_needed):
                    h = hostels[r_idx % len(hostels)]
                    b = blocks[r_idx % len(blocks)]
                    is_acc = (r_idx % 20 == 0)
                    rooms_to_create.append(
                        Room(
                            hostel=h,
                            block=b,
                            room_number=f'BM-{r_idx:04d}',
                            floor_number=(r_idx % 5) + 1,
                            floor=f'Floor {(r_idx % 5) + 1}',
                            room_type='Twin',
                            capacity=2,
                            is_accessible=is_acc,
                            status='active',
                        )
                    )
                created_rooms = Room.objects.bulk_create(rooms_to_create, batch_size=1000)

                beds_to_create = []
                for room in created_rooms:
                    for letter in ('A', 'B'):
                        if len(beds_to_create) >= count:
                            break
                        beds_to_create.append(
                            Bed(room=room, bed_letter=letter, status='available', is_accessible=room.is_accessible)
                        )
                Bed.objects.bulk_create(beds_to_create, batch_size=2000)

                students = Student.objects.bulk_create([
                    Student(
                        name=f'Bench Student {i}',
                        student_id=f'BENCH-{int(now.timestamp())}-{i:05d}',
                        email=f'bench{i}@u.edu',
                        eligibility_status='Verified',
                    )
                    for i in range(count)
                ], batch_size=2000)

                apps = Application.objects.bulk_create([
                    Application(
                        application_id=f'BAPP-{int(now.timestamp())}-{i:05d}',
                        student=stu,
                        cycle=cycle,
                        quota='Continuing Students',
                        accessibility_required=(i % 25 == 0),
                        status='submitted',
                    )
                    for i, stu in enumerate(students)
                ], batch_size=2000)

                prefs = []
                for i, app in enumerate(apps):
                    prefs.append(ApplicationPreference(application=app, hostel=hostels[i % len(hostels)], room_type='Twin', rank=1))
                    prefs.append(ApplicationPreference(application=app, hostel=hostels[(i + 1) % len(hostels)], room_type='Twin', rank=2))
                ApplicationPreference.objects.bulk_create(prefs, batch_size=2000)

                run = AllocationRun.objects.create(
                    run_id=f'AR-BENCH-{int(now.timestamp())}',
                    cycle=cycle,
                    title=f'Benchmark {count}x{count}',
                    status='draft',
                    reproducibility_seed=seed,
                )

                t_setup_end = time.perf_counter()
                self.stdout.write(f"Dataset seeded in {t_setup_end - t_setup_start:.2f}s. Executing allocation engine...")

                t_engine_start = time.perf_counter()
                result = run_allocation_engine(run_id=run.run_id, cycle_id=cycle.cycle_id, seed=seed)
                t_engine_end = time.perf_counter()

                elapsed = t_engine_end - t_engine_start
                sla_seconds = 600.0  # 10 minutes P03 SLA
                self.stdout.write(self.style.SUCCESS(
                    f"\n=== P03 SCALE BENCHMARK RESULTS ({count:,} x {count:,}) ===\n"
                    f"  Engine Elapsed Time : {elapsed:.2f}s (SLA limit: {sla_seconds:.0f}s / 10 min)\n"
                    f"  Throughput          : {count / max(elapsed, 0.001):,.0f} applicants/sec\n"
                    f"  Allocated Count     : {result['allocated_count']:,}\n"
                    f"  Waitlisted Count    : {result['waitlisted_count']:,}\n"
                    f"  1st Choice Rate     : {result['top_preference_percent']}%\n"
                    f"  SLA Status          : {'PASSED' if elapsed < sla_seconds else 'FAILED'}\n"
                ))

                assert elapsed < sla_seconds, f"Benchmark exceeded 10-minute SLA ({elapsed:.2f}s)!"
                # Trigger clean rollback so benchmark data is never left in the database
                raise RuntimeError('__BENCHMARK_ROLLBACK__')
        except RuntimeError as exc:
            if str(exc) != '__BENCHMARK_ROLLBACK__':
                raise
