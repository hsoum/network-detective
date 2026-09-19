"""Shared pytest options: live tests need a running NIKA session, given with --session or ND_SESSION."""
import os                                                            # read the ND_SESSION environment variable
import pytest                                                        # fixtures and command-line options


def pytest_addoption(parser):                                        # extra option on the pytest command line
    parser.addoption("--session", default=os.environ.get("ND_SESSION", ""),  # session id, empty when none given
                     help="NIKA session id for tests marked live")   # shown by pytest --help


@pytest.fixture(scope="session")                                     # one Lab object shared by every live test in a run
def lab(request):                                                    # live tests take `lab` as an argument
    sid = request.config.getoption("--session")                      # the session the user pointed at
    if not sid:                                                      # no session given
        pytest.skip("live test: pass --session <id> or set ND_SESSION")  # skip instead of failing
    from lab import Lab                                              # imported here so offline runs never need docker
    return Lab(sid)                                                  # bound to that session's containers
