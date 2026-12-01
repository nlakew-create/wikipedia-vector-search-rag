"""A topic group for each article, from its Wikipedia categories, to colour
the star map. The first rule that matches wins; the order puts specific
object types before missions, deep sky and stars."""

import re

GROUPS = [
    ("planets", "Planets", r"planets of the solar system|terrestrial planets|gas giants|ice giants"),
    ("moons", "Moons", None),
    ("small", "Small bodies", r"dwarf planet|asteroid|comet|kuiper|trans-neptunian|minor planet|meteor|plutoids"),
    ("missions", "Missions", r"space probe|spacecraft|missions to|space telescope|space observator|rover|lander|orbiter|space program|telescopes|spaceflight|rocket"),
    ("deep", "Deep sky", r"galax|local group|messier|ngc objects|galaxy cluster|nebula|star cluster"),
    ("stars", "Stars", r"stars|star system|supernova|pulsar|black hole|bayer objects|hipparcos|exoplanet|\bsun\b"),
    ("concepts", "Other", None),
]
MOONS = r"moons of|moons with|irregular satellites|natural satellites"
ORDER = ["planets", "small", "moons", "missions", "deep", "stars"]
RULES = {gid: rule for gid, _, rule in GROUPS}
RULES["moons"] = MOONS


def topic(categories):
    text = "|".join(categories).lower()
    for gid in ORDER:
        if re.search(RULES[gid], text):
            return gid
    return "concepts"


def legend():
    return [{"id": gid, "name": name} for gid, name, _ in GROUPS]
