import logging

from app.log_redaction import RedactAccessToken, install


def render(logger: logging.Logger, caplog, *args) -> str:
    with caplog.at_level(logging.INFO, logger=logger.name):
        logger.info(*args)
    return caplog.records[-1].getMessage()


def test_the_token_is_removed_from_websocket_log_lines(caplog) -> None:
    logger = logging.getLogger("uvicorn.error")
    install()
    install()  # idempotent
    assert sum(isinstance(f, RedactAccessToken) for f in logger.filters) == 1
    caplog.handler.addFilter(RedactAccessToken())  # caplog's handler sits below the logger

    line = render(
        logger, caplog, '%s - "WebSocket %s" [accepted]', "1.2.3.4:5",
        "/trips/t/students/s/location?access_token=eyJ.abc.def&other=1",
    )

    assert "eyJ" not in line and "access_token=[redacted]&other=1" in line


def test_other_log_lines_are_untouched(caplog) -> None:
    logger = logging.getLogger("uvicorn.error")
    install()

    assert render(logger, caplog, "plain %s", "message") == "plain message"
