from typing import Iterable, List

import grpc

from login.channels import run_both
from injector import inject
from loguru import logger

from com.baboea.concept_pb2 import BoolConceptValues
from com.baboea.models.curated_diet_pb2 import CuratedDiet
from com.baboea.models.diet_pb2 import ClientMealSize, UserDietDefinition, MealSizes
from com.baboea.models.objectivegroup_pb2 import ObjectiveGroupRef
from com.baboea.models.property_pb2 import PropertyRef
from com.baboea.models.users_pb2 import User, UserRef
from com.baboea.services.base_pb2 import AddResponse, GetRequest, OperationResponse
from com.baboea.services.curated_diet_service_pb2_grpc import CuratedDietServiceStub
from com.baboea.services.diet_service_pb2_grpc import UserDietServiceStub
from com.baboea.services.login_service_pb2 import InitialLoginForm
from com.baboea.services.login_service_pb2_grpc import UserInitServiceServicer
from com.baboea.services.user_service_pb2_grpc import UserServiceStub
from login.dependencies import InitProperties, AdminDiet, Concepts
from login.diet_blocks import DietBlockApplier
from login.simplified_setup import ObjectiveGroupCreator, MealCreator, DayCreator


class GrpcSimplifiedLoginService(UserInitServiceServicer):
    """Sign-up: creates a new user's meals, day, objectives and diet."""

    @inject
    def __init__(self,
                 objective_creator: ObjectiveGroupCreator,
                 meal_creator: MealCreator,
                 day_creator: DayCreator,
                 user_service: UserServiceStub,
                 user_diet_service: UserDietServiceStub,
                 curated_diet_service: CuratedDietServiceStub,
                 admin_diet: AdminDiet,
                 props: InitProperties,
                 concepts: Concepts,
                 diet_blocks: DietBlockApplier,
                 ):
        super().__init__()
        self.user_diet_service = user_diet_service
        self.user_service = user_service
        self.objective_creator = objective_creator
        self.meal_creator = meal_creator
        self.day_creator = day_creator
        self.curated_diet_service = curated_diet_service
        self.admin_diet = admin_diet
        self.props = props
        self.concepts = concepts
        self.diet_blocks = diet_blocks

    def SetupUser(self, request: InitialLoginForm, context):
        try:
            user = self.create_user(request)
            logger.bind(user=user.id).info("User set up")
            return OperationResponse()
        except Exception as e:
            # Fail the call: a user left without a diet has no meal sizes, portion sizes or
            # meal-balancing properties, and generating their plan fails.
            logger.exception("Failed to set up user")
            context.abort(grpc.StatusCode.INTERNAL, f"Setting up the user failed: {e}")

    def create_user(self, request) -> UserRef:
        response: AddResponse = self.user_service.Add(
            User(externalId=request.remoteUserId, name=request.personal.name))
        user: UserRef = UserRef(id=response.id)
        # Meals (admin diet, then the user's copies) and goal groups don't depend on each other:
        # made at the same time.
        def meals():
            diet = self.admin_diet.load()
            return diet, list(self.meal_creator.create_meals(user, request, diet))

        (admin_diet, meals_with_size), objective_groups = run_both(
            meals, lambda: list(self.objective_creator.create_user(user, request)))
        self.day_creator.create_meals(user, request, [m.meal for m in meals_with_size])
        self.user_diet_service.Add(
            self.create_diet(
                request,
                self.load_curated_diet(request),
                admin_diet=admin_diet,
                user=user,
                all_meals=meals_with_size,
                target_objective_groups=objective_groups,
                meal_balancing_properties=self.get_meal_balancing_properties(self.props),
                concepts=self.concepts,
            )
        )
        # Last, on the finished plan: the blocks change the diet and objectives created above.
        # A block that can't be applied fails the sign-up: a vegan must not get meat silently.
        self.diet_blocks.apply(user, request)
        return user

    def load_curated_diet(self, request: InitialLoginForm) -> CuratedDiet:
        # No diet chosen (the app does not ask at sign-up): the user eats everything. They can pick
        # or tune a diet later, themselves or with the AI.
        if not request.diet.id:
            return CuratedDiet()
        return self.curated_diet_service.Get(GetRequest(id=request.diet.id))

    @staticmethod
    def create_diet(
            request: InitialLoginForm,
            curated: CuratedDiet,
            admin_diet: UserDietDefinition,
            user: UserRef,
            all_meals: Iterable[ClientMealSize],
            target_objective_groups: Iterable[ObjectiveGroupRef],
            meal_balancing_properties: Iterable[PropertyRef],
            concepts: Concepts,
    ) -> UserDietDefinition:
        # The whole food tree is allowed (root on) and supplements are not, as in every curated
        # diet; then the chosen diet's own choices, then the foods the user hates.
        base = {concepts.root.id: True}
        if concepts.supplements is not None:
            base[concepts.supplements.id] = False
        return UserDietDefinition(
            owner=user,
            objectiveGroups=target_objective_groups,
            portionSizes=admin_diet.portionSizes,
            concepts=BoolConceptValues(
                conceptValues={
                    **base,
                    **curated.concepts.conceptValues,
                    **{food: False for food, hated in request.hatedFoods.conceptValues.items() if hated},
                },
                tagPreferences=curated.concepts.tagPreferences
            ),
            mealSizes=MealSizes(sizes=all_meals),
            mealBalancingProperties=meal_balancing_properties
        )

    @staticmethod
    def get_meal_balancing_properties(properties: InitProperties) -> List[PropertyRef]:
        return [
            properties.kcal,
            properties.protein,
            properties.fiber,
            properties.fat,
            properties.net_carbs
        ]

    def StreamWithMe(self, request_iterator, context):
        return super().StreamWithMe(request_iterator, context)
