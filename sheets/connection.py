class LegacySpreadsheetIntegrationDisabled(RuntimeError):
    """Raised when retired Google Sheet code is called."""


def connect_spreadsheet(*_args, **_kwargs):
    """Reject every legacy spreadsheet connection attempt."""

    raise LegacySpreadsheetIntegrationDisabled(
        "Google Sheet integration is retired; Seller Workspace is the source of truth"
    )
