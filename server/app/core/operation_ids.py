"""对外 OpenAPI 的 operationId 登记表。

operationId 是外部调用方生成客户端方法名的依据；FastAPI 默认按路径拼接，
路径一改方法名就变。这里按「资源_动作」显式固定，路径调整不影响客户端方法名。
每个 HTTP 操作必须在此登记，缺项在装配应用时立即失败，避免静默回退到默认值。
"""

from __future__ import annotations

from fastapi.routing import APIRoute

OPERATION_IDS: dict[tuple[str, str], str] = {
    ("/api/v1/doors", "GET"): "doors_list",
    ("/api/v1/devices/{device_id}/assign", "POST"): "devices_assign",
    ("/api/v1/devices/{device_id}/settle", "POST"): "devices_settle",
    ("/api/v1/devices/enroll", "POST"): "devices_enroll",
    ("/api/v1/devices", "GET"): "devices_list",
    ("/api/v1/devices", "PATCH"): "devices_order_update",
    ("/api/v1/devices/{device_id}/photo", "POST"): "devices_photo",
    ("/api/v1/devices/{device_id}", "PATCH"): "devices_update",
    ("/api/v1/devices/{device_id}", "GET"): "devices_get",
    ("/api/v1/devices/{device_id}/exec", "POST"): "devices_exec",
    ("/api/v1/devices/{device_id}/capture", "POST"): "devices_capture",
    ("/api/v1/devices/{device_id}/restart-app", "POST"): "devices_restart_app",
    ("/api/v1/devices/{device_id}/clock-set", "POST"): "devices_clock_set",
    ("/api/v1/devices/{device_id}/restart-bath", "POST"): "devices_restart_bath",
    ("/api/v1/devices/{device_id}/reboot", "POST"): "devices_reboot",
    ("/api/v1/devices/{device_id}/ui-dump", "POST"): "devices_ui_dump",
    ("/api/v1/devices/{device_id}/ui-touch", "POST"): "devices_ui_touch",
    ("/api/v1/devices/{device_id}/ui-key", "POST"): "devices_ui_key",
    ("/api/v1/devices/{device_id}/ui-input", "POST"): "devices_ui_input",
    ("/api/v1/devices/link-events", "GET"): "devices_link_events_list",
    ("/api/v1/devices/{device_id}/logs", "GET"): "devices_logs_get",
    ("/api/v1/devices/{device_id}/logs/history", "GET"): "devices_logs_history_list",
    ("/api/v1/devices/{device_id}/logs/live", "GET"): "devices_logs_live_get",
    ("/api/v1/devices/{device_id}/freelist", "GET"): "devices_freelist_get",
    ("/api/v1/devices/{device_id}/freelist", "PUT"): "devices_freelist_put",
    ("/api/v1/devices/{device_id}/hold", "POST"): "power_hold",
    ("/api/v1/devices/{device_id}/hold", "GET"): "power_hold_status",
    ("/api/v1/devices/{device_id}/resume", "POST"): "power_resume",
    ("/api/v1/devices/{device_id}/water/open", "POST"): "water_open",
    ("/api/v1/devices/{device_id}/water/close", "POST"): "water_close",
    ("/api/v1/devices/{device_id}/water", "GET"): "water_status",
    ("/api/v1/devices/{device_id}/bridge/open", "POST"): "bridge_open",
    ("/api/v1/devices/{device_id}/bridge/close", "POST"): "bridge_close",
    ("/api/v1/devices/{device_id}/bridge", "GET"): "bridge_status",
    ("/api/v1/config/spec", "GET"): "config_spec_get",
    ("/api/v1/config", "GET"): "config_get",
    ("/api/v1/config", "PUT"): "config_put",
    ("/api/v1/devices/{device_id}/config", "GET"): "device_config_get",
    ("/api/v1/devices/{device_id}/config", "PUT"): "device_config_put",
    ("/api/v1/ota/releases/{version}/download", "GET"): "ota_release_download",
    ("/api/v1/ota/releases/{version}/rearm", "POST"): "ota_release_rearm",
    ("/api/v1/ota/releases/{version}", "DELETE"): "ota_release_delete",
    ("/api/v1/ota/releases", "GET"): "ota_releases_list",
    ("/api/v1/ota/releases", "POST"): "ota_release_upload",
    ("/api/v1/ota/installs", "GET"): "ota_installs_list",
    ("/ota/manifest", "GET"): "ota_manifest_get",
    ("/api/v1/audit/calls", "GET"): "audit_calls_list",
    ("/api/v1/audit/commands", "GET"): "audit_commands_list",
    ("/api/v1/audit/job-runs", "GET"): "audit_job_runs_list",
    ("/api/v1/users/me", "GET"): "users_me_get",
    ("/api/v1/users", "GET"): "users_list",
    ("/api/v1/users", "POST"): "users_create",
    ("/api/v1/users/{username}", "PUT"): "users_update",
    ("/api/v1/users/{username}", "DELETE"): "users_delete",
    ("/api/v1/users/{username}/keys", "POST"): "users_keys_issue",
    ("/api/v1/users/{username}/keys", "GET"): "users_keys_list",
    ("/api/v1/users/{username}/keys/{key_id}", "PUT"): "users_keys_update",
    ("/api/v1/users/{username}/keys/{key_id}", "DELETE"): "users_keys_revoke",
    ("/api/v1/jobs/status", "GET"): "jobs_status_get",
    ("/voice/assets/{asset_id}.mp3", "GET"): "voice_asset_download",
    ("/api/v1/voice/spec", "GET"): "voice_spec_get",
    ("/api/v1/voice/status", "GET"): "voice_status_get",
    ("/api/v1/voice/assets", "GET"): "voice_assets_list",
    ("/api/v1/voice/assets", "POST"): "voice_assets_create",
    ("/api/v1/voice/assets/{asset_id}", "PATCH"): "voice_asset_rename",
    ("/api/v1/voice/assets/{asset_id}", "DELETE"): "voice_asset_delete",
    ("/api/v1/voice/rules", "GET"): "voice_rules_list",
    ("/api/v1/voice/rules", "POST"): "voice_rules_create",
    ("/api/v1/voice/rules/{rule_id}", "PUT"): "voice_rule_update",
    ("/api/v1/voice/rules/{rule_id}", "PATCH"): "voice_rule_patch",
    ("/api/v1/voice/rules/{rule_id}", "DELETE"): "voice_rule_delete",
    ("/api/v1/voice/preview", "POST"): "voice_preview",
    ("/api/v1/voice/rules/{rule_id}/push", "POST"): "voice_rule_push",
    ("/api/v1/voice/deliveries", "GET"): "voice_deliveries_list",
    ("/api/v1/auth/login", "POST"): "auth_login",
    ("/api/v1/auth/logout", "POST"): "auth_logout",
    ("/healthz", "GET"): "health_get",
    ("/problems/{problem_code}", "GET"): "problems_get",
}


def operation_id_for(route: APIRoute) -> str:
    """FastAPI 的 operationId 生成器：只接受登记过的路径与方法。"""
    for method in sorted(route.methods or ()):
        if method == "HEAD":
            continue
        key = (route.path, method)
        if key in OPERATION_IDS:
            return OPERATION_IDS[key]
    message = f"OpenAPI operationId 未登记：{route.path} {sorted(route.methods or ())}"
    raise RuntimeError(message)


__all__: list[str] = ["OPERATION_IDS", "operation_id_for"]
