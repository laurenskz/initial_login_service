import threading
import unittest
from unittest.mock import Mock

import grpc
from injector import Injector, Module

from com.baboea.concept_pb2 import BoolConceptValues, PortionConceptValues, PortionSize
from com.baboea.models.concepts_pb2 import Concept
from com.baboea.services.application_level_service_pb2_grpc import ApplicationLevelServiceStub
from com.baboea.services.concept_service_pb2_grpc import ConceptServiceStub
from com.baboea.services.concept_tag_service_pb2_grpc import ConceptTagServiceStub
from com.baboea.services.curated_diet_service_pb2_grpc import CuratedDietServiceStub
from com.baboea.services.diet_service_pb2_grpc import UserDietServiceStub
from com.baboea.services.diet_block_service_pb2_grpc import DietBlockServiceStub
from com.baboea.models.diet_block_pb2 import DietBlockRef
from com.baboea.services.diet_block_service_pb2 import DietBlockApplyResponse
from com.baboea.services.login_service_pb2 import MealStructurePreference, MealSize
from com.baboea.services.login_service_pb2_grpc import UserInitServiceServicer
from com.baboea.services.meal_plan_day_service_pb2_grpc import MealPlanDayServiceStub
from com.baboea.services.meal_service_pb2_grpc import MealServiceStub
from com.baboea.services.objective_group_service_pb2_grpc import ObjectiveGroupServiceStub
from com.baboea.services.property_service_pb2_grpc import PropertyServiceStub
from com.baboea.services.recipe_service_pb2_grpc import RecipeServiceStub
from com.baboea.services.template_recipe_service_pb2_grpc import ImprovedTemplateRecipeServiceStub
from com.baboea.services.user_service_pb2_grpc import UserServiceStub
from login.dependencies import PropertyByHandleResolver, GrpcPropertyByHandleResolver
from login.modules import ObjectiveModule, UseCaseModule, DataModule, CreatorModule

from com.baboea.models.curated_diet_pb2 import CuratedDiet, CuratedDietRef
from com.baboea.models.diet_pb2 import UserDietDefinition, MealSizes, ClientMealSize
from com.baboea.models.meal_pb2 import Meal, MealRef, SmartRecipePreferences
from com.baboea.models.snack_box_pb2 import MealSnackBox, SnackBoxRef
from com.baboea.models.users_pb2 import UserRef
from com.baboea.services.base_pb2 import AddResponse, GetRequest
from com.baboea.services.login_service_pb2 import InitialLoginForm, MealInit, PersonalData, DesiredSetup, \
    MacroStrategy, ProteinStrategy, Gender, ActivityLevel
from login.bmr import BaseBmrUseCase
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
        self.assertAlmostEqual(reqs.minProtein, 80 * 1.5 * 0.925)
        self.assertAlmostEqual(reqs.maxProtein, 80 * 1.5 * 1.075)
        # The app shows the middle of the range as the target: it must be what sign-up promised.
        self.assertAlmostEqual((reqs.minProtein + reqs.maxProtein) / 2, 80 * 1.5)
        self.assertEqual((reqs.minCarbPercentage, reqs.maxCarbPercentage), (0.4, 0.65))
        self.assertEqual((reqs.minFatPercentage, reqs.maxFatPercentage), (0.2, 0.35))

    def test_advanced_setup_still_uses_the_answers(self):
        reqs = BaseBmrUseCase().calculate(
            form(DesiredSetup.advanced, macros=MacroStrategy.keto, proteinStrategy=ProteinStrategy.high_protein))
        self.assertAlmostEqual(reqs.minProtein, 80 * 2.5 * 0.925)
        self.assertEqual((reqs.minCarbPercentage, reqs.maxCarbPercentage), (0.0, 0.05))


    def test_kcal_window_is_five_percent_each_way(self):
        # B08: a ±1% window left each meal 10-20 kcal of room and most plans missed it.
        reqs = BaseBmrUseCase().calculate(form(DesiredSetup.simplified))
        mid = (reqs.minKcal + reqs.maxKcal) / 2
        self.assertAlmostEqual(reqs.minKcal / mid, 0.95 / 1.0, places=6)
        self.assertAlmostEqual(reqs.maxKcal / mid, 1.05, places=6)


class SignUpService(unittest.TestCase):
    """The sign-up service as main.py wires it (the real injector modules, fake backend stubs)."""

    ADMIN_MEALS = {"1": ("Breakfast", 1.0, True), "2": ("Lunch", 1.0, True), "3": ("Dinner", 1.25, True),
                   "4": ("Snacks", 0.75, False)}

    def setUp(self):
        # Sign-up adds meals and goal groups at the same time, so the fakes are thread-safe and the
        # tests don't depend on the order of the calls.
        ids = iter(range(100, 10000))
        lock = threading.Lock()

        def add(*_):
            with lock:
                return AddResponse(id=str(next(ids)))

        self.meals, self.users, self.groups, self.diets, self.curated, self.days = (Mock() for _ in range(6))
        self.added_meals = []
        self.meal_names = {}  # id the fake gave a meal -> its name

        def add_meal(m):
            with lock:
                self.added_meals.append(Meal.FromString(m.SerializeToString()))
                meal_id = str(next(ids))
                self.meal_names[meal_id] = m.name
                return AddResponse(id=meal_id)

        self.meals.Get.side_effect = lambda r: Meal(
            id=r.id, name=self.ADMIN_MEALS[r.id][0],
            smartRecipes=SmartRecipePreferences(enabled=self.ADMIN_MEALS[r.id][2], minTime=5),
            snackBoxes=[MealSnackBox(box=SnackBoxRef(id="fruit"), maxCount=1)])
        self.meals.Add.side_effect = add_meal
        self.users.FindByHandle.return_value = User(id="22")
        self.users.Add.return_value = AddResponse(id="152")
        portions = PortionConceptValues(conceptValues={"1": PortionSize(min=100, max=310, step=15),
                                                       "623": PortionSize(min=10, max=700, step=15)})
        self.diets.ByUser.return_value = UserDietDefinition(
            portionSizes=portions,
            mealSizes=MealSizes(sizes=[ClientMealSize(meal=MealRef(id=i), size=s)
                                       for i, (_, s, _) in self.ADMIN_MEALS.items()]))
        self.diets.Add.side_effect = add
        self.groups.Add.side_effect = add
        self.days.Add.side_effect = add
        self.blocks = Mock()
        concept_ids = {"root": "1", "fat": "623", "pantry": "2", "water": "3", "fruit": "4", "vegetable": "5",
                       "supplements": "660"}
        concept_stub = Mock()
        concept_stub.ByHandle.side_effect = lambda r: Concept(id=concept_ids[r.handle])
        by_handle = Mock()
        by_handle.ByHandleOrCreate.side_effect = lambda r: PropertyRef(id="p_" + r.handle)
        levels = Mock()
        levels.ByHandleOrCreate.side_effect = lambda r: ApplicationLevelRef(id=r.handle)
        tags = Mock()
        tags.ByHandleOrCreate.side_effect = lambda r: ConceptTagRef(id=r.handle)
        stubs = {MealServiceStub: self.meals, UserServiceStub: self.users, ObjectiveGroupServiceStub: self.groups,
                 UserDietServiceStub: self.diets, CuratedDietServiceStub: self.curated,
                 MealPlanDayServiceStub: self.days, ConceptServiceStub: concept_stub,
                 PropertyServiceStub: by_handle, ApplicationLevelServiceStub: levels, ConceptTagServiceStub: tags,
                 ImprovedTemplateRecipeServiceStub: Mock(), RecipeServiceStub: Mock(), DietBlockServiceStub: self.blocks}

        class FakeBackend(Module):
            def configure(self, binder):
                for cls, stub in stubs.items():
                    binder.bind(cls, to=stub)
                binder.bind(PropertyByHandleResolver, to=GrpcPropertyByHandleResolver(by_handle))

        self.service = Injector([ObjectiveModule(), UseCaseModule(), DataModule(), CreatorModule(),
                                 FakeBackend()]).get(UserInitServiceServicer)

    def sign_up(self, choices, usual=frozenset(), **kw):
        """choices: (meal name, surprise me) per meal, as the app sends them; usual: meals with
        "My usual" (mealPref ownRecipe without ingredients)."""
        meals = [MealInit(name=n, mealPref=MealStructurePreference.ownRecipe if n in usual
                          else MealStructurePreference.generated, mealSize=MealSize.normal,
                          smart=SmartRecipePreferences(enabled=surprise)) for n, surprise in choices]
        self.service.SetupUser(form(DesiredSetup.simplified, meals=meals, **kw), Mock())
        self.diets.Add.assert_called_once()
        return self.diets.Add.call_args.args[0]

    EVERY_MEAL = [("Breakfast", True), ("Lunch", True), ("Dinner", True), ("Snacks", True)]

    def test_pick_recipes_turns_smart_recipes_off_and_surprise_me_on(self):
        self.sign_up([("Breakfast", False), ("Lunch", True), ("Dinner", False), ("Snacks", True)])
        self.assertCountEqual([(m.name, m.smartRecipes.enabled, m.owner.id, m.id) for m in self.added_meals],
                              [("Breakfast", False, "152", ""), ("Lunch", True, "152", ""),
                               ("Dinner", False, "152", ""), ("Snacks", True, "152", "")])
        # The admin's other smart-recipe settings are kept.
        self.assertEqual({m.smartRecipes.minTime for m in self.added_meals}, {5})

    def test_my_usual_plans_only_from_simple_recipes(self):
        self.sign_up([("Breakfast", True), ("Lunch", True), ("Dinner", True), ("Snacks", True)],
                     usual={"Breakfast", "Snacks"})
        meals = {m.name: m for m in self.added_meals}
        self.assertFalse(meals["Breakfast"].smartRecipes.enabled)
        self.assertFalse(meals["Snacks"].smartRecipes.enabled)
        self.assertEqual(list(meals["Breakfast"].templateRecipes), [])
        self.assertTrue(meals["Lunch"].smartRecipes.enabled)
        # the admin's other smart-recipe settings stay, for a later "Surprise me"
        self.assertEqual(meals["Snacks"].smartRecipes.minTime, 5)

    def test_my_usual_main_meal_gets_no_default_snack_boxes(self):
        # A usual breakfast is the user's own food; it isn't padded with the admin's default
        # fruit/yogurt/drink boxes. The snack meal keeps them (snacks come from boxes), and a
        # "Surprise me" meal keeps the admin defaults too.
        self.sign_up(self.EVERY_MEAL, usual={"Breakfast", "Snacks"})
        boxes = {m.name: [b.box.id for b in m.snackBoxes] for m in self.added_meals}
        self.assertEqual(boxes, {"Breakfast": [], "Lunch": ["fruit"], "Dinner": ["fruit"],
                                 "Snacks": ["fruit"]})

    def test_is_snack_meal(self):
        from login.meal_creator import BaseMealCreator
        for name in ["Snacks", "Afternoon snack", "Tussendoortjes", "Night snack"]:
            self.assertTrue(BaseMealCreator.is_snack_meal(name), name)
        for name in ["Breakfast", "Lunch", "Dinner", "Avondeten"]:
            self.assertFalse(BaseMealCreator.is_snack_meal(name), name)

    def test_the_diet_has_meal_sizes_balancing_properties_and_portions(self):
        diet = self.sign_up(self.EVERY_MEAL)
        self.curated.Get.assert_not_called()  # no diet chosen at sign-up
        self.assertEqual(diet.owner.id, "152")
        # Every created meal has the admin's size for that meal, in the order the user listed them.
        self.assertEqual([(self.meal_names[s.meal.id], s.size) for s in diet.mealSizes.sizes],
                         [("Breakfast", 1.0), ("Lunch", 1.0), ("Dinner", 1.25), ("Snacks", 0.75)])
        self.assertEqual([p.id for p in diet.mealBalancingProperties],
                         ["p_kcal", "p_protein", "p_fiber", "p_fat", "p_net_carbs"])
        self.assertEqual({k: (v.min, v.max, v.step) for k, v in diet.portionSizes.conceptValues.items()},
                         {"1": (100, 310, 15), "623": (10, 700, 15)})
        self.assertEqual(len(diet.objectiveGroups), 6)  # ... and the salt limit

    def test_no_diet_blocks_ticked_no_call(self):
        self.sign_up(self.EVERY_MEAL)
        self.blocks.Apply.assert_not_called()

    def test_ticked_diet_blocks_are_applied_after_the_diet_exists(self):
        calls = []
        self.diets.Add.side_effect = lambda e: (calls.append("diet"), AddResponse(id="900"))[1]
        self.blocks.Apply.side_effect = lambda r: (calls.append("blocks"), DietBlockApplyResponse())[1]
        self.sign_up(self.EVERY_MEAL, dietBlocks=[DietBlockRef(id="2"), DietBlockRef(id="7")])
        request = self.blocks.Apply.call_args.args[0]
        self.assertEqual(calls, ["diet", "blocks"])
        self.assertEqual([b.id for b in request.blocks], ["2", "7"])
        self.assertEqual(request.user.id, "152")
        self.assertGreater(request.context.weightKg, 0)
        self.assertGreater(request.context.kcal, 1000)

    def test_a_block_that_fails_fails_the_sign_up(self):
        self.blocks.Apply.side_effect = RuntimeError("Vegan, operation 1: the user has no diet")
        context = Mock()
        self.service.SetupUser(form(DesiredSetup.simplified, meals=[MealInit(name="Lunch")],
                                    dietBlocks=[DietBlockRef(id="2")]), context)
        context.abort.assert_called_once()
        self.assertIn("Vegan", context.abort.call_args.args[1])

    def test_the_whole_food_tree_is_allowed_except_supplements(self):
        diet = self.sign_up(self.EVERY_MEAL)
        self.assertEqual(dict(diet.concepts.conceptValues), {"1": True, "660": False})

    def test_hated_foods_and_a_chosen_diet_are_applied_on_top(self):
        self.curated.Get.return_value = CuratedDiet(concepts=BoolConceptValues(conceptValues={"7": False}))
        diet = self.sign_up(self.EVERY_MEAL, diet=CuratedDietRef(id="5"),
                            hatedFoods=BoolConceptValues(conceptValues={"42": True, "43": False}))
        self.curated.Get.assert_called_once_with(GetRequest(id="5"))
        self.assertEqual(dict(diet.concepts.conceptValues), {"1": True, "660": False, "7": False, "42": False})

    def test_a_skipped_meal_is_not_created(self):
        meals = [MealInit(name="Breakfast", mealPref=MealStructurePreference.disable),
                 MealInit(name="Lunch", mealPref=MealStructurePreference.generated)]
        self.service.SetupUser(form(DesiredSetup.simplified, meals=meals), Mock())
        self.assertEqual([m.name for m in self.added_meals], ["Lunch"])
        diet = self.diets.Add.call_args.args[0]
        self.assertEqual([s.size for s in diet.mealSizes.sizes], [1.0])

    def test_fats_and_sugars_targets(self):
        self.sign_up(self.EVERY_MEAL)
        group = next(g.args[0] for g in self.groups.Add.call_args_list if g.args[0].name == "Fats and sugars")
        self.assertEqual(group.owner.id, "152")
        got = {}
        for o in group.objectives:
            self.assertEqual(o.applicationLevel.id, "day")
            got[o.numerator.id] = (o.useRatio, o.denominator.id if o.useRatio else None, o.scaleNumerator,
                                   o.min if o.useMin else None, o.max if o.useMax else None)
        self.assertEqual(got, {
            "p_sugars": (True, "p_kcal", 4, None, 0.17),  # 4 kcal/g: sugar kcal at most 17% of kcal
            "p_sfa": (True, "p_kcal", 9, None, 0.10),
            "p_pufa": (True, "p_kcal", 9, None, 0.09),
            "p_omega_3": (False, None, 1, 1.6, None),  # adequate intake for men (B12: 2.5 g was never met)
        })
        self.assertIn("1.6 g of omega-3", group.description)

    def test_omega_3_minimum_for_women(self):
        self.sign_up(self.EVERY_MEAL)
        self.groups.Add.reset_mock()
        self.diets.Add.reset_mock()
        meals = [MealInit(name="Lunch", mealPref=MealStructurePreference.generated)]
        f = form(DesiredSetup.simplified, meals=meals)
        f.personal.gender = Gender.female
        self.service.SetupUser(f, Mock())
        group = next(g.args[0] for g in self.groups.Add.call_args_list if g.args[0].name == "Fats and sugars")
        self.assertEqual(next(o.min for o in group.objectives if o.numerator.id == "p_omega_3"), 1.1)

    def test_no_vitamin_d_goal_and_no_placeholder_maximum(self):
        # B12: food alone gives 0.3-2 µg of the 15 µg, so the goal was missed in every plan.
        self.sign_up(self.EVERY_MEAL)
        group = next(g.args[0] for g in self.groups.Add.call_args_list
                     if g.args[0].name == "Vitamins and minerals")
        ids = {o.numerator.id for o in group.objectives}
        self.assertNotIn("p_vitamin_d", ids)
        self.assertIn("supplement", group.description)
        self.assertTrue(all(not (o.useMax and o.max > 10000) for o in group.objectives))

    def test_sodium_limit_is_its_own_group_weighted_like_the_macros(self):
        # New users' first plans went 100-300 mg over 2,300 mg: at reward 1 the limit lost to the macros.
        self.sign_up(self.EVERY_MEAL)
        groups = {g.args[0].name: g.args[0] for g in self.groups.Add.call_args_list}
        salt = groups["Salt limit"]
        self.assertEqual([(o.numerator.id, o.useMax, o.max) for o in salt.objectives], [("p_sodium", True, 2300)])
        self.assertEqual(salt.reward, 10.0)
        self.assertNotIn("p_sodium", {o.numerator.id for o in groups["Vitamins and minerals"].objectives})

    def test_custom_meal_names_are_created_not_dropped(self):
        # B07: "Second breakfast" and "Night snack" were skipped with only a log line.
        diet = self.sign_up([("Breakfast", True), ("Second breakfast", True), ("Lunch", False),
                             ("Night snack", True), ("Elevenses", True), ("Snack", True)])
        self.assertEqual([self.meal_names[s.meal.id] for s in diet.mealSizes.sizes],
                         ["Breakfast", "Second breakfast", "Lunch", "Night snack", "Elevenses", "Snack"])
        by_name = {m.name: m for m in self.added_meals}
        self.assertEqual(len(diet.mealSizes.sizes), 6)
        # A role match keeps the admin meal's settings; an unknown name may use any recipe.
        self.assertEqual(by_name["Second breakfast"].smartRecipes.minTime, 5)
        self.assertEqual((by_name["Elevenses"].smartRecipes.minTime, by_name["Elevenses"].smartRecipes.maxTime),
                         (0, 0))
        self.assertFalse(by_name["Lunch"].smartRecipes.enabled)
        self.assertTrue(all(m.owner.id == "152" and m.id == "" for m in self.added_meals))

    def test_one_recipe_per_meal_is_a_rule(self):
        # B14: as a soft goal it was traded away; plans mixed 2-5 recipes in one meal.
        self.sign_up(self.EVERY_MEAL)
        group = next(g.args[0] for g in self.groups.Add.call_args_list if g.args[0].name == "Recipe preferences")
        (o,) = group.objectives
        self.assertEqual((o.numerator.id, o.useMax, o.max, o.applicationLevel.id, o.hard),
                         ("p_recipe_count", True, 1, "meal", True))

    def test_admin_meal_for(self):
        from login.meal_creator import BaseMealCreator as C
        admin = {"breakfast": "B", "lunch": "L", "dinner": "D", "snacks": "S"}
        cases = {"Breakfast": ("B", C.EXACT), " lunch ": ("L", C.EXACT), "Second breakfast": ("B", C.ROLE),
                 "Supper": ("D", C.ROLE), "Snack": ("S", C.ROLE), "Night snack": ("S", C.ROLE),
                 "Post-workout": ("S", C.ROLE), "Elevenses": ("S", C.OTHER),
                 # The app's default meal names in Dutch.
                 "Ontbijt": ("B", C.ROLE), "Lunch": ("L", C.EXACT), "Avondeten": ("D", C.ROLE),
                 "Tussendoortjes": ("S", C.ROLE), "Middageten": ("L", C.ROLE)}
        for name, want in cases.items():
            self.assertEqual(C.admin_meal_for(name, admin), want, name)
        self.assertEqual(C.admin_meal_for("Elevenses", {"lunch": "L"}), ("L", C.OTHER))
        self.assertEqual(C.admin_meal_for("x", {}), (None, C.OTHER))

    def test_vitamin_a_target_is_in_micrograms(self):
        self.sign_up(self.EVERY_MEAL)
        group = next(g.args[0] for g in self.groups.Add.call_args_list
                     if g.args[0].name == "Vitamins and minerals")
        vit_a = next(o for o in group.objectives if o.numerator.id == "p_vitamin_a")
        self.assertEqual((vit_a.min, vit_a.max), (900, 3000))

    def test_a_failed_setup_fails_the_call(self):
        self.diets.Add.side_effect = RuntimeError("crud is down")
        context = Mock()
        context.abort.side_effect = Exception("aborted")
        with self.assertRaises(Exception):
            self.service.SetupUser(form(DesiredSetup.simplified, meals=[]), context)
        context.abort.assert_called_once()
        self.assertEqual(context.abort.call_args.args[0], grpc.StatusCode.INTERNAL)


if __name__ == '__main__':
    unittest.main()
