"""Hosting scope recovery without weakening the exported ALL_BOOKABLE guard."""
from calendar import monthrange
from dataclasses import replace
from .shared.scope import BOOKING_POLICY, MonitoringScope, next_calendar_month_same_day

VERIFIED_SUBSET = 'KATSUSHIKA_VERIFIED_CORRESPONDING_DATES_SUBSET_V1'


def resolve_public_scope(*, anchor, policy_path=BOOKING_POLICY):
    try:
        return MonitoringScope().resolve(anchor=anchor, policy_path=policy_path)
    except ValueError as error:
        end = next_calendar_month_same_day(anchor)
        ambiguous_tail = (anchor.day == monthrange(anchor.year, anchor.month)[1]
                          and anchor.day < monthrange(end.year, end.month)[1])
        if str(error) != 'BOOKABLE_BOUNDARY_UNVERIFIED' or not ambiguous_tail:
            raise
        # Revalidate the policy in CUSTOM resolution; a missing/tampered policy
        # must never be bypassed. Only the existing corresponding date is known.
        # The extra next-month days remain UNVERIFIED, not reserved/unavailable.
        subset = MonitoringScope('CUSTOM', end_date=end).resolve(
            anchor=anchor, policy_path=policy_path)
        return replace(subset, boundary_source=VERIFIED_SUBSET)
