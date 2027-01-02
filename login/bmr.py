import abc
from abc import abstractmethod
from dataclasses import dataclass

from injector import inject

from com.baboea.services.login_service_pb2 import InitialLoginForm, ActivityLevel, Gender, MacroStrategy, \
    DesiredWeightLoss, ProteinStrategy, DesiredSetup

# The simple sign-up (what the app uses) does not ask about protein or carbs: it plans 1.5 g of
# protein per kg of body weight and balanced (normal) carbs. Users change these later in their
# objectives, themselves or with the AI. The advanced setup still uses the form's answers.
SIMPLE_SETUP_PROTEIN_G_PER_KG = 1.5
SIMPLE_SETUP_MACROS = MacroStrategy.balanced


@dataclass
class UserReqs:
    minKcal: float
    maxKcal: float
    minProtein: float
    maxProtein: float
    minFiber: float
    maxFiber: float
    minCarbPercentage: float
    maxCarbPercentage: float
    minFatPercentage: float
    maxFatPercentage: float


class BmrUseCase(abc.ABC):
    @abstractmethod
    def calculate(self, form: InitialLoginForm) -> UserReqs:
        pass


class BaseBmrUseCase(BmrUseCase):

    @inject
    def __init__(self):
        super().__init__()

    def calculate(self, form: InitialLoginForm) -> UserReqs:
        kcal = calculate_bmr(form.personal.heightCm, form.personal.weightKg, form.personal.activityLevel,
                             form.personal.gender, form.personal.age, form.weightLoss)
        carb_percentages = {
            MacroStrategy.low_carb: (0.1, 0.35),
            MacroStrategy.balanced: (0.4, 0.65),
            MacroStrategy.keto: (0.0, 0.05),
            MacroStrategy.high_carb: (0.65, 0.8),
        }

        fat_percentages = {
            MacroStrategy.low_carb: (0.5, 0.7),  # Adjusted for typical low-carb ranges
            MacroStrategy.balanced: (0.2, 0.35),  # Balanced diets usually have moderate fat intake
            MacroStrategy.keto: (0.7, 0.85),  # Keto diets emphasize high fat intake
            MacroStrategy.high_carb: (0.1, 0.2),  # High protein diets generally have moderate fat
        }

        bw = form.personal.weightKg

        grams_of_protein = {
            ProteinStrategy.high_protein: 2.5 * bw,  # Adjusted for typical low-carb ranges
            ProteinStrategy.low_protein: 0.8 * bw,  # Balanced diets usually have moderate fat intake
            ProteinStrategy.medium_low_protein: 1.2 * bw,  # Keto diets emphasize high fat intake
            ProteinStrategy.medium_high_protein: 2.0 * bw,
            ProteinStrategy.medium_protein: 1.6 * bw,
        }
        fiber = {
            Gender.male: (35, 55),
            Gender.other: (35, 55),
            Gender.female: (23, 50)
        }
        minFiber, maxFiber = fiber[form.personal.gender]
        simple = form.desiredSetup == DesiredSetup.simplified
        macros = SIMPLE_SETUP_MACROS if simple else form.macros
        protein = SIMPLE_SETUP_PROTEIN_G_PER_KG * bw if simple else grams_of_protein[form.proteinStrategy]
        minCarb, maxCarb = carb_percentages[macros]
        minFat, maxFat = fat_percentages[macros]
        # Energy-need estimates are ±10% at best, so a ±1% window only makes plans miss it (B08):
        # ±5% for kcal, -5%/+10% for protein.
        minProtein, maxProtein = protein * PROTEIN_MARGIN[0], protein * PROTEIN_MARGIN[1]
        return UserReqs(
            minKcal=kcal * KCAL_MARGIN[0],
            maxKcal=kcal * KCAL_MARGIN[1],
            minProtein=minProtein,
            maxProtein=maxProtein,
            minCarbPercentage=minCarb,
            maxCarbPercentage=maxCarb,
            minFiber=minFiber,
            maxFiber=maxFiber,
            minFatPercentage=minFat,
            maxFatPercentage=maxFat
        )


KCAL_MARGIN = (0.95, 1.05)
# Centred on the target, so the midpoint the app shows as "of 126 g" is the number sign-up promised.
PROTEIN_MARGIN = (0.925, 1.075)


def calculate_bmr(height_cm: float, weight_kg: float, activity_level: ActivityLevel, gender: Gender, age: int,
                  desired_weight_loss: DesiredWeightLoss) -> float:
    """
    Calculate Basal Metabolic Rate (BMR) and adjust it based on activity level.

    :param desired_weight_loss:
    :param height_cm: Height in centimeters
    :param weight_kg: Weight in kilograms
    :param activity_level: Activity level (options: 'sedentary', 'lightly_active', 'moderately_active', 'very_active', 'extra_active')
    :param gender: Gender ('male' or 'female')
    :param age: Age in years
    :return: Adjusted BMR
    """

    # Harris-Benedict Equation for BMR
    if gender == Gender.male:
        bmr = 5 + (10 * weight_kg) + (6.25 * height_cm) - (5.0 * age)
    elif gender == Gender.female:
        bmr = (10 * weight_kg) + (6.25 * height_cm) - (5 * age) - 161
    else:
        bmr = 88.362 + (13.397 * weight_kg) + (4.799 * height_cm) - (5.677 * age)

    # Adjust BMR based on activity level
    activity_multipliers = {
        ActivityLevel.sedentary: 1.2,
        ActivityLevel.lightlyActive: 1.375,
        ActivityLevel.moderatelyActive: 1.55,
        ActivityLevel.veryActive: 1.725,
        ActivityLevel.extraActive: 1.9
    }
    if activity_level not in activity_multipliers:
        raise ValueError(
            "Invalid activity level. Must be one of: 'sedentary', 'lightly_active', 'moderately_active', 'very_active', 'extra_active'.")

    weight_loss_kcal_offset = {
        DesiredWeightLoss.gain_weight: 350,
        DesiredWeightLoss.maintain: 0,
        DesiredWeightLoss.lose_slowly: -300,
        DesiredWeightLoss.lose_rapid: -500
    }
    adjusted_bmr = bmr * activity_multipliers[activity_level]
    adjusted_bmr = adjusted_bmr + weight_loss_kcal_offset[desired_weight_loss]
    return adjusted_bmr


if __name__ == '__main__':
    print(calculate_bmr(193, 93, ActivityLevel.extraActive, Gender.male, 28, DesiredWeightLoss.maintain))
