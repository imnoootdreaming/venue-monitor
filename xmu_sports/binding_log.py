"""One UTF-8 diagnostic file per binding attempt."""
from contextlib import contextmanager
from datetime import datetime
import logging
from pathlib import Path
import time
from uuid import uuid4

DIRECTORY = Path(__file__).resolve().parents[1] / "logs"
LOG = logging.getLogger("venue.binding")
# Only errors defined by the binding workflow may be copied verbatim.
WINDOW_ERRORS = {
    "mini_program_window_not_unique_or_not_open", "interactive_desktop_locked_or_unavailable",
    "window_changed_while_restoring", "mini_program_foreground_activation_failed",
    "page_or_data_did_not_become_ready", "normal_entry_identity_not_available", "wrong_stadium",
}


@contextmanager
def attempt(campus, sports):
    DIRECTORY.mkdir(parents=True, exist_ok=True)
    filename = f"binding-{datetime.now():%Y%m%d-%H%M%S}-{uuid4().hex[:8]}.log"
    handler = logging.FileHandler(DIRECTORY / filename, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    previous = LOG.level
    LOG.setLevel(logging.INFO)
    LOG.addHandler(handler)
    try:
        with step(f"账号绑定（{campus}，{'、'.join(sports)}）"):
            yield
    finally:
        LOG.removeHandler(handler)
        LOG.setLevel(previous)
        handler.close()


@contextmanager
def step(label):
    start = time.monotonic()
    LOG.info("开始 %s", label)
    try:
        yield
    except Exception as exc:
        reason = str(exc) if type(exc) is RuntimeError and str(exc) in WINDOW_ERRORS else type(exc).__name__
        LOG.error("失败 %s，耗时 %.2f 秒，原因 %s", label, time.monotonic() - start, reason)
        raise
    else:
        LOG.info("完成 %s，耗时 %.2f 秒", label, time.monotonic() - start)
