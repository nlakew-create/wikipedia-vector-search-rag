"""Two hints the page can show next to the results. Both are hints, not
classifiers.

weak_match: the best passage is farther than the distance cut-off from
our evaluation (results/environment.json: the smallest cut-off that keeps
all unfiltered answerable test questions). In that evaluation it also let some
unanswerable questions through (the note in the response says how
many), so a passage below the cut-off can still be wrong.

language_hint: the model (bge-small-en) and the articles are English.
A question in another language usually finds weaker passages. We flag a
question as probably not English when most of its letters are not ASCII
(Cyrillic, Chinese, ...), or when it contains a common function word of
another European language and no English one. "jupiter saturn uranus"
has neither, so it is not flagged.
"""

import re

ENGLISH = set("""the a an and or of to in on at by for from with is are was were be
been has have had do does did which what who whom whose where when why how that
this these those it its as than there their they can could may might will would
should about any some most more very only also our your his her not no""".split())

OTHER = set("""der die das und ist sind ein eine einen nicht mit dem den des welcher
welche welches wie warum unter auf hat le la les des est sont une un et qui quel
quelle quels comment pourquoi sous sur du el los las es son una que cual cuál
cómo por qué bajo il lo gli di che è sono della o um uma não por que qual é het
een van wat welke hoe waarom onder""".split())


def language_hint(question):
    letters = re.findall(r"[^\W\d_]", question)
    if letters:
        non_ascii = sum(1 for ch in letters if ord(ch) > 127) / len(letters)
        if non_ascii > 0.5:
            return {"likely_non_english": True,
                    "reason": "most letters are not from the English alphabet"}
    words = set(re.findall(r"[^\W\d_]+", question.lower()))
    if words & OTHER and not words & ENGLISH:
        return {"likely_non_english": True,
                "reason": "common words of another language, none of English"}
    return {"likely_non_english": False, "reason": None}


def relevance(runs, evaluation):
    """weak_match from the best cosine distance of the vector run, if any.
    evaluation: findings.cutoff() (None if results/ has no cut-off)."""
    cutoff = evaluation["value"] if evaluation else None
    note = "No cut-off measured." if not evaluation else (
        "A hint, not a reliable classifier: in our evaluation this cut-off "
        "kept all unfiltered answerable questions but also let through "
        f"{evaluation['passed']} of {evaluation['of']} unanswerable ones.")
    run = runs.get("vector")
    if run is None or not run["results"] or cutoff is None:
        return {"weak_match": None, "best_distance": None, "cutoff": cutoff,
                "note": "No cosine distance in this mode." if run is None
                else note}
    best = min(r["distance"] for r in run["results"])
    return {"weak_match": best > cutoff, "best_distance": round(best, 4),
            "cutoff": round(cutoff, 4), "note": note}
