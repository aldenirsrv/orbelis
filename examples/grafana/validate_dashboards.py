"""Fail CI on duplicate UIDs, invalid grid positions or undeclared variables."""

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent
UIDS = set()
all_queries = 0
for path in sorted(ROOT.glob("*.json")):
    d = json.loads(path.read_text())
    uid = d["uid"]
    assert uid not in UIDS, uid
    UIDS.add(uid)
    panels = d["panels"]
    assert len({x["id"] for x in panels}) == len(panels), path
    variables = {v["name"] for v in d["templating"]["list"]}
    for i, panel in enumerate(panels):
        a = panel["gridPos"]
        assert a["x"] >= 0 and a["y"] >= 0 and a["w"] > 0 and a["h"] > 0 and a["x"] + a["w"] <= 24
        for other in panels[i + 1 :]:
            b = other["gridPos"]
            assert not (
                a["x"] < b["x"] + b["w"]
                and b["x"] < a["x"] + a["w"]
                and a["y"] < b["y"] + b["h"]
                and b["y"] < a["y"] + a["h"]
            ), (path, panel["title"], other["title"])
        if panel["type"] == "row":
            continue
        targets = panel["targets"]
        assert len({t["refId"] for t in targets}) == len(targets)
        for target in targets:
            assert target["expr"].strip()
            refs = set(re.findall(r"\$\{([a-zA-Z_][a-zA-Z_0-9]*)", target["expr"]))
            refs |= set(re.findall(r"\$\{([a-zA-Z_][a-zA-Z_0-9]*)", target["datasource"]["uid"]))
            assert refs <= variables, (path, refs - variables)
            all_queries += 1
    print(path.name, "OK")
assert len(UIDS) == 3
print(all_queries, "dashboard queries structurally validated")
