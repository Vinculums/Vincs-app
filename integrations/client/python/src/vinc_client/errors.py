from __future__ import annotations

from typing import Any


class VincError(Exception):

    def __init__(self, code: str, message: str, *, status: int | None = None,
                 request_id: str = "", details: dict[str, Any] | None = None,
                 retry_after: float | None = None) -> None:
        super().__init__(f"{code}: {message}" if message else code)
        self.code = code
        self.message = message
        self.status = status
        self.request_id = request_id
        self.details = details or {}
        self.retry_after = retry_after


class VincAuthError(VincError):
    pass


class VincNotFound(VincError):
    pass


class VincInvalidArgument(VincError):
    pass


class VincRoleChanged(VincInvalidArgument):
    pass


class VincQuotaExceeded(VincError):
    pass


class VincUnavailable(VincError):
    pass


class VincPartialWrite(VincError):

    def __init__(self, message: str, result: dict[str, Any]) -> None:
        super().__init__("partial_write", message, details={"warnings": result.get("warnings")})
        self.result = result


_BY_STATUS: dict[int, type[VincError]] = {
    400: VincInvalidArgument, 401: VincAuthError, 403: VincAuthError,
    404: VincNotFound, 405: VincInvalidArgument, 409: VincInvalidArgument,
    413: VincInvalidArgument, 429: VincQuotaExceeded,
}


def error_class(status: int, code: str | None = None) -> type[VincError]:
    if status >= 500:
        return VincUnavailable
    if status == 409 and code == "role_changed":
        return VincRoleChanged
    return _BY_STATUS.get(status, VincError)
