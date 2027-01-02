from dataclasses import dataclass, field
from typing import List, Optional


@dataclass
class Objective:
    nutrient1: str
    min: float
    max: Optional[float] = None


@dataclass
class VitaminsAndMinerals:
    name: str
    description: str
    objectives: List[Objective]


NUTRIENT_DATA = VitaminsAndMinerals(
    name="Vitamins and minerals",
    description="The Recommended Dietary Intake (RDI) of vitamins represents the daily nutrient levels that are considered sufficient to meet the needs of most healthy individuals. These guidelines are established to ensure that people receive essential vitamins to maintain good health and prevent deficiencies. Vitamin D is not planned: food alone rarely gives the 15 µg a day you need, so most people rely on sunlight or a supplement.",
    objectives=[
        # µg RAE (the property is in micrograms): 900 µg is the adult RDA, 3000 µg the upper limit.
        # (Was 3000-10000, i.e. IU: 3000 IU ≈ 900 µg, 10000 IU ≈ 3000 µg.)
        Objective(nutrient1="vitamin_a", min=900, max=3000),
        Objective(nutrient1="vitamin_b1", min=1.2),
        Objective(nutrient1="vitamin_b2", min=1.3),
        Objective(nutrient1="vitamin_b3", min=16, max=35),
        Objective(nutrient1="vitamin_b5", min=5),
        Objective(nutrient1="vitamin_b6", min=1.7, max=100),
        Objective(nutrient1="vitamin_b9", min=200, max=1000),
        Objective(nutrient1="vitamin_b12", min=2.4),
        Objective(nutrient1="vitamin_c", min=90, max=2000),
        # Vitamin D is left out: the catalog's recipes reach 0.3-2 µg of the 15 µg RDA (only fatty fish
        # and eggs have any), so it was missed in every plan (B12). Most people need sun or a supplement;
        # the description says so.
        Objective(nutrient1="vitamin_e", min=15, max=1000),
        Objective(nutrient1="vitamin_k", min=120),
        Objective(nutrient1="calcium", min=1000, max=2500),
        Objective(nutrient1="copper", min=900, max=10000),
        Objective(nutrient1="iron", min=18, max=45),
        Objective(nutrient1="magnesium", min=420, max=1000),
        Objective(nutrient1="manganese", min=2.3, max=11),
        Objective(nutrient1="phosphorus", min=1250, max=4000),
        Objective(nutrient1="selenium", min=55, max=400),
        Objective(nutrient1="zinc", min=11, max=40),
        Objective(nutrient1="potassium", min=4700, max=9500),
    ]
)

# Sodium has its own group, weighted like the macros: in the vitamins group (reward 1) the solver
# traded 100-300 mg over the 2,300 mg limit for a slightly better macro fit, so a new user's first
# plan was already "too much salt".
SALT_LIMIT = VitaminsAndMinerals(
    name="Salt limit",
    description="At most 2,300 mg of sodium a day (about 6 g of salt), the upper limit most health agencies advise.",
    objectives=[Objective(nutrient1="sodium", min=0, max=2300)],
)
SALT_LIMIT_REWARD = 10.0
