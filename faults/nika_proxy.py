"""Cable-proxy helper, run by NIKA's own interpreter: splice a lossy cable into a link, look for it, take it out."""

import sys                                                           # command-line arguments and exit status
import docker                                                        # NIKA depends on it: used to read a proxy's qdisc and to list the proxies of one lab
from nika.utils.session import Session                               # NIKA's record of a running lab
from nika.problems.registry import get_problem_instance              # builds a problem bound to that lab
from nika.runtime.factory import resolve_backend                     # kathara or containerlab, as the session says
from nika.runtime.kathara.vde_proxy import KatharaVdeFaultProxy      # the proxy that NIKA splices into a link

USAGE = """usage: nika_proxy.py SESSION_ID ACTION [HOST INTF [PCT]]
  loss HOST INTF PCT   splice a proxy into the cable and drop PCT % of frames sent from HOST toward the peer
  discover HOST INTF   print "proxy" when that cable has a proxy, else "none"
  qdisc HOST INTF      print the proxy's qdisc (what it does to frames), or "none"
  remove HOST INTF     put the original cable back ("removed" or "nothing to remove")
  remove_all           remove every proxy of this lab ("removed N" or "nothing to remove")"""  # help text
MAX_INTERFACES = 16                                                  # eth0 .. eth15 are tried when a proxy must be matched to its link


def controller(session_id: str):                                     # build the proxy controller bound to one running session
    """Return (proxy controller, lab name) for the session, the way `nika failure inject` builds its own."""
    s = Session()                                                    # empty session object
    s.load_running_session(session_id=session_id)                    # fill it from runtime/sessions/<id>.json
    params = dict(s.scenario_params)                                 # scenario settings recorded at env run (size, backend, ...)
    params.setdefault("backend", resolve_backend({k: v for k, v in s.__dict__.items() if k != "store"}))  # same rule inject uses
    problem = get_problem_instance(["link_packet_corruption"], s.scenario_name, **params)  # any link problem gives a bound runtime
    return KatharaVdeFaultProxy(problem.runtime), problem.runtime.lab_name  # controller and the label NIKA puts on this lab's proxies


def qdisc_of(state) -> str:                                          # what the proxy does to frames, read from the proxy container itself
    """The proxy's qdisc on eth1 (the port toward the peer), as one line of `tc qdisc show`."""
    proxy = docker.from_env().containers.get(state.proxy_id)         # the hidden container
    result = proxy.exec_run(["tc", "qdisc", "show", "dev", "eth1"])  # same command NIKA uses to verify
    return " ".join(result.output.decode(errors="ignore").split())   # one line, single spaces


def find_state(ctl, container):                                      # match a proxy container to the link it sits on
    """The proxy state of `container`: try every interface of its endpoint node until discover() returns this very proxy."""
    node = container.labels["nika.endpoint_node"]                    # NIKA labels each proxy with the node it was inserted on
    for number in range(MAX_INTERFACES):                             # the interface is not in the labels, so try them in turn
        try:                                                         # an interface that does not exist or is not a point-to-point link raises
            state = ctl.discover(node, f"eth{number}")               # proxy on this interface, or None
        except Exception:                                            # not a cable that can carry a proxy
            continue                                                 # try the next interface
        if state is not None and state.proxy_id == container.id:     # found the proxy we are looking for
            return state                                             # its state is what remove() needs
    return None                                                      # no interface matched: an orphan


def remove_all(ctl, lab_name: str) -> int:                           # take every proxy of this lab out
    """Remove each proxy container labelled with this lab's name; returns how many were removed."""
    client = docker.from_env()                                       # docker client
    proxies = client.containers.list(all=True, filters={"label": [f"nika.lab_name={lab_name}", "nika.fault_proxy"]})  # this lab's only
    for container in proxies:                                        # one by one
        state = find_state(ctl, container)                           # which link is it on
        if state is None:                                            # cannot say which link: refuse to guess
            raise RuntimeError(f"proxy {container.name} does not match any link of {lab_name}")  # fail loudly
        ctl.remove(state)                                            # reattach both ends to the original network and delete the proxy
    return len(proxies)                                              # how many were taken out


def main(argv: list[str]) -> int:                                    # entry point: argv = [SESSION_ID, ACTION, ...]
    """Run one action and print one line of result; exit status 0 on success, 1 on error."""
    args = argv                                                      # SESSION_ID ACTION [HOST INTF [PCT]]
    if len(args) < 2 or args[1] not in ("loss", "discover", "qdisc", "remove", "remove_all"):  # session and a known action
        print(USAGE, file=sys.stderr)                                # tell the caller what was expected
        return 2                                                     # usage error
    session_id, action = args[0], args[1]                            # which lab, what to do
    ctl, lab_name = controller(session_id)                           # controller bound to the session
    if action == "remove_all":                                       # no host or interface needed
        n = remove_all(ctl, lab_name)                                # take them all out
        print(f"removed {n}" if n else "nothing to remove")          # one line for the log
        return 0                                                     # done
    host, intf = args[2], args[3]                                    # the link is named by one endpoint
    if action == "loss":                                             # our own fault
        state = ctl.insert(host, intf)                               # splice a proxy container into the link
        ctl.set_netem_loss(state, int(args[4]))                      # drop this % of frames leaving the proxy toward the peer
        print("inserted", state.proxy_id[:12])                       # short container id, for the log
        return 0                                                     # done
    state = ctl.discover(host, intf)                                 # proxy on this link, or None
    if action == "discover":                                         # is there one?
        print("proxy" if state else "none")                          # one word
    elif action == "qdisc":                                          # what does it do?
        print(qdisc_of(state) if state else "none")                  # its qdisc line
    else:                                                            # remove
        if state:                                                    # only when there is one
            ctl.remove(state)                                        # reattach both ends to the original network, delete the proxy
        print("removed" if state else "nothing to remove")           # outcome for the log
    return 0                                                         # done


if __name__ == "__main__":                                           # run as a script by NIKA's interpreter
    sys.exit(main(sys.argv[1:]))                                     # exit status = result of the action
