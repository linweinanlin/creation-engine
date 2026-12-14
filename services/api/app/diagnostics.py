import logging
import re
import traceback
from pathlib import PureWindowsPath
from typing import Iterable


_DATA_IMAGE = re.compile(r"data:image/[a-z0-9.+-]+;base64,[a-z0-9+/=_-]+", re.IGNORECASE)
_CREDENTIAL = re.compile(r"\bbearer\s+[^\s\"'<>]+|\b(?:sk|ak)-[a-z0-9_-]{12,}", re.IGNORECASE)
_ABSOLUTE_PATH = re.compile(
    r"(?<![\w/])(?:[a-z]:[\\/]|\\\\|/(?![\s/]))[^\r\n\t\"'<>|;，。；]+",
    re.IGNORECASE,
)


def redact_error_message(message: str, secrets: Iterable[str]) -> str:
    for secret in sorted(filter(None, secrets), key=len, reverse=True):
        message = message.replace(secret, "[credential]")
    message = _DATA_IMAGE.sub("[image data]", message)
    message = _CREDENTIAL.sub("[credential]", message)
    return _ABSOLUTE_PATH.sub("[local path]", message)[:500]


def log_exception(logger: logging.Logger, context: str, error: BaseException) -> None:
    # SDK exception messages and source lines can include requests, credentials or image data.
    stacks = []
    visited = set()
    current = error
    while current is not None and id(current) not in visited:
        visited.add(id(current))
        frames = [
            f'  File "{PureWindowsPath(frame.f_code.co_filename).name}", line {line}, in {frame.f_code.co_name}'
            for frame, line in traceback.walk_tb(current.__traceback__)
        ]
        stacks.append("\n".join(["Traceback (most recent call last):", *frames, type(current).__name__]))
        current = current.__cause__ or (None if current.__suppress_context__ else current.__context__)
    logger.error("%s\n%s", context, "\nCaused by:\n".join(stacks))
