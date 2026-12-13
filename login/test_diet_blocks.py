import unittest
from unittest.mock import MagicMock

from com.baboea.models.diet_block_pb2 import DietBlockRef
from com.baboea.models.users_pb2 import UserRef
from com.baboea.services.diet_block_service_pb2 import DietBlockApplyResponse, DIET_BLOCK_APPLY
from com.baboea.services.login_service_pb2 import InitialLoginForm, PersonalData
from login.bmr import UserReqs
from login.diet_blocks import DietBlockApplier


def reqs(min_kcal, max_kcal):
    return UserReqs(min_kcal, max_kcal, 0, 0, 0, 0, 0, 0, 0, 0)


class DietBlockApplierTest(unittest.TestCase):
    def setUp(self):
        self.stub = MagicMock()
        self.stub.Apply.return_value = DietBlockApplyResponse(changeRequestId="5")
        self.bmr = MagicMock()
        self.bmr.calculate.return_value = reqs(1900, 2100)
        self.applier = DietBlockApplier(self.stub, self.bmr)
        self.user = UserRef(id="9")

    def test_no_blocks_no_call(self):
        self.assertIsNone(self.applier.apply(self.user, InitialLoginForm()))
        self.stub.Apply.assert_not_called()

    def test_blocks_applied_in_order_with_weight_and_kcal(self):
        form = InitialLoginForm(personal=PersonalData(weightKg=72.5),
                                dietBlocks=[DietBlockRef(id="3"), DietBlockRef(id="1")])
        self.assertEqual(self.applier.apply(self.user, form).changeRequestId, "5")
        request = self.stub.Apply.call_args[0][0]
        self.assertEqual([b.id for b in request.blocks], ["3", "1"])
        self.assertEqual(request.mode, DIET_BLOCK_APPLY)
        self.assertEqual(request.user.id, "9")
        self.assertEqual(request.requestedBy.id, "9")
        self.assertEqual(request.context.weightKg, 72.5)
        self.assertEqual(request.context.kcal, 2000)

    def test_a_failing_block_fails_the_sign_up(self):
        self.stub.Apply.side_effect = RuntimeError("Vegan, operation 1: the user has no diet")
        form = InitialLoginForm(dietBlocks=[DietBlockRef(id="3")])
        with self.assertRaises(RuntimeError):
            self.applier.apply(self.user, form)


if __name__ == "__main__":
    unittest.main()
