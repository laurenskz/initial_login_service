from abc import ABC
from dataclasses import dataclass
from typing import Iterable, Dict, Optional

from injector import inject

from com.baboea.models.concept_tag_pb2 import ConceptTagRef
from com.baboea.models.concepts_pb2 import ConceptRef
from com.baboea.models.meal_pb2 import Meal, MealRef
from com.baboea.models.objectivegroup_pb2 import ApplicationLevelRef, ObjectiveGroup, ObjectiveGroupRef
from com.baboea.models.property_pb2 import PropertyRef
from com.baboea.models.users_pb2 import UserRef, User
from com.baboea.services.base_pb2 import FindSingleHandleRequest
from com.baboea.models.diet_pb2 import UserDietDefinition
from com.baboea.services.diet_service_pb2_grpc import UserDietServiceStub
from com.baboea.services.property_service_pb2_grpc import PropertyServiceStub
from com.baboea.services.user_service_pb2_grpc import UserServiceStub


@dataclass
class InitProperties:
    kcal: PropertyRef
    fat: PropertyRef
    protein: PropertyRef
    fiber: PropertyRef
    net_carbs: PropertyRef
    recipe_count: PropertyRef
    food_weight: PropertyRef


@dataclass
class ApplicationLevels:
    meal: ApplicationLevelRef
    day: ApplicationLevelRef


@dataclass
class Concepts:
    root: ConceptRef
    water: ConceptRef
    pantry: ConceptRef
    fat: ConceptRef
    fruit: ConceptRef
    vegetable: ConceptRef
    # Food supplements: off in every curated diet, and in the default "eat everything" diet. None
    # when the environment has no such concept.
    supplements: Optional[ConceptRef] = None


@dataclass
class ConceptTags:
    common_item: ConceptTagRef
    side_dish: ConceptTagRef


class PropertyByHandleResolver(ABC):

    def resolve(self, handle: str) -> PropertyRef:
        pass


class GrpcPropertyByHandleResolver(PropertyByHandleResolver):

    @inject
    def __init__(self, service: PropertyServiceStub):
        self.service = service
        self.cache: Dict[str, PropertyRef] = {}

    def resolve(self, handle: str) -> PropertyRef:
        if handle in self.cache:
            return self.cache[handle]
        prop = self.service.ByHandleOrCreate(FindSingleHandleRequest(handle=handle))
        self.cache[handle] = prop
        return prop

    def warm(self, handles: Iterable[str]) -> None:
        """Looks the handles up at the same time (at start-up), so a sign-up doesn't resolve
        them one by one."""
        from login.channels import parallel_map
        parallel_map(self.resolve, [h for h in dict.fromkeys(handles) if h not in self.cache])


class UnitTestPropertyResolver(PropertyByHandleResolver):

    def resolve(self, handle: str) -> PropertyRef:
        return PropertyRef(id=handle)


class AdminDiet(ABC):
    """The admin user's diet: the template for a new user's meals, meal sizes and portion sizes."""

    def load(self) -> UserDietDefinition:
        pass


class GrpcAdminDiet(AdminDiet):
    def __init__(self, user_service: UserServiceStub, diet_service: UserDietServiceStub):
        self.user_service = user_service
        self.diet_service = diet_service

    def load(self) -> UserDietDefinition:
        admin: User = self.user_service.FindByHandle(FindSingleHandleRequest(handle="admin"))
        return self.diet_service.ByUser(UserRef(id=admin.id))
