from celery import shared_task
from kombu.exceptions import OperationalError
from housing.models import AllocationRun, AuditLog
from housing.services.allocation_engine import run_allocation_engine
from housing.views import invalidate_allocation_caches


def dispatch_allocation_run(run, actor_name):
    try:
        result = execute_allocation_run_task.delay(
            run_id=run.run_id,
            cycle_id=run.cycle.cycle_id if run.cycle_id else None,
            seed=run.reproducibility_seed,
            parameters=run.parameters,
            actor_name=actor_name,
        )
    except OperationalError:
        AllocationRun.objects.filter(pk=run.pk).update(validation_status='Dispatch failed')
        invalidate_allocation_caches()
        raise
    AllocationRun.objects.filter(pk=run.pk).update(celery_task_id=str(result.id or ''))
    return result


@shared_task(bind=True, name='housing.execute_allocation_run')
def execute_allocation_run_task(self, run_id: str, cycle_id=None, seed=None, parameters=None, actor_name='System'):
    """
    Celery background worker task that executes the deterministic allocation engine,
    tracks progress on AllocationRun.progress_percent, and broadcasts live Socket.IO updates.
    """
    def _emit_progress(pct: int, stage: str):
        AllocationRun.objects.filter(run_id=run_id).update(progress_percent=pct)
        try:
            from housing.sockets import sio
            sio.emit('allocation_progress', {
                'run_id': run_id,
                'progress_percent': pct,
                'stage': stage,
            })
        except Exception:
            pass

    try:
        result = run_allocation_engine(
            run_id=run_id,
            cycle_id=cycle_id,
            seed=seed,
            parameters=parameters,
            progress_callback=_emit_progress,
        )
    except Exception:
        AllocationRun.objects.filter(run_id=run_id).exclude(status='published').update(validation_status='Failed')
        invalidate_allocation_caches()
        raise

    invalidate_allocation_caches()

    AuditLog.objects.create(
        action=(
            f"Allocation engine completed draft run {run_id} with seed {result['seed']}: "
            f"{result['allocated_count']} allocated, {result['waitlisted_count']} waitlisted "
            f"({result['top_preference_percent']}% 1st choice)"
        ),
        actor=actor_name,
        entity_type='AllocationRun',
        entity_id=run_id,
        after_state=result,
    )

    try:
        from housing.sockets import broadcast_notification, sio
        broadcast_notification(
            title="Allocation Draft Ready for Review",
            message=(
                f"Run {run_id} allocated {result['allocated_count']} students "
                f"({result['top_preference_percent']}% 1st choice, seed {result['seed']})."
            ),
            level="success",
            target_role="all",
        )
        sio.emit('new_activity', {
            'actor': actor_name,
            'action': f"Completed draft allocation run {run_id}",
            'time': "Just now",
        })
    except Exception:
        pass

    return result
