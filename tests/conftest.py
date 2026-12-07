import pytest


@pytest.fixture(scope="session")
def tiny_wan(tmp_path_factory):
    pytest.importorskip("diffusers")
    from tests import tiny_wan
    return tiny_wan.build(tmp_path_factory.mktemp("tinywan"))
