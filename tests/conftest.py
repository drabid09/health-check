"""Test setup. Environment is fixed before the application is imported; the corpus is a synthetic fixture."""
import os
import tempfile
from pathlib import Path

_tmp = Path(tempfile.mkdtemp(prefix="chi-tests-"))
os.environ.update({
    "CHI_DATABASE_URL": "sqlite:///%s" % (_tmp / "default.sqlite"),
    "CHI_REFERENCE_DIR": str(Path(__file__).parent / "fixtures" / "reference"),
    "CHI_INDEX_PATH": str(_tmp / "index.sqlite"),
    "CHI_COUNTRY": "TST",
    "CHI_RUN_INLINE": "1",
    "CHI_LLM_PROVIDER": "none",
    "CHI_LIVE_ABSTRACTS": "0",
})
os.environ.pop("CHI_ACCESS_TOKEN", None)

import typing  # noqa: E402

import pytest  # noqa: E402
from pydantic import BaseModel  # noqa: E402

from chi import models  # noqa: E402
from chi.llm import provider as provider_mod  # noqa: E402
from chi.pipeline import schemas  # noqa: E402


@pytest.fixture(autouse=True)
def fresh_state(tmp_path):
    models.init_db("sqlite:///%s" % (tmp_path / "t.sqlite"))
    provider_mod.set_provider(provider_mod.Provider())
    yield
    provider_mod.set_provider(provider_mod.Provider())


@pytest.fixture
def db():
    s = models.session()
    yield s
    s.close()


@pytest.fixture
def inv(db):
    i = models.Investigation(title="Low ANC attendance", country="Testland", district="Testdistrict", community="Ward 9",
                             reported_concern="Few women attend antenatal care at the health post",
                             reported_by="Municipal health section", target_population="Pregnant women")
    db.add(i)
    db.commit()
    return i


@pytest.fixture
def client():
    from fastapi.testclient import TestClient
    from chi.web.app import app
    return TestClient(app)  # not used as a context manager, so startup does not re-point the database


def build(model, finding_refs=("E999",)):
    """Smallest schema-valid instance of a model, as a dict. Findings claim evidence with the given refs."""
    if model is schemas.Finding:
        return {"statement": "Generated statement for tests", "basis": "evidence", "refs": list(finding_refs),
                "confidence": "high", "caveat": ""}
    out = {}
    for name, field in model.model_fields.items():
        out[name] = _value(field.annotation, finding_refs)
    return out


def _value(tp, refs):
    origin = typing.get_origin(tp)
    if origin in (list, typing.List):
        return [_value(typing.get_args(tp)[0], refs)]
    if origin is typing.Literal:
        return typing.get_args(tp)[0]
    if isinstance(tp, type) and issubclass(tp, BaseModel):
        return build(tp, refs)
    return "text"


class FakeProvider(provider_mod.Provider):
    """Returns schema-valid output without calling any service, and records the prompts it was given."""
    name = "fake"

    def __init__(self, refs=("E999",), overrides=None):
        self.refs, self.overrides, self.calls = refs, overrides or {}, []

    def available(self):
        return True

    def describe(self):
        return "Fake provider (tests)"

    def generate(self, system, user, schema):
        self.calls.append({"system": system, "user": user, "schema": schema})
        data = build(schema, self.refs)
        data.update(self.overrides.get(schema.__name__, {}))
        return schema.model_validate(data).model_dump(), {"provider": "fake", "model": "fake-model"}
