class ServiceError(Exception):
    """Base class for business-rule errors raised by services.

    Services don't know about HTTP; `app.main` maps these to status codes.
    """

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class NotFoundError(ServiceError):
    pass


class ConflictError(ServiceError):
    pass
