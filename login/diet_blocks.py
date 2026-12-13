from typing import Optional

from injector import inject
from loguru import logger

from com.baboea.models.users_pb2 import UserRef
from com.baboea.services.diet_block_service_pb2 import DietBlockApplyRequest, DietBlockApplyResponse, \
    DietBlockContext, DIET_BLOCK_APPLY
from com.baboea.services.diet_block_service_pb2_grpc import DietBlockServiceStub
from com.baboea.services.login_service_pb2 import InitialLoginForm
from login.bmr import BmrUseCase


class DietBlockApplier:
    """Applies the diet blocks a new user ticked (Vegan, Keto, ...) to the plan just created.

    The backend resolves the admin-defined blocks against the user's plan and applies the
    result as one accepted change request, so the user can see later what each block changed.
    Blocks that scale by body weight or by the kcal target get them from the sign-up form.
    """

    @inject
    def __init__(self, stub: DietBlockServiceStub, bmr: BmrUseCase):
        self.stub = stub
        self.bmr = bmr

    @staticmethod
    def context(form: InitialLoginForm, min_kcal: float, max_kcal: float) -> DietBlockContext:
        return DietBlockContext(weightKg=form.personal.weightKg, kcal=(min_kcal + max_kcal) / 2)

    def apply(self, user: UserRef, form: InitialLoginForm) -> Optional[DietBlockApplyResponse]:
        if not form.dietBlocks:
            return None
        reqs = self.bmr.calculate(form)
        response = self.stub.Apply(DietBlockApplyRequest(
            user=user,
            requestedBy=user,
            blocks=form.dietBlocks,
            context=self.context(form, reqs.minKcal, reqs.maxKcal),
            mode=DIET_BLOCK_APPLY,
        ))
        logger.bind(user=user.id).info(
            "Diet blocks applied: {} edit(s), change request {}", len(response.edits.edits),
            response.changeRequestId or "-")
        return response
