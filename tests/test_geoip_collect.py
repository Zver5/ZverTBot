# isort: skip_file

from importlib import util
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = PROJECT_ROOT / "hass" / "geo" / "geoip-collect.py"


def load_geoip_collector():
    spec = util.spec_from_file_location("geoip_collect", MODULE_PATH)
    assert spec is not None
    assert spec.loader is not None
    module = util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_geoip_enrichment_supports_naiveproxy_and_existing_protocols():
    module = load_geoip_collector()

    for protocol in ("awg", "xray", "hysteria", "naiveproxy"):
        assert module._supports_geoip_protocol({"protocol": protocol})

    assert not module._supports_geoip_protocol({"protocol": "unknown"})
    assert not module._supports_geoip_protocol({})
