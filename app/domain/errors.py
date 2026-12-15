"""Domain errors. The API layer maps these to HTTP status codes."""


class TripInProgress(Exception):
    pass


class BrokerUnavailable(Exception):
    pass


class TripNotFound(Exception):
    pass


class StudentNotFound(Exception):
    pass
