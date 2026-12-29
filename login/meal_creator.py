from typing import Iterable, Dict

from loguru import logger

from injector import inject

from com.baboea.concept_pb2 import BoolConceptValues
from com.baboea.models.curated_diet_pb2 import CuratedDiet
from com.baboea.models.diet_pb2 import ClientMealSize, UserDietDefinition
from com.baboea.models.localized_pb2 import LocaleRef
from com.baboea.models.meal_pb2 import MealRef, Meal
from com.baboea.models.template_recipe_data_pb2 import ImprovedTemplateRecipe, TemplateRecipeLocalized, \
    ImprovedTemplateRecipeRef
from com.baboea.models.users_pb2 import UserRef
from com.baboea.services.base_pb2 import GetRequest, AddResponse
from com.baboea.services.curated_diet_service_pb2_grpc import CuratedDietServiceStub
from com.baboea.services.login_service_pb2 import InitialLoginForm, MealStructurePreference, MealInit, MealSize
from com.baboea.services.meal_service_pb2_grpc import MealServiceStub
from com.baboea.services.template_recipe_service_pb2_grpc import ImprovedTemplateRecipeServiceStub
from login.dependencies import Concepts
from login.simplified_setup import MealCreator
from login.channels import parallel_map


class BaseMealCreator(MealCreator):
    meal_sizes = {
        MealSize.big: 1.5,
        MealSize.normal: 1.0,
        MealSize.small: 0.5
    }

    @inject
    def __init__(self,
                 meal_service: MealServiceStub,
                 template_recipe_service: ImprovedTemplateRecipeServiceStub,
                 concepts: Concepts
                 ):
        super().__init__()
        self.template_recipe_service = template_recipe_service
        self.meal_service = meal_service
        self.concepts = concepts

    def copy_meal_from_admin_diet(self, user: UserRef, admin_meal_ref: MealRef, init: MealInit,
                                  admin_meal: Meal = None) -> MealRef:
        if admin_meal is None:
            admin_meal = self.meal_service.Get(GetRequest(id=admin_meal_ref.id))
        meal = Meal()
        meal.CopyFrom(admin_meal)
        meal.owner.CopyFrom(user)
        meal.id = ""
        BaseMealCreator.apply_choice(meal, init)
        our_meal: AddResponse = self.meal_service.Add(meal)
        return MealRef(id=our_meal.id)

    def meal_based_on_template(self, user: UserRef, init: MealInit) -> MealRef:
        if init.templateRecipe.groups:
            user_meal = self.meal_based_on_template_recipe(user, init)
        else:
            user_meal = self.meal_based_on_side_dishes(user, init)
        meal_res: AddResponse = self.meal_service.Add(user_meal)
        return MealRef(id=meal_res.id)

    def meal_based_on_side_dishes(self, user: UserRef, init: MealInit):
        return Meal(
            name=init.name,
            owner=user,
            balanced=True,
            enableSides=True,
            maxSideKcalPercentage=100,
            simplifiedSides=init.sideDishes,
            maxSideFoods=init.maxSideFoods
        )

    def meal_based_on_template_recipe(self, user: UserRef, init: MealInit):
        template_recipe = ImprovedTemplateRecipe()
        template_recipe.CopyFrom(init.templateRecipe)
        template_recipe.owner.CopyFrom(user)
        while len(template_recipe.localizations) > 0:
            template_recipe.localizations.pop()
        template_recipe.localizations.append(TemplateRecipeLocalized(
            name=f"My standard {init.name}",
            locale=LocaleRef(id="en"),
        ))
        res: AddResponse = self.template_recipe_service.Add(template_recipe)
        user_meal = Meal(
            name=init.name,
            owner=user,
            templateRecipes=[ImprovedTemplateRecipeRef(id=res.id)],
            balanced=True,
            enableSides=False,
            maxSideKcalPercentage=30,
            concepts=BoolConceptValues(
                conceptValues={self.concepts.root.id: False}
            )
        )
        return user_meal

    @staticmethod
    def apply_choice(meal: Meal, init: MealInit) -> Meal:
        """The sign-up choice for this meal: "Surprise me" (smart.enabled) lets the planner find
        recipes for it (smart recipes on); "Pick recipes" turns smart recipes off, so the meal is
        planned only from the recipes the user picks. The admin's other smart-recipe settings stay.

        "My usual" (mealPref ownRecipe, no ingredients) is planned only from the simple recipes
        (fixed amounts of what the user already eats) they add right after sign-up: smart recipes
        off and the admin's template recipes left out. A usual breakfast, lunch or dinner also gets
        none of the admin's default snack boxes: the user's own food is the meal, not padded with
        fruit, yogurt or a drink they didn't ask for. A snack meal keeps them: snacks are planned
        from snack boxes (the app sets the ones the user picks right after sign-up)."""
        meal.smartRecipes.enabled = init.smart.enabled
        if init.mealPref == MealStructurePreference.ownRecipe and not init.ownRecipeIngredients:
            meal.smartRecipes.enabled = False
            del meal.templateRecipes[:]
            del meal.recipes[:]
            if not BaseMealCreator.is_snack_meal(init.name):
                del meal.snackBoxes[:]
        return meal

    @staticmethod
    def is_snack_meal(name: str) -> bool:
        """Whether a meal name is a snack meal ("Snacks", "Afternoon snack", "Tussendoortjes")."""
        key = name.strip().lower()
        return any(w in key for w in dict(BaseMealCreator.ROLE_WORDS)["snacks"])

    # A custom meal name is matched to the admin meal it is most like, by these words (B07):
    # "Second breakfast" plans like Breakfast, "Night snack" like Snacks. The Dutch words are
    # the names the app gives the default meals in Dutch (Ontbijt, Lunch, Avondeten,
    # Tussendoortjes). Dinner comes before Snacks, so "Avondeten" is dinner, not an evening snack.
    ROLE_WORDS = [
        ("breakfast", ("breakfast", "brunch", "morning", "ontbijt")),
        ("lunch", ("lunch", "midday", "noon", "middag")),
        ("dinner", ("dinner", "supper", "evening", "diner", "avondeten", "avondmaal")),
        ("snacks", ("snack", "workout", "night", "tea", "dessert", "shake", "bedtime",
                    "tussendoor", "training")),
    ]

    EXACT, ROLE, OTHER = "exact", "role", "other"

    @staticmethod
    def admin_meal_for(name: str, admin_meals: Dict[str, ClientMealSize]):
        """(admin meal, match) for a sign-up meal name: the admin meal with that name (EXACT), else
        the one whose role words the name contains (ROLE), else the snack meal or any meal (OTHER)."""
        key = name.strip().lower()
        if key in admin_meals:
            return admin_meals[key], BaseMealCreator.EXACT
        for role, words in BaseMealCreator.ROLE_WORDS:
            if any(w in key for w in words):
                for admin_name, admin in admin_meals.items():
                    if role.rstrip("s") in admin_name:
                        return admin, BaseMealCreator.ROLE
        fallback = next((a for n, a in admin_meals.items() if "snack" in n), None)
        return (fallback or next(iter(admin_meals.values()), None)), BaseMealCreator.OTHER

    def copy_custom_meal(self, user: UserRef, admin_meal_ref: MealRef, init: MealInit, keep_categories: bool,
                         admin_meal: Meal = None) -> MealRef:
        """A meal the admin diet doesn't have: a copy of the most similar admin meal under the user's
        own name. Without a role match it may use any recipe (no category, no time limit)."""
        if admin_meal is None:
            admin_meal = self.meal_service.Get(GetRequest(id=admin_meal_ref.id))
        meal = Meal()
        meal.CopyFrom(admin_meal)
        meal.owner.CopyFrom(user)
        meal.id = ""
        meal.name = init.name.strip()
        if not keep_categories:
            del meal.smartRecipes.categories[:]
            meal.smartRecipes.minTime = 0
            meal.smartRecipes.maxTime = 0
        BaseMealCreator.apply_choice(meal, init)
        return MealRef(id=self.meal_service.Add(meal).id)

    def create_meals(self, user: UserRef, login: InitialLoginForm,
                     admin_diet: UserDietDefinition) -> Iterable[ClientMealSize]:
        # The admin's meals, each fetched once and all at the same time, by name, with the admin's
        # size for each (dinner bigger, snacks smaller).
        sizes = list(admin_diet.mealSizes.sizes)
        fetched = parallel_map(lambda s: self.meal_service.Get(GetRequest(id=s.meal.id)), sizes)
        admin_meals: Dict[str, ClientMealSize] = {}
        admin_meal_by_id: Dict[str, Meal] = {}
        for s, admin_meal in zip(sizes, fetched):
            admin_meals[admin_meal.name.strip().lower()] = s
            admin_meal_by_id[s.meal.id] = admin_meal

        def create(m: MealInit):
            if m.mealPref == MealStructurePreference.disable:
                return None
            if m.mealPref == MealStructurePreference.ownRecipe and m.ownRecipeIngredients:
                # The old flow: a fixed recipe from the ingredients the user entered. Without
                # ingredients ("My usual") the meal is made like the others; see apply_choice.
                return ClientMealSize(
                    meal=self.meal_based_on_template(user, m),
                    size=self.meal_sizes[m.mealSize]
                )
            if not m.name.strip():
                logger.warning("Sign-up meal without a name: skipped")
                return None
            admin, match = BaseMealCreator.admin_meal_for(m.name, admin_meals)
            if admin is None:
                raise ValueError("The admin diet has no meals to copy")
            if match == BaseMealCreator.EXACT:
                return ClientMealSize(
                    meal=self.copy_meal_from_admin_diet(user, admin.meal, m, admin_meal_by_id.get(admin.meal.id)),
                    size=admin.size or self.meal_sizes[m.mealSize]
                )
            logger.info(f"Sign-up meal '{m.name}' is not an admin meal: planned like meal {admin.meal.id} ({match})")
            return ClientMealSize(
                meal=self.copy_custom_meal(user, admin.meal, m, keep_categories=match == BaseMealCreator.ROLE,
                                           admin_meal=admin_meal_by_id.get(admin.meal.id)),
                size=self.meal_sizes[m.mealSize]
            )

        # The user's meals are independent of each other: added at the same time, kept in order.
        return [x for x in parallel_map(create, login.meals) if x is not None]
