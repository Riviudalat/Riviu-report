"""The local FastAPI server: the `app` instance, its middleware, static files and routers.

Routes live in `riviu/api/` (one router per concern), scan dispatch in `riviu.scan_service`,
the single-scan/source gates in `riviu.scan_state`, and the data directory plus legacy
selection in `riviu.server_context`. This module re-exports their public names so that
`riviu.app.<name>` keeps working; the mutable state names in `_STATE_OWNERS` are forwarded
to their owning module on both read and write (e.g. `riviu.app.EXCEL_DIR = path` updates
`riviu.server_context.EXCEL_DIR`), so every router sees one value.
"""

import os
import sys
import types
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from riviu import manager_comments, scan_service, scan_state, scheduler, server_context, server_mode
from riviu.api import (
    auth,
    comments,
    export,
    google,
    internal,
    pages,
    proxy,
    riviu_data,
    scan,
    scan_settings,
    schedule,
    security,
    sources,
    threads_session,
    tiktok_session,
)

# Public names kept importable from `riviu.app` (tests, older callers).
from riviu.api.export import export_report, report_partners  # noqa: F401
from riviu.api.google import (  # noqa: F401
    delete_google_service_account,
    google_oauth_login,
    google_oauth_status,
    push_google_sheet,
    sync_download_google_sheet,
    sync_google_sheet,
    upload_google_oauth_client,
    upload_google_service_account,
)
from riviu.api.pages import (  # noqa: F401
    api_version,
    favicon,
    index,
    logo_png,
    riviu_logo,
    static_asset_version,
    templates,
)
from riviu.api.proxy import get_proxy_list, save_proxy_list, test_proxy_list  # noqa: F401
from riviu.api.scan import scrape_history, websocket_endpoint  # noqa: F401
from riviu.api.security import (  # noqa: F401
    LOCAL_HOSTS,
    LOCAL_SESSION_COOKIE,
    LOCAL_SESSION_TOKEN,
    protect_local_api,
    trusted_local_request,
    valid_local_session,
)
from riviu.api.sources import (  # noqa: F401
    download_excel,
    list_files,
    load_source_preferences,
    normalize_source_preferences,
    preview_excel,
    save_source_preferences,
    select_file,
    source_preferences,
    source_preferences_path,
    summary_dashboard,
    update_source_preferences,
    upload_excel,
)
from riviu.api.threads_session import (  # noqa: F401
    bounded_session_body,
    delete_threads_session,
    import_threads_session,
    threads_session_status,
    verify_threads_session,
)
from riviu.api.tiktok_session import (  # noqa: F401
    delete_tiktok_session,
    import_tiktok_session,
    tiktok_session_status,
    verify_tiktok_session,
)
from riviu.google_sheets_sync import GoogleLoginRequired  # noqa: F401
from riviu.scan_service import (  # noqa: F401
    PROXY_VALIDATORS,
    SCAN_RUNNERS,
    RunEvents,
    finalize_unstarted_run,
    prepare_scan_start,
    push_scan_results,
    run_scraper_safely,
    run_threads_scan,
    run_tiktok_scan,
    scan_options,
    threads_proxy_error,
    tiktok_proxy_error,
    validate_proxy_start,
)
from riviu.scan_state import ConnectionManager, scan_running, source_mutation_blocked  # noqa: F401
from riviu.server_context import (  # noqa: F401
    complete_blocking,
    google_io,
    threads_session_manager,
    tiktok_session_manager,
)
from riviu.source_files import (  # noqa: F401
    SourceRequestError,
    content_disposition,
    current_google_sheet_source,
    default_sheet_for_file,
    ensure_selected_file,
    file_display_label,
    file_entries,
    publish_new_workbook,
    resolve_file_path,
    resolve_source_file,
    source_sheet_default,
    validate_platform,
    validate_workbook,
)
from riviu.store import config as store_config
from riviu.workbook_utils import ensure_data_dir

_STATE_OWNERS = {
    **{name: server_context for name in (
        "APP_RESOURCE_DIR", "EXCEL_DIR", "LOGO_PATH",
        "CURRENT_SELECTED_FILE", "CURRENT_SELECTED_SHEET", "CURRENT_SCAN_SHEET",
        "THREADS_SESSION", "THREADS_SESSION_ROOT", "TIKTOK_SESSION", "TIKTOK_SESSION_ROOT",
        "GOOGLE_IO_LOCK", "GOOGLE_LOGIN_LOCK",
    )},
    **{name: scan_state for name in (
        "manager", "SCRAPE_TASK", "SCAN_STARTING", "SOURCE_BUSY",
    )},
}


class _StateForwardingModule(types.ModuleType):
    def __getattr__(self, name):
        owner = _STATE_OWNERS.get(name)
        if owner is None:
            raise AttributeError(f"module {self.__name__!r} has no attribute {name!r}")
        return getattr(owner, name)

    def __setattr__(self, name, value):
        owner = _STATE_OWNERS.get(name)
        if owner is None:
            super().__setattr__(name, value)
        else:
            setattr(owner, name, value)

    def __delattr__(self, name):
        if name in _STATE_OWNERS:
            raise AttributeError(f"cannot delete forwarded state {name!r}")
        super().__delattr__(name)


sys.modules[__name__].__class__ = _StateForwardingModule


# Off unless RIVIU_SERVER_MODE=1; a server-mode process with missing settings must not
# come up without its login, so ServerModeError propagates and stops the import.
server_mode.activate_from_environment()
# RIVIU_STORAGE (default workbook); postgres only in server mode. StoreConfigError stops the import.
store_config.activate_from_environment()
# Riviu Manager comments in partner reports (server mode, off without RIVIU_DATA_COMMENTS_TOKEN_FILE).
manager_comments.activate_from_environment()

os.makedirs(server_context.EXCEL_DIR, exist_ok=True)

@asynccontextmanager
async def lifespan(_app):
    # Scheduled automatic runs and resuming a scan the previous process left unfinished
    # (riviu/scan_journal.py) exist only on a server. The resume starts first, so a slot
    # due at the same minute is skipped as busy.
    if server_mode.ACTIVE is not None:
        scan_service.schedule_resume()
        scheduler.start()
        manager_comments.start()
    try:
        yield
    finally:
        await scan_service.stop_resume()
        await scheduler.stop()
        await manager_comments.stop()


app = FastAPI(lifespan=lifespan)

_STATIC_DIR = os.path.join(server_context.APP_RESOURCE_DIR, "static")
if os.path.isdir(_STATIC_DIR):
    app.mount("/static", StaticFiles(directory=_STATIC_DIR), name="static")
# The React web app (frontend/, built by Vite into riviu/web/app with base /app/).
# Mounted even before the first build (check_dir=False), so a build made while the server runs is served.
app.mount("/app", StaticFiles(directory=pages.WEB_APP_DIR, check_dir=False), name="web-app")

app.middleware("http")(security.protect_local_api)

for _router in (
    auth.router,
    pages.router,
    sources.router,
    google.router,
    proxy.router,
    export.router,
    threads_session.router,
    tiktok_session.router,
    scan.router,
    schedule.router,
    scan_settings.router,
    internal.router,
    riviu_data.router,
    comments.router,
):
    app.include_router(_router)

ensure_data_dir(server_context.EXCEL_DIR)
