import unittest
from unittest.mock import Mock

from com.baboea.models.curated_diet_pb2 import CuratedDiet, CuratedDietRef
from com.baboea.models.diet_pb2 import UserDietDefinition, MealSizes, ClientMealSize
from com.baboea.models.meal_pb2 import Meal, MealRef, SmartRecipePreferences
from com.baboea.models.users_pb2 import UserRef
from com.baboea.services.base_pb2 import AddResponse, GetRequest
from com.baboea.services.login_service_pb2 import InitialLoginForm, MealInit, PersonalData, DesiredSetup, \
    MacroStrategy, ProteinStrategy, Gender, ActivityLevel
from login.bmr import BaseBmrUseCase
from login.impl import GrpcLoginService


def form(setup, **kw):
    return InitialLoginForm(
        desiredSetup=setup,
        personal=PersonalData(gender=Gender.male, age=30, weightKg=80, heightCm=180,
                              activityLevel=ActivityLevel.lightlyActive),
        **kw)


def meal_init(name, surprise):
    return MealInit(name=name, smart=SmartRecipePreferences(enabled=surprise))


class SimpleSetupDefaults(unittest.TestCase):
    def test_simple_setup_plans_1_5_g_protein_per_kg_and_balanced_carbs(self):
        # Whatever the form says, the simple setup does not ask about protein or carbs.
        reqs = BaseBmrUseCase().calculate(
            form(DesiredSetup.simplified, macros=MacroStrategy.keto, proteinStrategy=ProteinStrategy.low_protein))
        self.assertAlmostEqual(reqs.minProtein, 80 * 1.5 * 0.99)
        self.assertAlmostEqual(reqs.maxProtein, 80 * 1.5 * 1.05)
        self.assertEqual((reqs.minCarbPercentage, reqs.maxCarbPercentage), (0.4, 0.65))
        self.assertEqual((reqs.minFatPercentage, reqs.maxFatPercentage), (0.2, 0.35))

    def test_advanced_setup_still_uses_the_answers(self):
        reqs = BaseBmrUseCase().calculate(
            form(DesiredSetup.advanced, macros=MacroStrategy.keto, proteinStrategy=ProteinStrategy.high_protein))
        self.assertAlmostEqual(reqs.minProtein, 80 * 2.5 * 0.99)
        self.assertEqual((reqs.minCarbPercentage, reqs.maxCarbPercentage), (0.0, 0.05))

    def test_no_diet_chosen_means_eat_everything(self):
        svc = Mock()
        diet = GrpcLoginService.load_curated_diet(svc, InitialLoginForm())
        self.assertEqual(diet, CuratedDiet())
        self.assertEqual(len(diet.concepts.conceptValues), 0)
        self.assertEqual(len(diet.concepts.tagPreferences), 0)
        svc.curated_diet.Get.assert_not_called()

    def test_a_chosen_diet_is_still_loaded(self):
        svc = Mock()
        svc.curated_diet.Get.return_value = CuratedDiet(emoji="x")
        diet = GrpcLoginService.load_curated_diet(svc, InitialLoginForm(diet=CuratedDietRef(id="5")))
        svc.curated_diet.Get.assert_called_once_with(GetRequest(id="5"))
        self.assertEqual(diet.emoji, "x")


class MealChoices(unittest.TestCase):
    def admin_meal(self, name, smart):
        return Meal(id="9", name=name, smartRecipes=SmartRecipePreferences(enabled=smart, minTime=5))

    def test_surprise_me_turns_smart_recipes_on_and_pick_turns_them_off(self):
        request = InitialLoginForm(meals=[meal_init("Breakfast", False), meal_init("snacks", True)])
        breakfast = GrpcLoginService.apply_meal_choices(self.admin_meal("Breakfast", True), request)
        snacks = GrpcLoginService.apply_meal_choices(self.admin_meal("Snacks", False), request)
        self.assertFalse(breakfast.smartRecipes.enabled)
        self.assertTrue(snacks.smartRecipes.enabled)
        # Only the switch changes; the rest of the admin's smart settings are kept.
        self.assertEqual(breakfast.smartRecipes.minTime, 5)

    def test_meals_the_form_does_not_name_keep_the_admin_setting(self):
        request = InitialLoginForm(meals=[meal_init("Lunch", False)])
        self.assertTrue(GrpcLoginService.apply_meal_choices(self.admin_meal("Dinner", True), request)
                        .smartRecipes.enabled)
        self.assertTrue(GrpcLoginService.apply_meal_choices(self.admin_meal("Dinner", True), None)
                        .smartRecipes.enabled)

    def test_copied_admin_meals_get_the_choices(self):
        svc = Mock()
        admin = {"1": self.admin_meal("Breakfast", True), "2": self.admin_meal("Snacks", False)}
        svc.meal_service.Get.side_effect = lambda r: admin[r.id]
        added = []
        svc.meal_service.Add.side_effect = lambda m: (added.append(Meal().__class__.FromString(m.SerializeToString())),
                                                      AddResponse(id=str(len(added))))[1]
        diet = UserDietDefinition(mealSizes=MealSizes(sizes=[ClientMealSize(meal=MealRef(id="1"), size=1),
                                                             ClientMealSize(meal=MealRef(id="2"), size=0.5)]))
        request = InitialLoginForm(meals=[meal_init("Breakfast", False), meal_init("Snacks", True)])
        refs = GrpcLoginService.create_meals_from_admin_diet(svc, diet, UserRef(id="7"), request)
        self.assertEqual([r.id for r in refs], ["1", "2"])
        self.assertEqual([(m.name, m.smartRecipes.enabled, m.owner.id, m.id) for m in added],
                         [("Breakfast", False, "7", ""), ("Snacks", True, "7", "")])
        # The admin's own meals are untouched.
        self.assertTrue(admin["1"].smartRecipes.enabled)


if __name__ == '__main__':
    unittest.main()
