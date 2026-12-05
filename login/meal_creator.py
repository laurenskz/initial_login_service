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

    def copy_meal_from_admin_diet(self, user: UserRef, admin_meal_ref: MealRef, init: MealInit) -> MealRef:
        admin_meal: Meal = self.meal_service.Get(GetRequest(id=admin_meal_ref.id))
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
        planned only from the recipes the user picks. The admin's other smart-recipe settings stay."""
        meal.smartRecipes.enabled = init.smart.enabled
        return meal

    def create_meals(self, user: UserRef, login: InitialLoginForm,
                     admin_diet: UserDietDefinition) -> Iterable[ClientMealSize]:
        # The admin's meals by name, with the admin's size for each (dinner bigger, snacks smaller).
        admin_meals: Dict[str, ClientMealSize] = {}
        for s in admin_diet.mealSizes.sizes:
            admin_meal: Meal = self.meal_service.Get(GetRequest(id=s.meal.id))
            admin_meals[admin_meal.name.strip().lower()] = s
        result = []
        for m in login.meals:
            if m.mealPref == MealStructurePreference.disable:
                continue
            admin = admin_meals.get(m.name.strip().lower())
            if m.mealPref == MealStructurePreference.generated and admin is not None:
                result.append(ClientMealSize(
                    meal=self.copy_meal_from_admin_diet(user, admin.meal, m),
                    size=admin.size or self.meal_sizes[m.mealSize]
                ))
            elif m.mealPref == MealStructurePreference.ownRecipe:
                result.append(ClientMealSize(
                    meal=self.meal_based_on_template(user, m),
                    size=self.meal_sizes[m.mealSize]
                ))
            else:
                logger.warning(f"Sign-up meal '{m.name}' is not one of the admin's meals: skipped")
        return result
