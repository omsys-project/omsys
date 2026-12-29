"""The worker that runs one backend step in the backend's environment (ADR 0052).

Started by the runner as ``python -m omsys.pipeline.internal.worker REQUEST RESPONSE``.
It reads the request, imports the backend from its ``module:attribute`` reference,
runs the step and writes the result, or the exception the step raised, as the
response. It exits with status 0 when a response was written, whatever it says.
"""

from __future__ import annotations

import importlib
import signal
import sys
import traceback
from pathlib import Path
from types import FrameType

from omsys.pipeline.interfaces import Message
from omsys.pipeline.internal.runner import (
    StepError,
    StepRequest,
    StepResponse,
    decode_arguments,
)


def load_backend(reference: str) -> object:
    """Import ``module:attribute`` and call it to make the backend."""
    module_name, _, attribute = reference.partition(":")
    factory = getattr(importlib.import_module(module_name), attribute)
    return factory()


def handle(request: StepRequest) -> StepResponse:
    """Run the requested step and wrap its result or exception."""
    try:
        backend = load_backend(request.backend)
        arguments = decode_arguments(request.step, request.arguments, request.role)
        result = getattr(backend, request.step)(**arguments)
        if not isinstance(result, Message):
            raise TypeError(f"step {request.step!r} returned {type(result).__name__}")
        return StepResponse(result=result.model_dump(mode="json"))
    except Exception as err:
        return StepResponse(
            error=StepError(
                type=type(err).__name__, message=str(err), traceback=traceback.format_exc()
            )
        )


def _terminated(number: int, frame: FrameType | None) -> None:
    """End the worker by an exception, so the step stops the engine it started."""
    signal.signal(signal.SIGTERM, signal.SIG_IGN)  # once: nothing interrupts the clean-up
    raise SystemExit(128 + number)


def main(argv: list[str]) -> int:
    """Read the request file, run the step, write the response file."""
    signal.signal(signal.SIGTERM, _terminated)
    request_path, response_path = (Path(arg) for arg in argv)
    request = StepRequest.from_json(request_path.read_bytes())
    response = handle(request)
    response_path.write_text(response.to_json(), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
