"""可选的模型配置：增删改查与连接测试。所有成员可读（发起运行时选用），只有管理员可改。"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from agentplatform import model_profiles
from agentplatform.audit import audit
from agentplatform.config import get_settings
from agentplatform.db import db_session
from agentplatform.models import ModelProfile
from agentplatform.secrets import SecretError, decrypt_secret, encrypt_secret

from .deps import ApiError, Principal, authorize, client_ip, require_user, uuid_or_404

router = APIRouter(prefix="/v1", tags=["models"])


def model_dict(row: ModelProfile) -> dict[str, Any]:
    effective_input, effective_output = model_profiles.derive_prices(row)
    return {
        "id": str(row.id), "name": row.name, "protocol": row.protocol, "protocol_label": model_profiles.PROTOCOLS.get(row.protocol, row.protocol),
        "base_url": row.base_url, "model": row.model, "api_key_hint": row.api_key_hint, "group_name": row.group_name,
        "price_factor": float(row.price_factor) if row.price_factor is not None else None,
        "price_input_per_1m": float(row.price_input_per_1m or 0), "price_output_per_1m": float(row.price_output_per_1m or 0),
        "effective_price_input_per_1m": effective_input, "effective_price_output_per_1m": effective_output,
        "currency": "CNY",
        "enabled": row.enabled, "is_default": row.is_default,
        "last_check_at": row.last_check_at.isoformat() if row.last_check_at else None, "last_check_ok": row.last_check_ok,
        "last_check_message": row.last_check_message,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def _load(db, principal: Principal, model_id: str, *, act: str) -> ModelProfile:  # noqa: ANN001
    row = db.execute(
        select(ModelProfile).where(ModelProfile.id == uuid_or_404(model_id, "模型"), ModelProfile.tenant_id == uuid.UUID(principal.tenant_id))
    ).scalar_one_or_none()
    if row is None:
        raise ApiError(404, "not_found", "模型配置不存在")
    authorize(principal, "models", act)
    return row


def _key_material(body: dict[str, Any], principal: Principal) -> tuple[str, str | None]:
    """新密钥的（密文， 提示）；没给密钥时可以从另一条配置沿用同一把密钥（例如同一服务商的多个模型）。"""
    api_key = str(body.get("api_key") or "").strip()
    if api_key:
        return encrypt_secret(api_key), f"…{api_key[-4:]}"
    source_id = body.get("inherit_key_from")
    if source_id:
        with db_session() as db:
            source = _load(db, principal, str(source_id), act="read")
            return source.api_key_encrypted, source.api_key_hint
    raise ApiError(400, "validation_error", "请填写 API 密钥")


def _clear_other_defaults(db, tenant_id: str, keep: uuid.UUID) -> None:  # noqa: ANN001
    db.execute(
        update(ModelProfile).where(ModelProfile.tenant_id == uuid.UUID(tenant_id), ModelProfile.id != keep, ModelProfile.is_default.is_(True))
        .values(is_default=False)
    )


def _apply(body: dict[str, Any], *, creating: bool) -> dict[str, Any]:
    try:
        return model_profiles.normalize(body, creating=creating)
    except ValueError as exc:
        raise ApiError(400, "validation_error", str(exc)) from exc


def _platform(settings) -> dict[str, str]:  # noqa: ANN001
    return {"model": settings.llm_model, "label": f"平台默认 · {settings.llm_model}"}


@router.get("/models")
def list_models(principal: Principal = Depends(require_user)) -> dict[str, Any]:
    authorize(principal, "models", "read")
    with db_session() as db:
        rows = db.execute(select(ModelProfile).order_by(ModelProfile.is_default.desc(), ModelProfile.created_at)).scalars().all()
        items = [model_dict(row) for row in rows]
    default_id = next((item["id"] for item in items if item["is_default"] and item["enabled"]), None)
    return {"models": items, "default_model_id": default_id, "platform": _platform(get_settings())}


@router.post("/models", status_code=201)
def create_model(body: dict[str, Any], request: Request, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    authorize(principal, "models", "manage")
    values = _apply(body, creating=True)
    encrypted, hint = _key_material(body, principal)
    with db_session() as db:
        row = ModelProfile(tenant_id=uuid.UUID(principal.tenant_id), api_key_encrypted=encrypted, api_key_hint=hint, **values)
        if body.get("is_default"):
            row.is_default = True
        db.add(row)
        try:
            db.flush()
        except IntegrityError as exc:
            raise ApiError(409, "conflict", f"已有名为「{row.name}」的模型") from exc
        if row.is_default:
            _clear_other_defaults(db, principal.tenant_id, row.id)
        audit(db, tenant_id=principal.tenant_id, action="model.create", resource_type="model_profile", resource_id=str(row.id),
              actor_id=principal.user_id, actor_type="user", ip=client_ip(request),
              detail={"name": row.name, "protocol": row.protocol, "model": row.model, "base_url": row.base_url})
        return {"model": model_dict(row)}


@router.patch("/models/{model_id}")
def update_model(model_id: str, body: dict[str, Any], request: Request, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    if not any(key in body for key in ("name", "protocol", "base_url", "model", "api_key", "inherit_key_from", "group_name", "price_factor",
                                       "price_input_per_1m", "price_output_per_1m", "enabled", "is_default")):
        raise ApiError(400, "validation_error", "没有要修改的内容")
    values = _apply(body, creating=False)
    replace_key = "api_key" in body or "inherit_key_from" in body
    encrypted, hint = _key_material(body, principal) if replace_key else (None, None)
    with db_session() as db:
        row = _load(db, principal, model_id, act="manage")
        for key, value in values.items():
            setattr(row, key, value)
        if replace_key:
            row.api_key_encrypted, row.api_key_hint = encrypted, hint
            row.last_check_at = row.last_check_ok = row.last_check_message = None
        if "is_default" in body:
            row.is_default = bool(body["is_default"])
        try:
            db.flush()
        except IntegrityError as exc:
            raise ApiError(409, "conflict", f"已有名为「{row.name}」的模型") from exc
        if row.is_default:
            _clear_other_defaults(db, principal.tenant_id, row.id)
        audit(db, tenant_id=principal.tenant_id, action="model.update", resource_type="model_profile", resource_id=str(row.id),
              actor_id=principal.user_id, actor_type="user", ip=client_ip(request), detail={"fields": sorted(body)})
        return {"model": model_dict(row)}


@router.delete("/models/{model_id}")
def delete_model(model_id: str, request: Request, principal: Principal = Depends(require_user)) -> dict[str, Any]:
    with db_session() as db:
        row = _load(db, principal, model_id, act="manage")
        name = row.name
        db.delete(row)
        audit(db, tenant_id=principal.tenant_id, action="model.delete", resource_type="model_profile", resource_id=str(row.id),
              actor_id=principal.user_id, actor_type="user", ip=client_ip(request), detail={"name": name})
    return {"deleted": True, "id": model_id}


@router.post("/models/test")
def test_model(body: dict[str, Any], principal: Principal = Depends(require_user)) -> dict[str, Any]:
    """连接测试：对已保存的配置（带 id）或表单里尚未保存的内容发一次最小请求。已保存的配置会记下这次结果。"""
    protocol, base_url, model, api_key = (str(body.get(key) or "") for key in ("protocol", "base_url", "model", "api_key"))
    stored = None
    if body.get("id"):
        with db_session() as db:
            stored = _load(db, principal, str(body["id"]), act="manage")
        protocol, base_url, model = protocol or stored.protocol, base_url or stored.base_url, model or stored.model
        if not api_key:
            try:
                api_key = decrypt_secret(stored.api_key_encrypted)
            except SecretError as exc:
                raise ApiError(409, "conflict", f"已保存的密钥无法使用：{exc}") from exc
    elif not (protocol and base_url and model and api_key):
        raise ApiError(400, "validation_error", "请先填写协议、接口地址、模型 ID 与 API 密钥")
    if protocol not in model_profiles.PROTOCOLS:
        raise ApiError(400, "validation_error", "协议只能是 anthropic 或 openai")
    try:
        base_url = model_profiles.normalize_url(base_url)
    except ValueError as exc:
        raise ApiError(400, "validation_error", str(exc)) from exc
    result = model_profiles.probe(protocol, base_url, model, api_key)
    if stored is not None and not body.get("api_key"):
        with db_session() as db:
            stored = db.get(ModelProfile, stored.id)
            stored.last_check_at = datetime.now(timezone.utc)
            stored.last_check_ok = result["ok"]
            stored.last_check_message = str(result["message"])[:300]
            return {"result": result, "model": model_dict(stored)}
    return {"result": result}
