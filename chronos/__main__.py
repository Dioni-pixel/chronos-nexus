import argparse
import json
import sys

from .generator import SIZES, generate
from .model import World
from .planner import Optimizer


def main():
    ap = argparse.ArgumentParser(prog="python3 -m chronos")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("generate", "run"):
        s = sub.add_parser(name)
        s.add_argument("--size", choices=SIZES, default="small")
        s.add_argument("--seed", type=int, default=1)
        s.add_argument("--out", help="output JSON path", required=name == "generate")
        if name == "run":
            s.add_argument("--dataset", help="JSON dataset (overrides --size)")
            s.add_argument("--time", type=float, help="time budget in seconds")
            s.add_argument("--memory", type=int, default=4096, help="memory budget in MB")
            s.add_argument("--quiet", action="store_true")
    a = ap.parse_args()
    world = World.load(a.dataset) if getattr(a, "dataset", None) else generate(*SIZES[a.size], a.seed)
    if a.cmd == "generate":
        world.save(a.out)
        return
    opt = Optimizer(world, a.time, a.memory, a.seed, not a.quiet).initial_plan()
    plan = opt.snapshot() if a.out else None
    rep = opt.run().report()
    print(json.dumps(rep, indent=1))
    if a.out:
        with open(a.out, "w") as f:
            json.dump({"civilization_plan": plan, "replanning": opt.replans, "executed": opt.log, "report": rep}, f)
        print("full plan written to", a.out, file=sys.stderr)


if __name__ == "__main__":
    main()
