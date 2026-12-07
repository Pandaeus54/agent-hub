"""agent-hub errors and exit codes.

Exit codes follow sysexits.h, as designed in SPIKE-RESULT.md section 4.
"""

EXIT_OK = 0
EXIT_GENERAL = 1
EXIT_MISUSE = 2
EXIT_USAGE = 64
EXIT_DATA = 65
EXIT_UNAVAILABLE = 69
EXIT_IO = 74
EXIT_PERMISSION = 77
EXIT_CONFIG = 78


class HubError(Exception):
    """An error raised by the core. Carries everything the JSON envelope needs."""

    def __init__(self, code, message, suggestion="", details=None,
                 exit_code=EXIT_GENERAL):
        super().__init__(message)
        self.code = code
        self.message = message
        self.suggestion = suggestion
        self.details = details if details is not None else {}
        self.exit_code = exit_code


class AdapterError(Exception):
    """An error raised by an adapter handler.

    The core converts this into the same envelope shape as HubError.
    Adapters never choose an exit code for the process; they only name
    the failure, and the core maps it.
    """

    def __init__(self, code, message, suggestion="", details=None,
                 exit_code=EXIT_GENERAL):
        super().__init__(message)
        self.code = code
        self.message = message
        self.suggestion = suggestion
        self.details = details if details is not None else {}
        self.exit_code = exit_code
