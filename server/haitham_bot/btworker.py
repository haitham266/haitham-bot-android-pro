"""Runs one backtest in a separate low-priority process so live trading is never slowed down."""
import json
import os
import sys

import numpy as np

from .backtest import full_test
from .models import Bars, Spec


def main(job: str, out: str):
    try:
        os.nice(10)
    except OSError:
        pass
    with np.load(job, allow_pickle=False) as z:
        b = Bars(z["t"], z["o"], z["h"], z["l"], z["c"], z["v"])
        a = json.loads(str(z["args"]))
    try:
        res = {"ok": full_test(b, a["tf"], a["strategy"], a["params"], Spec(**a["spec"]), a["spread"], a["slip"], a["risk"],
                               a["manage"], a["balance"], a["uv"])}
    except ValueError as e:
        res = {"error": str(e)}
    with open(out, "w") as f:
        json.dump(res, f)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
