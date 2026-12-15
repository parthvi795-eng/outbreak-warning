import json, math, os

ART = os.path.join(os.path.dirname(os.path.abspath(__file__)), "artifacts")
_cache = {}


def load(disease):
    if disease not in _cache:
        with open(os.path.join(ART, f"model_{disease}.json")) as fh:
            _cache[disease] = json.load(fh)
    return _cache[disease]


def reload():
    """Drop cached models so the next prediction reads the new files."""
    _cache.clear()


def level_of(probs, cut):
    """probs = [low, med, high]. With a cut-off, High wins as soon as P(High) >= cut."""
    if cut is None:
        return probs.index(max(probs))
    if probs[2] >= cut:
        return 2
    return 1 if probs[1] > probs[0] else 0


def predict_with(m, feats):
    """Score with an already-loaded model dict (used by the trainer's parity check)."""
    z = [(feats[f] - mu) / sd for f, mu, sd in zip(m["features"], m["mean"], m["std"])]
    eta = m["nb"]["intercept"] + sum(c * v for c, v in zip(m["nb"]["coef"], z))
    cases = math.exp(max(-10.0, min(12.0, eta)))
    scores = [b + sum(c * v for c, v in zip(row, z))
              for b, row in zip(m["clf"]["intercept"], m["clf"]["coef"])]
    top = max(scores)
    ex = [math.exp(s - top) for s in scores]
    tot = sum(ex)
    probs = [e / tot for e in ex]
    cut = m.get("high_cutoff")
    return {"cases": cases, "level": m["clf"]["classes"][level_of(probs, cut)],
            "probs": dict(zip(m["clf"]["classes"], probs)), "cutoff": cut}

def stamp(m):
    """Identifies one trained model, so a saved curve can be matched to it."""
    return f"{m.get('trained_through')}|{round(m['parity']['cases'], 6)}"



def predict(disease, feats):
    """feats: dict with the model's feature names (already transformed, e.g. c1 = log1p(cases))."""
    return predict_with(load(disease), feats)


if __name__ == "__main__":
    for d in ("dengue", "malaria"):
        p = load(d)["parity"]
        out = predict(d, p["features"])
        ok = abs(out["cases"] - p["cases"]) < 0.01 and all(
            abs(a - b) < 1e-4 for a, b in zip(out["probs"].values(), p["probs"]))
        print(d, "| flask cases", round(out["cases"], 2), "vs colab", round(p["cases"], 2),
              "| level", out["level"], "| MATCH" if ok else "| MISMATCH")