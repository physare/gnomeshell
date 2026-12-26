"""What the screen asks the piece preview for, put together from the advisor's
own suggestions, for the tests."""
import advisor
import measure
import pieces
import seam
import server


def measured(o, data=None, settings=None):
    data = data or advisor.load_data()
    m = measure.measure(o, settings or server.DEFAULT_SETTINGS, {k: v["value"] for k, v in data["limits"].items()})
    return m, m.pop("places")


def cut_args(cuts, parts):
    """The suggested cuts and pieces the way a build gets them."""
    out = [{"point": c["point"], "normal": c["normal"], "scope": measure._sides(c["parent"], cuts) if c["parent"] else []} for c in cuts]
    return out, [{"id": str(k), "hs": p["hs"], "pull": p["pull"], "order": order(k, parts)} for k, p in enumerate(parts)]


def order(k, parts):
    return parts[k].get("order", 1)


def job(o, method, seen, mother="printed", data=None, settings=None, **more):
    data, settings = data or advisor.load_data(), dict(server.DEFAULT_SETTINGS, **(settings or {}))
    m, places = seen
    x = next(q for q in advisor.advise(m, None, data, original=True)["methods"] if q["id"] == method)
    show = x["seam_show"] or {}
    J = {"method": method, "mother": mother, "model": "original", "thickness_mm": x["amount"]["thickness_mm"], "clearance_mm": 0.5, "seam": x["seam"]["id"],
         "cards": [], "two": None, "skin_pieces": None, "box": {"method": method}, "insert": None, "back": None, "settings": settings, "data": data, "spouts": [],
         "printer": server._printer(settings), "measured": m, "shell_kw": lambda sp, two, ins: server._shell_kw(settings, sp, two, ins)}
    n = show["n"] if show.get("what") == "cuts" else advisor._best_cut(m, data["limits"]["rigid_ok"]["value"])[0]
    cuts, parts = places["cuts"][str(n)], places["overhang"][str(n)]
    if show.get("what") == "slit":
        J["cards"] = ([places["slit"]] if show["main"] else []) + [{"point": q["line"][len(q["line"]) // 2], "out": q["out"], "top": q["top"], "bottom": q["bottom"]}
                                                                   for q in (places["limbs"][k] for k in show["limbs"])]
    if J["seam"] == "two_piece" and method in advisor.BRUSHED:
        u = places["upright"][0]
        J["two"] = {"point": u["point"], "normal": u["normal"]}
        neg = [-v for v in u["normal"]]
        cuts, parts = [u], [{"hs": [(u["point"], u["normal"])], "pull": u["normal"]}, {"hs": [(u["point"], neg)], "pull": neg}]
    J["cuts"], J["pieces"] = cut_args(cuts, parts)
    if J["seam"] == "multi_piece" and method in advisor.BRUSHED:
        J["skin_pieces"] = J["pieces"]
    J.update(more)
    return J
