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
from login.dependencies import InitProperties, Concepts, ConceptTags, ApplicationLevels
from com.baboea.models.concept_tag_pb2 import ConceptTagRef
from com.baboea.models.concepts_pb2 import ConceptRef
from com.baboea.models.objectivegroup_pb2 import ApplicationLevelRef
from com.baboea.models.property_pb2 import PropertyRef
from com.baboea.models.users_pb2 import User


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


class SimpleSignUpSavesTheDiet(unittest.TestCase):
    """Regression: a simple sign-up (no diet chosen, as the app now sends it) must end with a diet that
    has a meal size for every created meal and the meal-balancing properties. Without them the
    generator has no meal sizes and fails ("Invalid bounds from sizes [0.0,NaN]")."""

    def service(self):
        ids = iter(range(100, 10000))
        add = lambda *_: AddResponse(id=str(next(ids)))
        props = InitProperties(kcal=PropertyRef(id="p_kcal"), fat=PropertyRef(id="p_fat"),
                               protein=PropertyRef(id="p_protein"), fiber=PropertyRef(id="p_fiber"),
                               net_carbs=PropertyRef(id="p_net_carbs"), recipe_count=PropertyRef(id="p_count"),
                               food_weight=PropertyRef(id="p_weight"))
        concepts = Concepts(*[ConceptRef(id=f"c{i}") for i in range(6)])
        tags = ConceptTags(common_item=ConceptTagRef(id="t1"), side_dish=ConceptTagRef(id="t2"))
        levels = ApplicationLevels(meal=ApplicationLevelRef(id="meal"), day=ApplicationLevelRef(id="day"))
        resolver = Mock()
        resolver.resolve.side_effect = lambda handle: PropertyRef(id="p_" + handle)
        meals, users, groups, diets, curated = Mock(), Mock(), Mock(), Mock(), Mock()
        admin_sizes = [("1", 1.0), ("2", 1.0), ("3", 1.25), ("4", 0.75)]
        meals.Get.side_effect = lambda r: Meal(id=r.id, name={"1": "Breakfast", "2": "Lunch", "3": "Dinner",
                                                              "4": "Snacks"}[r.id])
        meals.Add.side_effect = add
        users.FindByHandle.return_value = User(id="22")
        diets.ByUser.return_value = UserDietDefinition(mealSizes=MealSizes(
            sizes=[ClientMealSize(meal=MealRef(id=i), size=s) for i, s in admin_sizes]))
        diets.Add.side_effect = add
        groups.Add.side_effect = add
        svc = GrpcLoginService(BaseBmrUseCase(), concepts, tags, levels, props, resolver, meals, Mock(), Mock(),
                               users, groups, diets, curated, Mock(), Mock())
        return svc, meals, diets, curated

    def test_simple_sign_up_without_a_diet_saves_meal_sizes_and_balancing_properties(self):
        svc, meals, diets, curated = self.service()
        request = form(DesiredSetup.simplified, meals=[meal_init(n, True) for n in ["Breakfast", "Lunch", "Dinner", "Snacks"]])
        svc.initialize_user(request, UserRef(id="152"))

        curated.Get.assert_not_called()
        diets.Add.assert_called_once()
        diet: UserDietDefinition = diets.Add.call_args.args[0]
        created_meals = [str(i) for i in range(100, 100 + meals.Add.call_count)]
        self.assertEqual(diet.owner.id, "152")
        self.assertEqual([(s.meal.id, s.size) for s in diet.mealSizes.sizes],
                         list(zip(created_meals, [1.0, 1.0, 1.25, 0.75])))
        self.assertEqual({p.id for p in diet.mealBalancingProperties},
                         {"p_kcal", "p_protein", "p_fiber", "p_fat", "p_net_carbs"})

    def test_setup_user_reports_a_failed_setup(self):
        svc, _, diets, _ = self.service()
        svc.user_service.Add.return_value = AddResponse(id="152")
        diets.Add.side_effect = RuntimeError("crud is down")
        with self.assertRaises(RuntimeError):
            svc.SetupUser(form(DesiredSetup.simplified, meals=[meal_init("Lunch", True)]), Mock())


if __name__ == '__main__':
    unittest.main()
