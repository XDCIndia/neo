"""The result grades. One place, so the API, the viewer and the exit code agree."""

PASS = "PASS"                  # checked, and right
FAIL = "FAIL"                  # checked, and wrong
UNSUPPORTED = "UNSUPPORTED"    # the client says it does not have this feature
UNCLEAR = "UNCLEAR"            # an answer that proves nothing either way
ERROR = "ERROR"                # the check could not run (network, crash, bad setup)
NOT_TESTED = "NOT TESTED"      # something the check needs was not supplied
NA = "N/A"                     # the check has no meaning for this client

ALL = (PASS, FAIL, UNSUPPORTED, UNCLEAR, ERROR, NOT_TESTED, NA)
BAD = (FAIL, ERROR)            # these make the run exit with code 1


def of(result):
    """Grade of a stored result. Results written by hive only carry `pass`."""
    s = result.get("status")
    if s in ALL:
        return s
    if result.get("timeout"):
        return ERROR
    return PASS if result.get("pass") else FAIL


def tally(statuses):
    out = {}
    for s in statuses:
        out[s] = out.get(s, 0) + 1
    return {s: out[s] for s in ALL if s in out}
