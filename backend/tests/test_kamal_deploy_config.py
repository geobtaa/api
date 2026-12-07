import re
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
APP_REVISION_EXPR = (
    "ENV.fetch('APP_REVISION') { ENV.fetch('KAMAL_VERSION') "
    "{ `git rev-parse --verify HEAD`.strip } }"
)


def _load_deploy_config(path: str) -> dict:
    config_text = (REPO_ROOT / path).read_text()
    config_text = re.sub(r"<%.*?%>", "", config_text, flags=re.DOTALL)
    return yaml.safe_load(config_text)


def test_prd_secret_override_keeps_base_secrets():
    base_config = _load_deploy_config("config/deploy.yml")
    prd_config = _load_deploy_config("config/deploy.prd.yml")

    base_secrets = set(base_config["env"]["secret"])
    prd_secrets = set(prd_config["env"]["secret"])

    missing = base_secrets - prd_secrets
    assert not missing, (
        "config/deploy.prd.yml env.secret replaces the base list; "
        f"missing inherited secrets: {sorted(missing)}"
    )


def test_prd_allows_search_engine_indexing():
    prd_config = _load_deploy_config("config/deploy.prd.yml")

    assert prd_config["env"]["clear"]["SEARCH_ENGINE_INDEXING_ENABLED"] == "true"


def test_kamal_configs_do_not_deploy_flower_role():
    deploy_paths = [
        "config/deploy.yml",
        "config/deploy.dev1.yml",
        "config/deploy.dev2.yml",
        "config/deploy.prd.yml",
    ]

    for path in deploy_paths:
        config = _load_deploy_config(path)
        assert "flower" not in config.get("servers", {})

    base_config = _load_deploy_config("config/deploy.yml")
    for accessory in base_config["accessories"].values():
        assert "flower" not in accessory.get("roles", [])


def test_prd_uses_canonical_geoportal_base_url():
    prd_config = _load_deploy_config("config/deploy.prd.yml")

    assert prd_config["env"]["clear"]["GEOPORTAL_BASE_URL"] == "https://geo.btaa.org"


def test_prd_uses_info_log_level():
    prd_config = _load_deploy_config("config/deploy.prd.yml")

    assert prd_config["env"]["clear"]["LOG_LEVEL"] == "INFO"


def test_prd_feedback_defaults_to_sendmail():
    config_text = (REPO_ROOT / "config/deploy.prd.yml").read_text()

    assert "ENV.fetch('FEEDBACK_DELIVERY', 'sendmail')" in config_text


def test_prd_frontend_ignores_closed_stream_appsignal_notice():
    config_text = (REPO_ROOT / "config/deploy.prd.yml").read_text()

    assert (
        "ENV.fetch('APPSIGNAL_FRONTEND_IGNORE_ERRORS', 'Writable closed before stream finished')"
    ) in config_text


def test_prd_postgres_backup_streams_with_local_recovery_storage():
    prd_config = _load_deploy_config("config/deploy.prd.yml")
    config_text = (REPO_ROOT / "config/deploy.prd.yml").read_text()

    assert (
        "/var/lib/btaa-geospatial-api/backups:/var/backups/btaa-geospatial-api"
        in prd_config["volumes"]
    )
    assert "ENV.fetch('BACKUP_POSTGRES_TARGET', 's3')" in config_text
    assert "ENV.fetch('BACKUP_LOCAL_DIR', '/var/backups/btaa-geospatial-api')" in config_text
    assert "ENV.fetch('BACKUP_RETENTION_COUNT', '1')" in config_text


def test_prd_memory_profile_protects_service_headroom():
    prd_config = _load_deploy_config("config/deploy.prd.yml")
    config_text = (REPO_ROOT / "config/deploy.prd.yml").read_text()

    assert prd_config["servers"]["web"]["options"]["memory"] == "6144m"
    assert prd_config["servers"]["worker"]["options"]["memory"] == "4096m"
    assert prd_config["servers"]["cron"]["options"]["memory"] == "2048m"
    assert prd_config["servers"]["cron"]["options"]["cpus"] == 1.75

    elasticsearch = prd_config["accessories"]["elasticsearch"]
    assert elasticsearch["options"]["memory"] == "8g"
    assert elasticsearch["env"]["clear"]["ES_JAVA_OPTS"] == "-Xms4g -Xmx4g"

    redis = prd_config["accessories"]["redis"]
    assert redis["options"]["memory"] == "18g"
    assert "ENV.fetch('REDIS_MAXMEMORY', '14gb')" in config_text


def test_appsignal_prd_identity():
    prd_env = _load_deploy_config("config/deploy.prd.yml")["env"]["clear"]
    config_text = (REPO_ROOT / "config/deploy.prd.yml").read_text()

    assert prd_env["APPSIGNAL_ACTIVE"] == "true"
    assert prd_env["APPSIGNAL_APP_ENV"] == "production"
    assert prd_env["APPSIGNAL_APP_NAME"] == "BTAA Geospatial API - Production"
    assert prd_env["APPSIGNAL_BACKEND_ACTIVE"] == "true"
    assert prd_env["APPSIGNAL_BACKEND_APP_ENV"] == "production"
    assert prd_env["APPSIGNAL_BACKEND_APP_NAME"] == "BTAA Geospatial API - Production"
    assert prd_env["APPSIGNAL_BACKEND_APP_ID"] == "6a31948735fc588db66c770e"
    assert prd_env["APPSIGNAL_BACKEND_ENABLE_HOST_METRICS"] == "true"
    assert prd_env["APPSIGNAL_BACKEND_HOST_ROLE"] == "backend"
    assert prd_env["APPSIGNAL_BACKEND_WORKING_DIRECTORY_PATH"] == "/tmp/appsignal-backend"
    assert prd_env["APPSIGNAL_BACKEND_OPENTELEMETRY_PORT"] == "8099"
    assert prd_env["APPSIGNAL_FRONTEND_ACTIVE"] == "true"
    assert prd_env["APPSIGNAL_FRONTEND_APP_ENV"] == "production"
    assert prd_env["APPSIGNAL_FRONTEND_APP_NAME"] == "BTAA Geoportal SSR - Production"
    assert prd_env["APPSIGNAL_FRONTEND_APP_ID"] == "6a31948035fc588db66c7704"
    assert prd_env["APPSIGNAL_FRONTEND_ENABLE_HOST_METRICS"] == "false"
    assert prd_env["APPSIGNAL_FRONTEND_HOST_ROLE"] == "frontend"
    assert prd_env["APPSIGNAL_FRONTEND_WORKING_DIRECTORY_PATH"] == "/tmp/appsignal-frontend"
    assert prd_env["APPSIGNAL_FRONTEND_OPENTELEMETRY_PORT"] == "8100"
    assert "APP_REVISION" in prd_env
    assert APP_REVISION_EXPR in config_text
    assert "unknown" not in prd_env["APP_REVISION"]
    assert "'unknown'" not in config_text


def test_appsignal_dev2_identity():
    dev2_env = _load_deploy_config("config/deploy.dev2.yml")["env"]["clear"]
    config_text = (REPO_ROOT / "config/deploy.dev2.yml").read_text()

    assert dev2_env["APPSIGNAL_ACTIVE"] == "true"
    assert dev2_env["APPSIGNAL_APP_ENV"] == "development"
    assert dev2_env["APPSIGNAL_APP_NAME"] == "BTAA Geospatial API - Development"
    assert dev2_env["APPSIGNAL_BACKEND_ACTIVE"] == "true"
    assert dev2_env["APPSIGNAL_BACKEND_APP_ENV"] == "development"
    assert dev2_env["APPSIGNAL_BACKEND_APP_NAME"] == "BTAA Geospatial API - Development"
    assert dev2_env["APPSIGNAL_BACKEND_APP_ID"] == "6a316c2135fc588db66c7661"
    assert dev2_env["APPSIGNAL_BACKEND_ENABLE_HOST_METRICS"] == "true"
    assert dev2_env["APPSIGNAL_BACKEND_HOST_ROLE"] == "backend"
    assert dev2_env["APPSIGNAL_BACKEND_WORKING_DIRECTORY_PATH"] == "/tmp/appsignal-backend"
    assert dev2_env["APPSIGNAL_BACKEND_OPENTELEMETRY_PORT"] == "8099"
    assert dev2_env["APPSIGNAL_FRONTEND_ACTIVE"] == "true"
    assert dev2_env["APPSIGNAL_FRONTEND_APP_ENV"] == "development"
    assert dev2_env["APPSIGNAL_FRONTEND_APP_NAME"] == "BTAA Geoportal SSR - Development"
    assert dev2_env["APPSIGNAL_FRONTEND_APP_ID"] == "6a316c1a35fc588db66c7657"
    assert dev2_env["APPSIGNAL_FRONTEND_ENABLE_HOST_METRICS"] == "false"
    assert dev2_env["APPSIGNAL_FRONTEND_HOST_ROLE"] == "frontend"
    assert dev2_env["APPSIGNAL_FRONTEND_WORKING_DIRECTORY_PATH"] == "/tmp/appsignal-frontend"
    assert dev2_env["APPSIGNAL_FRONTEND_OPENTELEMETRY_PORT"] == "8100"
    assert "APP_REVISION" in dev2_env
    assert APP_REVISION_EXPR in config_text
    assert "unknown" not in dev2_env["APP_REVISION"]
    assert "'unknown'" not in config_text


def test_appsignal_dev1_disabled():
    dev1_env = _load_deploy_config("config/deploy.dev1.yml")["env"]["clear"]
    config_text = (REPO_ROOT / "config/deploy.dev1.yml").read_text()

    assert dev1_env["APPSIGNAL_ACTIVE"] == "false"
    assert dev1_env["APPSIGNAL_APP_ENV"] == "development"
    assert dev1_env["APPSIGNAL_BACKEND_ACTIVE"] == "false"
    assert dev1_env["APPSIGNAL_BACKEND_APP_ENV"] == "development"
    assert dev1_env["APPSIGNAL_BACKEND_APP_NAME"] == "BTAA Geospatial API - Development"
    assert dev1_env["APPSIGNAL_BACKEND_APP_ID"] == "6a316c2135fc588db66c7661"
    assert dev1_env["APPSIGNAL_BACKEND_ENABLE_HOST_METRICS"] == "false"
    assert dev1_env["APPSIGNAL_BACKEND_HOST_ROLE"] == "backend"
    assert dev1_env["APPSIGNAL_BACKEND_WORKING_DIRECTORY_PATH"] == "/tmp/appsignal-backend"
    assert dev1_env["APPSIGNAL_BACKEND_OPENTELEMETRY_PORT"] == "8099"
    assert dev1_env["APPSIGNAL_FRONTEND_ACTIVE"] == "false"
    assert dev1_env["APPSIGNAL_FRONTEND_APP_ENV"] == "development"
    assert dev1_env["APPSIGNAL_FRONTEND_APP_NAME"] == "BTAA Geoportal SSR - Development"
    assert dev1_env["APPSIGNAL_FRONTEND_APP_ID"] == "6a316c1a35fc588db66c7657"
    assert dev1_env["APPSIGNAL_FRONTEND_ENABLE_HOST_METRICS"] == "false"
    assert dev1_env["APPSIGNAL_FRONTEND_HOST_ROLE"] == "frontend"
    assert dev1_env["APPSIGNAL_FRONTEND_WORKING_DIRECTORY_PATH"] == "/tmp/appsignal-frontend"
    assert dev1_env["APPSIGNAL_FRONTEND_OPENTELEMETRY_PORT"] == "8100"
    assert "APP_REVISION" in dev1_env
    assert APP_REVISION_EXPR in config_text
    assert "unknown" not in dev1_env["APP_REVISION"]
    assert "'unknown'" not in config_text


def test_frontend_appsignal_uses_node_option_names():
    config_text = (REPO_ROOT / "frontend/appsignal.cjs").read_text()

    assert "enableHostMetrics:" in config_text
    assert "hostRole:" in config_text
    assert "workingDirectoryPath:" in config_text
    assert "opentelemetryPort:" in config_text
    assert "opentelemetry_port:" not in config_text


def test_frontend_appsignal_preloads_before_other_node_require_hooks():
    package_text = (REPO_ROOT / "frontend/package.json").read_text()

    assert "--require ./appsignal.cjs --require source-map-support/register" in package_text
    assert "--require source-map-support/register --require ./appsignal.cjs" not in package_text


def test_redis_keeps_aof_and_exposes_snapshot_schedule():
    base = _load_deploy_config("config/deploy.yml")
    command = base["accessories"]["redis"]["cmd"]
    assert '--save "$REDIS_SAVE"' in command
    assert "--appendonly yes" in command
    production = (REPO_ROOT / "config/deploy.prd.yml").read_text()
    assert "ENV.fetch('REDIS_SAVE', '')" in production


def test_elasticsearch_rebuilds_snapshot_keystore_before_start():
    config = _load_deploy_config("config/deploy.prd.yml")
    command = config["accessories"]["elasticsearch"]["cmd"]
    for setting in ("access_key", "secret_key"):
        assert f"elasticsearch-keystore add -x -f s3.client.default.{setting}" in command
    assert command.index("elasticsearch-keystore") < command.index("exec /usr/local/bin/")


def test_streaming_backup_default_preserves_encryption():
    production = (REPO_ROOT / "config/deploy.prd.yml").read_text()
    assert "ENV.fetch('BACKUP_POSTGRES_STREAM', 'true')" in production
    assert "ENV.fetch('BACKUP_S3_SSE', 'AES256')" in production


def test_dev2_regular_release_omits_the_cutover_credential():
    base = _load_deploy_config("config/deploy.yml")["env"]["secret"]
    dev2 = _load_deploy_config("config/deploy.dev2.yml")["env"]
    assert set(dev2["secret"]) == set(base) - {"KITHE_BRIDGE_TOKEN"}
    assert dev2["clear"]["KITHE_BRIDGE_URL"] == ""


def test_geomg_alpha_opt_in_is_confined_to_dev2():
    base = _load_deploy_config("config/deploy.yml")["env"]["clear"]
    assert base["GEOMG_V2_ENABLED"] == "false"
    for destination in ("dev1", "prd"):
        overrides = _load_deploy_config(f"config/deploy.{destination}.yml")["env"]["clear"]
        assert (base | overrides)["GEOMG_V2_ENABLED"] == "false"
    for profile in (
        "config/deploy.dev2.yml",
        "config/deploy.geomg-alpha.dev2.yml",
        "config/deploy.stage-combined.dev2.yml",
        "admin/config/deploy.alpha.dev2.yml",
    ):
        assert "GEOMG_V2_ENABLED" in _load_deploy_config(profile)["env"]["clear"]
