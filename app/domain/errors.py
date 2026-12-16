"""Domain errors. The API layer maps these to HTTP status codes."""


class CatalogNotFound(Exception):
    pass


class CatalogConflict(Exception):
    pass


class CatalogInvalid(Exception):
    pass


class TripInProgress(Exception):
    pass


class BrokerUnavailable(Exception):
    pass


class TripNotFound(Exception):
    pass


class StudentNotFound(Exception):
    pass
