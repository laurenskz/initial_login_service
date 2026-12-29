import os
from dataclasses import dataclass
from typing import Optional

import grpc
from loguru import logger

from login.channels import make_channel, parallel_map
from injector import Module, singleton, provider

from com.baboea.models.concepts_pb2 import ConceptRef
from com.baboea.models.diet_pb2 import UserDietDefinition
from com.baboea.models.users_pb2 import User, UserRef
from com.baboea.services.application_level_service_pb2_grpc import ApplicationLevelServiceStub
from com.baboea.services.base_pb2 import FindSingleHandleRequest, GetRequest
from com.baboea.services.concept_service_pb2_grpc import ConceptServiceStub
from com.baboea.services.concept_tag_service_pb2_grpc import ConceptTagServiceStub
from com.baboea.services.curated_diet_service_pb2_grpc import CuratedDietServiceStub
from com.baboea.services.diet_service_pb2_grpc import UserDietServiceStub
from com.baboea.services.diet_block_service_pb2_grpc import DietBlockServiceStub
from com.baboea.services.login_service_pb2_grpc import UserInitServiceServicer
from com.baboea.services.meal_plan_day_service_pb2_grpc import MealPlanDayServiceStub
from com.baboea.services.meal_service_pb2_grpc import MealServiceStub
from com.baboea.services.objective_group_service_pb2_grpc import ObjectiveGroupServiceStub
from com.baboea.services.property_service_pb2_grpc import PropertyServiceStub
from com.baboea.services.recipe_service_pb2_grpc import RecipeServiceStub
from com.baboea.services.template_recipe_service_pb2_grpc import ImprovedTemplateRecipeServiceStub
from com.baboea.services.user_service_pb2_grpc import UserServiceStub
from login.GrpcSimplifiedLoginService import GrpcSimplifiedLoginService
from login.bmr import BaseBmrUseCase
from login.bmr import BmrUseCase
from login.day_creator import BaseDayCreator
from login.dependencies import Concepts, ConceptTags, InitProperties, ApplicationLevels, PropertyByHandleResolver, \
    AdminDiet, GrpcAdminDiet
from login.dependencies import GrpcPropertyByHandleResolver
from login.impl import GrpcLoginService
from login.meal_creator import BaseMealCreator
from login.nutrients import VitaminsAndMinerals, NUTRIENT_DATA
from login.objective_group_creator import BaseObjectiveGroupCreator
from login.simplified_setup import ObjectiveGroupCreator, MealCreator, DayCreator


def optional_concept(concept_service: ConceptServiceStub, handle: str) -> Optional[ConceptRef]:
    try:
        concept = concept_service.ByHandle(FindSingleHandleRequest(handle=handle))
        return ConceptRef(id=concept.id) if concept.id else None
    except grpc.RpcError:
        logger.warning(f"No concept with handle '{handle}'")
        return None


class CreatorModule(Module):
    @singleton
    @provider
    def provide_objective_creator(self, b: BaseObjectiveGroupCreator) -> ObjectiveGroupCreator:
        return b

    @singleton
    @provider
    def provide_meal_creator(self, b: BaseMealCreator) -> MealCreator:
        return b

    @singleton
    @provider
    def provide_day_creator(self, b: BaseDayCreator) -> DayCreator:
        return b


class ObjectiveModule(Module):

    @singleton
    @provider
    def provide_vitamins_and_minerals(self) -> VitaminsAndMinerals:
        return NUTRIENT_DATA


@dataclass
class Locations:
    crud_address: str


class UseCaseModule(Module):

    @provider
    @singleton
    def provide_bmr(self, bmr: BaseBmrUseCase) -> BmrUseCase:
        return bmr

    @provider
    @singleton
    def provide_user_init_servicer(self, login: GrpcSimplifiedLoginService) -> UserInitServiceServicer:
        return login


class DataModule(Module):
    @provider
    @singleton
    def provide_init_properties(self, prop_service: PropertyServiceStub) -> InitProperties:
        handles = ["kcal", "protein", "net_carbs", "fat", "fiber", "recipe_count", "food_weight"]
        found = parallel_map(lambda h: prop_service.ByHandleOrCreate(FindSingleHandleRequest(handle=h)), handles)
        return InitProperties(**dict(zip(handles, found)))

    @provider
    @singleton
    def provide_concepts(self, concept_service: ConceptServiceStub) -> Concepts:
        handles = ["root", "fat", "pantry", "water", "fruit", "vegetable"]
        # The required concepts and the optional one, all at the same time.
        results = parallel_map(
            lambda h: optional_concept(concept_service, h) if h == "supplements"
            else ConceptRef(id=concept_service.ByHandle(FindSingleHandleRequest(handle=h)).id),
            handles + ["supplements"])
        return Concepts(**dict(zip(handles, results[:-1])), supplements=results[-1])

    @provider
    @singleton
    def provide_tags(self, tag_service: ConceptTagServiceStub) -> ConceptTags:
        return ConceptTags(
            common_item=tag_service.ByHandleOrCreate(FindSingleHandleRequest(handle="common_supermarket")),
            side_dish=tag_service.ByHandleOrCreate(FindSingleHandleRequest(handle="normal_side_food")),
        )

    @provider
    @singleton
    def provide_application_levels(self, application_service: ApplicationLevelServiceStub) -> ApplicationLevels:
        return ApplicationLevels(
            meal=application_service.ByHandleOrCreate(FindSingleHandleRequest(handle="meal")),
            day=application_service.ByHandleOrCreate(FindSingleHandleRequest(handle="day")),
        )

    @provider
    @singleton
    def provide_admin_diet(self, user_service: UserServiceStub,
                           diet_service: UserDietServiceStub) -> AdminDiet:
        # Loaded per sign-up, so a change to the admin's meals, meal sizes or portions applies to the
        # next new user without restarting this service.
        return GrpcAdminDiet(user_service, diet_service)


class NetworkingModule(Module):

    @provider
    @singleton
    def property_resolver(self, resolver: GrpcPropertyByHandleResolver) -> PropertyByHandleResolver:
        return resolver

    @provider
    @singleton
    def provide_property_stub(self, locations: Locations) -> PropertyServiceStub:
        return PropertyServiceStub(make_channel(locations.crud_address))

    @singleton
    @provider
    def provide_template_recipe_stub(self, locations: Locations) -> ImprovedTemplateRecipeServiceStub:
        return ImprovedTemplateRecipeServiceStub(make_channel(locations.crud_address))

    @provider
    @singleton
    def provide_concept_stub(self, locations: Locations) -> ConceptServiceStub:
        return ConceptServiceStub(make_channel(locations.crud_address))

    @provider
    @singleton
    def provide_concept_tag_stub(self, locations: Locations) -> ConceptTagServiceStub:
        return ConceptTagServiceStub(make_channel(locations.crud_address))

    @provider
    @singleton
    def provide_application_stub(self, locations: Locations) -> ApplicationLevelServiceStub:
        return ApplicationLevelServiceStub(make_channel(locations.crud_address))

    @provider
    @singleton
    def provide_locations(self) -> Locations:
        return Locations(
            crud_address=os.getenv("CRUD_SERVICE_URL") or "localhost:50052"
        )

    @provider
    @singleton
    def provide_diet_block_stub(self, locations: Locations) -> DietBlockServiceStub:
        return DietBlockServiceStub(make_channel(locations.crud_address))

    @provider
    @singleton
    def provide_meal_service(self, locations: Locations) -> MealServiceStub:
        return MealServiceStub(make_channel(locations.crud_address))

    @provider
    @singleton
    def provide_quantified_recipes(self, locations: Locations) -> RecipeServiceStub:
        return RecipeServiceStub(make_channel(locations.crud_address))

    @provider
    @singleton
    def provide_day_service(self, locations: Locations) -> MealPlanDayServiceStub:
        return MealPlanDayServiceStub(make_channel(locations.crud_address))

    @provider
    @singleton
    def provide_user_service(self, locations: Locations) -> UserServiceStub:
        return UserServiceStub(make_channel(locations.crud_address))

    @provider
    @singleton
    def provide_objective_group_service(self, locations: Locations) -> ObjectiveGroupServiceStub:
        return ObjectiveGroupServiceStub(make_channel(locations.crud_address))

    @provider
    @singleton
    def provide_diet_service(self, locations: Locations) -> UserDietServiceStub:
        return UserDietServiceStub(make_channel(locations.crud_address))

    @provider
    @singleton
    def provide_curated_diet(self, locations: Locations) -> CuratedDietServiceStub:
        return CuratedDietServiceStub(make_channel(locations.crud_address))
