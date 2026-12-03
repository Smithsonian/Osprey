"""File ID validation and static preview path helpers."""

import logging
import os
from urllib.parse import quote
from uuid import UUID

import requests
from flask import url_for

import settings
from osprey.db import run_query

logger = logging.getLogger(__name__)


def check_file_id(file_id=None):
    """Return (file_id, uid) or (False, False) for int or UUID file identifiers."""
    if file_id is None:
        return False, False
    try:
        file_id = int(file_id)
        file_id_type = "int"
    except ValueError:
        try:
            file_uid = UUID(file_id, version=4)
            file_id_type = "uuid"
        except ValueError:
            return False, False
    if file_id_type == "uuid":
        rows = run_query("SELECT file_id FROM files WHERE uid = %(uid)s", {'uid': file_uid})
        if len(rows) == 0:
            return False, False
        return rows[0]['file_id'], file_uid
    rows = run_query("SELECT uid FROM files WHERE file_id = %(file_id)s", {'file_id': file_id})
    if len(rows) == 0:
        return False, False
    return file_id, rows[0]['uid']


def _preview_base_path(folder_id, file_id, transcription=False):
    if transcription:
        return f"image_previews/{folder_id}"
    return f"image_previews/folder{folder_id}"


_PREVIEWS_PREFIX = "image_previews/"


def previews_remote():
    """True when settings.previews_url points the image_previews folder at another host."""
    return bool(getattr(settings, 'previews_url', ''))


def preview_src(path):
    """Browser URL for a static-relative preview path.

    image_previews/... paths go to settings.previews_url when it is set; the
    file name is URL-quoted since full-size JPGs are named after the original
    file. Anything else (na_*.png placeholders, or every path when
    previews_url is empty) is served from this app's static folder.
    """
    if previews_remote() and path and path.startswith(_PREVIEWS_PREFIX):
        rel = path[len(_PREVIEWS_PREFIX):]
        head, _, name = rel.rpartition('/')
        rel = f"{head}/{quote(name)}" if head else quote(name)
        return f"{settings.previews_url.rstrip('/')}/{rel}"
    return url_for('static', filename=path)


def static_preview_path(folder_id, file_id, size="160", transcription=False):
    """Return a static/ relative path for a sized preview, or na_{size}.png fallback.

    With a remote previews_url the file can't be checked here: the path is
    returned as-is (the page falls back to a placeholder if it 404s). The
    worker only writes 160 and 800 px previews, so other sizes use the 800.
    """
    if previews_remote():
        remote_size = "160" if str(size) == "160" else "800"
        return f"{_preview_base_path(folder_id, file_id, transcription)}/{remote_size}/{file_id}.jpg"
    path = f"{_preview_base_path(folder_id, file_id, transcription)}/{size}/{file_id}.jpg"
    if os.path.isfile(f"static/{path}"):
        return path
    if size in ("160", "200", "600", "800", "1200"):
        return f"na_{size}.png"
    return "na_160.png"


def resolve_static_preview_fallback(folder_id, file_id, transcription=False):
    """Prefer 800px, then 160px; return relative static path or None if neither exists."""
    base = _preview_base_path(folder_id, file_id, transcription)
    if previews_remote():
        return f"{base}/800/{file_id}.jpg"
    for size in ("800", "160"):
        path = f"{base}/{size}/{file_id}.jpg"
        if os.path.isfile(f"static/{path}"):
            return path
    return None


def _remote_fullsize_path(base, file_id, file_name):
    """Full-size JPG on the remote previews host: named after the file, like Cantaloupe's source."""
    if file_name:
        return f"{base}/{file_name}.jpg"
    logger.warning("No file_name for remote full-size preview of file_id=%s; using %s.jpg", file_id, file_id)
    return f"{base}/{file_id}.jpg"


def static_fullsize_path(folder_id, file_id, transcription=False, file_name=None):
    """Return the best available static path for a full-size JPG preview."""
    base = _preview_base_path(folder_id, file_id, transcription)
    if previews_remote():
        return _remote_fullsize_path(base, file_id, file_name)
    for candidate in (
        f"{base}/{file_id}.jpg",
        f"{base}/600/{file_id}.jpg",
        f"{base}/160/{file_id}.jpg",
    ):
        if os.path.isfile(f"static/{candidate}"):
            return candidate
    return static_preview_path(folder_id, file_id, size="600", transcription=transcription)


def sysadmin_download_paths(folder_id, file_id, transcription=False, file_name=None):
    """Return {'800': path|None, 'full': path|None} for files that exist on disk.

    Unlike static_fullsize_path, there is no fallback to smaller sizes or
    na_*.png placeholders: a missing file yields None. With a remote
    previews_url both paths are returned unchecked.
    """
    base = _preview_base_path(folder_id, file_id, transcription)
    if previews_remote():
        return {'800': f"{base}/800/{file_id}.jpg",
                'full': _remote_fullsize_path(base, file_id, file_name)}
    out = {}
    for key, path in (('800', f"{base}/800/{file_id}.jpg"), ('full', f"{base}/{file_id}.jpg")):
        out[key] = path if os.path.isfile(f"static/{path}") else None
    return out


def attach_preview_paths(file_details, file_id, transcription=False):
    """Add preview_img_path, preview_img_path_600, and fullsize_img_path to file_details."""
    if transcription:
        folder_id = file_details['folder_transcription_id']
    else:
        folder_id = file_details['folder_id']
    file_details['preview_img_path'] = static_preview_path(
        folder_id, file_id, size="160", transcription=transcription
    )
    file_details['preview_img_path_600'] = static_preview_path(
        folder_id, file_id, size="600", transcription=transcription
    )
    file_details['fullsize_img_path'] = static_fullsize_path(
        folder_id, file_id, transcription=transcription, file_name=file_details.get('file_name')
    )
    file_details['preview_fallback_path'] = resolve_static_preview_fallback(
        folder_id, file_id, transcription=transcription
    )
    return file_details


def _iiif_disk_dir(folder_id, transcription=False):
    if transcription:
        return str(folder_id)
    return f"folder{folder_id}"


def _iiif_manifest_id(folder_id, file_name, transcription=False):
    prefix = _iiif_disk_dir(folder_id, transcription)
    return f"{prefix}__{file_name}"


def _iiif_url_is_remote(iiif_base):
    """True when iiif_url points at another host (absolute or scheme-relative URL)."""
    return iiif_base.lower().startswith(('http://', 'https://', '//'))


def _iiif_info_available(info_url):
    """True when the IIIF server answers info_url with 200 and a JSON object."""
    if info_url.startswith('//'):
        info_url = 'https:' + info_url
    timeout = getattr(settings, 'iiif_check_timeout', 5)
    try:
        resp = requests.get(info_url, timeout=timeout)
        return resp.status_code == 200 and isinstance(resp.json(), dict)
    except (requests.RequestException, ValueError) as exc:
        logger.warning("IIIF info.json check failed for %s: %s", info_url, exc)
        return False


def _dzi_available(preview_base, file_id):
    """Return True if a DZI manifest exists for this file."""
    return os.path.isfile(f"static/{preview_base}/{file_id}.dzi")


def resolve_image_viewer(folder_id, file_id, file_name, *, transcription=False):
    """Resolve DZI or IIIF OpenSeadragon source for a file preview.

    Returns zoom_exists (0=none, 1=DZI, 2=IIIF), zoom_filename, and iiif_image.
    """
    preview_base = _preview_base_path(folder_id, file_id, transcription)
    zoom_exists = 0
    zoom_filename = None
    iiif_image = None

    if _dzi_available(preview_base, file_id):
        zoom_exists = 1
        zoom_filename = f"../../static/{preview_base}/{file_id}.dzi"

    if settings.iiif_enabled:
        # settings.py files that predate iiif_url keep the old default
        iiif_base = (getattr(settings, 'iiif_url', '') or '/iiif/3').rstrip('/')
        iiif_dir = _iiif_disk_dir(folder_id, transcription)
        manifest_id = _iiif_manifest_id(folder_id, file_name, transcription)
        info_url = f"{iiif_base}/{manifest_id}/info.json"
        if _iiif_url_is_remote(iiif_base) and not getattr(settings, 'iiif_check_path', True):
            # Remote IIIF server whose images are not mounted locally: ask it.
            iiif_found = _iiif_info_available(info_url)
            logger.info(
                "IIIF lookup for file_id=%s: info_url=%s found=%s",
                file_id, info_url, iiif_found,
            )
        else:
            jpg_path = f"{settings.iiif_path}/{iiif_dir}/{file_name}.jpg"
            iiif_found = os.path.isfile(jpg_path)
            logger.info(
                "IIIF lookup for file_id=%s: jpg_path=%s found=%s",
                file_id, jpg_path, iiif_found,
            )
        if iiif_found:
            zoom_exists = 2
            iiif_image = info_url
    else:
        logger.info("IIIF lookup for file_id=%s: skipped (iiif_enabled=False)", file_id)

    return {
        "zoom_exists": zoom_exists,
        "zoom_filename": zoom_filename,
        "iiif_image": iiif_image,
    }
