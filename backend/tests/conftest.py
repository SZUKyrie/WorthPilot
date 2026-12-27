import pytest

from worthpilot.api import create_app
from worthpilot.config import Settings
from worthpilot.domain import ShoppingRequest
from worthpilot.persistence import Repository, migrate


@pytest.fixture
def settings(tmp_path):
    return Settings(
        _env_file=None,
        data_dir=tmp_path,
        data_mode="demo",
        model_mode="scripted",
        agent_engine="action_loop",
        demo_scenario="normal",
        allow_model_calls=False,
        allow_ebay_calls=False,
        OPENAI_API_KEY="",
        EBAY_ACCESS_TOKEN="",
    )


@pytest.fixture
def repository(settings):
    migrate(settings.database_url)
    store = Repository(settings.database_url)
    yield store
    store.engine.dispose()


@pytest.fixture
def shopping_request():
    return ShoppingRequest(
        market="EBAY_US",
        currency="USD",
        budget="1000.00",
        budget_basis="item",
        purpose="学习和编程",
        minimum_ram_gb=16,
        minimum_storage_gb=512,
        condition="new",
    )


@pytest.fixture
def app(settings, repository):
    return create_app(settings, repository)


def submit_run(repository, settings, request, session_id=None, revision=0, key="request-key-0001"):
    identifier = session_id or repository.create_session()["id"]
    return repository.submit(
        identifier,
        revision,
        request,
        key,
        settings.data_mode,
        settings.model_mode,
        settings.demo_scenario,
        settings.blockers(),
        settings.agent_engine,
    )
