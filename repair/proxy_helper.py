"""Run with NIKA's own interpreter: look for NIKA's hidden cable proxy on a list of links, remove the first one found."""
import sys                                                                   # command-line arguments
from nika.utils.session import Session                                       # NIKA's record of a running lab
from nika.problems.registry import get_problem_instance                      # builds a problem bound to that lab
from nika.runtime.factory import resolve_backend                             # kathara or containerlab, as the session says
from nika.runtime.kathara.vde_proxy import KatharaVdeFaultProxy              # the proxy that NIKA splices into a link


def controller(session_id: str) -> KatharaVdeFaultProxy:                     # proxy controller bound to one running session
    session = Session()                                                      # empty session object
    session.load_running_session(session_id=session_id)                      # fill it from NIKA's runtime/sessions/<id>.json
    params = dict(session.scenario_params)                                   # scenario settings recorded when the lab was started
    params.setdefault("backend", resolve_backend({k: v for k, v in session.__dict__.items() if k != "store"}))  # same rule NIKA's inject uses
    problem = get_problem_instance(["link_packet_corruption"], session.scenario_name, **params)  # any link problem gives a bound runtime
    ctl = KatharaVdeFaultProxy(problem.runtime)                              # the object that finds, inserts and removes proxies
    ctl._await_routing_stability = lambda *endpoints: None                   # skip NIKA's fixed 60 s wait for BGP sessions: campus_lan runs OSPF only
    return ctl                                                               # ready to use


def parse_links(args: list[str]) -> list[tuple[str, str]]:                   # "router_core_3:eth0" -> ("router_core_3", "eth0")
    return [tuple(a.split(":", 1)) for a in args]                            # one (host, interface) pair per argument, order kept


def main() -> None:                                                          # verbs: discover | remove_first | loss
    session_id, verb, *rest = sys.argv[1:]                                   # the session id comes first, as lab.Lab.nika_python passes it
    ctl = controller(session_id)                                             # one NIKA start-up for the whole walk (about 3.5 s)
    if verb == "discover":                                                   # report every link, change nothing
        for host, intf in parse_links(rest):                                 # in the order given
            print(f"{host}:{intf}", "proxy" if ctl.discover(host, intf) else "none")  # one line per link
    elif verb == "remove_first":                                             # replace the first faulty cable of the list
        for host, intf in parse_links(rest):                                 # inspect the links in the order given
            state = ctl.discover(host, intf)                                 # None when this link is a plain cable
            if state is None:                                                # nothing here: look at the next link
                continue                                                     # go on with the next link
            ctl.remove(state)                                                # reattach both ends to the original network, delete the proxy
            print("removed", f"{host}:{intf}", state.endpoint.node, state.peer.node)  # which link, and the two routers it joins
            return                                                           # only the first faulty cable is replaced
        print("none")                                                        # every link of the list was a plain cable
    elif verb == "loss":                                                     # used by tests only: create the netem_random_loss fault
        host, intf, percent = rest                                           # link endpoint, its interface, loss in percent
        state = ctl.insert(host, intf)                                       # splice a proxy container into the link
        ctl.set_netem_loss(state, int(percent))                              # drop this % of frames leaving the proxy toward the peer
        print("inserted", state.proxy_id[:12])                               # short container id, for the log
    else:                                                                    # unknown verb
        raise SystemExit(f"unknown verb {verb!r}")                           # exit code 1 with a readable message


if __name__ == "__main__":                                                   # run as a script, never on import
    main()                                                                   # do the work
