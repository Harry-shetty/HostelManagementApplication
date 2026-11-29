from typing import Dict, List, Optional
from housing.models import AllocationCycle, RoommateProfile, RoommateSuggestion

DEFAULT_COMPATIBILITY_WEIGHTS = {
    'sleep_schedule': 0.25,
    'cleanliness': 0.25,
    'noise_level': 0.20,
    'study_habits': 0.15,
    'visitor_habits': 0.10,
    'interests': 0.05,
}

# Ordered scales so adjacent options receive partial compatibility credit
SLEEP_SCALE = ['Before 10 PM', '9 PM – 11 PM', '10 PM – 12 AM', '12 AM – 2 AM', 'After 2 AM']
CLEAN_SCALE = ['Very tidy', 'Generally tidy', 'Moderately clean', 'Relaxed', 'Flexible']
NOISE_SCALE = ['Silent study only', 'Very quiet', 'Low background noise', 'Music is okay', 'Flexible']
STUDY_SCALE = ['Library / silent desk', 'Quiet in-room study', 'Group / collaborative', 'Flexible']
VISITOR_SCALE = ['No overnight guests', 'Occasional daytime visitors', 'Weekend guests okay', 'Flexible']


def _ordinal_similarity(val_a: str, val_b: str, scale: List[str]) -> float:
    a = (val_a or '').strip()
    b = (val_b or '').strip()
    if not a or not b:
        return 0.5
    if a.lower() == b.lower():
        return 1.0
    if 'flexible' in a.lower() or 'flexible' in b.lower():
        return 0.85
    low_scale = [s.lower() for s in scale]
    if a.lower() in low_scale and b.lower() in low_scale:
        idx_a = low_scale.index(a.lower())
        idx_b = low_scale.index(b.lower())
        dist = abs(idx_a - idx_b)
        max_dist = max(len(scale) - 1, 1)
        return max(0.0, 1.0 - (dist / max_dist))
    return 0.5


def _interests_similarity(val_a: str, val_b: str) -> float:
    tokens_a = {t.strip().lower() for t in (val_a or '').replace(',', '·').split('·') if t.strip()}
    tokens_b = {t.strip().lower() for t in (val_b or '').replace(',', '·').split('·') if t.strip()}
    if not tokens_a or not tokens_b:
        return 0.5
    union = tokens_a | tokens_b
    return len(tokens_a & tokens_b) / len(union) if union else 0.5


def get_compatibility_weights(cycle: Optional[AllocationCycle] = None) -> Dict[str, float]:
    weights = dict(DEFAULT_COMPATIBILITY_WEIGHTS)
    active_cycle = cycle or AllocationCycle.objects.filter(is_active=True).first()
    if active_cycle and isinstance(active_cycle.priority_weights, dict):
        cw = active_cycle.priority_weights.get('compatibility_weights')
        if isinstance(cw, dict):
            for k, v in cw.items():
                if k in weights:
                    try:
                        weights[k] = float(v)
                    except (TypeError, ValueError):
                        pass
    total = sum(weights.values()) or 1.0
    return {k: v / total for k, v in weights.items()}


def compute_pairwise_compatibility(
    profile_a: RoommateProfile,
    profile_b: RoommateProfile,
    weights: Optional[Dict[str, float]] = None,
) -> Dict:
    """
    Computes aggregate compatibility score (0–100) and high-level themes between two
    consenting RoommateProfiles. NEVER exposes raw lifestyle answers.
    """
    if not (profile_a.consented and profile_a.is_active and profile_b.consented and profile_b.is_active):
        return {'score': 0, 'themes': [], 'difference': 'Consent not active'}

    w = weights or get_compatibility_weights()

    sims = {
        'sleep_schedule': _ordinal_similarity(profile_a.sleep_schedule, profile_b.sleep_schedule, SLEEP_SCALE),
        'cleanliness': _ordinal_similarity(profile_a.cleanliness, profile_b.cleanliness, CLEAN_SCALE),
        'noise_level': _ordinal_similarity(profile_a.noise_level, profile_b.noise_level, NOISE_SCALE),
        'study_habits': _ordinal_similarity(profile_a.study_habits, profile_b.study_habits, STUDY_SCALE),
        'visitor_habits': _ordinal_similarity(profile_a.visitor_habits, profile_b.visitor_habits, VISITOR_SCALE),
        'interests': _interests_similarity(profile_a.interests, profile_b.interests),
    }

    weighted_sum = sum(sims[k] * w.get(k, 0.0) for k in sims)
    score = int(round(max(0.0, min(1.0, weighted_sum)) * 100))

    theme_labels = {
        'sleep_schedule': 'Aligned sleep schedule',
        'cleanliness': 'Shared cleanliness expectations',
        'noise_level': 'Compatible room noise preference',
        'study_habits': 'Matching study routine',
        'visitor_habits': 'Aligned visitor boundaries',
        'interests': 'Overlapping personal interests',
    }
    diff_labels = {
        'sleep_schedule': 'Different bedtime rhythms',
        'cleanliness': 'Different tidiness pace',
        'noise_level': 'Different ambient noise preferences',
        'study_habits': 'Different study routines',
        'visitor_habits': 'Different guest visiting preferences',
        'interests': 'Diverse outside interests',
    }

    themes = [theme_labels[k] for k, v in sims.items() if v >= 0.75][:3]
    if not themes:
        themes = ['Complementary living preferences']

    lowest_key = min(sims, key=lambda k: sims[k])
    difference = diff_labels[lowest_key] if sims[lowest_key] < 0.85 else 'Highly aligned across all dimensions'

    return {
        'score': score,
        'themes': themes,
        'difference': difference,
    }


def recompute_suggestions_for_student(student, cycle: Optional[AllocationCycle] = None) -> List[RoommateSuggestion]:
    """
    Recomputes RoommateSuggestion records for `student` against all other consenting students.
    Only aggregate scores and high-level themes are persisted (never raw answers).
    """
    my_profile = RoommateProfile.objects.filter(student=student, consented=True, is_active=True).first()
    if not my_profile:
        RoommateSuggestion.objects.filter(target_student=student).delete()
        return []

    weights = get_compatibility_weights(cycle=cycle)
    others = (
        RoommateProfile.objects
        .filter(consented=True, is_active=True)
        .exclude(student=student)
        .select_related('student')
    )

    saved_ids = set(
        RoommateSuggestion.objects.filter(target_student=student, is_saved=True)
        .values_list('suggested_student_id', flat=True)
    )

    scored = []
    for other_profile in others:
        result = compute_pairwise_compatibility(my_profile, other_profile, weights=weights)
        scored.append((other_profile.student, result))

    scored.sort(key=lambda item: item[1]['score'], reverse=True)

    RoommateSuggestion.objects.filter(target_student=student).delete()
    created = []
    for idx, (other_student, res) in enumerate(scored):
        created.append(
            RoommateSuggestion.objects.create(
                target_student=student,
                suggested_student=other_student,
                compatibility_score=res['score'],
                align_items=res['themes'],
                difference=res['difference'],
                is_best_match=(idx == 0),
                is_saved=(other_student.id in saved_ids),
            )
        )
    return created
