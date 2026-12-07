from __future__ import annotations


class AppError(Exception):
    status = 400

    def __init__(self, code: str, message: str, status: int | None = None, **extra):
        super().__init__(message)
        self.code = code
        self.message = message
        self.extra = extra
        if status:
            self.status = status

    def to_dict(self) -> dict:
        return {"error": self.code, "message": self.message, **self.extra}


class NotFound(AppError):
    status = 404


class Forbidden(AppError):
    status = 403


class Unauthorized(AppError):
    status = 401


class Locked(AppError):
    """Licença ausente/expirada/adulterada: o app inteiro fica bloqueado (HTTP 423)."""
    status = 423


class Conflict(AppError):
    status = 409
