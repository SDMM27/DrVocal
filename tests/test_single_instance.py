import sys
import uuid

import pytest

from drvocal.single_instance import acquire_single_instance


@pytest.mark.skipif(sys.platform != "win32", reason="mutex Windows")
def test_second_acquire_fails_while_first_is_held():
    name = rf"Local\DrVocal.Test.{uuid.uuid4().hex}"
    first = acquire_single_instance(name)
    assert first is not None
    assert acquire_single_instance(name) is None
    first.close()  # type: ignore[attr-defined]
    again = acquire_single_instance(name)
    assert again is not None
    again.close()  # type: ignore[attr-defined]
