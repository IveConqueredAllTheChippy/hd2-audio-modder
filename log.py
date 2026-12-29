import logging
import logging.handlers
import os
import sys


default_formatter = logging.Formatter(
    "{time:\"%(asctime)s\","
    "level:\"%(levelname)s\","
    "filename:\"%(filename)s\","
    "function:\"%(funcName)s\"," 
    "lineno:%(lineno)d,"
    "msg:\"%(message)s\"}"
)

if getattr(sys, "frozen", False):
    log_folder = os.path.dirname(os.path.abspath(sys.argv[0]))
else:
    log_folder = os.path.dirname(os.path.abspath(__file__))

try:
    default_file_handler = logging.handlers.RotatingFileHandler(os.path.join(log_folder, "log.txt"), backupCount=2, encoding="utf-8")
except OSError: # read only folder
    default_file_handler = logging.NullHandler()
try:
    default_file_handler.doRollover()
except:
    pass
default_file_handler.setLevel(logging.INFO)
default_file_handler.setFormatter(default_formatter)

default_stream_handler = logging.StreamHandler()
default_stream_handler.setLevel(logging.ERROR)
default_stream_handler.setFormatter(default_formatter)


def get_logger():
    logger: logging.Logger | None = None

    def _get_logger():
        nonlocal logger
        if logger != None:
            return logger

        logger = logging.getLogger()
        logger.setLevel(logging.INFO)
        
        logger.addHandler(default_file_handler)
        logger.addHandler(default_stream_handler)

        return logger

    return _get_logger


logger = get_logger()()
