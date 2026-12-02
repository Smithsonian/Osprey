"""Ongoing projects whose statistics have not changed recently (sysadmin only).

Used to notice when osprey_worker has stopped processing a project: after
each folder the worker triggers folder_stats.recalculate_project_stats(),
which rolls counts up into projects_stats, so projects_stats.updated_at is
the last time the project's numbers moved.

Limits of this signal:
- MySQL bumps an ON UPDATE timestamp only when a value actually changes, so
  a project with no new deliveries looks the same as one whose worker died.
  Give quiet projects a longer limit, or turn them off (see below).
- Saving the edit-project form also changes projects_stats (collex_total and
  so on), which can hide a stalled worker for one cycle. The nightly
  refresh_project_stats only changes it when the counts differ.

Watched projects: project_status = 'Ongoing' and not skip_project (the same
set the nightly refresh covers). Limit in hours: settings.project_stale_hours
(default 72), overridden per project by a projects_settings row with
project_setting = 'stale_alert_hours'; a value of 0 turns the alert off for
that project.
"""

from cache import cache
import settings
from osprey.db import run_query

DEFAULT_STALE_HOURS = 72
SETTING_NAME = 'stale_alert_hours'
COUNT_CACHE_SECONDS = 60

# One row per watched project with its effective limit. projects_settings is
# unique on (project_id, project_setting, settings_value), so a project could
# have several stale_alert_hours rows: MAX() keeps one.
_WATCHED = """
    SELECT p.project_id, p.project_alias, p.project_title,
           ps.updated_at AS last_update,
           COALESCE(o.limit_hours, %(default_hours)s) AS limit_hours,
           TIMESTAMPDIFF(HOUR, ps.updated_at, NOW()) AS hours_since
    FROM projects p
    LEFT JOIN projects_stats ps ON ps.project_id = p.project_id
    LEFT JOIN (
        SELECT project_id, MAX(CAST(settings_value AS UNSIGNED)) AS limit_hours
        FROM projects_settings
        WHERE project_setting = %(setting)s
        GROUP BY project_id
    ) o ON o.project_id = p.project_id
    WHERE p.project_status = 'Ongoing' AND p.skip_project IS NOT True
"""

# Compared in SQL so both sides use the DB session time zone.
_STALE_FILTER = (
    "w.limit_hours > 0 AND (w.last_update IS NULL "
    "OR w.last_update < NOW() - INTERVAL w.limit_hours HOUR)"
)


def default_hours():
    try:
        hours = int(getattr(settings, 'project_stale_hours', DEFAULT_STALE_HOURS))
    except (TypeError, ValueError):
        return DEFAULT_STALE_HOURS
    return hours if hours >= 0 else DEFAULT_STALE_HOURS


def _params():
    return {'default_hours': default_hours(), 'setting': SETTING_NAME}


def stale_projects():
    """Stale watched projects, oldest first, plus how many projects are watched."""
    params = _params()
    rows = run_query(
        "SELECT w.* FROM (" + _WATCHED + ") w WHERE " + _STALE_FILTER
        + " ORDER BY w.last_update IS NOT NULL, w.last_update, w.project_alias",
        params,
    )
    watched = run_query(
        "SELECT COUNT(*) AS n FROM (" + _WATCHED + ") w WHERE w.limit_hours > 0",
        params,
    )
    return {
        'projects': rows,
        'watched': int(watched[0]['n'] or 0) if watched else 0,
        'default_hours': params['default_hours'],
        'setting': SETTING_NAME,
    }


@cache.memoize(timeout=COUNT_CACHE_SECONDS)
def stale_count():
    """Number of stale watched projects, for the badge on the sysadmin nav."""
    rows = run_query(
        "SELECT COUNT(*) AS n FROM (" + _WATCHED + ") w WHERE " + _STALE_FILTER,
        _params(),
        log_vals=False,
    )
    return int(rows[0]['n'] or 0) if rows else 0
