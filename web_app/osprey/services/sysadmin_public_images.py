"""projects_stats.images_public, edited by hand on the superuser "Public
images" tab of /sysadmin (one number per project, shown with its title).

Only projects that already have a projects_stats row are listed; the row is
created with the project (projects.new_project), so that is every project.
"""

from __future__ import annotations

from osprey import audit
from osprey import db


class PublicImagesError(ValueError):
    """A submitted value is not a whole number >= 0."""


def list_projects() -> list[dict]:
    """Every project with a stats row: title, status, images taken and public."""
    return db.run_query(
        "SELECT p.project_id, p.project_title, p.project_alias, p.project_status, "
        "       ps.images_taken, ps.images_public "
        "FROM projects p JOIN projects_stats ps ON (p.project_id = ps.project_id) "
        "ORDER BY p.project_status = 'Completed', p.project_title"
    )


def parse_form(form, projects: list[dict]) -> dict[int, int]:
    """{project_id: new images_public} for each listed project whose field
    differs from its current value. A blank field means 0."""
    changes = {}
    for p in projects:
        pid = int(p['project_id'])
        raw = form.get('images_public_{}'.format(pid))
        if raw is None:
            continue  # not in the submitted form (list changed since it was loaded)
        raw = raw.strip().replace(',', '')
        try:
            value = int(raw) if raw else 0
        except ValueError:
            raise PublicImagesError("{}: \"{}\" is not a whole number".format(
                p['project_title'] or pid, raw)) from None
        if value < 0:
            raise PublicImagesError("{}: the count cannot be negative".format(p['project_title'] or pid))
        if value != int(p['images_public'] or 0):
            changes[pid] = value
    return changes


def save(changes: dict[int, int], projects: list[dict]) -> None:
    """UPDATE each changed row and record it in the audit trail."""
    old = {int(p['project_id']): int(p['images_public'] or 0) for p in projects}
    for pid, value in changes.items():
        db.query_database_insert(
            "UPDATE projects_stats SET images_public = %(value)s WHERE project_id = %(pid)s",
            {'value': value, 'pid': pid})
        audit.record('update', 'project', 'images_public updated', project_id=pid,
                     note="images_public {} -> {}".format(old.get(pid), value),
                     details={'images_public_old': old.get(pid), 'images_public_new': value})
