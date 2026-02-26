import logging
from pathlib import Path


class _JobIdFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if not hasattr(record, "job_id"):
            record.job_id = "na"
        return True


def setup_logging(log_dir: Path) -> None:
    log_dir.mkdir(parents=True, exist_ok=True)
    root_logger = logging.getLogger()
    root_logger.handlers.clear()
    root_logger.setLevel(logging.INFO)
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(name)s [job_id=%(job_id)s] %(message)s")
    handlers = [
        logging.FileHandler(log_dir / "app.log", encoding="utf-8"),
        logging.StreamHandler(),
    ]
    job_id_filter = _JobIdFilter()
    for handler in handlers:
        handler.setFormatter(formatter)
        handler.addFilter(job_id_filter)
        root_logger.addHandler(handler)
